#!/usr/bin/env python3
"""
mutant_hunt.py — Motor AST de testes de mutação diff-scoped para Python (PROTOCOLO v5.0, §10).

Gera mutantes cirúrgicos na AST (operadores aritméticos, comparadores, constantes booleanas
e retornos não-nulos) e executa o comando de teste para cada mutante — sempre sobre uma
CÓPIA do alvo em diretório temporário (bootstrap explícito + meta_path),
NUNCA sobre o fonte original. Hunts paralelas não se corrompem porque o
arquivo-fonte jamais é escrito.

Veredito honesto: antes de mutar, a suíte é executada uma vez contra o código ORIGINAL.
Se ela já está vermelha (`baseline_broken`) ou estoura o timeout (`baseline_timeout`),
não existe baseline confiável — saída 2. Timeout em mutante individual é INCONCLUSIVO
(não conta como kill) e zero mutantes gerados também é inconclusivo (saída 2), nunca 100%.
Sem recibo de carga com módulo, caminho resolvido e SHA-256 do mutante, o resultado é
`load_unverified` (saída 2), nunca sobrevivência ou abate presumido.

Modo `--auto-diff`: em vez de `--target`, enumera sozinho os arquivos `.py`
alterados no worktree (`git diff --name-only <ref>` + não-rastreados via
`ls-files --others`) e caça mutantes em cada um — é o modo usado quando o
portão entra na matriz EXECUTAR, onde o "alvo" é justamente o diff do driver.

Códigos de saída:
  0  kill_rate >= --min-kill-rate
  1  kill_rate < --min-kill-rate (testes fracos / mutantes sobreviventes acima do tolerado)
  2  arquivo inválido, erro de sintaxe, parâmetros incorretos, suíte base quebrada,
     timeout de baseline, carga não comprovada ou zero mutantes (resultado inconclusivo)
  3  NÃO-APLICÁVEL (--auto-diff): zero arquivos .py no diff — o portão rodou e
     reportou "nada a verificar"; o runner conta 3 como n/a, nunca verde
"""
from __future__ import annotations

import argparse
import ast
import copy
import hashlib
import json
import os
import secrets
os.environ.setdefault("NoDefaultCurrentDirectoryInExePath", "1")  # CWD-poisoning (banca v10 A2)
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import tempfile

SUITE_ROOT = Path(__file__).resolve().parents[2]
if str(SUITE_ROOT) not in sys.path:
    sys.path.insert(0, str(SUITE_ROOT))


for _s in (sys.stdout, sys.stderr, sys.stdin):
    if hasattr(_s, "reconfigure"):
        try:
            _s.reconfigure(encoding="utf-8")
        except Exception:
            pass

_BINOP_SWAPS: dict[type[ast.operator], tuple[type[ast.operator], str]] = {
    ast.Add: (ast.Sub, "BinOp(+ -> -)"),
    ast.Sub: (ast.Add, "BinOp(- -> +)"),
    ast.Mult: (ast.FloorDiv, "BinOp(* -> //)"),
    ast.FloorDiv: (ast.Mult, "BinOp(// -> *)"),
}

_CMPOP_SWAPS: dict[type[ast.cmpop], tuple[type[ast.cmpop], str]] = {
    ast.Eq: (ast.NotEq, "Compare(== -> !=)"),
    ast.NotEq: (ast.Eq, "Compare(!= -> ==)"),
    ast.Lt: (ast.GtE, "Compare(< -> >=)"),
    ast.GtE: (ast.Lt, "Compare(>= -> <)"),
    ast.Gt: (ast.LtE, "Compare(> -> <=)"),
    ast.LtE: (ast.Gt, "Compare(<= -> >)"),
}


def _is_main_guard(node: ast.Compare) -> bool:
    if isinstance(node.left, ast.Name) and node.left.id == "__name__":
        return True
    for comp in node.comparators:
        if isinstance(comp, ast.Constant) and comp.value == "__main__":
            return True
    return False


