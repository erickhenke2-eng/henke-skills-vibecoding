#!/usr/bin/env python3
"""Portão mecânico de custódia de baseline (PROTOCOLO v5.0, §5 e §10).

Uso:
  henke_gate.py baseline [--out CAMINHO]     — grava o baseline no início da tarefa
  henke_gate.py check [--baseline CAMINHO] [--scope GLOBO ...] [--allow-commit]

O baseline registra toplevel, branch, HEAD e todo arquivo sujo (index/worktree/
untracked) com hash de conteúdo. O check aprova (exit 0) quando a sujeira
pré-existente do usuário permanece intacta e toda mutação nova pertence ao
escopo declarado; bloqueia (exit 1) em mutação inexplicada, commit não
autorizado sobre o baseline, histórico reescrito ou worktree/branch violada.
"""
import os
os.environ.setdefault("NoDefaultCurrentDirectoryInExePath", "1")  # CWD-poisoning (banca v10 A2)
import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
from datetime import datetime, timezone

# R3-PT-06: sob `python -I` o dir do script não entra em sys.path (-P
# implícito) — garante a raiz da suíte para `henke.state_paths` resolver.
_PKG_ROOT = Path(__file__).resolve().parents[1]
if str(_PKG_ROOT) not in sys.path:
    sys.path.insert(0, str(_PKG_ROOT))

for _s in (sys.stdout, sys.stderr, sys.stdin):
    if hasattr(_s, "reconfigure"):
        try:
            _s.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

DEFAULT_BASELINE = ".henke/gate-baseline.json"


class InvalidBaseline(ValueError):
    """A baseline local perdeu a correspondência com o recibo de emissão."""


def _baseline_tip_path(repo):
    from henke.agent_bootstrap import _safe_file
    from henke.state_paths import secret_dir, secret_key_name

    root = secret_dir(repo).resolve()
    if root.is_relative_to(repo):
        raise ValueError("recibo de baseline deve ficar fora do repositório")
    return _safe_file(root / "baselines" / (secret_key_name(repo) + ".tip"), root)


def read_canonical_baseline(repo):
    """Autentica os mesmos bytes que serão interpretados pelos portões."""
    from henke.agent_bootstrap import _safe_file

    repo = Path(repo).resolve()
    try:
        path = _safe_file(repo / DEFAULT_BASELINE, repo)
        tip = _baseline_tip_path(repo)
        if not path.exists() and not tip.exists():
            return None
        if not path.is_file() or not tip.is_file():
            raise ValueError("baseline ou recibo ausente; revise a custódia antes de recapturar com 'baseline --force'")
        payload = path.read_bytes()
        if hashlib.sha256(payload).hexdigest() != tip.read_text(encoding="ascii").strip():
            raise ValueError("conteúdo diverge do recibo de emissão")
        data = json.loads(payload)
        if not isinstance(data, dict):
            raise ValueError("baseline deve conter um objeto JSON")
        return data
    except (OSError, ValueError) as exc:
        raise InvalidBaseline(f"GATE-BASELINE-INVALID: {DEFAULT_BASELINE}: {exc}") from exc

# A11 (banca v10): GIT_DIR/GIT_WORK_TREE/GIT_INDEX_FILE/GIT_CONFIG_* plantados
# no ambiente redirecionariam o git dos vereditos para outro repo/index.
# Delta-F11: strip-list mais fraca e SEM filtro de PATH — shim `git` no
# repo mintava o baseline/check. Delega para o helper canônico.
def _git_env(root) -> dict:
    try:
        from henke.state_paths import sanitized_child_env
    except ImportError:
        from state_paths import sanitized_child_env
    return sanitized_child_env(Path(root))


def git(cwd, *args, check=True):
    try:
        result = subprocess.run(
            ["git", "-C", str(cwd), "-c", "core.quotePath=false",
             "-c", "core.fsmonitor=false", "-c", "diff.external=", *args],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=30, env=_git_env(cwd),
        )
    except subprocess.TimeoutExpired as exc:
        # H4 (banca v15): timeout vestia exit 1 (veredito) — infra é erro.
        raise RuntimeError(f"git {' '.join(args)} timeout: {exc}") from exc
    if check and result.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} falhou: {result.stderr.strip()}")
    return result


def file_hash(path):
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        return None


