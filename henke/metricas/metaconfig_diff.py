#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""metaconfig_diff.py — Trava de metaconfiguração & anti-TOCTOU (spec: docs/designs/wave4-consenso-adversarial.md).

Portões auditam código-fonte, mas o pipeline real executa metaconfiguração:
`package.json.scripts` (pretest/test/posttest/prepack/postinstall), manifests de
dependências, lockfiles, `build.rs`, `conftest.py`, workflows e `.cargo/config`.
Mutar ou adicionar esses arquivos entre a auditoria e o publish executa código nunca auditado.

Auditoria em DUAS superfícies independentes — mutação em qualquer uma conta:
  - worktree: `git diff --name-status -z --no-renames <against>` + untracked (??)
  - index/staged: `git diff --cached --name-status -z --no-renames <against>`,
    com conteúdo lido via `git show :<path>` — pega mutação "staged-only"
    (ex.: postinstall malicioso commitado no índice com worktree limpo).

Regra: qualquer mutação em metaconfiguração exige aprovação humana explícita —
saída carrega `requires_human_auth: true`. Arquivo listado em `## 4. Escopo
Declarado` da spec fornecida via `--spec` conta como autorizado.

Exit codes:
  0  sem mutação não autorizada
  1  mutação não autorizada encontrada (requires_human_auth)
  2  erro de uso / ref inválida / repo ilegível
