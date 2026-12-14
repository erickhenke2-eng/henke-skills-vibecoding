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
import base64
from contextlib import contextmanager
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
import time
import zlib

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

# fullname -> (mutant_path, original_path, is_package, original_pkg_dir, isolated_path)
_MUTANT_FILES = {mapping!r}
_RECEIPT = {receipt!r}


class {cls}(object):
    def find_spec(self, fullname, path=None, target=None):
        original = _im.PathFinder.find_spec(fullname, path)
        if original is None or original.origin is None:
            return None
        try:
            resolved = _P(original.origin).resolve()
        except (OSError, RuntimeError):
            return None
        ent = _MUTANT_FILES.get(fullname)
        if ent is not None:
            targets = (_P(ent[1]), _P(ent[4])) if ent[4] else (_P(ent[1]),)
            if resolved not in targets:
                ent = None
        if ent is None:
            leaf = fullname.rsplit(".", 1)[-1]
            for name, candidate in _MUTANT_FILES.items():
                if name.rsplit(".", 1)[-1] != leaf:
                    continue
                targets = (_P(candidate[1]), _P(candidate[4])) if candidate[4] else (_P(candidate[1]),)
                if resolved in targets:
                    ent = candidate
                    break
        if ent is None:
            return None
        src, orig, is_pkg, pkg_dir, iso_orig = ent
        eff_orig = iso_orig or orig
        eff_pkg_dir = str(_P(iso_orig).parent) if (is_pkg and iso_orig) else pkg_dir
        loader = {loader_cls}(src, eff_orig)
        spec = _ilu.spec_from_loader(fullname, loader, origin=eff_orig, is_package=is_pkg)
        spec.has_location = True
        if is_pkg:
            spec.submodule_search_locations = [eff_pkg_dir]
        return spec


class {loader_cls}(_ia.Loader):
    \"\"\"Executa o código do MUTANTE mas reporta __file__/__package__ do ORIGINAL.\"\"\"

    def __init__(self, src, origin):
        self._src = src
        self._origin = origin

    def create_module(self, spec):
        return None

    def get_code(self, fullname):
        data = _P(self._src).read_bytes()
        return compile(data, self._origin or self._src, "exec", dont_inherit=True)

    def exec_module(self, module):
        data = _P(self._src).read_bytes()
        origin = module.__spec__.origin or self._origin or self._src
        code = compile(data, origin, "exec", dont_inherit=True)
        exec(code, module.__dict__)


if not any(isinstance(_f, {cls}) for _f in _sys.meta_path):
    _sys.meta_path.insert(0, {cls}())