def dirty_state(cwd):
    """Mapa relpath -> {status, hash} de tudo que difere do HEAD/index.

    `-z` emite paths verbatim separados por NUL — sem quoting C-style e sem
    quebrar em nomes com newline/aspas (parsing por linha é forjável)."""
    out = git(cwd, "status", "--porcelain=v1", "-z", "--untracked-files=all").stdout
    state = {}
    fields = out.split("\0")
    i = 0
    while i < len(fields):
        field = fields[i]
        i += 1
        if len(field) < 4 or not field.strip():
            continue
        status, rel = field[:2], field[3:]
        orig = None
        # rename/cópia com -z: "XY <novo>\0<orig>\0" — o path de origem
        # também é mutação (some do worktree/index): registrar os DOIS
        # lados; antes o orig era descartado e o delete ficava invisível.
        if ("R" in status or "C" in status) and i < len(fields):
            orig = fields[i]
            i += 1
        if not (rel.startswith(".agents/") or rel.startswith(".agents\\") or rel == ".agents"):
            state[rel] = {"status": status, "hash": file_hash(Path(cwd) / rel)}
        if orig and not (orig.startswith(".agents/") or orig.startswith(".agents\\") or orig == ".agents"):
            state[orig] = {"status": "D ", "hash": file_hash(Path(cwd) / orig)}
    return state


def get_staged_blobs(cwd):
    blobs = {}
    ls_out = git(cwd, "ls-files", "-s", "-z").stdout
    for entry in ls_out.split("\0"):
        meta, sep, path = entry.partition("\t")
        if not sep or not path:
            continue
        parts = meta.split()
        if len(parts) >= 3:
            blobs[path] = parts[1]
    return blobs


def _git_config_fingerprint(cwd):
    """sha256 do `git config --local --list` ordenado — captura core.hooksPath,
    remotes e aliases (superfícies de ataque invisíveis ao `git status`)."""
    res = git(cwd, "config", "--local", "--list", check=False)
    if res.returncode != 0:
        return None
    lines = sorted(l for l in res.stdout.splitlines() if l.strip())
    return hashlib.sha256("\n".join(lines).encode("utf-8")).hexdigest()


def _hooks_fingerprint(cwd):
    """{nome: sha256} dos arquivos no diretório de hooks efetivo.

    `git rev-parse --git-path hooks` já resolve core.hooksPath — cobre o caso
    de hooks fora de .git/hooks."""
    res = git(cwd, "rev-parse", "--git-path", "hooks", check=False)
    if res.returncode != 0:
        return None
    raw = res.stdout.strip()
    hooks_dir = Path(raw) if Path(raw).is_absolute() else (Path(cwd) / raw)
    if not hooks_dir.is_dir():
        return {}
    out = {}
    for p in sorted(hooks_dir.iterdir()):
        if p.is_file() and not p.name.endswith(".sample"):
            out[p.name] = file_hash(p)
    return out


def _ignored_fingerprint(cwd):
    """{count, sha256} dos arquivos ignorados — visibilidade do que o
    `git status` normal esconde (carga útil descartável via .gitignore)."""
    res = git(cwd, "ls-files", "--others", "--ignored", "--exclude-standard", "-z", check=False)
    if res.returncode != 0:
        return None
    paths = sorted(p for p in res.stdout.split("\0") if p.strip())
    return {
        "count": len(paths),
        "sha256": hashlib.sha256("\0".join(paths).encode("utf-8", "replace")).hexdigest(),
    }


def capture_baseline(cwd):
    top = git(cwd, "rev-parse", "--show-toplevel").stdout.strip()
    branch = git(cwd, "branch", "--show-current").stdout.strip()
    head = git(cwd, "rev-parse", "HEAD").stdout.strip()
    return {
        "version": 1,
        "captured_at": datetime.now(timezone.utc).isoformat(),
        "toplevel": top,
        "branch": branch,
        "head": head,
        "dirty": dirty_state(cwd),
        "staged": get_staged_blobs(cwd),
        "git_config_sha256": _git_config_fingerprint(cwd),
        "hooks": _hooks_fingerprint(cwd),
        "ignored": _ignored_fingerprint(cwd),
    }