"""
from pathlib import Path
import os
os.environ.setdefault("NoDefaultCurrentDirectoryInExePath", "1")  # CWD-poisoning (banca v10 A2)
import argparse
import hashlib
import json
import re
import subprocess
import sys

try:
    import tomllib
except ImportError:  # pragma: no cover - py<3.11
    tomllib = None

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8")

_HERE = Path(__file__).resolve().parent
_SCRIPTS = _HERE.parent
_PKG_ROOT = _SCRIPTS.parent
for _p in reversed((str(_PKG_ROOT), str(_SCRIPTS), str(_HERE))):
    if _p in sys.path:
        sys.path.remove(_p)
    sys.path.insert(0, _p)

import spec_drift as _sd  # noqa: E402

_PKG_WATCHED_KEYS = (
    "scripts", "dependencies", "devDependencies", "peerDependencies",
    "optionalDependencies", "overrides", "resolutions", "publishConfig", "bin",
    # campos que trocam entry point/resolução do pacote (A1-banca)
    "workspaces", "main", "exports", "imports", "files", "type",
    # instalação condicionada / exec nativo (M5 banca v6)
    "gypfile", "os", "cpu", "libc", "engines", "config",
    # hook-runners de commit/install — executam comandos arbitrários (C4 v7)
    "husky", "lint-staged", "simple-git-hooks", "gitHooks", "nano-staged",
    "precommit-hook", "packageManager",
)
# Qualquer arquivo cujo diff inteiro é sensível (não há seção segura)
_WHOLE_FILE_SENSITIVE = (
    "build.rs", "conftest.py", ".cargo/config", ".cargo/config.toml",
    "package-lock.json", "pnpm-lock.yaml", "yarn.lock",
    "poetry.lock", "uv.lock", "Cargo.lock", ".npmrc", "Makefile",
)
_WHOLE_FILE_BASENAMES = {
    "build.rs", "conftest.py",
    "package-lock.json", "pnpm-lock.yaml", "yarn.lock",
    "poetry.lock", "uv.lock", "Cargo.lock",
    ".npmrc", "Makefile", ".gitlab-ci.yml",
    # install-time code exec / supply-chain (A1-banca)
    "setup.py", "setup.cfg", "MANIFEST.in",
    "go.mod", "go.sum", "Gemfile", "Gemfile.lock",
    "Dockerfile", "docker-compose.yml", "docker-compose.yaml",
    ".gitmodules", ".travis.yml", "tox.ini",
    "rust-toolchain", "rust-toolchain.toml",
    # task runners / hooks / CI fora de .github (M5 banca v6)
    ".envrc", "justfile", "Justfile", "justfile.toml",
    ".pre-commit-config.yaml", ".pre-commit-config.yml",
    "lefthook.yml", "lefthook.yaml", "mise.toml", ".mise.toml",
    "Jenkinsfile", "bitbucket-pipelines.yml", "azure-pipelines.yml",
    "Brewfile", "Earthfile", ".gitlab-ci.yml",
    # mutação invisível/exec via git: ignore esconde arquivos dos portões de
    # diff; attributes+diff=driver executa comando externo (F-02/F-10 adj.)
    ".gitignore", ".gitattributes", ".mailmap",
}
# requirements*.txt / Pipfile* / Dockerfile* — matching por padrão, não exato
_WHOLE_FILE_GLOBS = (
    "requirements*.txt", "Pipfile", "Pipfile.lock", "Dockerfile*",
    ".env", ".env.*",
)
# Composite actions do GitHub também executam código
_ACTION_FILE_RE = re.compile(r"(^|/|\\)\.github/actions/[^/\\]+/action\.ya?ml$", re.IGNORECASE)
_WORKFLOW_DIR_RE = re.compile(r"(^|/|\\)\.github/workflows/[^/\\]+\.ya?ml$", re.IGNORECASE)
# Outros CI dirs fora de .github (M5 banca v6)
_ALT_CI_RE = re.compile(r"(^|/|\\)\.circleci/[^/\\]+\.ya?ml$|(^|/|\\)\.husky/[^/\\]+$", re.IGNORECASE)
# Arquivos de custódia do próprio Henke — adulterá-los é metaconfig também
# (defesa em profundidade: o spec_drift os veria como touched, mas só se a
# spec existir e a âncora não tiver sido movida).
_HENKE_CUSTODY = frozenset({
    ".henke/POLICY.json", ".henke/PROJECT.json", ".henke/fence.json",
    ".henke/ratchet-baseline.tsv", ".henke/gate-baseline.json",
    ".henke/coverage-ledger.json",
    # banca-v18 (rev C-N): adulterar a evidência de auditoria é metaconfig.
    # `exec_log.jsonl`/`events.jsonl` ficam de fora de propósito — já têm
    # âncora/verificação própria (hash-chain em audit_ledger.verify_exec_log
    # e event_store), e listá-los aqui duplicaria autoridade.
    ".henke/LEDGER.json", ".henke/CONFIG.json",
})


def _strip_dot_prefix(rel: str) -> str:
    """Remove prefixo './' apenas — NUNCA lstrip('./'): isso comeria o ponto de
    '.github/workflows/x.yml' → 'github/...' e toda metaconfig-dotfile sumia do
    diff (C1-banca: CI adulterado invisível)."""
    n = rel.replace("\\", "/")
    while n.startswith("./"):
        n = n[2:]
    return n


def _is_protected(rel: str) -> str | None:
    """Classifica o path relativo; retorna o tipo de inspeção ou None."""
    import fnmatch
    rel_n = _strip_dot_prefix(rel)
    base = rel_n.rsplit("/", 1)[-1]
    # Case-fold: em FS case-insensitive (Windows/macOS), 'Package.json' ou
    # '.GITHUB/workflows/x.yml' SÃO os arquivos protegidos de verdade —
    # comparação exata os deixava invisíveis (banca v7 — C3). Direção
    # conservadora: flag extra em FS sensível a caso é falso-vermelho, não
    # falso-verde.
    base_l = base.lower()
    rel_l = rel_n.lower()
    if base_l == "package.json":
        return "package_json"
    if base_l in ("pyproject.toml", "cargo.toml"):
        return "toml"
    # BANCA-SEC: exec-on-install/run fora do radar — devcontainer
    # postCreateCommand, task runners e manifests alternativos.
    if base_l in ("devcontainer.json", "taskfile.yml", "taskfile.yaml",
                  "nx.json", "turbo.json", "composer.json", "makefile"):
        return "whole_file"
    if rel_l.endswith(".vscode/tasks.json") or rel_l.endswith(".vscode/launch.json"):
        return "whole_file"
    if (
        rel_l in {s.lower() for s in _WHOLE_FILE_SENSITIVE}
        or rel_l in {s.lower() for s in _HENKE_CUSTODY}
        or base_l in {s.lower() for s in _WHOLE_FILE_BASENAMES}
    ):
        return "whole_file"
    if any(fnmatch.fnmatchcase(base_l, pat.lower()) or fnmatch.fnmatchcase(rel_l, pat.lower())
           for pat in _WHOLE_FILE_GLOBS):
        return "whole_file"
    if (_WORKFLOW_DIR_RE.search(rel_n) or _ACTION_FILE_RE.search(rel_n)
            or _ALT_CI_RE.search(rel_n)):
        return "whole_file"
    return None


_is_metaconfig = _is_protected


# Diretórios de dependências/cache: `ls-files --ignored` os varre por
# inteiro e um package.json/.gitignore dentro deles não é metaconfig do
# projeto — reprovava 100% dos repos Node/Python reais (banca).
_IGNORED_PRUNE_DIRS = frozenset({
    "node_modules", ".venv", "venv", ".pytest_cache", ".mypy_cache",
    ".ruff_cache", ".tox", "target", "__pycache__",
})


def _git(repo: Path, *args) -> subprocess.CompletedProcess:
    # Env sanitizado canônico (state_paths): o strip-list local não cobria
    # PATH com entradas dentro do repo nem npm_config_* minúsculo — um shim
    # `git`/`npm` plantado resolvia binário hostil (banca).
    try:
        from henke.state_paths import sanitized_child_env
    except ImportError:
        from state_paths import sanitized_child_env  # type: ignore[no-redef]
    # BANCA-SEC: .gitattributes hostil + filter.*.clean=<cmd> executava no
    # status/diff do próprio portão. Neutraliza driver lfs (o comum) e o
    # attr-file global; drivers custom em .git/config seguem needs_validation.
    try:
        return subprocess.run(
            ["git", "-c", "core.quotePath=false",
             "-c", "core.fsmonitor=false", "-c", "diff.external=",
             "-c", f"core.attributesFile={os.devnull}",
             "-c", "filter.lfs.clean=", "-c", "filter.lfs.smudge=",
             "-c", "filter.lfs.process=", "-c", "filter.lfs.required=false",
             *args],
            cwd=str(repo), capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=30,
            env=sanitized_child_env(repo),
        )
    except subprocess.TimeoutExpired:
        # BANCA-SEC: timeout vazava como traceback exit 1 (código de veredito
        # vermelho) — indeterminado é exit 2 como o resto do portão.
        print("ERRO: git excedeu 30s — indeterminado.", file=sys.stderr)
        raise SystemExit(2)


def _parse_name_status_z(raw: str) -> list[tuple[str, str]]:
    """Parse de `git diff --name-status -z --no-renames`: registros `STATUS\\0PATH\\0`.
    Com -z os paths NÃO vêm quoted; --no-renames elimina registros R/C (que viram pares)."""
    out: list[tuple[str, str]] = []
    toks = raw.split("\0")
    i = 0
    while i + 1 < len(toks):
        status = toks[i].strip()
        path = toks[i + 1].strip().replace("\\", "/")
        i += 2
        if status and path:
            out.append((status, path))
    return out


def _changed_protected_files(repo: Path, against: str) -> tuple[list[tuple[str, str, str, str]] | None, str | None]:
    """Retorna [(status, rel, kind, surface)] para arquivos protegidos alterados.

    `surface` é "worktree" (diff worktree vs ref + untracked ??) ou "staged"
    (`git diff --cached` — conteúdo do índice via `git show :<rel>`). As duas
    superfícies são auditadas separadamente: mutação em qualquer uma conta.
    Retorna (None, erro) se algum diff falhar."""
    res = _git(repo, "diff", "--name-status", "-z", "--no-renames", against, "--")
    if res.returncode != 0:
        return None, res.stderr.strip() or "git diff falhou"
    entries_worktree = _parse_name_status_z(res.stdout)

    res_cached = _git(repo, "diff", "--cached", "--name-status", "-z", "--no-renames", against, "--")
    if res_cached.returncode != 0:
        return None, res_cached.stderr.strip() or "git diff --cached falhou"
    entries_staged = _parse_name_status_z(res_cached.stdout)

    changed: list[tuple[str, str, str, str]] = []
    seen: set[tuple[str, str]] = set()
    for surface, entries in (("worktree", entries_worktree), ("staged", entries_staged)):
        for status, rel in entries:
            kind = _is_protected(rel)
            if not kind:
                continue
            key = (surface, rel)
            if key in seen:
                continue
            seen.add(key)
            changed.append((status, rel, kind, surface))

    # Captura arquivos untracked (??) como adições ('A') na superfície worktree
    res_untracked = _git(repo, "ls-files", "--others", "--exclude-standard", "-z")
    if res_untracked.returncode != 0:
        return None, f"git ls-files --others falhou: {res_untracked.stderr.strip()}"
    if res_untracked.returncode == 0:
        for rel in res_untracked.stdout.split("\0"):
            rel = rel.strip().replace("\\", "/")
            if not rel or ("worktree", rel) in seen:
                continue
            kind = _is_protected(rel)
            if kind:
                changed.append(("A", rel, kind, "worktree"))
                seen.add(("worktree", rel))

    # Arquivos IGNORADOS (.gitignore) também são superfície: um payload em path
    # ignorado (.env.local, dist/, .envrc) é invisível ao diff normal — vetor
    # supply-chain direto (M3 banca v6). Filtramos aos nomes protegidos.
    res_ignored = _git(repo, "ls-files", "--others", "--ignored", "--exclude-standard", "-z")
    if res_ignored.returncode != 0:
        return None, f"git ls-files --ignored falhou: {res_ignored.stderr.strip()}"
    if res_ignored.returncode == 0:
        for rel in res_ignored.stdout.split("\0"):
            rel = rel.strip().replace("\\", "/")
            if not rel or ("worktree", rel) in seen:
                continue
            if any(seg.lower() in _IGNORED_PRUNE_DIRS for seg in rel.split("/")):
                continue
            kind = _is_protected(rel)
            if kind:
                changed.append(("A", rel, kind, "worktree"))
                seen.add(("worktree", rel))

    return changed, None


def _blob(repo: Path, against: str, rel: str) -> str | None:
    res = _git(repo, "show", f"{against}:{rel}")
    return res.stdout if res.returncode == 0 else None


def _blob_index(repo: Path, rel: str) -> str | None:
    """Conteúdo do arquivo NO INDEX (staged): `git show :<rel>`."""
    res = _git(repo, "show", f":{rel}")
    return res.stdout if res.returncode == 0 else None


def _diff_pkg_keys(old_text: str | None, new_text: str | None) -> list[str]:
    """Diff semântico das seções vigiadas de package.json; textual se não parsear."""
    try:
        old = json.loads(old_text) if old_text else {}
        new = json.loads(new_text) if new_text else {}
    except json.JSONDecodeError:
        return ["package.json não parseável — diff textual conta como mutação"]
    diffs = []
    for key in _PKG_WATCHED_KEYS:
        ov, nv = old.get(key), new.get(key)
        if ov == nv:
            continue
        if isinstance(ov, dict) and isinstance(nv, dict):
            for sub in sorted(set(ov) | set(nv)):
                if ov.get(sub) != nv.get(sub):
                    diffs.append(f"package.json:{key}.{sub}")
        else:
            diffs.append(f"package.json:{key}")
    return diffs


def _strip_toml_comments_py310(text: str) -> str:
    """Normaliza comentários `#` e linhas em branco fora de strings TOML para Python < 3.11."""
    out_lines: list[str] = []
    in_multiline: str | None = None
    for raw_line in text.replace("\r\n", "\n").splitlines():
        buf: list[str] = []
        i = 0
        n = len(raw_line)
        in_quote: str | None = None
        while i < n:
            if in_multiline is not None:
                if raw_line.startswith(in_multiline, i):
                    buf.append(in_multiline)
                    i += 3
                    in_multiline = None
                else:
                    buf.append(raw_line[i])
                    i += 1
                continue
            if in_quote is None and raw_line.startswith(('"""', "'''"), i):
                in_multiline = raw_line[i:i + 3]
                buf.append(in_multiline)
                i += 3
                continue
            ch = raw_line[i]
            if in_quote is not None:
                buf.append(ch)
                if ch == "\\" and in_quote == '"' and i + 1 < n:
                    buf.append(raw_line[i + 1])
                    i += 2
                    continue
                if ch == in_quote:
                    in_quote = None
                i += 1
                continue
            if ch in ('"', "'"):
                in_quote = ch
                buf.append(ch)
                i += 1
                continue
            if ch == "#":
                break
            buf.append(ch)
            i += 1
        cleaned = "".join(buf).strip()
        if cleaned:
            out_lines.append(cleaned)
    return "\n".join(out_lines)