def _collect_mutants(tree: ast.AST, diff_lines: set[int] | None, max_mutants: int) -> list[tuple[int, str, str]]:
    """Retorna lista de (lineno, description, mutated_source) limitada a max_mutants."""
    candidates: list[tuple[int, str, str]] = []

    # Enumera nós em ordem determinística (pré-ordem)
    all_nodes = list(ast.walk(tree))
    for idx, node in enumerate(all_nodes):
        if len(candidates) >= max_mutants:
            break
        lineno = getattr(node, "lineno", None)
        if lineno is None:
            continue
        if diff_lines is not None and lineno not in diff_lines:
            continue

        if isinstance(node, ast.BinOp) and type(node.op) in _BINOP_SWAPS:
            new_op_cls, desc = _BINOP_SWAPS[type(node.op)]
            cloned = copy.deepcopy(tree)
            target_node = list(ast.walk(cloned))[idx]
            if isinstance(target_node, ast.BinOp):
                target_node.op = new_op_cls()
                ast.fix_missing_locations(cloned)
                candidates.append((lineno, desc, ast.unparse(cloned)))

        elif isinstance(node, ast.Compare) and node.ops and not _is_main_guard(node):
            first_op = node.ops[0]
            if type(first_op) in _CMPOP_SWAPS:
                new_cmp_cls, desc = _CMPOP_SWAPS[type(first_op)]
                cloned = copy.deepcopy(tree)
                target_node = list(ast.walk(cloned))[idx]
                if isinstance(target_node, ast.Compare) and target_node.ops:
                    target_node.ops[0] = new_cmp_cls()
                    ast.fix_missing_locations(cloned)
                    candidates.append((lineno, desc, ast.unparse(cloned)))

        elif isinstance(node, ast.Constant) and isinstance(node.value, bool):
            new_val = not node.value
            desc = f"Constant({node.value} -> {new_val})"
            cloned = copy.deepcopy(tree)
            target_node = list(ast.walk(cloned))[idx]
            if isinstance(target_node, ast.Constant):
                target_node.value = new_val
                ast.fix_missing_locations(cloned)
                candidates.append((lineno, desc, ast.unparse(cloned)))

        elif isinstance(node, ast.Return) and node.value is not None:
            if isinstance(node.value, ast.Constant) and node.value.value is None:
                continue
            desc = "Return(expr -> None)"
            cloned = copy.deepcopy(tree)
            target_node = list(ast.walk(cloned))[idx]
            if isinstance(target_node, ast.Return):
                target_node.value = ast.Constant(value=None)
                ast.fix_missing_locations(cloned)
                candidates.append((lineno, desc, ast.unparse(cloned)))

    return candidates


# A11 (banca v10): GIT_DIR/GIT_WORK_TREE/GIT_INDEX_FILE/GIT_CONFIG_* plantados
# no ambiente redirecionariam o git dos vereditos para outro repo/index.
# Delta-F10: delega para sanitized_child_env canônico.
def _git_env(root: Path) -> dict:
    from henke.state_paths import sanitized_child_env
    return sanitized_child_env(root)