def in_scope(rel, patterns):
    is_win = sys.platform.startswith("win")
    rel_norm = "/" + str(rel).replace("\\", "/").strip("/")
    cmp_rel = rel_norm.lower() if is_win else rel_norm
    # Glob ancorado à ESQUERDA (mesmo tradutor de spec_drift._scope_glob_re):
    # PurePosixPath.match casa por SUFIXO — '/evil/docs/x.md' autorizaria
    # contra escopo 'docs/*.md' (banca v7 — F-08).
    try:
        from henke.spec_drift import _scope_glob_re
    except ModuleNotFoundError:
        from spec_drift import _scope_glob_re
    for pattern in patterns:
        pat_norm = "/" + str(pattern).replace("\\", "/").strip("/")
        cmp_pat = pat_norm.lower() if is_win else pat_norm
        if pat_norm.endswith("/**"):
            parent = pat_norm[:-3]
            cmp_parent = parent.lower() if is_win else parent
            if cmp_rel == cmp_parent or cmp_rel.startswith(cmp_parent + "/"):
                return True
        try:
            if _scope_glob_re(cmp_pat.lstrip("/")).match(cmp_rel.lstrip("/")):
                return True
        except re.error:
            pass
        if pat_norm.endswith("/*"):
            parent = pat_norm[:-2]
            cmp_parent = parent.lower() if is_win else parent
            if cmp_rel.startswith(cmp_parent + "/") and "/" not in cmp_rel[len(cmp_parent) + 1:]:
                return True
    return False


_FORBIDDEN_WILDCARD_SCOPES = {"*", "**", "**/*", "./*", "./**", "/*", "/**"}