def _toml_sections(text: str) -> dict:
    if tomllib is None:
        # py<3.11 sem tomllib: normaliza comentários e linhas vazias para que
        # edições puramente de comentário não acusem falso-vermelho, mantendo
        # qualquer diferença semântica/textual real como mutação (fail-closed).
        norm = _strip_toml_comments_py310(text)
        if not norm:
            return {}
        sections: dict[str, list[str]] = {}
        cur = "_root"
        for ln in norm.splitlines():
            m = re.match(r"^\[+([^\[\]]+)\]+$", ln)
            if m:
                cur = m.group(1).strip().split(".")[0]
                sections.setdefault(cur, [])
            else:
                sections.setdefault(cur, []).append(ln)
        return {k: "\n".join(v) for k, v in sections.items()}
    try:
        return tomllib.loads(text)
    except Exception:
        return {"_unparsed": text}


_TOML_WATCH = ("dependencies", "dev-dependencies", "build-dependencies",
               "build-system", "project", "tool",
               # Cargo.toml supply-chain: [patch] redireciona deps para fonte
               # arbitrária; [source]/[replace] trocam o registry inteiro (A2).
               "patch", "source", "replace", "target", "package",
               "features", "workspace",
               # PEP 735: onde uv/pdm colocam dev-deps hoje (M5 banca v6)
               "dependency-groups")