def _diff_hunk_lines(output: str) -> set[int] | None:
    lines: set[int] = set()
    for m in re.finditer(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@", output, flags=re.M):
        start = int(m.group(1))
        count = int(m.group(2)) if m.group(2) is not None else 1
        lines.update(range(start, start + max(count, 1)))
    return lines if lines else None


def extract_diff_lines(target: Path, git_ref: str = "HEAD") -> set[int] | None:
    """Extrai o conjunto de linhas modificadas/adicionadas em `target` via `git diff -U0`."""
    t = Path(target).resolve()
    try:
        res = subprocess.run(
            ["git", "-c", "core.fsmonitor=false", "-c", "diff.external=",
             "diff", "--no-ext-diff", "--no-textconv", "-U0", git_ref, "--", str(t)],
            cwd=str(t.parent),
            capture_output=True,
            text=True,
            encoding="utf-8",
            env=_git_env(t.parent),
            errors="replace",
            timeout=5,
        )
        if res.returncode != 0 or not res.stdout.strip():
            return None
        return _diff_hunk_lines(res.stdout)
    except Exception:
        return None


def _import_module_names(t: Path) -> list[str]:
    """Nomes de import que devem resolver para o mutante (ex.: 'calc', 'pkg.calc')."""
    if t.stem == "__init__":
        parts = [t.parent.name]
        parent = t.parent.parent
    else:
        parts = [t.stem]
        parent = t.parent
    while parent.name and (parent / "__init__.py").is_file():
        parts.append(parent.name)
        parent = parent.parent
    return [".".join(reversed(parts))]


_SITE_HOOK_TEMPLATE = """\
# mutant_hunt.py — hook gerado: força resolução do alvo para o mutante no tempdir.
import importlib.abc as _ia
import importlib.machinery as _im
import importlib.util as _ilu
import sys as _sys
from pathlib import Path as _P

# fullname -> (mutant_path, original_path, is_package, original_pkg_dir)
_MUTANT_FILES = {mapping!r}
_RECEIPT = {receipt!r}


class {cls}(object):
    def find_spec(self, fullname, path=None, target=None):
        ent = _MUTANT_FILES.get(fullname)
        if ent is None:
            # Namespace packages and unittest discovery can import under an alternate name.
            # Only intercept when Python resolves fullname to the exact target file.
            leaf = fullname.rsplit(".", 1)[-1]
            for name, candidate in _MUTANT_FILES.items():
                if name.rsplit(".", 1)[-1] != leaf:
                    continue
                original = _im.PathFinder.find_spec(fullname, path)
                if original is None or original.origin is None:
                    continue
                try:
                    if _P(original.origin).resolve() == _P(candidate[1]):
                        ent = candidate
                        break
                except (OSError, RuntimeError):
                    continue
        if ent is None:
            return None
        src, orig, is_pkg, pkg_dir = ent
        loader = {loader_cls}(src)
        spec = _ilu.spec_from_loader(fullname, loader, origin=orig, is_package=is_pkg)
        spec.has_location = True
        if is_pkg:
            spec.submodule_search_locations = [pkg_dir]
        return spec


class {loader_cls}(_ia.Loader):
    \"\"\"Executa o código do MUTANTE mas reporta __file__/__package__ do ORIGINAL.\"\"\"

    def __init__(self, src):
        self._src = src

    def create_module(self, spec):
        return None

    def exec_module(self, module):
        data = _P(self._src).read_bytes()
        code = compile(data, module.__spec__.origin or self._src, "exec")
        exec(code, module.__dict__)


if not any(isinstance(_f, {cls}) for _f in _sys.meta_path):
    _sys.meta_path.insert(0, {cls}())
"""


_BOOTSTRAP_TEMPLATE = r'''
"""Trusted prefix; test code starts only after the signing worker consumes its key."""
import _queue
import _thread
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import runpy
import site
import sys
import types


def _code_fields(code):
    return (code.co_consts, code.co_names, code.co_varnames, code.co_freevars,
            code.co_cellvars, code.co_filename, code.co_name, code.co_code,
            _getattr(code, 'co_qualname', code.co_name), code.co_linetable,
            _getattr(code, 'co_exceptiontable', b''))


def _plain_code(code):
    values = _list(_fields(code))
    for value in values:
        kind = _id(_type(value))
        if kind == _code_id:
            values.extend(_fields(value))
        elif kind in _containers:
            values.extend(value)
        elif kind not in _leaves:
            return False
    return True


def _frame_key(frame):
    if _type(frame) is not _frame_type:
        return None
    code = frame.f_code
    if not _plain(code):
        return None
    return _normcase(code.co_filename), code


def _private_frame_key():
    fields = types.FunctionType(_code_fields.__code__, {'_getattr': getattr})
    plain = types.FunctionType(_plain_code.__code__, dict(
        _list=list, _id=id, _type=type, _fields=fields, _code_id=id(types.CodeType),
        _containers=frozenset((id(tuple), id(frozenset))),
        _leaves=frozenset(map(id, (type(None), type(Ellipsis), bool, int, float, complex, str, bytes)))))
    return types.FunctionType(_frame_key.__code__, dict(
        _type=type, _frame_type=types.FrameType, _plain=plain, _normcase=os.path.normcase))


def _worker(queue, replies, ready, sealed, complete_id, key_path, receipt, expected, controls,
            open_file=open, remove=os.unlink, write=os.write, close_fd=os.close, open_fd=os.open,
            mac=hashlib.blake2b, ident=id,
            encode=json.encoder.encode_basestring_ascii, dict_get=dict.get,
            exit_now=os._exit, error_type=BaseException):
    frame_key = _private_frame_key()
    with open_file(key_path, 'rb') as input_file:
        key = input_file.read()
    remove(key_path)
    fd = open_fd(receipt, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    get, put = queue.get, replies.put
    release_seal = sealed.release
    pinned = []
    ready.release()
    try:
        while key:
            item = get()
            pinned.append(item)
            item_id = ident(item)
            payload, next_key = controls.get(item_id, (None, key))
            prefix = expected.get(frame_key(item))
            if prefix is not None:
                payload = (prefix + encode(dict_get(item.f_globals, '__name__')) + '}').encode()
            if payload is not None:
                line = payload.hex() + '\t' + mac(payload, key=key, digest_size=32).hexdigest() + '\n'
                write(fd, line.encode())
            key = next_key
            if not key:
                close_fd(fd)
                if item_id == complete_id:
                    release_seal()
            put(item_id)
    except error_type:
        exit_now(88)


def _worker_entry(arguments, exit_now=os._exit, error_type=BaseException):
    try:
        _worker(*arguments)
    except error_type:
        exit_now(88)


def _profile(frame, event, arg, native_audit=sys.audit):
    if event == 'call' and frame.f_code.co_name == '<module>':
        native_audit('henke.mutation.frame', frame)


def _install_guard(queue, violation, sealed, exit_now=os._exit):
    forbidden = frozenset(('gc.get_objects', 'gc.get_referrers', 'gc.get_referents',
                           'sys._current_frames', 'sys._current_exceptions',
                           'sys.addaudithook', 'sys.setprofile', 'sys.settrace'))
    put = queue.put
    is_sealed = sealed.locked

    def guard(event, args):
        if is_sealed() and event in forbidden:
            put(violation)
            exit_now(89)
        if is_sealed() and event == 'henke.mutation.frame':
            put(args[0])

    sys.setprofile(_profile)
    sys.addaudithook(guard)


def _expected_code(configuration):
    source = Path(configuration['source_path']).read_bytes()
    if hashlib.sha256(source).hexdigest() != configuration['source_sha256']:
        raise RuntimeError('mutation source changed before bootstrap')
    origin = configuration['target']
    code = compile(source, origin, 'exec', dont_inherit=True)
    evidence = dict(kind='load', original_path=origin,
                    mutated_path=configuration['source_path'], sha256=configuration['source_sha256'])
    prefix = json.dumps(evidence, separators=(',', ':'))[:-1] + ',"module":'
    return types.MappingProxyType({(os.path.normcase(origin), code): prefix})


def _start_attestor(configuration):
    queue, replies = _queue.SimpleQueue(), _queue.SimpleQueue()
    complete, violation = object(), object()
    sealed = _thread.allocate_lock()
    sealed.acquire()
    expected = _expected_code(configuration)
    controls = types.MappingProxyType({id(complete): (b'{"kind":"complete"}', b''),
                                       id(violation): (b'{"kind":"violation"}', b'')})
    ready = _thread.allocate_lock()
    ready.acquire()
    _install_guard(queue, violation, sealed)
    _thread.start_new_thread(_worker_entry, ((queue, replies, ready, sealed, id(complete),
                                             configuration['key'], configuration['receipt'],
                                             expected, controls),))
    ready.acquire()
    return queue.put, replies.get, complete


def _main_module():
    module = types.ModuleType('__main__')
    module.__dict__.update(__package__=None, __spec__=None)
    sys.modules['__main__'] = module
    return module.__dict__


def _script_paths(configuration):
    path = Path(configuration['value']).resolve()
    norm_path = os.path.normcase(str(path))
    origin = Path(configuration['target']) if norm_path == os.path.normcase(configuration['source_path']) else path
    source = Path(configuration['source_path']) if norm_path == os.path.normcase(configuration['target']) else path
    return origin, source


def _run(configuration):
    stage = str(Path(__file__).resolve().parent)
    sys.path[:] = [entry for entry in sys.path if entry != stage]
    if not configuration['no_site']:
        site.ENABLE_USER_SITE = False
        site.main()
    if configuration['hook'] is not None and not configuration['no_site']:
        spec = importlib.util.spec_from_file_location('sitecustomize', configuration['hook'])
        module = importlib.util.module_from_spec(spec)
        sys.modules['sitecustomize'] = module
        spec.loader.exec_module(module)
    put, receive, complete = _start_attestor(configuration)
    if not configuration['isolated']:
        if configuration['mode'] == 'script':
            origin, _ = _script_paths(configuration)
            sys.path.insert(0, str(origin.parent))
        else:
            sys.path.insert(0, '' if configuration['mode'] == 'command' else os.getcwd())
    try:
        mode = configuration['mode']
        if mode == 'command':
            sys.argv[:] = ['-c', *configuration['args']]
            exec(compile(configuration['value'], '<string>', 'exec', dont_inherit=True), _main_module())
        elif mode == 'module':
            sys.argv[:] = [configuration['value'], *configuration['args']]
            _main_module()
            runpy._run_module_as_main(configuration['value'], alter_argv=True)
        else:
            origin, source = _script_paths(configuration)
            sys.argv[:] = [configuration['value'], *configuration['args']]
            namespace = _main_module()
            namespace.update(__file__=str(origin), __cached__=None)
            exec(compile(source.read_bytes(), str(origin), 'exec', dont_inherit=True), namespace)
    finally:
        put(complete)
        while receive() != id(complete):
            pass


_run(json.loads(Path(sys.argv[1]).read_text(encoding='utf-8')))
'''


def _run_test_cmd(test_cmd: list[str], timeout_sec: float, env: dict | None = None,
                  cwd: Path | None = None) -> tuple[int | None, object | None]:
    """Roda a suíte uma vez sob ChildSupervisor. Retorna (returncode, res); (None, None) em timeout."""
    from henke.process_runner import run_process
    try:
        res = run_process(list(test_cmd), cwd=cwd, timeout_sec=timeout_sec, env=env)
    except (OSError, ValueError):
        return 1, None
    if getattr(res, "timed_out", False):
        return None, None
    return res.returncode, res


def _prepare_stage(stage: Path, target: Path) -> tuple[Path, Path]:
    stage = Path(stage).resolve()
    target = Path(target).resolve()
    finder_class = "_I" + secrets.token_hex(8)
    loader_class = "_L" + secrets.token_hex(8)
    mutant_path = stage / target.name
    is_pkg = target.stem == "__init__"
    pkg_dir = str(target.parent.resolve()) if is_pkg else ""
    mapping = {
        name: (str(mutant_path), str(target), is_pkg, pkg_dir)
        for name in _import_module_names(target)
    }
    receipt = stage / "loads.jsonl"
    hook = _SITE_HOOK_TEMPLATE.format(
        mapping=mapping, cls=finder_class, loader_cls=loader_class, receipt=str(receipt),
    )
    (stage / "sitecustomize.py").write_text(hook, encoding="utf-8")
    (stage / "bootstrap.py").write_text(_BOOTSTRAP_TEMPLATE, encoding="utf-8")
    return mutant_path, receipt


def _python_invocation(test_cmd: list[str], cwd: Path) -> dict | None:
    if not test_cmd:
        return None
    environment = _git_env(cwd)
    resolved = shutil.which(test_cmd[0], path=environment.get("PATH"))
    if resolved is None:
        return None
    if os.path.normcase(str(Path(resolved).resolve())) != os.path.normcase(str(Path(sys.executable).resolve())):
        return None
    flags: dict[str, int] = {}
    arguments = test_cmd[1:]
    modes = {"-c": "command", "-m": "module", "--": "script_next", "-": "stdin"}
    index = 0
    while index < len(arguments):
        tok = arguments[index]
        mode = modes.get(tok) if tok in modes else (None if tok.startswith("-") else "script")
        if mode is not None:
            offset = index if mode == "script" else index + 1
            if offset >= len(arguments) or mode == "stdin":
                return None
            return {
                "mode": "script" if mode == "script_next" else mode,
                "value": arguments[offset],
                "args": arguments[offset + 1:],
                "flags": flags,
            }
        letters = tok[1:]
        if not letters or set(letters) - set("EsSIOBuqv"):
            return None
        for letter in letters:
            flags[letter] = flags.get(letter, 0) + 1
        if flags.get("O", 0) > 2:
            return None
        index += 1
    return None


def _read_proof(receipt: Path, key: bytes, target: Path, mutant_path: Path, expected_sha256: str) -> dict:
    records: list[dict] = []
    try:
        for line in receipt.read_text(encoding="utf-8").splitlines():
            encoded, signature = line.split("\t")
            payload = bytes.fromhex(encoded)
            expected_mac = hashlib.blake2b(payload, key=key, digest_size=32).hexdigest()
            if not secrets.compare_digest(signature, expected_mac):
                raise ValueError("unauthenticated execution receipt")
            rec = json.loads(payload)
            if not isinstance(rec, dict):
                raise ValueError("execution receipt must be an object")
            records.append(rec)
    except (OSError, ValueError):
        records = []
    kinds = {r.get("kind") for r in records}
    complete = "complete" in kinds and "violation" not in kinds
    norm_orig = os.path.normcase(str(target))
    norm_mut = os.path.normcase(str(mutant_path))
    loads = [
        r for r in records
        if r.get("kind") == "load"
        and isinstance(r.get("module"), str) and r["module"]
        and os.path.normcase(str(r.get("original_path", ""))) == norm_orig
        and os.path.normcase(str(r.get("mutated_path", ""))) == norm_mut
        and r.get("sha256") == expected_sha256
    ]
    return {"complete": complete, "loads": loads}


def _attested_child_env(cwd: Path) -> dict:
    return {
        k: v for k, v in _git_env(cwd).items()
        if k.upper()[:9] != "COVERAGE_"
    }


def _run_attested_test(
    test_cmd: list[str],
    timeout_sec: float,
    cwd: Path,
    stage: Path,
    target: Path,
    source_path: Path,
    expected_sha256: str,
    hook: Path | None,
) -> tuple[int | None, object | None, dict]:
    stage = Path(stage).resolve()
    target = Path(target).resolve()
    source_path = Path(source_path).resolve()
    invocation = _python_invocation(test_cmd, cwd)
    assert invocation is not None
    key = secrets.token_bytes(32)
    key_path = stage / ("key-" + secrets.token_hex(16))
    fd = os.open(str(key_path), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as out_key:
        out_key.write(key)
    receipt = stage / "loads.jsonl"
    receipt.unlink(missing_ok=True)
    configuration = {
        **invocation,
        "target": str(target),
        "source_path": str(source_path),
        "source_sha256": expected_sha256,
        "key": str(key_path),
        "receipt": str(receipt),
        "hook": str(Path(hook).resolve()) if hook is not None else None,
        "no_site": bool(invocation["flags"].get("S")),
        "isolated": bool(invocation["flags"].get("I")),
    }
    config_path = stage / "invocation.json"
    config_path.write_text(json.dumps(configuration), encoding="utf-8")
    boot_flags = ["-E", "-S"] + [
        "-" + letter * count
        for letter, count in invocation["flags"].items()
        if letter in "sIOBuqv" and count > 0
    ]
    command = [sys.executable, *boot_flags, str(stage / "bootstrap.py"), str(config_path)]
    try:
        returncode, result = _run_test_cmd(command, timeout_sec, env=_attested_child_env(cwd), cwd=cwd)
        proof = _read_proof(receipt, key, target, source_path, expected_sha256)
        if returncode in (88, 89):
            proof["complete"] = False
        return returncode, result, proof
    finally:
        key_path.unlink(missing_ok=True)


def run_mutant_hunt(
    target: Path,
    test_cmd: list[str],
    max_mutants: int = 15,
    diff_lines: set[int] | None = None,
    timeout_sec: float = 10.0,
    cwd: Path | None = None,
) -> dict:
    """Executa caça a mutantes sobre `target` SEM escrever no fonte original, exigindo recibo de carga."""
    t = Path(target).resolve()
    run_cwd = Path(cwd).resolve() if cwd is not None else Path.cwd()
    original_bytes = t.read_bytes()
    original_sha256 = hashlib.sha256(original_bytes).hexdigest()
    tree = ast.parse(original_bytes.decode("utf-8"), filename=str(t))

    mutants = _collect_mutants(tree, diff_lines=diff_lines, max_mutants=max_mutants)
    total = len(mutants)

    report: dict = {
        "target": str(target),
        "status": "ok",
        "baseline_exit": None,
        "total_mutants": total,
        "killed": 0,
        "survived": 0,
        "inconclusive": 0,
        "kill_rate": None,
        "survivors": [],
        "inconclusive_mutants": [],
        "original_sha256": original_sha256,
        "execution_evidence": [],
    }

    if total == 0:
        report["status"] = "no_mutants"
        return report

    if _python_invocation(test_cmd, run_cwd) is None:
        report["status"] = "runner_unverified"
        return report

    with tempfile.TemporaryDirectory() as td:
        stage = Path(td).resolve()
        mutant_path, _receipt = _prepare_stage(stage, t)
        base_rc, base_res, base_proof = _run_attested_test(
            test_cmd, timeout_sec, run_cwd, stage, t, t, original_sha256, None,
        )
        if base_rc is None:
            report["status"] = "baseline_timeout"
            return report
        report["baseline_exit"] = base_rc
        if not base_proof["complete"]:
            report["status"] = "baseline_unverified"
            if base_res is not None:
                tail = ((base_res.stderr or "") + (base_res.stdout or ""))[-800:]
                report["baseline_output_tail"] = tail.strip()
            return report
        if base_rc != 0:
            report["status"] = "baseline_broken"
            if base_res is not None:
                tail = ((base_res.stderr or "") + (base_res.stdout or ""))[-800:]
                report["baseline_output_tail"] = tail.strip()
            return report

        hook_path = stage / "sitecustomize.py"
        for lineno, desc, mutated_src in mutants:
            mutant_bytes = (mutated_src + "\n").encode("utf-8")
            mutant_path.write_bytes(mutant_bytes)
            expected_sha256 = hashlib.sha256(mutant_bytes).hexdigest()
            rc, _res, proof = _run_attested_test(
                test_cmd, timeout_sec, run_cwd, stage, t, mutant_path, expected_sha256, hook_path,
            )
            evidence = {
                "line": lineno,
                "mutation": desc,
                "sha256": expected_sha256,
                "loads": proof["loads"],
                "exit_code": rc,
                "attestation_complete": proof["complete"],
            }
            report["execution_evidence"].append(evidence)
            if rc is None:
                report["inconclusive_mutants"].append({"line": lineno, "mutation": desc, "status": "timeout"})
            elif not proof["loads"] or not proof["complete"]:
                report["status"] = "load_unverified"
                report["inconclusive_mutants"].append({"line": lineno, "mutation": desc, "status": "load_unverified"})
            elif rc != 0:
                report["killed"] += 1
            else:
                report["survivors"].append({"line": lineno, "mutation": desc, "status": "survived"})

    report.update({
        "survived": len(report["survivors"]),
        "inconclusive": len(report["inconclusive_mutants"]),
        "kill_rate": round(report["killed"] / total * 100.0, 1),
    })
    return report


def _split_cmd(cmd_str: str) -> list[str]:
    tokens = shlex.split(cmd_str, posix=(os.name != "nt"))
    return [tok.strip("\"'") if len(tok) >= 2 and tok[0] == tok[-1] and tok[0] in "\"'" else tok for tok in tokens]


def _git_z(repo: Path, *args: str) -> list[str] | None:
    """Lista de paths via saída NUL-safe (`-z`). None = falha de git."""
    try:
        res = subprocess.run(
            ["git", "-C", str(repo),
             "-c", "core.fsmonitor=false", "-c", "diff.external=", *args],
            capture_output=True, timeout=10, env=_git_env(repo),
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if res.returncode != 0:
        return None
    return [p for p in res.stdout.decode("utf-8", errors="replace").split("\0") if p]


def _auto_diff_targets(repo: Path, git_ref: str) -> list[tuple[Path, bool]] | None:
    """Arquivos .py do worktree diff vs `git_ref` + não-rastreados."""
    repo = repo.resolve()
    seen: set[str] = set()
    out: list[tuple[Path, bool]] = []
    diff_list = _git_z(repo, "diff", "-z", "--name-only", git_ref, "--", ":(icase)*.py")
    others_list = _git_z(repo, "ls-files", "-z", "--others", "--exclude-standard", "--", ":(icase)*.py")
    if diff_list is None or others_list is None:
        return None

    def _in_repo(p: Path) -> bool:
        return repo in (p, *p.parents)

    for rel in diff_list:
        p = (repo / rel).resolve()
        if not p.is_file() or not _in_repo(p):
            continue
        seen.add(os.path.normcase(str(p)))
        out.append((p, False))
    for rel in others_list:
        p = (repo / rel).resolve()
        norm = os.path.normcase(str(p))
        if norm in seen or not p.is_file() or not _in_repo(p):
            continue
        seen.add(norm)
        out.append((p, True))
    return out


_NONVERDICT_STATUSES = (
    "baseline_broken",
    "baseline_timeout",
    "baseline_unverified",
    "runner_unverified",
    "load_unverified",
)


def _main_auto_diff(args: argparse.Namespace) -> int:
    """Modo matriz: caça mutantes em todo .py do diff vs `--diff-against` (default HEAD)."""
    repo = Path(args.repo).resolve()
    if not (repo / ".git").exists():
        print(f"ERRO: --repo não é worktree git: {repo}", file=sys.stderr)
        return 2
    git_ref = args.diff_against or "HEAD"
    if git_ref.startswith("-") or not git_ref.strip():
        print(f"ERRO: --diff-against inválido: {git_ref!r}", file=sys.stderr)
        return 2
    targets = _auto_diff_targets(repo, git_ref)
    if targets is None:
        print(
            f"ERRO: git falhou ao enumerar o diff vs {git_ref} — inconclusivo "
            "(erro de infraestrutura ≠ 'nada a verificar').",
            file=sys.stderr,
        )
        return 2
    if not targets:
        print(
            f"N/A: zero arquivos .py no diff vs {git_ref} (inclui não-rastreados) — "
            "portão não aplicável (veredito n/a, não verde).",
            file=sys.stderr,
        )
        return 3

    cmd_list = _split_cmd(args.test_cmd or "")
    if not cmd_list:
        print(
            f"ERRO: {len(targets)} alvo(s) .py no diff mas --test-cmd ausente — "
            "inconclusivo, nunca verde.",
            file=sys.stderr,
        )
        return 2

    per_file: list[dict] = []
    total = killed = survived_n = inconclusive_n = 0
    hard_inconclusive = False
    for target_path, is_new in sorted(targets, key=lambda t: str(t[0])):
        diff_lines = None if is_new else extract_diff_lines(target_path, git_ref)
        try:
            rep = run_mutant_hunt(
                target_path, cmd_list,
                max_mutants=args.max_mutants,
                diff_lines=diff_lines,
                timeout_sec=args.timeout,
                cwd=repo,
            )
        except (SyntaxError, OSError, UnicodeDecodeError) as exc:
            print(f"ERRO ao processar AST de {target_path}: {exc}", file=sys.stderr)
            hard_inconclusive = True
            continue
        rep["_file"] = str(target_path)
        rep["_is_new"] = is_new
        per_file.append(rep)
        if rep.get("status") in _NONVERDICT_STATUSES:
            hard_inconclusive = True
        total += rep.get("total_mutants") or 0
        killed += rep.get("killed") or 0
        survived_n += rep.get("survived") or 0
        inconclusive_n += rep.get("inconclusive") or 0

    if args.json:
        print(json.dumps({
            "files": per_file,
            "total_mutants": total,
            "killed": killed,
            "survived": survived_n,
            "inconclusive": inconclusive_n,
            "kill_rate": round(killed / total * 100.0, 1) if total else None,
        }, ensure_ascii=False, indent=2))
    else:
        for rep in per_file:
            kr = rep.get("kill_rate")
            kr_txt = f"{kr:.1f}%" if isinstance(kr, (int, float)) else rep.get("status", "?")
            print(f"  {rep['_file']}: {rep.get('killed', 0)}/{rep.get('total_mutants', 0)} killed ({kr_txt})")
            for surv in rep.get("survivors") or []:
                print(f"    SURVIVED-MUTANT {rep['_file']}:{surv['line']}  {surv['mutation']}")
        print(f"Mutant Hunt (auto-diff): {killed}/{total} killed, "
              f"{survived_n} survived, {inconclusive_n} inconclusive em {len(per_file)} arquivo(s)")

    if hard_inconclusive:
        print("ERRO: baseline quebrada/timeout, AST inválida ou carga não comprovada em ≥1 alvo — inconclusivo.",
              file=sys.stderr)
        return 2
    if total == 0:
        print("N/A: 0 mutantes gerados nos alvos do diff — nada mutável a "
              "verificar (veredito n/a, não verde).", file=sys.stderr)
        return 3
    min_kr = args.min_kill_rate * 100.0 if 0.0 < args.min_kill_rate <= 1.0 else args.min_kill_rate
    kill_rate = killed / total * 100.0
    return 0 if kill_rate >= min_kr else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Motor AST de testes de mutação diff-scoped para Python.")
    parser.add_argument("target_pos", nargs="?", default=None, help="Arquivo .py alvo")
    parser.add_argument("--target", dest="target_opt", default=None, help="Arquivo .py alvo (alternativo)")
    parser.add_argument("--test-cmd", default=None,
                        help="Comando de teste (ex: 'python -m unittest discover -s tests'); "
                             "obrigatório exceto quando --auto-diff encontra zero alvos (veredito n/a)")
    parser.add_argument("--auto-diff", action="store_true",
                        help="Enumera alvos sozinho: .py do `git diff --against <ref>` + não-rastreados; "
                             "zero alvos → exit 3 (n/a), sem --test-cmd")
    parser.add_argument("--repo", type=Path, default=Path("."),
                        help="Raiz do repo git no modo --auto-diff (default: cwd)")
    parser.add_argument("--max-mutants", type=int, default=15, help="Máximo de mutantes gerados (default: 15)")
    parser.add_argument("--min-kill-rate", type=float, default=None, help="Taxa mínima de abate em %% (ex: 80.0 ou 0.80) — obrigatória")
    parser.add_argument(
        "--diff-against",
        "--diff",
        dest="diff_against",
        nargs="?",
        const="HEAD",
        default=None,
        help="Ref Git para filtrar linhas do diff (default se sem valor: HEAD)",
    )
    parser.add_argument("--timeout", type=float, default=10.0, help="Timeout em segundos por execução da suíte")
    parser.add_argument("--json", action="store_true", help="Saída em formato JSON")

    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return exc.code if isinstance(exc.code, int) and exc.code != 0 else 2

    if args.min_kill_rate is None:
        print("ERRO: --min-kill-rate é obrigatória — portão sem critério de "
              "abate é verde tautológico.", file=sys.stderr)
        return 2
    if args.min_kill_rate <= 0:
        print("ERRO: --min-kill-rate deve ser > 0 — critério <= 0 é verde "
              "tautológico.", file=sys.stderr)
        return 2

    if args.auto_diff:
        return _main_auto_diff(args)

    raw_target = args.target_opt or args.target_pos
    if not raw_target:
        print("ERRO: informe o arquivo Python alvo (posicional ou --target).", file=sys.stderr)
        return 2

    target_path = Path(raw_target)
    if not target_path.is_file() or target_path.suffix.lower() != ".py":
        print(f"ERRO: alvo inválido ou não é arquivo .py: {target_path}", file=sys.stderr)
        return 2

    if not args.test_cmd:
        print("ERRO: --test-cmd obrigatório sem --auto-diff.", file=sys.stderr)
        return 2
    cmd_list = _split_cmd(args.test_cmd)
    if not cmd_list:
        print("ERRO: --test-cmd vazio.", file=sys.stderr)
        return 2

    if args.diff_against:
        if args.diff_against.startswith("-"):
            print(f"ERRO: --diff-against inválida (parece flag): {args.diff_against!r}",
                  file=sys.stderr)
            return 2
        _tp_dir = target_path.resolve().parent
        _v = subprocess.run(
            ["git", "rev-parse", "--verify", "--quiet",
             f"{args.diff_against}^{{commit}}"],
            cwd=str(_tp_dir), capture_output=True, timeout=10,
            env=_git_env(_tp_dir),
        )
        if _v.returncode != 0:
            print(f"AVISO: --diff-against não resolve neste diretório: "
                  f"{args.diff_against!r} — caçando o arquivo inteiro.", file=sys.stderr)
            args.diff_against = None
    diff_lines = extract_diff_lines(target_path, args.diff_against) if args.diff_against else None

    try:
        report = run_mutant_hunt(
            target_path,
            cmd_list,
            max_mutants=args.max_mutants,
            diff_lines=diff_lines,
            timeout_sec=args.timeout,
            cwd=Path(args.repo).resolve(),
        )
    except (SyntaxError, OSError, UnicodeDecodeError) as exc:
        print(f"ERRO ao processar AST de {target_path}: {exc}", file=sys.stderr)
        return 2

    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        for surv in report["survivors"]:
            print(f"SURVIVED-MUTANT            {target_path}:{surv['line']}  {surv['mutation']}")
        for inc in report["inconclusive_mutants"]:
            print(f"INCONCLUSIVE-MUTANT        {target_path}:{inc['line']}  {inc['mutation']} ({inc['status']})")
        kr = report["kill_rate"]
        kr_txt = f"{kr:.1f}%" if isinstance(kr, (int, float)) else "inconclusivo"
        print(
            f"Mutant Hunt: {report['killed']}/{report['total_mutants']} killed "
            f"({kr_txt} kill rate), {report['survived']} survived, "
            f"{report['inconclusive']} inconclusive"
        )

    status = report.get("status")
    if status == "no_mutants" or report["total_mutants"] == 0:
        print("NÃO-VEREDITO: 0 mutantes AST gerados para o alvo — resultado inconclusivo.", file=sys.stderr)
        return 2
    nonverdict_messages = {
        "runner_unverified": "ERRO: runner ou flags sem bootstrap autenticável — resultado inconclusivo.",
        "baseline_unverified": "ERRO: bootstrap da baseline sem atestação válida — resultado inconclusivo.",
        "load_unverified": "ERRO: carga do código mutado não comprovada — resultado inconclusivo.",
        "baseline_timeout": "ERRO: suíte base excedeu --timeout no código ORIGINAL — resultado inconclusivo.",
        "baseline_broken": (
            f"ERRO: suíte base quebrada — '{args.test_cmd}' saiu com exit "
            f"{report.get('baseline_exit')} no código ORIGINAL; kill_rate não é veredito."
        ),
    }
    if status in nonverdict_messages:
        print(nonverdict_messages[status], file=sys.stderr)
        return 2

    min_kr = args.min_kill_rate * 100.0 if 0.0 < args.min_kill_rate <= 1.0 else args.min_kill_rate
    return 0 if report["kill_rate"] >= min_kr else 1


if __name__ == "__main__":
    # ISO-BOOT canônico (henke/_isoboot.py) — sitecustomize/usercustomize/
    # .pth hostis executam no startup e patcham verificadores no pai; o
    # respawn -Es nasce sem esses canais (prova ESTRUTURAL: sys.flags
    # autenticado + os.sys — nunca variável de ambiente). Texto sincronizado
    # por tests/test_isoboot_guard.py — editar só alterando o canônico.
    import importlib.util as _ilu
    import os.path as _osp
    _ib_p = _osp.join(_osp.dirname(_osp.abspath(__file__)), "_isoboot.py")
    if not _osp.isfile(_ib_p):
        _ib_p = _osp.join(_osp.dirname(_osp.dirname(_osp.abspath(__file__))),
                          "_isoboot.py")
    _ib_spec = _ilu.spec_from_file_location("henke_isoboot", _ib_p)
    _ib_mod = _ilu.module_from_spec(_ib_spec)
    _ib_spec.loader.exec_module(_ib_mod)
    _ib_mod.ensure_isolated(__file__, sys.argv[1:])
    sys.exit(main())