"""


_BOOTSTRAP_TEMPLATE = r'''
"""Trusted prefix; test code starts only after the signing worker consumes its key."""
import _queue
import _thread
import base64
import collections.abc
import encodings.aliases
import hashlib
import importlib.util
import json
import os
from pathlib import Path, PosixPath, PurePath, PurePosixPath, PureWindowsPath, WindowsPath
import runpy
import shlex
import site
import stat
import subprocess
import sys
import types
import warnings
import zlib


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


def _norm_filename_str(fn):
    if _type(fn) is not _str:
        return None
    return fn.replace('/', '\\').lower() if _is_nt else fn


def _frame_key(frame):
    if _type(frame) is not _frame_type:
        return None
    code = frame.f_code
    if not _plain(code):
        return None
    norm_fn = _norm(code.co_filename)
    if norm_fn is None:
        return None
    return norm_fn, code


def _private_frame_key(is_nt):
    fields = types.FunctionType(_code_fields.__code__, {'__builtins__': {}, '_getattr': getattr})
    plain = types.FunctionType(_plain_code.__code__, dict(
        __builtins__={}, _list=list, _id=id, _type=type, _fields=fields,
        _code_id=id(types.CodeType),
        _containers=frozenset((id(tuple), id(frozenset))),
        _leaves=frozenset(map(id, (type(None), type(Ellipsis), bool, int, float, complex, str, bytes)))))
    norm = types.FunctionType(_norm_filename_str.__code__, dict(
        __builtins__={}, _type=type, _str=str, _is_nt=is_nt))
    return types.FunctionType(_frame_key.__code__, dict(
        __builtins__={}, _type=type, _frame_type=types.FrameType, _plain=plain, _norm=norm))


_ALLOWED_PYTHON_ENV = frozenset((
    'PYTHONUTF8', 'PYTHONIOENCODING', 'PYTHONHASHSEED',
    'PYTHONDONTWRITEBYTECODE', 'PYTHONUNBUFFERED',
    'PYTHONINTMAXSTRDIGITS', 'PYTHONPATH',
))
_VALID_IO_ERRORS = frozenset((
    'strict', 'ignore', 'replace', 'xmlcharrefreplace',
    'backslashreplace', 'namereplace', 'surrogateescape',
))
_MAX_CHILD_DEPTH = 8
_ALLOWED_CTYPES_DLLS = frozenset(('kernel32', 'kernel32.dll', 'psapi', 'psapi.dll'))
_ALLOWED_CTYPES_SYMS = frozenset((
    'GetLastError', 'GetCurrentProcess', 'CreateFileW',
    'GetFileInformationByHandleEx', 'CloseHandle', 'OpenProcess',
    'CreateJobObjectW', 'SetInformationJobObject', 'AssignProcessToJobObject',
    'CreateToolhelp32Snapshot', 'Thread32First', 'Thread32Next',
    'OpenThread', 'ResumeThread', 'TerminateProcess',
    'GetProcessMemoryInfo', 'EmptyWorkingSet',
    'GetStdHandle', 'GetConsoleMode', 'SetConsoleMode',
    'GetConsoleScreenBufferInfo', 'SetConsoleTextAttribute',
    'FillConsoleOutputCharacterW', 'FillConsoleOutputAttribute',
    'SetConsoleCursorPosition', 'GetACP', 'GetConsoleOutputCP',
    'GetOEMCP', 'FormatMessageW',
    'GetShortPathNameW', 'GetExitCodeProcess',
))


def _build_valid_encodings():
    names = set()
    for k, v in encodings.aliases.aliases.items():
        names.add(k)
        names.add(v)
    for extra in (
        'utf_8', 'utf_8_sig', 'ascii', 'latin_1', 'cp1252', 'cp437', 'cp850',
        'mbcs', 'oem', 'locale', 'utf_16', 'utf_16_le', 'utf_16_be',
        'utf_32', 'utf_32_le', 'utf_32_be', 'raw_unicode_escape',
        'unicode_escape', 'charmap', 'punycode', 'idna',
    ):
        names.add(extra)
    return frozenset(names)


def _snapshot_env_once(raw_env, environ_ref, is_nt, mapping_cls, str_type, bytes_type, fsdecode_fn):
    if raw_env is None:
        items = list(environ_ref.items())
    elif isinstance(raw_env, mapping_cls):
        try:
            items = list(raw_env.items())
        except Exception:
            return None, None
    else:
        return None, None
    flat = {}
    norm = {}
    for k, v in items:
        if isinstance(k, str_type) and isinstance(v, str_type):
            ks, vs = k, v
        elif (not is_nt) and isinstance(k, (str_type, bytes_type)) and isinstance(v, (str_type, bytes_type)):
            ks, vs = fsdecode_fn(k), fsdecode_fn(v)
        else:
            return None, None
        nk = ks.upper() if is_nt else ks
        if is_nt and nk in norm:
            return None, None
        flat[ks] = vs
        norm[nk] = vs
    return flat, norm


def _pure_strip_win(p):
    if not _is_nt:
        return p
    s = p.replace('/', '\\')
    low = s.lower()
    if low.startswith('\\\\?\\unc\\') or low.startswith('\\\\.\\unc\\'):
        rest = s[8:]
        rlow = low[8:]
        last_sep = rest.rfind('\\')
        if (
            rest
            and last_sep > 0
            and not rlow.startswith(('\\', '?\\', '.\\', '??\\', 'globalroot\\', 'global\\', 'unc\\'))
            and ':' not in rest[:last_sep]
        ):
            segs = rest.split('\\')
            if '.' not in segs and '..' not in segs:
                return '\\\\' + rest
        return s
    if low.startswith('\\\\?\\') or low.startswith('\\\\.\\'):
        rest = s[4:]
        if (
            _len(rest) >= 3
            and rest[0].isalpha()
            and rest[0].isascii()
            and rest[1] == ':'
            and rest[2] == '\\'
        ):
            last_sep = rest.rfind('\\')
            segs = rest.split('\\')
            if '.' not in segs and '..' not in segs and ':' not in rest[2:last_sep]:
                return rest
        return s
    return s


def _pure_is_win_device_ns(p):
    if not _is_nt:
        return False
    s = _strip_win(p.replace('/', '\\'))
    return (
        s.startswith(('\\\\?\\', '\\\\.\\', '\\??\\', '\\\\??\\'))
        or s in ('\\\\?', '\\\\.', '\\??', '\\\\??')
    )


def _pure_norm_case(p):
    return p.replace('/', '\\').lower() if _is_nt else p


def _pure_split_win(p):
    s = _strip_win(p.replace('/', '\\'))
    if s.startswith('\\\\'):
        rest = s[2:]
        i1 = rest.find('\\')
        if i1 < 0:
            return s, ''
        i2 = rest.find('\\', i1 + 1)
        if i2 < 0:
            return s + '\\', ''
        return '\\\\' + rest[:i2 + 1], rest[i2 + 1:]
    if _len(s) >= 2 and s[1] == ':':
        if _len(s) >= 3 and s[2] == '\\':
            return s[:3], s[3:]
        return s[:2], s[2:]
    if s.startswith('\\'):
        return '\\', s[1:]
    return '', s


def _pure_collapse(p):
    if _is_nt:
        root, rest = _split_win(p)
        segs = []
        for part in rest.split('\\'):
            if not part or part == '.':
                continue
            if part == '..':
                if segs and segs[-1] != '..':
                    segs.pop()
                elif not root:
                    segs.append('..')
            else:
                segs.append(part)
        if root:
            if root.endswith('\\'):
                return root + '\\'.join(segs)
            return root + ('\\' + '\\'.join(segs) if segs else '')
        return '\\'.join(segs) if segs else '.'
    abs_slash = '//' if (p.startswith('//') and not p.startswith('///')) else ('/' if p.startswith('/') else '')
    segs = []
    for part in p.split('/'):
        if not part or part == '.':
            continue
        if part == '..':
            if segs and segs[-1] != '..':
                segs.pop()
            elif not abs_slash:
                segs.append('..')
        else:
            segs.append(part)
    if abs_slash:
        return abs_slash + '/'.join(segs)
    return '/'.join(segs) if segs else '.'


def _pure_is_abs(p):
    if _is_nt:
        s = _strip_win(p.replace('/', '\\'))
        if s.startswith('\\\\'):
            return True
        return _len(s) >= 3 and s[1] == ':' and s[2] == '\\'
    return p.startswith('/')


def _pure_is_drive_rel(p):
    if not _is_nt:
        return False
    s = _strip_win(p.replace('/', '\\'))
    if s.startswith('\\\\'):
        return False
    return _len(s) >= 2 and s[1] == ':' and (_len(s) == 2 or s[2] != '\\')


def _pure_join(base_dir, rel):
    if not rel:
        return _collapse(base_dir)
    if _is_abs(rel):
        return _collapse(rel)
    if _is_nt:
        s = _strip_win(rel.replace('/', '\\'))
        if s.startswith('\\'):
            broot, _ = _split_win(base_dir)
            drive = broot[:2] if (_len(broot) >= 2 and broot[1] == ':') else ''
            return _collapse(drive + s)
        if not s.startswith('\\\\') and _len(s) >= 2 and s[1] == ':' and (_len(s) == 2 or s[2] != '\\'):
            broot, _ = _split_win(base_dir)
            bdrv = broot[:2].lower() if (_len(broot) >= 2 and broot[1] == ':') else ''
            if bdrv and s[:2].lower() == bdrv:
                return _collapse(base_dir + '\\' + s[2:]) if _len(s) > 2 else _collapse(base_dir)
            return _collapse(s)
        return _collapse(base_dir + '\\' + s)
    return _collapse(base_dir + '/' + rel)


def _pure_parent(p):
    c = _collapse(p)
    if _is_nt:
        root, rest = _split_win(c)
        if not rest:
            return c
        idx = rest.rfind('\\')
        if idx < 0:
            return root if root else '.'
        return root + rest[:idx]
    if c in ('/', '//', '.'):
        return c
    idx = c.rfind('/')
    if idx < 0:
        return '.'
    if idx == 0:
        return '/'
    return c[:idx]


def _pure_resolve(p):
    cur = _collapse(p)
    if _is_nt and _getfinal is not None:
        tail = []
        while True:
            try:
                res = _getfinal(cur)
            except (_os_err, _val_err):
                par = _parent(cur)
                if par == cur:
                    return _collapse(p)
                base_len = _len(par)
                seg = cur[base_len:].lstrip('\\')
                if seg:
                    tail.append(seg)
                cur = par
            else:
                base = _collapse(_strip_win(res))
                if tail:
                    tail.reverse()
                    return _collapse(base + '\\' + '\\'.join(tail))
                return base
    if _readlink is None:
        return cur
    resolved = '/' if cur.startswith('/') else ''
    parts = [seg for seg in cur.split('/') if seg and seg != '.']
    hops = 0
    idx = 0
    while idx < _len(parts):
        part = parts[idx]
        idx += 1
        if part == '..':
            resolved = _parent(resolved) if resolved else '..'
            continue
        cand = (resolved.rstrip('/') + '/' + part) if resolved else part
        try:
            st = _lstat(cand)
        except (_os_err, _val_err):
            resolved = cand
            continue
        if (st.st_mode & _s_ifmt) == _s_iflnk:
            hops += 1
            if hops > 40:
                return _collapse(cand)
            try:
                link_t = _readlink(cand)
            except (_os_err, _val_err):
                resolved = cand
                continue
            rem = parts[idx:]
            if link_t.startswith('/'):
                resolved = '/'
            parts = [seg for seg in link_t.split('/') if seg and seg != '.'] + rem
            idx = 0
        else:
            resolved = cand
    return _collapse(resolved if resolved else '/')


def _pure_has_reparse(cand_abs, stop_root_norm):
    cur = _collapse(cand_abs)
    seen = _set()
    while True:
        key = _norm_case(cur)
        if key in seen:
            break
        seen.add(key)
        try:
            st = _lstat(cur)
        except (_os_err, _val_err):
            pass
        else:
            if (st.st_mode & _s_ifmt) == _s_iflnk:
                return True
            if _is_nt and _obj_getattr(st, 'st_reparse_tag') != 0:
                return True
        if stop_root_norm is not None and key == stop_root_norm:
            break
        par = _parent(cur)
        if par == cur:
            break
        cur = par
    return False


def _pure_in_sandbox(cand_abs, iso_root_norm):
    if _is_nt and _is_win_device_ns(cand_abs):
        return False
    try:
        res = _resolve(cand_abs)
    except (_os_err, _val_err):
        return False
    if _is_nt and _is_win_device_ns(res):
        return False
    res_norm = _norm_case(res)
    prefix = iso_root_norm if iso_root_norm.endswith(_sep) else (iso_root_norm + _sep)
    if res_norm != iso_root_norm and not res_norm.startswith(prefix):
        return False
    return not _has_reparse(cand_abs, iso_root_norm)


def _pure_norm_encoding(raw):
    out = []
    prev_u = False
    for ch in raw:
        o = _ord(ch)
        if (48 <= o <= 57) or (65 <= o <= 90) or (97 <= o <= 122) or o == 46:
            out.append(ch.lower())
            prev_u = False
        elif o in (32, 45, 95):
            if not prev_u:
                out.append('_')
                prev_u = True
        else:
            return ''
    return ''.join(out).strip('_')


def _pure_env_allowed(norm_env, base_dir, iso_root_norm):
    for k, v in _dict_items(norm_env):
        ku = k.upper() if _is_nt else k
        if ku.startswith('PYTHON') and ku not in _allowed_py_env:
            return False
    u8 = _dict_get(norm_env, 'PYTHONUTF8', '')
    if u8 and u8 not in ('0', '1'):
        return False
    hs = _dict_get(norm_env, 'PYTHONHASHSEED', '')
    if hs and hs != 'random':
        if not (hs.isascii() and hs.isdigit() and 0 <= _int(hs) <= 4294967295):
            return False
    ims = _dict_get(norm_env, 'PYTHONINTMAXSTRDIGITS', '')
    if ims and ims != '0':
        if not (ims.isascii() and ims.isdigit() and _int(ims) >= 640):
            return False
    ioe = _dict_get(norm_env, 'PYTHONIOENCODING', '')
    if ioe:
        enc, _, err = ioe.partition(':')
        if enc:
            if _norm_encoding(enc) not in _valid_encodings:
                return False
        if err and err not in _valid_io_errors:
            return False
    pp = _dict_get(norm_env, 'PYTHONPATH', '')
    if pp:
        for seg in pp.split(_pathsep):
            if _is_nt and seg and (_is_drive_rel(seg) or _is_win_device_ns(seg)):
                return False
            cand_abs = base_dir if not seg else _join(base_dir, seg)
            if not _in_sandbox(cand_abs, iso_root_norm):
                return False
    return True


def _pure_which(prog, path_env, pathext_env, base_dir):
    if not path_env:
        return None
    if _is_nt:
        exts = []
        raw_exts = pathext_env if pathext_env else '.COM;.EXE;.BAT;.CMD'
        for e in raw_exts.split(';'):
            el = e.strip().lower()
            if el:
                exts.append(el)
        prog_low = prog.lower()
        has_ext = False
        for e in exts:
            if prog_low.endswith(e):
                has_ext = True
                break
        names = [prog] if has_ext else [prog + e for e in exts]
        dirs = [base_dir]
        for d in path_env.split(_pathsep):
            ds = d.strip('"')
            if ds:
                dirs.append(ds)
        for d in dirs:
            for nm in names:
                cand = _join(d, nm)
                try:
                    st = _stat(cand)
                    ok_x = ((st.st_mode & _s_ifmt) == _s_ifreg) and _access(cand, _x_ok)
                except (_os_err, _val_err):
                    continue
                if ok_x:
                    return cand
        return None
    for d in path_env.split(_pathsep):
        eff_d = d if d else base_dir
        cand = _join(eff_d, prog)
        try:
            st = _stat(cand)
            ok_x = ((st.st_mode & _s_ifmt) == _s_ifreg) and _access(cand, _x_ok)
        except (_os_err, _val_err):
            continue
        if ok_x:
            return cand
    return None


def _pure_parse_cmd(tokens, exe_str, cwd_str, norm_env, allowed_exes):
    if not tokens:
        return None
    try:
        cur_cwd = _getcwd()
        if cwd_str:
            if _is_nt and _is_win_device_ns(cwd_str):
                return None
            if _is_nt and _is_drive_rel(cwd_str):
                croot, _ = _split_win(cur_cwd)
                cdrv = croot[:2].lower() if (_len(croot) >= 2 and croot[1] == ':') else ''
                scwd = _strip_win(cwd_str.replace('/', '\\'))
                if not cdrv or scwd[:2].lower() != cdrv:
                    return None
            base_dir = _resolve(_join(cur_cwd, cwd_str)) if not _is_abs(cwd_str) else _resolve(cwd_str)
        else:
            base_dir = _resolve(cur_cwd)
    except (_os_err, _val_err):
        return None
    prog = exe_str if exe_str else tokens[0]
    try:
        if _is_nt and _is_win_device_ns(prog):
            return None
        if _is_nt and _is_drive_rel(prog):
            broot, _ = _split_win(base_dir)
            bdrv = broot[:2].lower() if (_len(broot) >= 2 and broot[1] == ':') else ''
            sprog = _strip_win(prog.replace('/', '\\'))
            if not bdrv or sprog[:2].lower() != bdrv:
                return None
            exe_cand = _join(base_dir, prog)
        elif _is_abs(prog) or ('/' in prog) or ('\\' in prog):
            exe_cand = _join(base_dir, prog)
        else:
            exe_cand = _which(prog, _dict_get(norm_env, 'PATH', ''), _dict_get(norm_env, 'PATHEXT', ''), base_dir)
            if not exe_cand:
                return None
        st = _stat(exe_cand)
        if (st.st_mode & _s_ifmt) != _s_ifreg:
            return None
        if _norm_case(_resolve(exe_cand)) not in allowed_exes:
            return None
    except (_os_err, _val_err):
        return None
    flags = {}
    arguments = tokens[1:]
    modes = {'-c': 'command', '-m': 'module', '--': 'script_next', '-': 'stdin'}
    idx = 0
    n_args = _len(arguments)
    while idx < n_args:
        tok = arguments[idx]
        mode = _dict_get(modes, tok) if tok in modes else (None if tok.startswith('-') else 'script')
        if mode is not None:
            offset = idx if mode == 'script' else idx + 1
            if offset >= n_args or mode == 'stdin':
                return None
            eff_mode = 'script' if mode == 'script_next' else mode
            val = arguments[offset]
            if eff_mode == 'script' and _is_nt and _is_win_device_ns(val):
                return None
            return {
                'mode': eff_mode,
                'value': val,
                'args': arguments[offset + 1:],
                'flags': flags,
                'base_dir': base_dir,
            }
        if tok.startswith('--'):
            return None
        letters = tok[1:]
        if not letters:
            return None
        for ch in letters:
            if ch not in _flag_chars:
                return None
            flags[ch] = _dict_get(flags, ch, 0) + 1
        if _dict_get(flags, 'O', 0) > 2:
            return None
        idx += 1
    return None


def _pure_list2cmdline(seq):
    result = []
    for arg in seq:
        if result:
            result.append(' ')
        bs_buf = []
        needquote = (' ' in arg) or ('\t' in arg) or not arg
        if needquote:
            result.append('"')
        for c in arg:
            if c == '\\':
                bs_buf.append(c)
            elif c == '"':
                result.append('\\' * (_len(bs_buf) * 2))
                bs_buf = []
                result.append('\\"')
            else:
                if bs_buf:
                    result.extend(bs_buf)
                    bs_buf = []
                result.append(c)
        if bs_buf:
            result.extend(bs_buf)
        if needquote:
            result.extend(bs_buf)
            result.append('"')
    return ''.join(result)


def _pure_json(obj):
    t = _type(obj)
    if obj is None:
        return 'null'
    if t is _bool:
        return 'true' if obj else 'false'
    if t is _int:
        return _int_str(obj)
    if t is _str:
        return _encode_str(obj)
    if t is _list:
        parts = []
        for el in obj:
            parts.append(_json(el))
        return '[' + ','.join(parts) + ']'
    if t is _dict:
        parts = []
        for k, v in _dict_items(obj):
            parts.append(_encode_str(k) + ':' + _json(v))
        return '{' + ','.join(parts) + '}'
    raise _val_err('unsupported json value')


def _worker_body(queue, replies, ready, key_path, key_box, nonce_chain, receipt_fd, expected, controls, derive_tag_id):
    if key_box is not None:
        key = key_box.pop()
    else:
        with _open_file(key_path, 'rb') as input_file:
            key = input_file.read()
        _remove(key_path)
    get, put = queue.get, replies.put
    pinned = []
    ready.release()
    try:
        while key:
            item = get()
            pinned.append(item)
            if derive_tag_id is not None and _id(_type(item)) == _tuple_id and _len(item) == 3 and _id(item[0]) == derive_tag_id:
                nonce = item[1]
                resp_q = item[2]
                if _type(nonce) is not _str or _type(resp_q) is not _sq_cls:
                    continue
                child_key = _mac(nonce.encode('ascii'), key=key, digest_size=32).digest()
                child_nonce = (nonce_chain + ':' + nonce) if nonce_chain else nonce
                _sq_put(resp_q, (child_key.hex(), child_nonce))
                continue
            payload, next_key = controls.get(_id(item), (None, key))
            if payload is None:
                prefix = expected.get(_frame_key(item))
                if prefix is not None:
                    payload = (prefix + _encode(_dict_get(item.f_globals, '__name__')) + '}').encode()
            if payload is not None:
                sig = _mac(payload, key=key, digest_size=32).hexdigest()
                if nonce_chain:
                    line = payload.hex() + '\t' + sig + '\t' + nonce_chain + '\n'
                else:
                    line = payload.hex() + '\t' + sig + '\n'
                _write(receipt_fd, line.encode())
            key = next_key
            put(_id(item))
    except _base_exc:
        _exit_now(88)


def _worker_entry_body(arguments):
    try:
        _run_worker(*arguments)
    except _base_exc:
        _exit_now(88)


def _make_private_worker(is_nt):
    w_globals = {
        '__builtins__': {},
        '_open_file': open,
        '_remove': os.unlink,
        '_write': os.write,
        '_mac': hashlib.blake2b,
        '_id': id,
        '_type': type,
        '_len': len,
        '_tuple_id': id(tuple),
        '_str': str,
        '_sq_cls': _queue.SimpleQueue,
        '_sq_put': _queue.SimpleQueue.put,
        '_encode': json.encoder.encode_basestring_ascii,
        '_dict_get': dict.get,
        '_exit_now': os._exit,
        '_base_exc': BaseException,
        '_frame_key': _private_frame_key(is_nt),
    }
    run_worker = types.FunctionType(_worker_body.__code__, w_globals)
    w_globals['_run_worker'] = run_worker
    return types.FunctionType(_worker_entry_body.__code__, w_globals)


def _extract_clean_si_fields(startupinfo, startupinfo_cls, type_of, int_type, str_type,
                             list_type, dict_type, obj_getattr, dict_get, dict_keys,
                             handle_cls=None):
    if startupinfo is None:
        return (0, None, None, None, 0, {'handle_list': []})
    if startupinfo_cls is None or type_of(startupinfo) is not startupinfo_cls:
        return None
    si_dict = obj_getattr(startupinfo, '__dict__')
    if type_of(si_dict) is not dict_type:
        return None
    dw = dict_get(si_dict, 'dwFlags', 0)
    ws = dict_get(si_dict, 'wShowWindow', 0)
    if type_of(dw) is not int_type or type_of(ws) is not int_type:
        return None
    stds = []
    for name in ('hStdInput', 'hStdOutput', 'hStdError'):
        val = dict_get(si_dict, name, None)
        if val is None or type_of(val) is int_type:
            stds.append(val)
        elif handle_cls is not None and type_of(val) is handle_cls:
            stds.append(int_type(val))
        else:
            return None
    al = dict_get(si_dict, 'lpAttributeList', None)
    if al is None:
        clean_al = None
    elif type_of(al) is dict_type:
        for k in list_type(dict_keys(al)):
            if type_of(k) is not str_type or k != 'handle_list':
                return None
        if 'handle_list' in al:
            hl = dict_get(al, 'handle_list')
            if type_of(hl) is not list_type:
                return None
            clean_hl = []
            for h in list_type(hl):
                if type_of(h) is int_type:
                    clean_hl.append(h)
                elif handle_cls is not None and type_of(h) is handle_cls:
                    clean_hl.append(int_type(h))
                else:
                    return None
            clean_al = {'handle_list': clean_hl}
        else:
            clean_al = {}
    else:
        return None
    return (dw, stds[0], stds[1], stds[2], ws, clean_al)


def _pure_validate_posix(posix_args):
    if _type(posix_args) is not _tuple or _len(posix_args) != 17:
        return None
    (close_fds, pass_fds, startupinfo, creationflags,
     p2cread, p2cwrite, c2pread, c2pwrite, errread, errwrite,
     restore_signals, gid, gids, uid, umask, start_new_session, process_group) = posix_args
    if _type(close_fds) is not _bool:
        return None
    if _type(pass_fds) is not _tuple or _len(pass_fds) != 0:
        return None
    if startupinfo is not None:
        return None
    if _type(creationflags) is not _int or creationflags != 0:
        return None
    for fd in (p2cread, p2cwrite, c2pread, c2pwrite, errread, errwrite):
        if _type(fd) is not _int:
            return None
    if _type(restore_signals) is not _bool or _type(start_new_session) is not _bool:
        return None
    if gid is not None and _type(gid) is not _int:
        return None
    clean_gids = None
    if gids is not None:
        if _type(gids) is not _list:
            return None
        clean_gids = _list(gids)
        for g in clean_gids:
            if _type(g) is not _int:
                return None
    if uid is not None and _type(uid) is not _int:
        return None
    if _type(umask) is not _int:
        return None
    if process_group is not None and _type(process_group) is not _int:
        return None
    return (
        close_fds, (), None, 0,
        p2cread, p2cwrite, c2pread, c2pwrite, errread, errwrite,
        restore_signals, gid, clean_gids, uid, umask, start_new_session, process_group,
    )


def _pure_validate_common(payload):
    expected_len = 8 if _is_nt else 6
    if _type(payload) is not _tuple or _len(payload) != expected_len:
        return None
    tokens, exe_str, cwd_str, flat_env, norm_env = payload[:5]
    if _type(tokens) is not _list:
        return None
    clean_tokens = _list(tokens)
    for t in clean_tokens:
        if _type(t) is not _str:
            return None
    if exe_str is not None and _type(exe_str) is not _str:
        return None
    if cwd_str is not None and _type(cwd_str) is not _str:
        return None
    if _type(flat_env) is not _dict or _type(norm_env) is not _dict:
        return None
    clean_flat = _dict(flat_env)
    eff_norm = {}
    for k, v in _dict_items(clean_flat):
        if _type(k) is not _str or _type(v) is not _str:
            return None
        if k.upper().startswith('_HMH_'):
            return None
        nk = k.upper() if _is_nt else k
        if _is_nt and nk in eff_norm:
            return None
        eff_norm[nk] = v
    clean_norm = _dict(norm_env)
    for k, v in _dict_items(clean_norm):
        if _type(k) is not _str or _type(v) is not _str:
            return None
    if eff_norm != clean_norm:
        return None
    return (clean_tokens, exe_str, cwd_str, clean_flat, eff_norm)


def _pure_fsencode(val):
    if _type(val) is not _str:
        raise _type_err('expected str')
    return val.encode(_fs_enc, _fs_err)


def _pure_exc_str_arg(exc):
    try:
        args = _obj_getattr(exc, 'args')
    except _attr_err:
        args = ()
    if _type(args) is _tuple and _len(args) >= 1 and _type(args[0]) is _str:
        return args[0]
    return ''


def _pure_exc_path_str(val):
    vt = _type(val)
    if vt is _str:
        return val
    if vt is _bytes:
        try:
            return val.decode(_fs_enc, _fs_err)
        except _val_err:
            return None
    return None


def _pure_serialize_exc(exc):
    et = _type(exc)
    if _issubclass(et, _os_err):
        try:
            en = _obj_getattr(exc, 'errno')
        except _attr_err:
            en = None
        try:
            st = _obj_getattr(exc, 'strerror')
        except _attr_err:
            st = None
        try:
            fn = _obj_getattr(exc, 'filename')
        except _attr_err:
            fn = None
        try:
            we = _obj_getattr(exc, 'winerror')
        except _attr_err:
            we = None
        try:
            fn2 = _obj_getattr(exc, 'filename2')
        except _attr_err:
            fn2 = None
        en = en if _type(en) is _int else None
        st = st if _type(st) is _str else None
        fn = _pure_exc_path_str(fn)
        we = we if _type(we) is _int else None
        fn2 = _pure_exc_path_str(fn2)
        if en is None and st is None and we is None:
            return ('OS_MSG', _pure_exc_str_arg(exc) or 'OSError')
        return ('OS', en, st, fn, we, fn2)
    if _issubclass(et, _val_err):
        return ('VAL', _pure_exc_str_arg(exc))
    if _issubclass(et, _type_err):
        return ('TYPE', _pure_exc_str_arg(exc))
    try:
        tn = _obj_getattr(et, '__name__')
    except _attr_err:
        tn = 'Exception'
    if _type(tn) is not _str:
        tn = 'Exception'
    msg = _pure_exc_str_arg(exc)
    return ('RUN', (tn + ': ' + msg) if msg else tn)


def _spawn_worker_body(spawn_q, worker_put, derive_tag, base_cfg, iso_root_norm, boot_zb64,
                       allowed_exes, sys_exe, winapi_mod, orig_create, posix_mod, orig_fork,
                       startupinfo_cls):
    expected_kind = 'WIN' if _is_nt else 'POSIX'
    child_loader = (
        "import base64,os,zlib;"
        "_hmh_b=os.environ.pop('_HMH_B');"
        "exec(compile(zlib.decompress(base64.b64decode(_hmh_b)),'<henke_boot>','exec'))"
    )
    depth = _int(_dict_get(base_cfg, 'depth', 0))
    while True:
        req = _sq_get(spawn_q)
        if req is None:
            return
        if _type(req) is not _tuple or _len(req) != 3:
            continue
        resp_q, kind, payload = req
        if _type(resp_q) is not _sq_cls:
            continue
        spawn_env = None
        child_cfg = None
        child_key_hex = None
        child_nonce = None
        try:
            if _type(kind) is not _str or kind != expected_kind:
                _sq_put(resp_q, ('FALLBACK', None))
                continue
            if depth >= _max_depth:
                _sq_put(resp_q, ('FALLBACK', None))
                continue
            if _is_nt:
                if orig_create is None or winapi_mod is None:
                    _sq_put(resp_q, ('FALLBACK', None))
                    continue
                if _dict_get(_obj_getattr(winapi_mod, '__dict__'), 'CreateProcess') is not orig_create:
                    _sq_put(resp_q, ('FALLBACK', None))
                    continue
            else:
                if orig_fork is None or posix_mod is None:
                    _sq_put(resp_q, ('FALLBACK', None))
                    continue
                if _dict_get(_obj_getattr(posix_mod, '__dict__'), 'fork_exec') is not orig_fork:
                    _sq_put(resp_q, ('FALLBACK', None))
                    continue
            common = _validate_common(payload)
            if common is None:
                _sq_put(resp_q, ('FALLBACK', None))
                continue
            tokens, exe_str, cwd_str, flat_env, norm_env = common
            if _is_nt:
                close_fds, creationflags, startupinfo = payload[5], payload[6], payload[7]
                if _type(close_fds) is not _bool or _type(creationflags) is not _int or (creationflags & 0x7):
                    _sq_put(resp_q, ('FALLBACK', None))
                    continue
                si_fields = _extract_si(
                    startupinfo, startupinfo_cls, _type, _int, _str,
                    _list, _dict, _obj_getattr, _dict_get, _dict_keys, None,
                )
                if si_fields is None:
                    _sq_put(resp_q, ('FALLBACK', None))
                    continue
                dw, hi, ho, he, ws, clean_al = si_fields
                clean_si = _simple_ns(
                    dwFlags=dw, hStdInput=hi, hStdOutput=ho, hStdError=he,
                    wShowWindow=ws, lpAttributeList=clean_al,
                )
            else:
                posix_ok = _validate_posix(payload[5])
                if posix_ok is None:
                    _sq_put(resp_q, ('FALLBACK', None))
                    continue
            parsed = _parse_cmd(tokens, exe_str, cwd_str, norm_env, allowed_exes)
            if parsed is None:
                _sq_put(resp_q, ('FALLBACK', None))
                continue
            flags = parsed['flags']
            base_dir = parsed['base_dir']
            mode = parsed['mode']
            value = parsed['value']
            if 'E' not in flags and 'I' not in flags:
                if not _env_allowed(norm_env, base_dir, iso_root_norm):
                    _sq_put(resp_q, ('FALLBACK', None))
                    continue
            cwd_in_iso = _in_sandbox(base_dir, iso_root_norm)
            if mode == 'script':
                if _is_nt and _is_win_device_ns(value):
                    _sq_put(resp_q, ('FALLBACK', None))
                    continue
                sp_abs = _join(base_dir, value)
                if not (_in_sandbox(sp_abs, iso_root_norm) or cwd_in_iso):
                    _sq_put(resp_q, ('FALLBACK', None))
                    continue
            elif mode == 'module':
                has_pp = ('E' not in flags and 'I' not in flags and _bool(_dict_get(norm_env, 'PYTHONPATH')))
                if not (cwd_in_iso or has_pp):
                    _sq_put(resp_q, ('FALLBACK', None))
                    continue
            else:
                if not cwd_in_iso:
                    _sq_put(resp_q, ('FALLBACK', None))
                    continue
            boot_flags = ['-S'] + (['-E'] if 'E' in flags else [])
            for letter, count in _dict_items(flags):
                if letter in _boot_flag_chars and count > 0:
                    boot_flags.append('-' + letter * count)
            child_argv = [sys_exe, *boot_flags, '-c', child_loader]
            if _is_nt:
                cmdline = _list2cmdline(child_argv)
                _audit('subprocess.Popen', sys_exe, cmdline, cwd_str, flat_env)
            else:
                _audit('subprocess.Popen', sys_exe, child_argv, cwd_str, flat_env)
            nonce = _urandom(16).hex()
            key_resp = _sq_cls()
            worker_put((derive_tag, nonce, key_resp))
            child_key_hex, child_nonce = _sq_get(key_resp)
            if not child_key_hex:
                _sq_put(resp_q, ('FALLBACK', None))
                continue
            child_cfg = {
                'mode': mode,
                'value': value,
                'args': parsed['args'],
                'flags': flags,
                'target': base_cfg['target'],
                'source_path': base_cfg['source_path'],
                'source_sha256': base_cfg['source_sha256'],
                'receipt': base_cfg['receipt'],
                'hook': base_cfg['hook'],
                'hook_sha256': _dict_get(base_cfg, 'hook_sha256'),
                'stage': _dict_get(base_cfg, 'stage'),
                'no_site': _bool(_dict_get(flags, 'S')),
                'isolated': _bool(_dict_get(flags, 'I')),
                'safe_path': _bool(_dict_get(flags, 'P')),
                'isolated_root': _dict_get(base_cfg, 'isolated_root'),
                'isolated_target': _dict_get(base_cfg, 'isolated_target'),
                'module_names': _dict_get(base_cfg, 'module_names'),
                'depth': depth + 1,
            }
            spawn_env = _dict(flat_env)
            spawn_env['_HMH_B'] = boot_zb64
            spawn_env['_HMH_K'] = child_key_hex
            spawn_env['_HMH_N'] = child_nonce
            spawn_env['_HMH_C'] = _json(child_cfg)
            if _is_nt:
                res = orig_create(
                    sys_exe, cmdline, None, None,
                    _int(not close_fds), creationflags,
                    spawn_env, cwd_str, clean_si,
                )
                _sq_put(resp_q, ('OK_WIN', res))
            else:
                (close_fds, _pass_fds, _si, _cf,
                 p2cread, p2cwrite, c2pread, c2pwrite, errread, errwrite,
                 restore_signals, gid, gids, uid, umask, start_new_session, process_group) = posix_ok
                errpipe_read, errpipe_write = _pipe()
                low_fds = []
                while errpipe_write < 3:
                    low_fds.append(errpipe_write)
                    errpipe_write = _dup(errpipe_write)
                for lfd in low_fds:
                    _close(lfd)
                env_list = []
                try:
                    try:
                        for ek, ev in _dict_items(spawn_env):
                            ek_b = _pure_fsencode(ek)
                            if b'=' in ek_b:
                                raise _val_err('illegal environment variable name')
                            env_list.append(ek_b + b'=' + _pure_fsencode(ev))
                        cwd_b = _pure_fsencode(cwd_str) if cwd_str is not None else None
                        pid = orig_fork(
                            child_argv, (_pure_fsencode(sys_exe),),
                            close_fds, (errpipe_write,),
                            cwd_b, env_list,
                            p2cread, p2cwrite, c2pread, c2pwrite,
                            errread, errwrite,
                            errpipe_read, errpipe_write,
                            restore_signals, start_new_session,
                            process_group, gid, gids, uid, umask,
                            None, False,
                        )
                    finally:
                        env_list.clear()
                        _close(errpipe_write)
                    errpipe_data = _bytearray()
                    while True:
                        part = _read(errpipe_read, 50000)
                        errpipe_data += part
                        if not part or _len(errpipe_data) > 50000:
                            break
                finally:
                    _close(errpipe_read)
                _sq_put(resp_q, ('OK_POSIX', (pid, _bytes(errpipe_data))))
        except _base_exc as exc:
            err_data = _serialize_exc(exc)
            exc = None
            _sq_put(resp_q, ('ERR', err_data))
        finally:
            if spawn_env is not None:
                spawn_env.clear()
                spawn_env = None
            if child_cfg is not None:
                child_cfg.clear()
                child_cfg = None
            child_key_hex = None
            child_nonce = None


def _make_private_spawn_worker(is_nt, valid_encodings):
    sw_globals = {
        '__builtins__': {},
        '_is_nt': is_nt,
        '_sep': '\\' if is_nt else '/',
        '_pathsep': os.pathsep,
        '_max_depth': _MAX_CHILD_DEPTH,
        '_allowed_py_env': _ALLOWED_PYTHON_ENV,
        '_valid_io_errors': _VALID_IO_ERRORS,
        '_valid_encodings': valid_encodings,
        '_flag_chars': frozenset('EsSIOBuqvP'),
        '_boot_flag_chars': 'sIPOBuqv',
        '_s_ifmt': stat.S_IFMT(0o170000),
        '_s_ifreg': stat.S_IFREG,
        '_s_iflnk': stat.S_IFLNK,
        '_x_ok': os.X_OK,
        '_type': type,
        '_tuple': tuple,
        '_list': list,
        '_dict': dict,
        '_dict_items': dict.items,
        '_dict_get': dict.get,
        '_dict_keys': dict.keys,
        '_str': str,
        '_bytes': bytes,
        '_bytearray': bytearray,
        '_int': int,
        '_int_str': int.__str__,
        '_bool': bool,
        '_set': set,
        '_len': len,
        '_ord': ord,
        '_obj_getattr': object.__getattribute__,
        '_simple_ns': types.SimpleNamespace,
        '_sq_cls': _queue.SimpleQueue,
        '_sq_put': _queue.SimpleQueue.put,
        '_sq_get': _queue.SimpleQueue.get,
        '_encode_str': json.encoder.encode_basestring_ascii,
        '_urandom': os.urandom,
        '_getcwd': os.getcwd,
        '_lstat': os.lstat,
        '_stat': os.stat,
        '_access': os.access,
        '_getfinal': getattr(sys.modules.get('nt'), '_getfinalpathname', None) or getattr(os.path, '_getfinalpathname', None),
        '_readlink': getattr(os, 'readlink', None),
        '_fs_enc': sys.getfilesystemencoding(),
        '_fs_err': sys.getfilesystemencodeerrors(),
        '_issubclass': issubclass,
        '_pipe': getattr(os, 'pipe', None),
        '_dup': getattr(os, 'dup', None),
        '_close': getattr(os, 'close', None),
        '_read': getattr(os, 'read', None),
        '_audit': sys.audit,
        '_os_err': OSError,
        '_val_err': ValueError,
        '_type_err': TypeError,
        '_attr_err': AttributeError,
        '_base_exc': BaseException,
    }
    for name, fn in (
        ('_strip_win', _pure_strip_win),
        ('_is_win_device_ns', _pure_is_win_device_ns),
        ('_norm_case', _pure_norm_case),
        ('_split_win', _pure_split_win),
        ('_collapse', _pure_collapse),
        ('_is_abs', _pure_is_abs),
        ('_is_drive_rel', _pure_is_drive_rel),
        ('_join', _pure_join),
        ('_parent', _pure_parent),
        ('_resolve', _pure_resolve),
        ('_has_reparse', _pure_has_reparse),
        ('_in_sandbox', _pure_in_sandbox),
        ('_norm_encoding', _pure_norm_encoding),
        ('_env_allowed', _pure_env_allowed),
        ('_which', _pure_which),
        ('_parse_cmd', _pure_parse_cmd),
        ('_list2cmdline', _pure_list2cmdline),
        ('_json', _pure_json),
        ('_extract_si', _extract_clean_si_fields),
        ('_validate_posix', _pure_validate_posix),
        ('_validate_common', _pure_validate_common),
        ('_pure_fsencode', _pure_fsencode),
        ('_pure_exc_str_arg', _pure_exc_str_arg),
        ('_pure_exc_path_str', _pure_exc_path_str),
        ('_serialize_exc', _pure_serialize_exc),
    ):
        sw_globals[name] = types.FunctionType(fn.__code__, sw_globals)
    return types.FunctionType(_spawn_worker_body.__code__, sw_globals)


def _install_child_spawner(spawn_q, is_nt):
    orig_exec = subprocess.Popen._execute_child
    startupinfo_cls = getattr(subprocess, 'STARTUPINFO', None)
    handle_cls = getattr(subprocess, 'Handle', None)
    winapi_mod = getattr(subprocess, '_winapi', None)
    startf_std = getattr(winapi_mod, 'STARTF_USESTDHANDLES', 0x100)
    orig_close_handle = getattr(winapi_mod, 'CloseHandle', None)
    mapping_cls = collections.abc.Mapping
    fsdecode_fn = os.fsdecode
    environ_ref = os.environ
    shlex_split = shlex.split
    simple_queue_cls = _queue.SimpleQueue
    simple_queue_get = _queue.SimpleQueue.get
    isinstance_fn = isinstance
    type_of = type
    str_type = str
    bytes_type = bytes
    int_type = int
    bool_type = bool
    list_type = list
    tuple_type = tuple
    dict_type = dict
    dict_get = dict.get
    dict_keys = dict.keys
    len_fn = len
    chr_fn = chr
    obj_getattr = object.__getattribute__
    pathlike_cls = os.PathLike
    warn_fn = warnings.warn
    waitpid_fn = getattr(os, 'waitpid', None)
    subproc_err_cls = subprocess.SubprocessError
    os_err_cls = OSError
    val_err_cls = ValueError
    type_err_cls = TypeError
    runtime_err_cls = RuntimeError
    max_int = sys.maxsize
    snapshot_env = _snapshot_env_once
    extract_si = _extract_clean_si_fields
    spawn_put = spawn_q.put

    def _rebuild_spawn_exc(err_data):
        if type_of(err_data) is not tuple_type or not err_data:
            return runtime_err_cls('child spawn failed')
        tag = err_data[0]
        if tag == 'OS' and len_fn(err_data) == 6:
            en, st, fn, we, fn2 = err_data[1], err_data[2], err_data[3], err_data[4], err_data[5]
            if is_nt:
                if we is not None or fn2 is not None:
                    return os_err_cls(en, st, fn, we, fn2)
                if fn is not None:
                    return os_err_cls(en, st, fn)
                return os_err_cls(en, st)
            if fn2 is not None:
                return os_err_cls(en, st, fn, None, fn2)
            if fn is not None:
                return os_err_cls(en, st, fn)
            return os_err_cls(en, st)
        if tag == 'OS_MSG' and len_fn(err_data) == 2:
            return os_err_cls(err_data[1])
        if tag == 'VAL' and len_fn(err_data) == 2:
            return val_err_cls(err_data[1])
        if tag == 'TYPE' and len_fn(err_data) == 2:
            return type_err_cls(err_data[1])
        if tag == 'RUN' and len_fn(err_data) == 2:
            return runtime_err_cls(err_data[1])
        return runtime_err_cls('child spawn failed')

    def _tokenize(args_in):
        if isinstance_fn(args_in, str_type):
            try:
                qchars = chr_fn(34) + chr_fn(39)
                return [
                    t.strip(qchars) if len_fn(t) >= 2 and t[0] == t[-1] and t[0] in qchars else t
                    for t in shlex_split(args_in, posix=(not is_nt))
                ]
            except ValueError:
                return None
        if isinstance_fn(args_in, (bytes_type, pathlike_cls)):
            try:
                return [fsdecode_fn(args_in)]
            except (TypeError, ValueError):
                return None
        try:
            return [fsdecode_fn(a) for a in list_type(args_in)]
        except (TypeError, ValueError):
            return None

    def wrapped_execute_child(self, args, executable, preexec_fn, close_fds,
                              pass_fds, cwd, env,
                              startupinfo, creationflags, shell,
                              p2cread, p2cwrite,
                              c2pread, c2pwrite,
                              errread, errwrite,
                              *rest):
        flat_env, norm_env = snapshot_env(
            env, environ_ref, is_nt, mapping_cls, str_type, bytes_type, fsdecode_fn,
        )
        eff_env_fb = flat_env if flat_env is not None else env
        if shell or preexec_fn is not None or pass_fds or flat_env is None or type_of(creationflags) is not int_type or (creationflags & 0x7):
            return orig_exec(
                self, args, executable, preexec_fn, close_fds, pass_fds, cwd, eff_env_fb,
                startupinfo, creationflags, shell,
                p2cread, p2cwrite, c2pread, c2pwrite, errread, errwrite, *rest,
            )
        tokens = _tokenize(args)
        if not tokens:
            return orig_exec(
                self, args, executable, preexec_fn, close_fds, pass_fds, cwd, eff_env_fb,
                startupinfo, creationflags, shell,
                p2cread, p2cwrite, c2pread, c2pwrite, errread, errwrite, *rest,
            )
        try:
            exe_str = fsdecode_fn(executable) if executable is not None else None
            cwd_str = fsdecode_fn(cwd) if cwd is not None else None
        except (TypeError, ValueError):
            return orig_exec(
                self, args, executable, preexec_fn, close_fds, pass_fds, cwd, eff_env_fb,
                startupinfo, creationflags, shell,
                p2cread, p2cwrite, c2pread, c2pwrite, errread, errwrite, *rest,
            )
        if is_nt:
            if type_of(close_fds) is not bool_type:
                return orig_exec(
                    self, args, executable, preexec_fn, close_fds, pass_fds, cwd, eff_env_fb,
                    startupinfo, creationflags, shell,
                    p2cread, p2cwrite, c2pread, c2pwrite, errread, errwrite, *rest,
                )
            si_fields = extract_si(
                startupinfo, startupinfo_cls, type_of, int_type, str_type,
                list_type, dict_type, obj_getattr, dict_get, dict_keys,
                handle_cls=handle_cls,
            )
            if si_fields is None:
                return orig_exec(
                    self, args, executable, preexec_fn, close_fds, pass_fds, cwd, eff_env_fb,
                    startupinfo, creationflags, shell,
                    p2cread, p2cwrite, c2pread, c2pwrite, errread, errwrite, *rest,
                )
            dw, hi, ho, he, ws, clean_al = si_fields
            si = startupinfo_cls(
                dwFlags=dw, hStdInput=hi, hStdOutput=ho, hStdError=he,
                wShowWindow=ws, lpAttributeList=clean_al,
            )
            use_std = -1 not in (p2cread, c2pwrite, errwrite)
            if use_std:
                si.dwFlags |= startf_std
                si.hStdInput = int_type(p2cread)
                si.hStdOutput = int_type(c2pwrite)
                si.hStdError = int_type(errwrite)
            attr_list = si.lpAttributeList
            have_hl = bool_type(attr_list and 'handle_list' in attr_list and attr_list['handle_list'])
            eff_close = close_fds
            if have_hl or (use_std and close_fds):
                if attr_list is None:
                    attr_list = si.lpAttributeList = {}
                hl = attr_list['handle_list'] = list_type(attr_list.get('handle_list', []))
                if use_std:
                    hl += [int_type(p2cread), int_type(c2pwrite), int_type(errwrite)]
                hl[:] = [int_type(h) for h in self._filter_handle_list(hl)]
                if hl:
                    if not close_fds:
                        warn_fn("startupinfo.lpAttributeList['handle_list'] overriding close_fds", RuntimeWarning)
                    eff_close = False
            resp_q = simple_queue_cls()
            spawn_put((resp_q, 'WIN', (tokens, exe_str, cwd_str, flat_env, norm_env, eff_close, creationflags, si)))
            status, result = simple_queue_get(resp_q)
            if status == 'FALLBACK':
                return orig_exec(
                    self, args, executable, preexec_fn, close_fds, pass_fds, cwd, eff_env_fb,
                    startupinfo, creationflags, shell,
                    p2cread, p2cwrite, c2pread, c2pwrite, errread, errwrite, *rest,
                )
            try:
                if status == 'ERR':
                    raise _rebuild_spawn_exc(result)
                hp, ht, pid, _tid = result
            finally:
                self._close_pipe_fds(p2cread, p2cwrite, c2pread, c2pwrite, errread, errwrite)
            self._child_created = True
            self._handle = handle_cls(hp)
            self.pid = pid
            orig_close_handle(ht)
            return None
        if len_fn(rest) < 7:
            return orig_exec(
                self, args, executable, preexec_fn, close_fds, pass_fds, cwd, eff_env_fb,
                startupinfo, creationflags, shell,
                p2cread, p2cwrite, c2pread, c2pwrite, errread, errwrite, *rest,
            )
        resp_q = simple_queue_cls()
        posix_args = (
            close_fds, tuple_type(pass_fds), startupinfo, creationflags,
            p2cread, p2cwrite, c2pread, c2pwrite, errread, errwrite,
            rest[0], rest[1], rest[2], rest[3], rest[4], rest[5], rest[6],
        )
        spawn_put((resp_q, 'POSIX', (tokens, exe_str, cwd_str, flat_env, norm_env, posix_args)))
        status, result = simple_queue_get(resp_q)
        if status == 'FALLBACK':
            return orig_exec(
                self, args, executable, preexec_fn, close_fds, pass_fds, cwd, eff_env_fb,
                startupinfo, creationflags, shell,
                p2cread, p2cwrite, c2pread, c2pwrite, errread, errwrite, *rest,
            )
        try:
            if status == 'ERR':
                raise _rebuild_spawn_exc(result)
            pid, errpipe_data = result
            self._child_created = True
            self.pid = pid
        finally:
            self._close_pipe_fds(p2cread, p2cwrite, c2pread, c2pwrite, errread, errwrite)
        if errpipe_data:
            try:
                wpid, sts = waitpid_fn(pid, 0)
                if wpid == pid:
                    self._handle_exitstatus(sts)
                else:
                    self.returncode = max_int
            except ChildProcessError:
                pass
            raise subproc_err_cls(errpipe_data.decode('utf-8', 'replace'))
        return None

    subprocess.Popen._execute_child = wrapped_execute_child


def _profile_body(frame, event, arg):
    if event == 'call' and frame.f_code.co_name == '<module>':
        _audit('henke.mutation.frame', frame)


def _guard_join_parts(seq):
    acc = ''
    for part in seq:
        if not _issubclass(_type(part), _str):
            return None
        ps = _str_raw(part)
        if ps:
            acc = _join(acc, ps) if acc else ps
    return acc if acc else '.'


def _guard_extract_pure_slots(raw):
    for mp, pairs in _path_attr_baseline:
        for attr, orig_val in pairs:
            if _mp_get(mp, attr, _slot_sentinel) is not orig_val:
                return (True, None)
    out = []
    if _slot_raw_paths is not None:
        try:
            rp = _slot_raw_paths(raw)
        except _attr_err:
            return (True, None)
        if _type(rp) is not _list:
            return (True, None)
        acc = _guard_join_parts(rp)
        if acc is None:
            return (True, None)
        out.append(acc)
    elif _slot_parts is not None:
        try:
            parts = _slot_parts(raw)
        except _attr_err:
            return (True, None)
        pt = _type(parts)
        if pt is not _list and pt is not _tuple:
            return (True, None)
        acc = _guard_join_parts(parts)
        if acc is None:
            return (True, None)
        out.append(acc)
    else:
        return (True, None)
    if _slot_str is not None:
        try:
            s_cached = _slot_str(raw)
        except _attr_err:
            s_cached = None
        if s_cached is not None:
            if not _issubclass(_type(s_cached), _str):
                return (True, None)
            sc = _str_raw(s_cached)
            if sc and sc not in out:
                out.append(sc)
    has_parsed = False
    drv = ''
    root = ''
    tail = None
    if _slot_drv is not None:
        try:
            v_drv = _slot_drv(raw)
        except _attr_err:
            v_drv = None
        if v_drv is not None:
            if not _issubclass(_type(v_drv), _str):
                return (True, None)
            drv = _str_raw(v_drv)
            has_parsed = True
    if _slot_root is not None:
        try:
            v_root = _slot_root(raw)
        except _attr_err:
            v_root = None
        if v_root is not None:
            if not _issubclass(_type(v_root), _str):
                return (True, None)
            root = _str_raw(v_root)
            has_parsed = True
    if _slot_tail_cached is not None:
        try:
            v_tail = _slot_tail_cached(raw)
        except _attr_err:
            v_tail = None
        if v_tail is not None:
            if _type(v_tail) is not _list:
                return (True, None)
            tail = v_tail
            has_parsed = True
    if has_parsed:
        parsed_parts = []
        prefix = drv + root
        if prefix:
            parsed_parts.append(prefix)
        if tail is not None:
            for tp in tail:
                if not _issubclass(_type(tp), _str):
                    return (True, None)
                parsed_parts.append(_str_raw(tp))
        pc = _guard_join_parts(parsed_parts) if parsed_parts else '.'
        if pc is None:
            return (True, None)
        if pc not in out:
            out.append(pc)
    return (False, out)


def _guard_extract_path(raw):
    if raw is None:
        return (False, None)
    rt = _type(raw)
    if rt is _int or rt is _bool:
        return (False, None)
    if _issubclass(rt, _str):
        s = _str_raw(raw)
        return (False, (s,) if s else None)
    if _issubclass(rt, _bytes):
        try:
            s = _bytes_decode(raw, _fs_enc, _fs_err)
        except _val_err:
            return (True, None)
        return (False, (s,) if s else None)
    if rt in _exact_path_types:
        return _extract_pure_slots(raw)
    return (True, None)


def _guard_has_rel_dirfd(path_arg, fd_arg):
    if fd_arg is None:
        return False
    ft = _type(fd_arg)
    if ft is _int:
        fd_val = fd_arg
    elif _issubclass(ft, _int):
        fd_val = _int_raw(fd_arg, 0)
    else:
        return True
    if fd_val < 0:
        return False
    fail_closed, paths = _extract_path(path_arg)
    if fail_closed:
        return True
    if not paths:
        return False
    for p in paths:
        if p and not _is_abs(p):
            return True
    return False


def _guard_is_safe_win_device(s):
    low = s.lower()
    if low in ('\\\\.\\nul', '\\\\.\\con', '\\\\.\\conin$', '\\\\.\\conout$'):
        return True
    if low.startswith('\\\\.\\pipe\\'):
        tail = low[9:]
        if not tail or ':' in tail or '\\' in tail or '\x00' in tail or tail in ('.', '..'):
            return False
        return True
    return False


def _guard_strip_ads(path_s):
    if not _is_nt:
        return path_s
    n = _len(path_s)
    if path_s.startswith(('\\\\?\\', '\\\\.\\')) and n > 5 and path_s[5] == ':':
        base_cut = 6
    elif n >= 2 and path_s[1] == ':':
        base_cut = 2
    else:
        base_cut = 0
    sep_cut = path_s.rfind('\\') + 1
    cut = sep_cut if sep_cut > base_cut else base_cut
    if n > cut and ':' in path_s[cut:]:
        return path_s[:cut] + path_s[cut:].split(':', 1)[0]
    return path_s


def _guard_stat_hits_inodes(path_s, target_inodes):
    try:
        st = _stat(path_s)
    except (_os_err, _val_err):
        st = None
    if st is not None and st.st_ino and (st.st_dev, st.st_ino) in target_inodes:
        return True
    if _is_nt:
        base_s = _strip_ads(path_s)
        if base_s != path_s:
            try:
                st2 = _stat(base_s)
            except (_os_err, _val_err):
                st2 = None
            if st2 is not None and st2.st_ino and (st2.st_dev, st2.st_ino) in target_inodes:
                return True
    return False


def _guard_in_roots(norm_p, roots, strict):
    for root in roots:
        if not root:
            continue
        pref = root if root.endswith(_sep) else (root + _sep)
        if not strict and norm_p == root:
            return True
        if norm_p.startswith(pref):
            return True
    return False


def _guard_hits_body(raw, targets, target_inodes=(), roots=()):
    if not targets and not target_inodes and not roots:
        return False
    fail_closed, paths = _extract_path(raw)
    if fail_closed:
        return True
    if not paths:
        return False
    cands = []
    for p in paths:
        if not p:
            continue
        if _is_nt:
            raw_win = p.replace('/', '\\')
            stripped = _strip_win(raw_win)
            if not stripped:
                continue
            if _is_win_device_ns(stripped):
                if not _is_safe_win_device(stripped):
                    return True
                continue
            if target_inodes and _stat_hits_inodes(raw_win, target_inodes):
                return True
            cands.append(stripped)
            no_ads = _strip_ads(stripped)
            if no_ads != stripped:
                cands.append(no_ads)
        else:
            cands.append(p)
    if not cands:
        return False
    try:
        cwd_s = _getcwd()
    except (_os_err, _val_err):
        cwd_s = ''
    cwd_norm = _strip_win(cwd_s.replace('/', '\\')) if (_is_nt and cwd_s) else cwd_s
    cwd_drv = cwd_norm[:2].lower() if (_is_nt and _len(cwd_norm) >= 2 and cwd_norm[1] == ':') else ''
    for cand in cands:
        try:
            if _is_nt:
                if not cand.startswith('\\\\') and _len(cand) >= 2 and cand[1] == ':' and (_len(cand) == 2 or cand[2] != '\\'):
                    if not cwd_drv or cand[:2].lower() != cwd_drv:
                        return True
                    rel_part = cand[2:]
                    abs_p = _collapse(cwd_norm + '\\' + rel_part) if rel_part else _collapse(cwd_norm)
                else:
                    abs_p = _join(cwd_norm, cand) if cwd_norm else _collapse(cand)
            else:
                abs_p = _join(cwd_s, cand) if cwd_s else _collapse(cand)
            norm_abs = _norm_case(abs_p)
            if norm_abs in targets or (roots and _in_roots(norm_abs, roots, False)):
                return True
            norm_res = _norm_case(_resolve(abs_p))
            if norm_res in targets or (roots and _in_roots(norm_res, roots, False)):
                return True
            if target_inodes and _stat_hits_inodes(abs_p, target_inodes):
                return True
        except (_os_err, _val_err):
            continue
    return False


def _guarded_hits_body(tid, raw, targets, target_inodes=(), roots=()):
    _in_guard_add(tid)
    try:
        return _hits(raw, targets, target_inodes, roots)
    finally:
        _in_guard_discard(tid)


def _guard_sqlite_uri_blocked(tid, s):
    if '#' in s:
        return True
    body, has_q, query = s[5:].partition('?')
    if '%' in query:
        return True
    q_mode_mem = False
    if has_q:
        if not query:
            return True
        for part in query.split('&'):
            k, eq, v = part.partition('=')
            kl = k.lower()
            if not eq or kl not in _sqlite_ok_params or not v:
                return True
            if kl == 'mode' and v.lower() == 'memory':
                q_mode_mem = True
    if body == ':memory:':
        return False
    if body == '':
        return not q_mode_mem
    body = body.replace('%20', ' ')
    if '%' in body:
        return True
    if body.startswith('///'):
        after = body[3:]
        if _is_nt:
            if after.startswith('/'):
                extracted = '//' + body.lstrip('/')
            elif _len(after) >= 2 and after[0].isalpha() and after[0].isascii() and after[1] == ':':
                extracted = after
            else:
                extracted = '/' + after
        else:
            extracted = '/' + after
    elif body.startswith('//'):
        rest_auth = body[2:]
        slash_i = rest_auth.find('/')
        if slash_i <= 0:
            return True
        host = rest_auth[:slash_i].lower()
        path_part = rest_auth[slash_i:]
        if host == 'localhost':
            if _is_nt and _len(path_part) >= 3 and path_part[1].isalpha() and path_part[1].isascii() and path_part[2] == ':':
                extracted = path_part[1:]
            else:
                extracted = path_part
        elif _is_nt:
            if ':' in host or '/' not in path_part[1:]:
                return True
            extracted = body
        else:
            return True
    else:
        if _is_nt and _len(body) >= 3 and body[0] == '/' and body[1].isalpha() and body[1].isascii() and body[2] == ':':
            extracted = body[1:]
        else:
            extracted = body
    if not extracted:
        return True
    return _guarded_hits(tid, extracted, _protected_all, _protected_all_inodes, _trusted_ext_roots)


def _guard_sqlite_blocked(tid, raw):
    rt = _type(raw)
    if rt is _str and (raw == '' or raw == ':memory:'):
        return False
    if not (_issubclass(rt, _str) or _issubclass(rt, _bytes) or rt in _exact_path_types):
        return True
    fail_closed, paths = _extract_path(raw)
    if fail_closed:
        return True
    if not paths:
        return False
    for s in paths:
        if not s or s == ':memory:':
            continue
        if s.lower().startswith('file:'):
            if _sqlite_uri_blocked(tid, s):
                return True
        elif _guarded_hits(tid, s, _protected_all, _protected_all_inodes, _trusted_ext_roots):
            return True
    return False


def _guard_import_blocked(tid, args):
    if _type(args) is not _tuple or not args:
        return False
    mod = args[0]
    if not _issubclass(_type(mod), _str):
        return True
    raw = _str_raw(mod)
    if '\x00' in raw:
        return True
    for seg in raw.lower().split('.'):
        if seg in _blocked_c_mods:
            return True
    if _len(args) >= 2 and args[1] is not None:
        fn_arg = args[1]
        ft = _type(fn_arg)
        if _issubclass(ft, _str):
            fn = _str_raw(fn_arg)
        elif _issubclass(ft, _bytes):
            try:
                fn = _bytes_decode(fn_arg, _fs_enc, _fs_err)
            except (_os_err, _val_err, _type_err):
                return True
        else:
            return True
        if not fn or '\x00' in fn:
            return True
        base = fn.replace('/', '\\').split('\\')[-1].lower()
        if base.split(':')[0].split('.')[0] in _blocked_c_mods:
            return True
        if not _trusted_ext_roots:
            return True
        if _is_nt:
            cand = _strip_win(fn.replace('/', '\\'))
            if not cand or _is_win_device_ns(cand):
                return True
            colon_i = cand.find(':')
            if colon_i != -1:
                if colon_i != 1 or not (cand[0].isalpha() and cand[0].isascii()):
                    return True
                if ':' in cand[2:]:
                    return True
        else:
            cand = fn
        _in_guard_add(tid)
        try:
            try:
                cwd_s = _getcwd()
            except (_os_err, _val_err):
                return True
            if _is_nt:
                cwd_norm = _strip_win(cwd_s.replace('/', '\\')) if cwd_s else ''
                if not cwd_norm or _is_win_device_ns(cwd_norm):
                    return True
                cwd_drv = cwd_norm[:2].lower() if (_len(cwd_norm) >= 2 and cwd_norm[1] == ':') else ''
                if not cand.startswith('\\\\') and _len(cand) >= 2 and cand[1] == ':' and (_len(cand) == 2 or cand[2] != '\\'):
                    if not cwd_drv or cand[:2].lower() != cwd_drv:
                        return True
                    rel_part = cand[2:]
                    abs_p = _collapse(cwd_norm + '\\' + rel_part) if rel_part else _collapse(cwd_norm)
                else:
                    abs_p = _join(cwd_norm, cand)
            else:
                if not cwd_s:
                    return True
                abs_p = _join(cwd_s, cand)
            res_p = _resolve(abs_p)
        except (_os_err, _val_err):
            return True
        finally:
            _in_guard_discard(tid)
        if not res_p:
            return True
        if _is_nt and _is_win_device_ns(res_p):
            return True
        res_base = res_p.replace('/', '\\').split('\\')[-1].lower()
        if res_base.split(':')[0].split('.')[0] in _blocked_c_mods:
            return True
        if not _in_roots(_norm_case(res_p), _trusted_ext_roots, True):
            return True
    return False


def _guard_extra_event_blocked(event, args, tid):
    if event == 'sqlite3.connect' and _type(args) is _tuple and args:
        return _sqlite_blocked(tid, args[0])
    if event == 'import':
        return _import_blocked(tid, args)
    return False


def _guard_dispatch(event, args):
    if event in _forbidden:
        _put(_violation)
        _exit_now(89)
    if event == 'henke.mutation.frame':
        if _type(args) is _tuple and _len(args) == 1 and _type(args[0]) is _frame_type:
            _put(args[0])
            return
        if _strict_frame:
            _put(_violation)
            _exit_now(89)
        return
    if event == 'ctypes.dlopen':
        if not (
            _is_nt and _type(args) is _tuple and _len(args) == 1
            and _type(args[0]) is _str
            and args[0].lower() in _allowed_dlls
        ):
            _put(_violation)
            _exit_now(89)
        return
    if event == 'ctypes.dlsym':
        ok_sym = False
        if (
            _is_nt and _windll_cls is not None
            and _type(args) is _tuple and _len(args) == 2
            and _type(args[0]) is _windll_cls
            and _type(args[1]) is _str
            and args[1] in _allowed_syms
        ):
            try:
                d = _obj_getattr(args[0], '__dict__')
            except _attr_err:
                d = None
            if _type(d) is _dict:
                nm = _dict_get(d, '_name')
                if _type(nm) is _str and nm.lower() in _allowed_dlls:
                    ok_sym = True
        if not ok_sym:
            _put(_violation)
            _exit_now(89)
        return
    if not _protected_files:
        return
    tid = _get_tid()
    if tid in _in_guard:
        return
    if event == 'open' and _type(args) is _tuple and _len(args) >= 3:
        if (_receipt_files or _receipt_inodes) and _guarded_hits(tid, args[0], _receipt_files, _receipt_inodes):
            _put(_violation)
            _exit_now(89)
        mode, flags = args[1], args[2]
        is_write = False
        if mode is not None:
            if _issubclass(_type(mode), _str):
                for ch in _str_raw(mode):
                    if ch in _write_modes:
                        is_write = True
                        break
            else:
                _put(_violation)
                _exit_now(89)
        if not is_write and flags is not None:
            ft = _type(flags)
            if ft is _int:
                is_write = _bool(flags & _write_flags)
            elif _issubclass(ft, _int):
                is_write = _bool(_int_and(flags, _write_flags))
            else:
                _put(_violation)
                _exit_now(89)
        if is_write and _guarded_hits(tid, args[0], _protected_all, _protected_all_inodes, _trusted_ext_roots):
            _put(_violation)
            _exit_now(89)
    elif event == '_winapi.CreateFile' and _type(args) is _tuple and _len(args) >= 5:
        if (_receipt_files or _receipt_inodes) and _guarded_hits(tid, args[0], _receipt_files, _receipt_inodes):
            _put(_violation)
            _exit_now(89)
        da_raw, cd_raw, fa_raw = args[1], args[3], args[4]
        if not (
            _issubclass(_type(da_raw), _int)
            and _issubclass(_type(cd_raw), _int)
            and _issubclass(_type(fa_raw), _int)
        ):
            _put(_violation)
            _exit_now(89)
        da = _int_raw(da_raw, 0)
        cd = _int_raw(cd_raw, 0)
        fa = _int_raw(fa_raw, 0)
        is_write = not ((da & ~_winapi_read_mask) == 0 and cd == 3 and (fa & 0x04000000) == 0)
        if is_write and _guarded_hits(tid, args[0], _protected_all, _protected_all_inodes, _trusted_ext_roots):
            _put(_violation)
            _exit_now(89)
    elif event in _single_mut and _type(args) is _tuple and _len(args) >= 1:
        if (
            (event in _dirfd_arg1 and _len(args) >= 2 and _has_rel_dirfd(args[0], args[1]))
            or (event == 'os.chmod' and _len(args) >= 3 and _has_rel_dirfd(args[0], args[2]))
            or _guarded_hits(tid, args[0], _protected_all, _protected_all_inodes, _trusted_ext_roots)
        ):
            _put(_violation)
            _exit_now(89)
    elif event == 'os.rename' and _type(args) is _tuple and _len(args) >= 2:
        if (
            (_len(args) >= 3 and _has_rel_dirfd(args[0], args[2]))
            or (_len(args) >= 4 and _has_rel_dirfd(args[1], args[3]))
            or _guarded_hits(tid, args[0], _protected_all, _protected_all_inodes, _trusted_ext_roots)
            or _guarded_hits(tid, args[1], _protected_all, _protected_all_inodes, _trusted_ext_roots)
        ):
            _put(_violation)
            _exit_now(89)
    elif event in _dst_mut and _type(args) is _tuple and _len(args) >= 2:
        if (
            (event == 'os.link' and _len(args) >= 3 and _has_rel_dirfd(args[0], args[2]))
            or (event == 'os.link' and _len(args) >= 4 and _has_rel_dirfd(args[1], args[3]))
            or (event == 'os.symlink' and _len(args) >= 3 and _has_rel_dirfd(args[1], args[2]))
            or (event == 'os.link' and _guarded_hits(tid, args[0], _protected_all, _protected_all_inodes, _trusted_ext_roots))
            or ((_receipt_files or _receipt_inodes) and _guarded_hits(tid, args[0], _receipt_files, _receipt_inodes))
            or _guarded_hits(tid, args[1], _protected_all, _protected_all_inodes, _trusted_ext_roots)
        ):
            _put(_violation)
            _exit_now(89)
    elif _extra_event_blocked(event, args, tid):
        _put(_violation)
        _exit_now(89)


def _guard_body(event, args):
    try:
        _guard_dispatch(event, args)
    except _sys_exit:
        if _allow_sys_exit:
            raise
        try:
            _put(_violation)
        except _base_exc:
            pass
        _exit_now(89)
    except _base_exc:
        try:
            _put(_violation)
        except _base_exc:
            pass
        _exit_now(89)


def _install_guard(queue, violation, protected_files, protected_ancestors, receipt_files, is_nt, strict_frame=True, exit_now=os._exit, protected_file_inodes=frozenset(), protected_all_inodes=frozenset(), receipt_inodes=frozenset()):
    forbidden = frozenset((
        'gc.get_objects', 'gc.get_referrers', 'gc.get_referents',
        'sys._current_frames', 'sys._current_exceptions',
        'sys.addaudithook', 'sys.setprofile', 'sys.settrace',
        'sys.monitoring.register_callback',
        'ctypes.string_at', 'ctypes.wstring_at', 'ctypes.cdata',
        'os.add_dll_directory',
    ))
    write_flags = (
        os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND
        | getattr(os, 'O_TEMPORARY', 0)
    )
    windll_cls = None
    if is_nt:
        import ctypes as _ctypes
        windll_cls = getattr(_ctypes, 'WinDLL', None)
    exact_path_classes = (PurePath, PurePosixPath, PureWindowsPath, Path, PosixPath, WindowsPath)
    pp_dict = PurePath.__dict__
    slot_getters = {}
    for sname in ('_raw_paths', '_parts', '_str', '_drv', '_root', '_tail_cached'):
        desc = pp_dict.get(sname)
        slot_getters['_slot_' + sname.lstrip('_')] = (
            desc.__get__ if type(desc) is types.MemberDescriptorType else None
        )
    watched_path_attrs = ('_raw_paths', '_parts', '_str', '_drv', '_root', '_tail_cached', '__fspath__', '__str__')
    slot_sentinel = object()
    path_attr_baseline = tuple(
        (cls.__dict__, tuple((attr, cls.__dict__.get(attr, slot_sentinel)) for attr in watched_path_attrs))
        for cls in exact_path_classes
    )
    sep = '\\' if is_nt else '/'
    def _trim_sep(v):
        if is_nt:
            return v.rstrip('\\') if len(v) > 3 and v.endswith('\\') else v
        return v.rstrip('/') if len(v) > 1 else v

    protected_all_set = protected_files | protected_ancestors | receipt_files
    excl_paths = set()
    for ep in protected_all_set:
        if ep:
            excl_paths.add(_trim_sep(_norm_static_path(ep, is_nt)))
    try:
        cwd_abs = os.path.abspath(os.getcwd())
        excl_paths.add(_trim_sep(_norm_static_path(cwd_abs, is_nt)))
        excl_paths.add(_trim_sep(_norm_static_path(os.path.realpath(cwd_abs), is_nt)))
    except OSError:
        pass

    def _paths_overlap(a, b):
        if a == b:
            return True
        ap = a if a.endswith(sep) else (a + sep)
        bp = b if b.endswith(sep) else (b + sep)
        return a.startswith(bp) or b.startswith(ap)

    trusted_ext_roots = set()
    for pref in (sys.base_prefix, sys.prefix, sys.exec_prefix, sys.base_exec_prefix):
        if not pref:
            continue
        for sub in ('DLLs', 'Lib', 'lib', 'lib64'):
            cand = os.path.join(pref, sub)
            try:
                if not os.path.isdir(cand):
                    continue
                r_norm = _trim_sep(_norm_static_path(os.path.realpath(cand), is_nt))
            except OSError:
                continue
            if not r_norm:
                continue
            if any(_paths_overlap(r_norm, ex) for ex in excl_paths):
                continue
            trusted_ext_roots.add(r_norm)

    in_guard = set()
    g_globals = {
        '__builtins__': {},
        '_is_nt': is_nt,
        '_windll_cls': windll_cls,
        '_strict_frame': strict_frame,
        '_allow_sys_exit': (exit_now is not os._exit),
        '_forbidden': forbidden,
        '_allowed_dlls': _ALLOWED_CTYPES_DLLS,
        '_allowed_syms': _ALLOWED_CTYPES_SYMS,
        '_put': queue.put,
        '_violation': violation,
        '_exit_now': exit_now,
        '_protected_files': protected_files,
        '_protected_all': protected_files | protected_ancestors | receipt_files,
        '_receipt_files': receipt_files,
        '_protected_file_inodes': protected_file_inodes,
        '_protected_all_inodes': protected_all_inodes | receipt_inodes,
        '_receipt_inodes': receipt_inodes,
        '_write_flags': write_flags,
        '_write_modes': frozenset('wax+'),
        '_winapi_read_mask': 0x80120089,
        '_single_mut': frozenset(('os.remove', 'os.rmdir', 'os.chmod', 'os.truncate', 'shutil.rmtree')),
        '_dirfd_arg1': frozenset(('os.remove', 'os.rmdir', 'shutil.rmtree')),
        '_dst_mut': frozenset(('os.link', 'os.symlink', 'shutil.copyfile', '_winapi.CopyFile2', '_winapi.CreateJunction')),
        '_sqlite_ok_params': frozenset(('mode', 'cache', 'psow', 'nolock', 'immutable')),
        '_blocked_c_mods': frozenset(('_msi', '_tkinter', '_testcapi', '_testinternalcapi', '_ctypes_test')),
        '_trusted_ext_roots': frozenset(trusted_ext_roots),
        '_sep': sep,
        '_in_guard': in_guard,
        '_in_guard_add': in_guard.add,
        '_in_guard_discard': in_guard.discard,
        '_get_tid': _thread.get_ident,
        '_type': type,
        '_issubclass': issubclass,
        '_tuple': tuple,
        '_list': list,
        '_dict': dict,
        '_dict_get': dict.get,
        '_mp_get': types.MappingProxyType.get,
        '_int': int,
        '_int_and': int.__and__,
        '_int_raw': int.__add__,
        '_bool': bool,
        '_str': str,
        '_str_raw': str.__str__,
        '_bytes': bytes,
        '_bytes_decode': bytes.decode,
        '_len': len,
        '_frame_type': types.FrameType,
        '_exact_path_types': frozenset(exact_path_classes),
        '_slot_sentinel': slot_sentinel,
        '_path_attr_baseline': path_attr_baseline,
        '_obj_getattr': object.__getattribute__,
        '_fs_enc': sys.getfilesystemencoding(),
        '_fs_err': sys.getfilesystemencodeerrors(),
        '_getcwd': os.getcwd,
        '_stat': os.stat,
        '_lstat': os.lstat,
        '_getfinal': getattr(sys.modules.get('nt'), '_getfinalpathname', None) or getattr(os.path, '_getfinalpathname', None),
        '_readlink': getattr(os, 'readlink', None),
        '_s_ifmt': stat.S_IFMT(0o170000),
        '_s_iflnk': stat.S_IFLNK,
        '_os_err': OSError,
        '_val_err': ValueError,
        '_type_err': TypeError,
        '_attr_err': AttributeError,
        '_sys_exit': SystemExit,
        '_base_exc': BaseException,
        **slot_getters,
    }
    for name, fn in (
        ('_strip_win', _pure_strip_win),
        ('_is_win_device_ns', _pure_is_win_device_ns),
        ('_norm_case', _pure_norm_case),
        ('_split_win', _pure_split_win),
        ('_collapse', _pure_collapse),
        ('_is_abs', _pure_is_abs),
        ('_is_drive_rel', _pure_is_drive_rel),
        ('_join', _pure_join),
        ('_parent', _pure_parent),
        ('_resolve', _pure_resolve),
        ('_guard_join_parts', _guard_join_parts),
        ('_extract_pure_slots', _guard_extract_pure_slots),
        ('_extract_path', _guard_extract_path),
        ('_has_rel_dirfd', _guard_has_rel_dirfd),
        ('_is_safe_win_device', _guard_is_safe_win_device),
        ('_strip_ads', _guard_strip_ads),
        ('_stat_hits_inodes', _guard_stat_hits_inodes),
        ('_in_roots', _guard_in_roots),
        ('_hits', _guard_hits_body),
        ('_guarded_hits', _guarded_hits_body),
        ('_sqlite_uri_blocked', _guard_sqlite_uri_blocked),
        ('_sqlite_blocked', _guard_sqlite_blocked),
        ('_import_blocked', _guard_import_blocked),
        ('_extra_event_blocked', _guard_extra_event_blocked),
        ('_guard_dispatch', _guard_dispatch),
    ):
        g_globals[name] = types.FunctionType(fn.__code__, g_globals, fn.__name__, fn.__defaults__)
    guard = types.FunctionType(_guard_body.__code__, g_globals)
    profile = types.FunctionType(_profile_body.__code__, {'__builtins__': {}, '_audit': sys.audit})
    sys.setprofile(profile)
    sys.addaudithook(guard)


def _norm_static_path(p, is_nt):
    s = p.replace('/', '\\').lower() if is_nt else p
    if is_nt:
        if s.startswith(('\\\\?\\unc\\', '\\\\.\\unc\\')):
            rest = s[8:]
            last_sep = rest.rfind('\\')
            if (
                rest
                and last_sep > 0
                and not rest.startswith(('\\', '?\\', '.\\', '??\\', 'globalroot\\', 'global\\', 'unc\\'))
                and ':' not in rest[:last_sep]
            ):
                segs = rest.split('\\')
                if '.' not in segs and '..' not in segs:
                    s = '\\\\' + rest
        elif s.startswith(('\\\\?\\', '\\\\.\\')):
            rest = s[4:]
            if len(rest) >= 3 and rest[0].isalpha() and rest[0].isascii() and rest[1] == ':' and rest[2] == '\\':
                last_sep = rest.rfind('\\')
                segs = rest.split('\\')
                if '.' not in segs and '..' not in segs and ':' not in rest[2:last_sep]:
                    s = rest
    return s


def _expected_code(configuration, is_nt):
    source = Path(configuration['source_path']).read_bytes()
    if hashlib.sha256(source).hexdigest() != configuration['source_sha256']:
        raise RuntimeError('mutation source changed before bootstrap')
    origin = configuration['target']
    evidence = dict(kind='load', original_path=origin,
                    mutated_path=configuration['source_path'], sha256=configuration['source_sha256'])
    prefix = json.dumps(evidence, separators=(',', ':'))[:-1] + ',"module":'
    norm_origin = origin.replace('/', '\\').lower() if is_nt else origin
    mapping = {(norm_origin, compile(source, origin, 'exec', dont_inherit=True)): prefix}
    iso_target = configuration.get('isolated_target')
    if iso_target:
        norm_iso = iso_target.replace('/', '\\').lower() if is_nt else iso_target
        mapping[(norm_iso, compile(source, iso_target, 'exec', dont_inherit=True))] = prefix
    return types.MappingProxyType(mapping), prefix


def _collect_inode(path, out_set):
    try:
        st = os.stat(path)
    except OSError:
        return
    if st.st_ino:
        out_set.add((st.st_dev, st.st_ino))


def _protected_target_sets(iso_target, iso_root, source_path, hook_path, receipt_path, is_nt):
    files = set()
    receipt_files = set()
    file_inodes = set()
    receipt_inodes = set()
    if iso_target:
        p_abs = os.path.abspath(iso_target)
        p_real = os.path.realpath(iso_target)
        files.add(_norm_static_path(p_abs, is_nt))
        files.add(_norm_static_path(p_real, is_nt))
        _collect_inode(p_abs, file_inodes)
        _collect_inode(p_real, file_inodes)
    if source_path:
        s_real = os.path.realpath(source_path)
        files.add(_norm_static_path(s_real, is_nt))
        _collect_inode(s_real, file_inodes)
    if hook_path:
        h_real = os.path.realpath(hook_path)
        files.add(_norm_static_path(h_real, is_nt))
        _collect_inode(h_real, file_inodes)
    if receipt_path:
        rp_abs = os.path.abspath(receipt_path)
        rp_real = os.path.realpath(receipt_path)
        r_abs = _norm_static_path(rp_abs, is_nt)
        r_real = _norm_static_path(rp_real, is_nt)
        receipt_files.add(r_abs)
        receipt_files.add(r_real)
        files.add(r_abs)
        files.add(r_real)
        _collect_inode(rp_abs, receipt_inodes)
        _collect_inode(rp_real, receipt_inodes)
        file_inodes |= receipt_inodes
    ancestors = set()
    ancestor_inodes = set()
    if iso_target:
        cur = Path(iso_target).resolve().parent
        root_res = Path(iso_root).resolve() if iso_root else None
        while True:
            c_str = str(cur)
            c_real = os.path.realpath(c_str)
            ancestors.add(_norm_static_path(c_str, is_nt))
            ancestors.add(_norm_static_path(c_real, is_nt))
            _collect_inode(c_str, ancestor_inodes)
            _collect_inode(c_real, ancestor_inodes)
            if root_res is None or cur == root_res or cur.parent == cur:
                break
            cur = cur.parent
    for p_art in (receipt_path, source_path, hook_path):
        if not p_art:
            continue
        for p_base in (os.path.abspath(p_art), os.path.realpath(p_art)):
            par = os.path.dirname(p_base)
            if not par:
                continue
            par_real = os.path.realpath(par)
            ancestors.add(_norm_static_path(par, is_nt))
            ancestors.add(_norm_static_path(par_real, is_nt))
            _collect_inode(par, ancestor_inodes)
            _collect_inode(par_real, ancestor_inodes)
    return (
        frozenset(files),
        frozenset(ancestors),
        frozenset(receipt_files),
        frozenset(file_inodes),
        frozenset(file_inodes | ancestor_inodes),
        frozenset(receipt_inodes),
    )


def _start_attestor(configuration, key_box=None, nonce_chain='', is_child=False):
    is_nt = (os.name == 'nt')
    queue, replies = _queue.SimpleQueue(), _queue.SimpleQueue()
    complete, violation, derive_tag = object(), object(), object()
    expected, _load_prefix = _expected_code(configuration, is_nt)
    complete_payload = b'{"kind":"child_complete"}' if is_child else b'{"kind":"complete"}'
    controls = types.MappingProxyType({id(complete): (complete_payload, b''),
                                       id(violation): (b'{"kind":"violation"}', b'')})
    iso_target = configuration.get('isolated_target')
    iso_root = configuration.get('isolated_root')
    receipt_path = configuration['receipt']
    receipt_fd = os.open(receipt_path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    (
        protected_files, protected_ancestors, receipt_files,
        protected_file_inodes, protected_all_inodes, receipt_inodes,
    ) = _protected_target_sets(
        iso_target, iso_root,
        configuration.get('source_path') if configuration.get('hook') else None,
        configuration.get('hook'),
        receipt_path,
        is_nt,
    )
    boot_zb64 = configuration.get('bootstrap_zb64')
    if iso_root and boot_zb64:
        winapi_mod = getattr(subprocess, '_winapi', None)
        orig_create = getattr(winapi_mod, 'CreateProcess', None)
        posix_mod = getattr(subprocess, '_posixsubprocess', None)
        orig_fork = getattr(posix_mod, 'fork_exec', None)
        startupinfo_cls = getattr(subprocess, 'STARTUPINFO', None)
        allowed_exes = frozenset({_norm_static_path(str(Path(sys.executable).resolve()), is_nt)})
        iso_root_norm = _norm_static_path(str(Path(iso_root).resolve()), is_nt)
        valid_encodings = _build_valid_encodings()
        spawn_worker_fn = _make_private_spawn_worker(is_nt, valid_encodings)
        spawn_q = _queue.SimpleQueue()
        _install_child_spawner(spawn_q, is_nt)
        _thread.start_new_thread(spawn_worker_fn, (
            spawn_q, queue.put, derive_tag, dict(configuration), iso_root_norm, boot_zb64,
            allowed_exes, sys.executable, winapi_mod, orig_create, posix_mod, orig_fork,
            startupinfo_cls,
        ))
    worker_entry_fn = _make_private_worker(is_nt)
    ready = _thread.allocate_lock()
    ready.acquire()
    _install_guard(
        queue, violation, protected_files, protected_ancestors, receipt_files, is_nt,
        strict_frame=(configuration.get('hook') is not None),
        protected_file_inodes=protected_file_inodes,
        protected_all_inodes=protected_all_inodes,
        receipt_inodes=receipt_inodes,
    )
    _thread.start_new_thread(worker_entry_fn, ((
        queue, replies, ready, configuration.get('key'), key_box, nonce_chain,
        receipt_fd, expected, controls, id(derive_tag),
    ),))
    ready.acquire()
    return queue.put, replies.get, complete, violation


def _main_module():
    module = types.ModuleType('__main__')
    module.__dict__.update(__package__=None, __spec__=None)
    sys.modules['__main__'] = module
    return module.__dict__


def _script_paths(configuration):
    path = Path(configuration['value']).resolve()
    norm_path = os.path.normcase(str(path))
    iso_target = configuration.get('isolated_target')
    iso_norm = os.path.normcase(iso_target) if iso_target else None
    is_target = norm_path in (os.path.normcase(configuration['target']),
                              os.path.normcase(configuration['source_path']),
                              iso_norm)
    if is_target:
        origin = Path(iso_target) if (iso_target and norm_path == iso_norm) else Path(configuration['target'])
        return origin, Path(configuration['source_path'])
    return path, path


def _abort_violation(put, receive, violation):
    put(violation)
    while receive() != id(violation):
        pass
    os._exit(89)


def _clean_sys_path_for_site(configuration):
    flags = configuration.get('flags') or {}
    norm_cwd = os.path.normcase(str(Path(os.getcwd()).resolve()))
    iso_root = configuration.get('isolated_root')
    norm_iso = os.path.normcase(str(Path(iso_root).resolve())) if iso_root else None
    pp_norms = set()
    if not flags.get('E') and not flags.get('I'):
        pp_val = ''
        for k, v in os.environ.items():
            if (k.upper() if os.name == 'nt' else k) == 'PYTHONPATH':
                pp_val = v
                break
        for seg in pp_val.split(os.pathsep):
            if seg:
                try:
                    pp_norms.add(os.path.normcase(str(Path(seg).resolve())))
                except OSError:
                    pass
    kept = []
    saved_pp = []
    for entry in list(sys.path):
        if not entry:
            continue
        try:
            norm_e = os.path.normcase(str(Path(entry).resolve()))
        except OSError:
            kept.append(entry)
            continue
        if norm_e in pp_norms:
            saved_pp.append(entry)
            continue
        if norm_e == norm_cwd or (norm_iso and (norm_e == norm_iso or norm_e.startswith(norm_iso + os.sep))):
            continue
        kept.append(entry)
    sys.path[:] = kept
    return saved_pp


def _run(configuration, key_box=None, nonce_chain='', is_child=False):
    stage = configuration.get('stage')
    if not stage and '__file__' in globals():
        stage = str(Path(__file__).resolve().parent)
    if stage:
        sys.path[:] = [entry for entry in sys.path if entry != stage]
    put, receive, complete, violation = _start_attestor(
        configuration, key_box=key_box, nonce_chain=nonce_chain, is_child=is_child,
    )
    iso_t = configuration.get('isolated_target')
    if iso_t:
        try:
            iso_ok = hashlib.sha256(Path(iso_t).read_bytes()).hexdigest() == configuration['source_sha256']
        except OSError:
            iso_ok = False
        if not iso_ok:
            _abort_violation(put, receive, violation)
    if not configuration['no_site']:
        saved_pp = _clean_sys_path_for_site(configuration)
        site.ENABLE_USER_SITE = False
        site.main()
        if saved_pp:
            sys.path[:0] = saved_pp
    if configuration['hook'] is not None and not configuration['no_site']:
        hook_p = Path(configuration['hook'])
        try:
            hook_bytes = hook_p.read_bytes()
            expected_hook_sha = configuration.get('hook_sha256')
            hook_ok = (
                bool(expected_hook_sha)
                and hashlib.sha256(hook_bytes).hexdigest() == expected_hook_sha
            )
        except OSError:
            hook_ok = False
        if not hook_ok:
            _abort_violation(put, receive, violation)
        spec = importlib.util.spec_from_file_location('sitecustomize', str(hook_p))
        module = importlib.util.module_from_spec(spec)
        sys.modules['sitecustomize'] = module
        exec(compile(hook_bytes, str(hook_p), 'exec', dont_inherit=True), module.__dict__)
    if is_child and sys.path and sys.path[0] == '':
        sys.path.pop(0)
    if not configuration['isolated'] and not configuration.get('safe_path'):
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


if '_HMH_C' in os.environ:
    _hmh_cfg = json.loads(os.environ.pop('_HMH_C'))
    _hmh_cfg['bootstrap_zb64'] = globals().pop('_hmh_b', None)
    _hmh_key_box = [bytes.fromhex(os.environ.pop('_HMH_K'))]
    _hmh_nonce = os.environ.pop('_HMH_N')
    _run(_hmh_cfg, key_box=_hmh_key_box, nonce_chain=_hmh_nonce, is_child=True)
else:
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


_ISOLATED_COPY_PRUNE = frozenset({
    ".git", ".henke", "__pycache__", ".pytest_cache",
    ".mypy_cache", ".ruff_cache", "build", "dist",
    ".tox", ".venv", "venv", "node_modules",
})


def _isolated_ignore(directory: str, names: list[str]) -> set[str]:
    from henke.winpath import is_reparse_path

    base = Path(directory)
    return {
        n for n in names
        if n in _ISOLATED_COPY_PRUNE
        or n.endswith((".pyc", ".pyo"))
        or n.startswith(".coverage")
        or is_reparse_path(base / n)
    }


_HENKE_STATIC_CONFIGS = (
    "CONFIG.json", "POLICY.json", "PROJECT.json", "fence.json",
    "MAPA.md", "DECISOES.md", "DIARIO.md", "TEMPLATE.md", "ratchet-baseline.tsv",
)


def _copy_henke_static_configs(src_root: Path, dst_root: Path) -> None:
    """Preserva configs estáticas de `.henke/` no estágio isolado sem copiar estado runtime."""
    from henke.winpath import is_reparse_path

    src_henke = src_root / ".henke"
    if is_reparse_path(src_henke) or not src_henke.is_dir():
        return
    dst_henke = dst_root / ".henke"
    for name in _HENKE_STATIC_CONFIGS:
        cand = src_henke / name
        if not is_reparse_path(cand) and cand.is_file():
            dst_henke.mkdir(exist_ok=True)
            shutil.copy2(cand, dst_henke / name)


def _copy_workspace_isolated(src_root: Path, dst_root: Path) -> None:
    shutil.copytree(src_root, dst_root, ignore=_isolated_ignore)
    _copy_henke_static_configs(src_root, dst_root)


def _rewrite_abs_path(raw: str, src_root: Path, dst_root: Path) -> str:
    try:
        cand = Path(raw)
        if not cand.is_absolute():
            return raw
        rel = cand.resolve().relative_to(src_root)
        return str(dst_root / rel)
    except (OSError, ValueError):
        return raw


def _rewrite_cmd_for_isolated(test_cmd: list[str], src_root: Path, dst_root: Path) -> list[str]:
    if not test_cmd:
        return []
    out = [test_cmd[0]]
    for tok in test_cmd[1:]:
        if "=" in tok and tok.startswith("-"):
            flag, val = tok.split("=", 1)
            out.append(f"{flag}={_rewrite_abs_path(val, src_root, dst_root)}")
        else:
            out.append(_rewrite_abs_path(tok, src_root, dst_root))
    return out


def _prepare_stage(stage: Path, target: Path, isolated_target: Path | None = None) -> tuple[Path, Path]:
    stage = Path(stage).resolve()
    target = Path(target).resolve()
    iso_str = str(Path(isolated_target).resolve()) if isolated_target is not None else ""
    finder_class = "_I" + secrets.token_hex(8)
    loader_class = "_L" + secrets.token_hex(8)
    mutant_path = stage / target.name
    is_pkg = target.stem == "__init__"
    pkg_dir = str(target.parent.resolve()) if is_pkg else ""
    mapping = {
        name: (str(mutant_path), str(target), is_pkg, pkg_dir, iso_str)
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
        if not letters or set(letters) - set("EsSIOBuqvP"):
            return None
        for letter in letters:
            flags[letter] = flags.get(letter, 0) + 1
        if flags.get("O", 0) > 2:
            return None
        index += 1
    return None


_HEX_LOWER = frozenset("0123456789abcdef")


def _derive_receipt_key(master_key: bytes, nonce_field: str) -> bytes | None:
    parts = nonce_field.split(":")
    if not parts or len(parts) > 8:
        return None
    eff_key = master_key
    for seg in parts:
        if len(seg) != 32 or not all(ch in _HEX_LOWER for ch in seg):
            return None
        eff_key = hashlib.blake2b(seg.encode("ascii"), key=eff_key, digest_size=32).digest()
    return eff_key


def _parse_receipt_line(line: str, master_key: bytes) -> tuple[dict, str]:
    fields = line.split("\t")
    if len(fields) == 2:
        encoded, signature = fields
        nonce_field = ""
        eff_key = master_key
    elif len(fields) == 3:
        encoded, signature, nonce_field = fields
        eff_key = _derive_receipt_key(master_key, nonce_field)
        if eff_key is None:
            raise ValueError("invalid child receipt nonce")
    else:
        raise ValueError("malformed execution receipt line")
    payload = bytes.fromhex(encoded)
    expected_mac = hashlib.blake2b(payload, key=eff_key, digest_size=32).hexdigest()
    if not secrets.compare_digest(signature, expected_mac):
        raise ValueError("unauthenticated execution receipt")
    rec = json.loads(payload)
    if not isinstance(rec, dict):
        raise ValueError("execution receipt must be an object")
    if nonce_field and rec.get("kind") == "complete":
        raise ValueError("child receipt cannot forge parent complete")
    return rec, nonce_field


def _bootstrap_zb64() -> str:
    return base64.b64encode(zlib.compress(_BOOTSTRAP_TEMPLATE.encode("utf-8"), 9)).decode("ascii")


def _optional_file_sha256(path: Path | None) -> str | None:
    if path is None:
        return None
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _read_proof(receipt: Path, key: bytes, target: Path, mutant_path: Path, expected_sha256: str) -> dict:
    parsed: list[tuple[dict, str]] = []
    try:
        for line in receipt.read_text(encoding="utf-8").splitlines():
            parsed.append(_parse_receipt_line(line, key))
    except (OSError, ValueError):
        parsed = []
    parent_complete = any(r.get("kind") == "complete" and not n for r, n in parsed)
    has_violation = any(r.get("kind") == "violation" for r, _n in parsed)
    child_completed = {n for r, n in parsed if r.get("kind") == "child_complete" and n}
    complete = parent_complete and not has_violation
    norm_orig = os.path.normcase(str(target))
    norm_mut = os.path.normcase(str(mutant_path))
    loads = [
        r for r, n in parsed
        if r.get("kind") == "load"
        and (not n or n in child_completed)
        and isinstance(r.get("module"), str) and r["module"]
        and os.path.normcase(str(r.get("original_path", ""))) == norm_orig
        and os.path.normcase(str(r.get("mutated_path", ""))) == norm_mut
        and r.get("sha256") == expected_sha256
    ]
    return {"complete": complete, "loads": loads}


def _attested_child_env(cwd: Path, pythonpath: Path | None = None) -> dict:
    env = {
        k: v for k, v in _git_env(cwd).items()
        if k.upper()[:9] != "COVERAGE_"
        and k.upper()[:9] != "COV_CORE_"
        and not k.upper().startswith("HENKE_COVERAGE_")
        and not k.upper().startswith("_HMH_")
    }
    if pythonpath is not None:
        env["PYTHONPATH"] = str(pythonpath)
    return env


def _run_attested_test(
    test_cmd: list[str],
    timeout_sec: float,
    cwd: Path,
    stage: Path,
    target: Path,
    source_path: Path,
    expected_sha256: str,
    hook: Path | None,
    *,
    isolated_root: Path | None = None,
    isolated_target: Path | None = None,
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
        "hook_sha256": _optional_file_sha256(hook),
        "stage": str(stage),
        "no_site": bool(invocation["flags"].get("S")),
        "isolated": bool(invocation["flags"].get("I")),
        "safe_path": bool(invocation["flags"].get("P")),
        "isolated_root": str(isolated_root.resolve()) if isolated_root is not None else None,
        "isolated_target": str(isolated_target.resolve()) if isolated_target is not None else None,
        "module_names": _import_module_names(target),
        "bootstrap_zb64": _bootstrap_zb64(),
        "depth": 0,
    }
    config_path = stage / "invocation.json"
    config_path.write_text(json.dumps(configuration), encoding="utf-8")
    boot_flags = ["-E", "-S"] + [
        "-" + letter * count
        for letter, count in invocation["flags"].items()
        if letter in "sIPOBuqv" and count > 0
    ]
    command = [sys.executable, *boot_flags, str(stage / "bootstrap.py"), str(config_path)]
    child_env = _attested_child_env(cwd, pythonpath=isolated_root)
    try:
        returncode, result = _run_test_cmd(command, timeout_sec, env=child_env, cwd=cwd)
        proof = _read_proof(receipt, key, target, source_path, expected_sha256)
        if returncode in (88, 89):
            proof["complete"] = False
        return returncode, result, proof
    finally:
        key_path.unlink(missing_ok=True)


def _rmtree_with_retry(path: Path) -> None:
    """Remove diretório temporário com backoff curto contra handles transitórios no Windows."""
    for delay in (0.05, 0.15, 0.35):
        if not path.exists():
            return
        try:
            shutil.rmtree(path)
            return
        except OSError:
            time.sleep(delay)
    shutil.rmtree(path, ignore_errors=True)


@contextmanager
def _isolated_stage_dir():
    """Aloca stage temporário isolado sem abortar a caça se o Windows retiver handle transitório no cleanup."""
    stage = Path(tempfile.mkdtemp(prefix="henke_mutant_"))
    try:
        yield stage
    finally:
        _rmtree_with_retry(stage)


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

    invocation = _python_invocation(test_cmd, run_cwd)
    if invocation is None:
        report["status"] = "runner_unverified"
        return report
    no_site = bool(invocation["flags"].get("S"))

    with _isolated_stage_dir() as td:
        stage = Path(td).resolve()
        isolated_root = stage / "workspace"
        _copy_workspace_isolated(run_cwd, isolated_root)
        exec_cmd = _rewrite_cmd_for_isolated(test_cmd, run_cwd, isolated_root)
        isolated_target = (isolated_root / t.relative_to(run_cwd)) if t.is_relative_to(run_cwd) else None
        active_iso = isolated_target if (isolated_target is not None and not no_site) else None
        mutant_path, _receipt = _prepare_stage(stage, t, isolated_target=active_iso)
        base_rc, base_res, base_proof = _run_attested_test(
            exec_cmd, timeout_sec, isolated_root, stage, t, t, original_sha256, None,
            isolated_root=isolated_root, isolated_target=active_iso,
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
            if active_iso is not None:
                active_iso.write_bytes(mutant_bytes)
            expected_sha256 = hashlib.sha256(mutant_bytes).hexdigest()
            rc, _res, proof = _run_attested_test(
                exec_cmd, timeout_sec, isolated_root, stage, t, mutant_path, expected_sha256, hook_path,
                isolated_root=isolated_root, isolated_target=active_iso,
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


def _is_tests_path(rel: str) -> bool:
    parts = [seg.lower() for seg in Path(rel.replace("\\", "/")).parts[:-1]]
    return "tests" in parts


def _auto_diff_targets(repo: Path, git_ref: str) -> list[tuple[Path, bool]] | None:
    """Arquivos .py de produto/evals do worktree diff vs `git_ref` + não-rastreados (exclui tests/)."""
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
        if _is_tests_path(rel):
            continue
        p = (repo / rel).resolve()
        if not p.is_file() or not _in_repo(p):
            continue
        seen.add(os.path.normcase(str(p)))
        out.append((p, False))
    for rel in others_list:
        if _is_tests_path(rel):
            continue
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