def _diff_toml(old_text: str | None, new_text: str | None) -> list[str]:
    old = _toml_sections(old_text or "")
    new = _toml_sections(new_text or "")
    if "_unparsed" in old or "_unparsed" in new:
        return ["toml não parseável — diff textual conta como mutação"]
    diffs = []

    def walk(o, n, path):
        if o == n:
            return
        if isinstance(o, dict) and isinstance(n, dict):
            for k in sorted(set(o) | set(n)):
                walk(o.get(k), n.get(k), f"{path}.{k}" if path else k)
        else:
            diffs.append(path)

    for top in _TOML_WATCH:
        if old.get(top) is not None or new.get(top) is not None:
            walk(old.get(top), new.get(top), top)
    return diffs


def _spec_declared(spec: Path | None) -> set[str]:
    if spec is None or not spec.is_file():
        return set()
    try:
        return {p.replace("\\", "/") for p in _sd.parse_declared_scope(spec)}
    except Exception:
        return set()


def _run_snapshot(repo, against, spec_p, expected_hash, run_id):
    if not run_id:
        return {}
    else:
        from henke.rs_custody import load_anchor_sidecar
        anchor = load_anchor_sidecar(run_id, repo_root=repo)
        resolved = _git(repo, "rev-parse", "--verify", f"{against}^{{commit}}")
        if (not isinstance(anchor, dict) or resolved.returncode != 0
                or anchor.get("head_start") != resolved.stdout.strip()
                or not isinstance(anchor.get("fields"), dict)
                or not isinstance(anchor["fields"].get("ignored_start_hashes"), dict)):
            raise RuntimeError("âncora da run ausente ou incompatível")
        if anchor.get("spec_path"):
            bound = (repo / anchor["spec_path"]).resolve()
            if spec_p is None or spec_p.resolve() != bound or not expected_hash or expected_hash != anchor.get("spec_sha256"):
                raise RuntimeError("spec ou hash diverge da âncora da run")
        elif spec_p is not None:
            raise RuntimeError("run não possui spec ancorada")
        return anchor["fields"]["ignored_start_hashes"]