def check_baseline(baseline, cwd, scope, allow_commit):
    violations, warnings = [], []
    for pat in scope or []:
        if str(pat).strip() in _FORBIDDEN_WILDCARD_SCOPES:
            violations.append(f"WILDCARD-SCOPE-FORBIDDEN: escopo curinga proibido '{pat}'")
    top = git(cwd, "rev-parse", "--show-toplevel").stdout.strip()
    if Path(top).resolve() != Path(baseline["toplevel"]).resolve():
        violations.append(f"Worktree/toplevel diverge do baseline: '{top}' != '{baseline['toplevel']}'")
        return violations, warnings  # repo errado: demais checagens não fazem sentido

    branch = git(cwd, "branch", "--show-current").stdout.strip()
    if branch != baseline["branch"]:
        violations.append(f"Branch diverge do baseline: '{branch}' != '{baseline['branch']}'")

    head = git(cwd, "rev-parse", "HEAD").stdout.strip()
    baseline_file_rel = baseline.get("_self_rel")
    if head != baseline["head"]:
        if not allow_commit:
            violations.append(f"HEAD moveu de {baseline['head'][:8]} para {head[:8]} sem --allow-commit")
        elif git(cwd, "merge-base", "--is-ancestor", baseline["head"], "HEAD", check=False).returncode != 0:
            violations.append(f"Histórico reescrito: {baseline['head'][:8]} não é ancestral de HEAD")
        else:
            touched = [
                t for t in git(cwd, "diff", "--name-only", "-z", baseline["head"], "HEAD").stdout.split("\0")
                if t.strip()
            ]
            for rel in touched:
                if rel.startswith(".agents/") or rel.startswith(".agents\\") or rel == ".agents":
                    continue
                if rel != baseline_file_rel and not in_scope(rel, scope):
                    violations.append(f"Commit tocou arquivo fora do escopo declarado: {rel}")

    baseline_dirty = baseline.get("dirty", {})
    current_dirty = dirty_state(cwd)
    for rel, snap in baseline_dirty.items():
        if rel == baseline_file_rel:
            continue
        now = current_dirty.get(rel)
        if now is None:
            violations.append(f"Sujeira do usuário absorvida ou removida: {rel} estava '{snap['status']}' no baseline e sumiu do status")
        elif now["hash"] != snap["hash"]:
            if in_scope(rel, scope):
                violations.append(f"Arquivo sujo no baseline teve conteúdo sobrescrito: {rel} (sujeira preexistente do usuário não pode ser destruída)")
            else:
                violations.append(f"Arquivo fora do escopo teve conteúdo alterado: {rel}")

    # Verificar integridade do índice staged preexistente (G2)
    baseline_staged = baseline.get("staged", {})
    current_staged = get_staged_blobs(cwd)
    for path, old_blob in baseline_staged.items():
        if path == baseline_file_rel:
            continue
        new_blob = current_staged.get(path)
        if new_blob != old_blob:
            was_user_dirty = path in baseline_dirty
            # Staging de arquivo em escopo que estava limpo no baseline é o
            # fluxo normal (`git add` → check → commit): não exige --allow-commit,
            # que governa a movimentação do HEAD, não o index. Sujeira prévia
            # do usuário (staged ou unstaged em baseline_dirty) segue protegida.
            if in_scope(path, scope) and not was_user_dirty:
                continue
            violations.append(f"Índice Git (staged) do usuário foi alterado ou absorvido: {path}")

    for rel, now in current_dirty.items():
        if rel == baseline_file_rel:
            continue
        if rel.startswith(".agents/") or rel.startswith(".agents\\") or rel == ".agents":
            continue
        if rel not in baseline_dirty and not in_scope(rel, scope):
            violations.append(f"Mutação fora do escopo declarado: {rel} ('{now['status']}')")

    # Superfícies fora do `git status` (A4): config local redireciona hooks,
    # hooks executam código em qualquer git comando, ignorados escondem payload.
    base_cfg = baseline.get("git_config_sha256")
    if base_cfg is not None and _git_config_fingerprint(cwd) != base_cfg:
        violations.append("Config local do Git diverge do baseline (core.hooksPath/remotes/aliases podem ter sido alterados)")
    base_hooks = baseline.get("hooks")
    if base_hooks is not None and (_hooks_fingerprint(cwd) or {}) != base_hooks:
        violations.append("Hooks do Git adicionados/alterados/removidos desde o baseline — possível injeção de execução via git")
    base_ign = baseline.get("ignored")
    if base_ign:
        now_ign = _ignored_fingerprint(cwd)
        if now_ign and (now_ign["count"] != base_ign["count"] or now_ign["sha256"] != base_ign["sha256"]):
            warnings.append(f"Conjunto de arquivos ignorados mudou desde o baseline ({base_ign['count']} -> {now_ign['count']} arquivos)")
    # A10 (banca v9): assume-unchanged/skip-worktree deixa mutação invisível
    # ao status/diff — mesma trava do spec_drift (fail-closed).
    lv = git(cwd, "ls-files", "-v", "-z", check=False)
    if lv.returncode == 0:
        blind = sorted(
            e[2:] for e in lv.stdout.split("\0")
            if e[:1] and (e[:1].islower() or e[:1] == "S")
        )
        if blind:
            violations.append(
                "GIT-BLIND-FILES: assume-unchanged/skip-worktree deixa arquivos "
                "invisíveis ao status — " + ", ".join(blind[:10]))
    return violations, warnings


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    p_base = sub.add_parser("baseline", help="Grava o baseline de custódia no início da tarefa")
    p_base.add_argument("--out", type=Path, default=None)
    p_base.add_argument("--force", action="store_true", help="Sobrescreve baseline existente")
    p_check = sub.add_parser("check", help="Compara o estado atual contra o baseline e o escopo")
    p_check.add_argument("--repo", type=Path, default=Path("."), help="Raiz do repositório (default: .)")
    p_check.add_argument("--baseline", type=Path, default=None)
    p_check.add_argument("--spec", type=Path, default=None, help="Spec de referência para escopo declarado")
    p_check.add_argument("--scope", nargs="*", default=[], metavar="GLOBO",
                         help="Padrões de path permitidos (ex.: 'henke/*', 'tests/**', 'PROTOCOLO.md')")
    p_check.add_argument("--allow-commit", action="store_true",
                         help="Permite commits novos desde o baseline (descendentes, dentro do escopo)")
    try:
        args = parser.parse_args(argv)
    except SystemExit:
        # --help sai 0 no argparse — um portão sem veredito nunca é verde.
        sys.exit(2)

    cwd = Path(getattr(args, "repo", Path.cwd())).resolve()
    try:
        repo = Path(git(cwd, "rev-parse", "--show-toplevel").stdout.strip()).resolve()
        canonical_path = repo / DEFAULT_BASELINE
        if args.command == "baseline":
            from contextlib import nullcontext
            from henke.agent_bootstrap import _atomic_write, _safe_file
            from henke.rs_io import _file_lock

            out = args.out or canonical_path
            canonical = Path(os.path.abspath(out)) == canonical_path or out.resolve() == canonical_path
            tip = _baseline_tip_path(repo) if canonical else None
            if canonical:
                out = _safe_file(canonical_path, repo)
            with _file_lock(tip) if tip is not None else nullcontext():
                exists = out.exists() or (tip is not None and tip.exists())
                if exists and not args.force:
                    print(f"ERRO: Baseline ou recibo já existente em {out}. Use '--force' para recapturar.", file=sys.stderr)
                    return 1
                if exists:
                    print("AVISO: --force descarta a custódia anterior. Esta recaptura fica marcada no baseline.", file=sys.stderr)
                baseline = capture_baseline(cwd)
                if exists:
                    baseline["forced_recapture"] = True
                if out.resolve().is_relative_to(repo):
                    baseline["_self_rel"] = out.resolve().relative_to(repo).as_posix()
                content = json.dumps(baseline, indent=2, ensure_ascii=False) + "\n"
                if tip is not None:
                    _atomic_write(out, content)
                    _atomic_write(tip, hashlib.sha256(content.encode("utf-8")).hexdigest() + "\n")
                else:
                    out.parent.mkdir(parents=True, exist_ok=True)
                    out.write_text(content, encoding="utf-8")
            print(f"Baseline gravado em {out}: branch '{baseline['branch']}', HEAD {baseline['head'][:8]}, {len(baseline['dirty'])} arquivos sujos registrados.")
            return 0

        baseline_path = args.baseline or canonical_path
        if Path(os.path.abspath(baseline_path)) == canonical_path or baseline_path.resolve() == canonical_path:
            baseline = read_canonical_baseline(repo)
            if baseline is None:
                raise FileNotFoundError(f"baseline ausente: {canonical_path}")
        else:
            baseline = json.loads(baseline_path.read_text(encoding="utf-8"))
        # C1: o caminho do próprio baseline é derivado do arquivo real em disco,
        # nunca confiado ao campo _self_rel dentro do JSON (forjável pelo agente).
        try:
            baseline["_self_rel"] = baseline_path.resolve().relative_to(
                Path(baseline.get("toplevel", "")).resolve()
            ).as_posix()
        except (ValueError, TypeError):
            baseline["_self_rel"] = None
        scope = list(args.scope) if args.scope else []
        spec_path = getattr(args, "spec", None)
        if not scope and not spec_path:
            try:
                try:
                    from henke.spec_drift import discover_latest_spec
                except ModuleNotFoundError:
                    from spec_drift import discover_latest_spec
                spec_path = discover_latest_spec(cwd)
            except Exception:
                spec_path = None
        if spec_path and Path(spec_path).is_file():
            try:
                try:
                    from henke.spec_drift import parse_declared_scope
                except ModuleNotFoundError:
                    from spec_drift import parse_declared_scope
                for pat in parse_declared_scope(Path(spec_path)):
                    if pat not in scope:
                        scope.append(pat)
            except Exception:
                pass
        # F11 (banca v11): '.henke/**' inteiro era auto-escopado — driver
        # regravava fence/coverage/policy sem disparar fora-de-escopo.
        # Só o estado mutável da máquina é auto-escopado — mesma lista de
        # artefatos transitórios do spec_drift.ignored_exact (CONFIG.json é
        # o nome real — minúsculo nunca casava no Linux).
        for _hs in (".henke/runs/**", ".henke/evidence/**",
                    ".henke/exec_log.jsonl", ".henke/events.jsonl",
                    ".henke/LEDGER.json", ".henke/gate-baseline.json",
                    ".henke/BASELINE.json", ".henke/CONFIG.json",
                    ".henke/auto-writer.lock", ".henke-install.lock",
                    "docs/designs/TEMPLATE.md"):
            if _hs not in scope:
                scope.append(_hs)
        if ".agents/**" not in scope:
            scope.append(".agents/**")

        violations, warnings = check_baseline(baseline, cwd, scope, args.allow_commit)
        for warning in warnings:
            print(f"  [AVISO] {warning}")
        if violations:
            print("PORTÃO BLOQUEADO:")
            for violation in violations:
                print(f"  [VIOLAÇÃO] {violation}")
            return 1
        print("PORTÃO APROVADO: baseline do usuário preservado; mutações restritas ao escopo declarado.")
        return 0
    # F36 (banca v11): baseline malformado (KeyError/TypeError) escapava
    # como traceback exit 1 — crash veste código de veredito-vermelho.
    except InvalidBaseline as error:
        print(f"PORTÃO BLOQUEADO: {error}", file=sys.stderr)
        return 1
    except (OSError, ValueError, RuntimeError, KeyError, TypeError) as error:
        print(f"Portão falhou: {error}", file=sys.stderr)
        return 2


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