def _bound_scope(spec_p, expected_hash):
    if expected_hash:
        if spec_p is None:
            raise RuntimeError("hash informado sem spec")
        try:
            spec_text = _sd._decode_spec(spec_p.read_bytes())
            if _sd._hash_spec_text(spec_text) != expected_hash:
                raise RuntimeError("hash da spec diverge da âncora")
            return set(_sd._parse_scope_text(spec_text))
        except (OSError, UnicodeDecodeError) as exc:
            raise RuntimeError(f"spec inacessível: {exc}") from exc
    else:
        return _spec_declared(spec_p)


def _ignored_inventory(repo, run_id, snapshot):
    ignored = _git(repo, "ls-files", "--others", "--ignored", "--exclude-standard", "-z") if run_id else None
    if ignored is not None and ignored.returncode != 0:
        raise RuntimeError("não foi possível enumerar arquivos ignorados")
    paths = set(ignored.stdout.split("\0")) if ignored is not None else set()
    removed = []
    for rel, prior in snapshot.items():
        if _is_protected(rel) and isinstance(prior, dict) and prior.get("sha256") and rel not in paths:
            removed.append(f"[worktree:D] {rel}: metaconfig ignorado removido ou deixou de ser ignorado (METACONFIG-MUTATION)")
    return paths, removed


def _unchanged_ignored(repo, rel, snapshot):
    from henke.winpath import is_reparse_path

    prior = snapshot.get(rel)
    target = repo / rel
    try:
        parents = [target, *(repo / p for p in target.relative_to(repo).parents)]
        safe = all(not is_reparse_path(p) for p in parents)
        data = target.read_bytes() if safe and target.is_file() else None
        return (data is not None and isinstance(prior, dict)
                and len(data) == prior.get("size")
                and hashlib.sha256(data).hexdigest() == prior.get("sha256"))
    except (OSError, ValueError):
        return False


def _ignored_entry_unchanged(repo, status, surface, rel, ignored_paths, snapshot):
    return (surface == "worktree" and status == "A" and rel in ignored_paths
            and _unchanged_ignored(repo, rel, snapshot))


_CANONICAL_LEDGER_KEYS = frozenset({
    "cmd", "args", "cwd", "shell", "executavel_resolvido", "argv_resolvido",
    "snapshot", "exit", "testes_descobertos", "testes_passados",
    "stdout_sha256", "entry_hash",
})
_HEX64_RE = re.compile(r"^[0-9a-fA-F]{64}$")


def _safe_regular_repo_file(repo: Path, target: Path) -> bool:
    from henke.winpath import is_reparse_path

    try:
        parents = [target, *(repo / p for p in target.relative_to(repo).parents)]
        return all(not is_reparse_path(p) for p in parents) and target.is_file()
    except (OSError, ValueError):
        return False


_OPTIONAL_LEDGER_KEYS = frozenset({"code_snapshot_sha256"})


def _valid_optional_ledger_fields(entry: dict) -> bool:
    if "code_snapshot_sha256" not in entry:
        return True
    cs = entry["code_snapshot_sha256"]
    return isinstance(cs, str) and bool(_HEX64_RE.fullmatch(cs))


def _canonical_ledger_entry_ok(entry: object) -> bool:
    if not isinstance(entry, dict):
        return False
    keys = set(entry.keys())
    if not (_CANONICAL_LEDGER_KEYS <= keys <= (_CANONICAL_LEDGER_KEYS | _OPTIONAL_LEDGER_KEYS)):
        return False
    cmd = entry["cmd"]
    ehash = entry["entry_hash"]
    sha = entry["stdout_sha256"]
    return (isinstance(cmd, str) and bool(cmd.strip()) and entry["shell"] is False
            and isinstance(ehash, str) and bool(_HEX64_RE.fullmatch(ehash))
            and isinstance(sha, str) and bool(_HEX64_RE.fullmatch(sha))
            and _valid_optional_ledger_fields(entry))


def _ledger_covers_exec_log(entries: list[dict], exec_log_path: Path, audit_ledger) -> bool:
    try:
        latest: dict = {}
        for ln in exec_log_path.read_text(encoding="utf-8").splitlines():
            if not ln.strip():
                continue
            rec = json.loads(ln)
            if not isinstance(rec, dict) or rec.get("gate"):
                continue
            if not audit_ledger.is_test_cmd(audit_ledger._full_command_str(rec)):
                continue
            key = audit_ledger._record_canon_key(rec)
            if int(rec.get("testes_descobertos", 0)) > 0 or int(rec.get("exit", 0)) != 0 or key in latest:
                latest.pop(key, None)
                latest[key] = rec
        expected_hashes = [rec.get("entry_hash") for rec in latest.values()]
        actual_hashes = [e["entry_hash"] for e in entries]
        if len(entries) != len(latest) or len(set(actual_hashes)) != len(actual_hashes):
            return False
        return actual_hashes == expected_hashes
    except (OSError, ValueError, TypeError, json.JSONDecodeError):
        return False


def _is_canonical_runtime_ledger(repo: Path, status: str, surface: str) -> bool:
    """Tolera .henke/LEDGER.json no worktree só com vínculo íntegro ao exec_log."""
    if surface != "worktree" or status.startswith("D"):
        return False
    ledger_path = repo / ".henke" / "LEDGER.json"
    exec_log_path = repo / ".henke" / "exec_log.jsonl"
    if not (_safe_regular_repo_file(repo, ledger_path)
            and _safe_regular_repo_file(repo, exec_log_path)):
        return False
    try:
        entries = json.loads(ledger_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return False
    if not isinstance(entries, list) or not entries or not all(_canonical_ledger_entry_ok(e) for e in entries):
        return False
    try:
        from henke import audit_ledger
    except ImportError:
        import audit_ledger  # type: ignore[no-redef]
    if audit_ledger.verify_exec_log(entries, exec_log_path, repo_root=repo, state_root=repo / ".henke"):
        return False
    return _ledger_covers_exec_log(entries, exec_log_path, audit_ledger)


def check_metaconfig(repo: Path | str, against: str, spec: Path | str | None = None,
                     expected_hash: str | None = None, run_id: str | None = None) -> tuple[list[str], bool]:
    """Audita staged e worktree separadamente; retorna mutações e autorização."""
    repo = Path(repo)
    spec_p = Path(spec) if spec else None
    snapshot = _run_snapshot(repo, against, spec_p, expected_hash, run_id)
    declared = _bound_scope(spec_p, expected_hash)
    declared_list = list(declared)

    changed, err = _changed_protected_files(repo, against)
    if changed is None:
        raise RuntimeError(f"metaconfig_diff: não foi possível diff contra '{against}': {err}")

    ignored_paths, mutations = _ignored_inventory(repo, run_id, snapshot)
    invalid_baseline = False
    try:
        baseline = _sd.read_gate_baseline(repo)
    except ValueError as exc:
        baseline = None
        invalid_baseline = True
        mutations.append(f"{exc} (METACONFIG-MUTATION)")
    for status, rel, kind, surface in changed:
        rel_n = rel.replace("\\", "/")
        if rel_n == _sd.GATE_BASELINE_REL:
            if invalid_baseline or (baseline and surface == "worktree" and status == "A"):
                continue
        elif rel_n.lower() == ".henke/ledger.json" and _is_canonical_runtime_ledger(repo, status, surface):
            continue
        elif rel_n in declared or (declared_list and _sd.is_path_in_scope(rel_n, declared_list)):
            continue
        if _ignored_entry_unchanged(repo, status, surface, rel_n, ignored_paths, snapshot):
            continue
        if status.startswith("A"):
            mutations.append(f"[{surface}:A] {rel_n}: metaconfig alterado sem autorização na spec (METACONFIG-MUTATION)")
            continue
        if status.startswith("D"):
            mutations.append(f"[{surface}:D] {rel_n}: metaconfig removido sem autorização na spec (METACONFIG-MUTATION)")
            continue
        if surface == "staged":
            new_text = _blob_index(repo, rel_n)
        else:
            work = repo / rel
            new_text = work.read_text(encoding="utf-8", errors="replace") if work.is_file() else None
        old_text = _blob(repo, against, rel_n)
        if kind == "package_json":
            details = _diff_pkg_keys(old_text, new_text)
        elif kind == "toml":
            details = _diff_toml(old_text, new_text)
        else:
            details = ["metaconfig alterado sem autorização na spec"]
        for d in details:
            mutations.append(f"METACONFIG-MUTATION [{surface}:{status}] {rel_n}: {d}")
    return mutations, bool(mutations)


def main() -> int:
    ap = argparse.ArgumentParser(description="Trava de metaconfiguração anti-TOCTOU (diff semântico, staged+worktree).")
    ap.add_argument("--repo", type=str, required=True)
    ap.add_argument("--against", type=str, required=True, help="ref git de comparação (ex.: HEAD, main)")
    ap.add_argument("--spec", type=str, default=None, help="spec cujo '## 4. Escopo Declarado' autoriza arquivos")
    ap.add_argument("--expected-hash", default=None, help="hash da spec vinculada à run")
    ap.add_argument("--run-id", default=None, help="run cuja âncora local vincula spec e arquivos ignorados")
    ap.add_argument("--json", action="store_true")
    try:
        args = ap.parse_args()
    except SystemExit:
        # --help sai 0 no argparse — um portão sem veredito nunca é verde.
        sys.exit(2)

    repo = Path(args.repo)
    # `--against` vai ao argv do git: valor começando com '-' vira opção
    # (--output= / --ext-diff → file write/exec). Fail-closed, mesma regra
    # do spec_drift — e a ref precisa resolver para um commit real.
    against = str(args.against or "").strip()
    if not against or against.startswith("-"):
        print("ERRO: --against inválido (não pode ser vazio nem começar com '-')", file=sys.stderr)
        return 2
    chk = _git(repo, "rev-parse", "--verify", f"{against}^{{commit}}")
    if chk.returncode != 0:
        print(f"ERRO: --against '{against}' não resolve para um commit", file=sys.stderr)
        return 2
    try:
        mutations, requires_auth = check_metaconfig(repo, against, args.spec, args.expected_hash, args.run_id)
    except RuntimeError as exc:
        print(f"ERRO: {exc}", file=sys.stderr)
        return 2

    payload = {
        "mutations": mutations,
        "requires_human_auth": requires_auth,
        "outcome": "failed" if mutations else "verified",
    }
    if args.json:
        print(json.dumps(payload, indent=2, ensure_ascii=False))
    else:
        for m in mutations:
            print(f"FAIL: {m}")
        print(json.dumps({"outcome": payload["outcome"], "requires_human_auth": requires_auth}))
    return 1 if mutations else 0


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
