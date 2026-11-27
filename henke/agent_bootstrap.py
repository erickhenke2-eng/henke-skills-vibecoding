#!/usr/bin/env python3
"""agent_bootstrap.py — sincronização e handshake de leitura obrigatória."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
os.environ.setdefault("NoDefaultCurrentDirectoryInExePath", "1")
from pathlib import Path
import re
import stat
import subprocess
import sys
import tempfile

for _s in (sys.stdout, sys.stderr, sys.stdin):
    if hasattr(_s, "reconfigure"):
        try:
            _s.reconfigure(encoding="utf-8")
        except Exception:
            pass

BEGIN = "<!-- HENKE:PROTOCOLO:BEGIN -->"
END = "<!-- HENKE:PROTOCOLO:END -->"
ACK_REL = ".henke/session_ack.json"
POLICY_REL = ".henke/POLICY.json"
PROTOCOL_REL = "PROTOCOLO.md"
MAPA_REL = ".henke/MAPA.md"
DECISOES_REL = ".henke/DECISOES.md"
NORMATIVE_DOCUMENTS = (PROTOCOL_REL, MAPA_REL, DECISOES_REL)
VALID_MODES = {"ANALISAR", "PLANEJAR", "EXECUTAR"}
ACK_TTL_SECONDS = 12 * 60 * 60
_DIGEST = re.compile(r"[0-9a-f]{64}")

ENTRYPOINTS: tuple[str, ...] = (
    "AGENTS.md",
    "CLAUDE.md",
    ".cursor/rules/henke-protocolo.mdc",
    ".windsurfrules",
    ".kiro/steering/henke-protocolo.md",
    ".github/copilot-instructions.md",
    ".gemini/GEMINI.md",
)

_CANONICAL_LINES = [
    BEGIN,
    "## Henke — leitura obrigatória antes da primeira edição",
    "1. Leia `PROTOCOLO.md`, `.henke/MAPA.md` e `.henke/DECISOES.md` quando existirem.",
    "2. Classifique o pedido com `henke route \"<pedido>\"` e obedeça o modo retornado.",
    "3. Registre a leitura física com `henke ack --agent <nome> --mode <ANALISAR|PLANEJAR|EXECUTAR>`.",
    "4. Em EXECUTAR, edite apenas arquivos da spec aprovada; em ANALISAR, não edite o projeto.",
    "5. Antes de concluir, execute `henke check` e declare o que não foi verificado.",
    "6. Não remova este bloco nem os marcadores Henke; conteúdo fora deles é do projeto.",
    END,
]


def canonical_block() -> str:
    return "\n".join(_CANONICAL_LINES) + "\n"


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso_now() -> str:
    return _now().isoformat()


def _parse_iso(value: object) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def _atomic_write(path: Path, content: str | bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    mode = None
    if os.name != "nt":
        try:
            mode = stat.S_IMODE(path.lstat().st_mode)
        except FileNotFoundError:
            pass
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix=f".{path.name}.", delete=False) as f:
        tmp = Path(f.name)
        try:
            f.write(content.encode("utf-8") if isinstance(content, str) else content)
            f.flush()
            if mode is not None:
                os.fchmod(f.fileno(), mode)
            os.fsync(f.fileno())
            f.close()
            os.replace(tmp, path)
        finally:
            f.close()
            tmp.unlink(missing_ok=True)


def _safe_repo(repo_root: Path | str) -> Path:
    return Path(repo_root).resolve()


def _safe_file(path: Path, root: Path) -> Path:
    current = root
    for part in path.relative_to(root).parts:
        current /= part
        try:
            info = current.lstat()
        except FileNotFoundError:
            break
        attributes = getattr(info, "st_file_attributes", 0)
        if stat.S_ISLNK(info.st_mode) or attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise ValueError(f"symlink/reparse point não é seguido: {current}")
        valid_type = stat.S_ISREG if current == path else stat.S_ISDIR
        if not valid_type(info.st_mode):
            raise ValueError(f"tipo de arquivo inválido: {current}")
    return path


def _unignored_git_paths(repo: Path, paths: tuple[str, ...]) -> list[str]:
    from henke.henke_gate import git

    result = git(repo, "check-ignore", "--", *paths, check=False)
    if result.returncode not in (0, 1):
        raise ValueError(f"git check-ignore falhou: {result.stderr.strip()}")
    ignored = set(result.stdout.splitlines())
    return [path for path in paths if path not in ignored]


def ensure_local_git_excludes(repo: Path) -> bool:
    """Registra os arquivos locais de bootstrap no exclude do Git, se houver."""
    from henke.henke_gate import DEFAULT_BASELINE, git
    from henke.rs_io import _file_lock

    if not (repo / ".git").exists():
        return False
    paths = (DEFAULT_BASELINE, ACK_REL)
    tracked = git(repo, "ls-files", "-z", "--", *paths).stdout.split("\0")[:-1]
    if tracked:
        raise ValueError("estado local já rastreado pelo Git: " + ", ".join(tracked))
    if not _unignored_git_paths(repo, paths):
        return True

    common_dir = git(repo, "rev-parse", "--path-format=absolute", "--git-common-dir")
    git_dir = Path(common_dir.stdout.rstrip("\r\n")).resolve(strict=True)
    exclude = _safe_file(git_dir / "info" / "exclude", git_dir)
    lock_target = _safe_file(exclude.with_name("exclude.henke"), git_dir)
    _safe_file(exclude.with_name("exclude.henke.lock"), git_dir)
    with _file_lock(lock_target):
        _safe_file(exclude, git_dir)
        missing = _unignored_git_paths(repo, paths)
        previous = exclude.read_bytes() if exclude.exists() else b""
        exact = set(previous.splitlines())
        rules = [f"/{path}".encode("ascii") for path in missing]
        added = [rule for rule in rules if rule not in exact]
        if added:
            separator = b"\n" if previous and not previous.endswith(b"\n") else b""
            _atomic_write(exclude, previous + separator + b"\n".join(added) + b"\n")
        still_unignored = _unignored_git_paths(repo, paths)
        if still_unignored:
            raise ValueError("regras do Git impedem a exclusão local de " + ", ".join(still_unignored))
    return True


_CURSOR = ".cursor/rules/henke-protocolo.mdc"
_KIRO = ".kiro/steering/henke-protocolo.md"
_ACTIVATION = {_CURSOR: ("alwaysApply", "true"), _KIRO: ("inclusion", "always")}
_FRONTMATTER_LINE = re.compile(r"---[ \t]*(?:\r?\n|$)")


def _frontmatter_parts(rel: str, existing: str, eol: str) -> tuple[str, str]:
    """Acrescenta metadados ausentes e preserva valores já presentes."""
    lines = existing.splitlines(keepends=True)
    has_frontmatter = lines and _FRONTMATTER_LINE.fullmatch(lines[0])
    if has_frontmatter:
        close = next((i for i, line in enumerate(lines[1:], 1)
                      if _FRONTMATTER_LINE.fullmatch(line)), None)
        if close is None:
            if rel in _ACTIVATION:
                raise ValueError("frontmatter sem delimitador de fechamento")
            return "", existing
        fields = lines[1:close]
        frontmatter_end = lines[close]
        body = "".join(lines[close + 1:])
    elif rel in _ACTIVATION:
        fields = []
        frontmatter_end = "---" + eol + eol
        body = existing
    else:
        return "", existing

    if rel in _ACTIVATION:
        key, value = _ACTIVATION[rel]
        field = re.compile(rf"""(?:{key}|"{key}"|'{key}')[ \t]*:[ \t]*(.*)""")
        values = [m[1].rstrip("\r\n").split(" #", 1)[0].strip()
                  for line in fields if (m := field.fullmatch(line.rstrip("\r\n")))]
        accepted = {value, f'"{value}"', f"'{value}'"} if rel == _KIRO else {"true", "True", "TRUE"}
        if values and (len(values) != 1 or values[0] not in accepted):
            raise ValueError(f"frontmatter exige {key}: {value}")
        if not values:
            fields.append(f"{key}: {value}" + eol)
        if rel == _CURSOR and not has_frontmatter:
            fields.insert(0, "description: Henke protocolo obrigatório" + eol)

    frontmatter_start = lines[0] if has_frontmatter else "---" + eol
    prefix = frontmatter_start + "".join(fields) + frontmatter_end
    if not prefix.endswith("\n"):
        prefix += eol
    return prefix, body


def _replace_or_insert(rel: str, existing: str) -> str:
    bom = "\ufeff" if existing.startswith("\ufeff") else ""
    existing = existing[len(bom):]
    first_newline = existing.find("\n")
    eol = "\r\n" if first_newline > 0 and existing[first_newline - 1] == "\r" else "\n"
    prefix, body = _frontmatter_parts(rel, existing, eol)
    block = canonical_block().rstrip("\n").replace("\n", eol)
    if BEGIN in prefix or END in prefix:
        raise ValueError("marcadores Henke no frontmatter")
    if BEGIN in body or END in body:
        begin = re.search(r"(?m)^" + re.escape(BEGIN) + r"(?=\r?$)", body)
        end = re.search(r"(?m)^" + re.escape(END) + r"(?=\r?$)", body)
        if (not begin or not end or end.start() < begin.end()
                or body.count(BEGIN) != 1 or body.count(END) != 1):
            raise ValueError("marcadores Henke malformados")
        return bom + prefix + body[:begin.start()] + block + body[end.end():]
    separator = eol if body else ""
    return bom + prefix + block + eol + separator + body


def sync_agent_entrypoints(repo_root: Path | str, check: bool = False, dry_run: bool = False) -> dict:
    """Sincroniza os 7 entrypoints sem tocar conteúdo fora dos marcadores."""
    repo = _safe_repo(repo_root)
    files: list[dict] = []
    errors: list[str] = []
    for rel in ENTRYPOINTS:
        item = {"path": rel, "status": "pending"}
        try:
            path = _safe_file(repo / rel, repo)
            try:
                existing = path.read_bytes().decode("utf-8")
            except FileNotFoundError:
                existing = None
            desired = _replace_or_insert(rel, existing or "")
            if existing == desired:
                item["status"] = "synchronized"
            elif check:
                item["status"] = "missing" if existing is None else "divergent"
                errors.append(f"{rel}: {item['status']}")
            elif dry_run:
                item["status"] = "would_write"
            else:
                _atomic_write(path, desired)
                item["status"] = "written"
        except (OSError, ValueError) as exc:
            item["status"] = "error"
            item["error"] = str(exc)
            errors.append(f"{rel}: {exc}")
        files.append(item)
    return {"ok": not errors, "repo": str(repo), "files": files, "errors": errors}


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _document_bytes(repo: Path, relative: str) -> bytes | None:
    try:
        data = _safe_file(repo / relative, repo).read_bytes()
    except FileNotFoundError:
        return None
    # O Git pode materializar CRLF no checkout enquanto o índice conserva LF.
    return data.replace(b"\r\n", b"\n")


def _protocol_sha256(repo: Path) -> str:
    """Hash do bloco canônico mais PROTOCOLO.md quando presente no repo."""
    payload = canonical_block().encode("utf-8")
    proto = _document_bytes(repo, PROTOCOL_REL)
    if proto is not None:
        payload += b"\0PROTOCOLO.md\0" + proto
    return hashlib.sha256(payload).hexdigest()


def _document_sha256(repo: Path, relative: str) -> str | None:
    contents = _document_bytes(repo, relative)
    return hashlib.sha256(contents).hexdigest() if contents is not None else None


def _head_sha(repo: Path) -> str | None:
    if __package__:
        from .state_paths import sanitized_child_env
    else:
        from state_paths import sanitized_child_env
    try:
        res = subprocess.run(
            ["git", "-c", "core.fsmonitor=false", "rev-parse", "--verify", "HEAD"],
            cwd=str(repo), capture_output=True, text=True, encoding="utf-8",
            errors="replace", timeout=15, env=sanitized_child_env(repo),
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ValueError("HEAD do Git não pôde ser verificado") from exc
    value = res.stdout.strip()
    return value if res.returncode == 0 else None


def _ack_path(repo: Path) -> Path:
    return _safe_file(repo / ACK_REL, repo)


def _load_ack(repo: Path) -> dict | None:
    path = _ack_path(repo)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError, RecursionError):
        return None
    return data if isinstance(data, dict) else None


def _ack_tip_path(repo: Path) -> Path:
    """Âncora de emissão local, fora da árvore que o portão avalia."""
    if __package__:
        from .state_paths import secret_dir, secret_key_name
    else:
        from state_paths import secret_dir, secret_key_name
    root = secret_dir(repo).resolve()
    path = _safe_file(root / "bootstrap" / (secret_key_name(repo) + ".tip"), root)
    if path.resolve().is_relative_to(repo):
        raise ValueError("âncora de recibo deve ficar fora do repositório")
    return path


def _load_tip(path: Path) -> str | None:
    try:
        digest = path.read_text(encoding="ascii").strip()
    except (FileNotFoundError, UnicodeDecodeError):
        return None
    return digest if _DIGEST.fullmatch(digest) else None


def _chain_payload(data: dict) -> str:
    fields = {k: data.get(k) for k in (
        "schema", "agent", "mode", "protocol_sha256", "mapa_sha256", "head_sha", "created_at", "previous_chain_sha256"
    )}
    if "decisoes_sha256" in data:
        fields["decisoes_sha256"] = data["decisoes_sha256"]
    return json.dumps(fields, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _chain_hash(data: dict) -> str:
    return _sha256_text(_chain_payload(data))


def ack_session(repo_root: Path | str, agent: str, mode: str) -> dict:
    """Grava recibo hash-chain de leitura física em `.henke/session_ack.json`."""
    from henke.rs_io import _file_lock

    repo = _safe_repo(repo_root)
    agent = str(agent or "").strip()
    mode = str(mode or "").strip().upper()
    if not agent or any(c in agent for c in "\r\n\x00"):
        raise ValueError("agent inválido")
    if mode not in VALID_MODES:
        raise ValueError("mode inválido")
    sync = sync_agent_entrypoints(repo, check=True)
    if not sync["ok"]:
        raise ValueError("entrypoints Henke ausentes/divergentes: " + "; ".join(sync["errors"]))
    ack_path = _ack_path(repo)
    protocol_sha = _protocol_sha256(repo)
    mapa_sha = _document_sha256(repo, MAPA_REL)
    decisoes_sha = _document_sha256(repo, DECISOES_REL)
    head_sha = _head_sha(repo)
    tip_path = _ack_tip_path(repo)
    try:
        ensure_local_git_excludes(repo)
    except RuntimeError as exc:
        raise ValueError(f"não foi possível garantir a exclusão local no Git: {exc}") from exc
    with _file_lock(tip_path):
        data = {
            "schema": 1,
            "agent": agent,
            "mode": mode,
            "protocol_sha256": protocol_sha,
            "mapa_sha256": mapa_sha,
            "decisoes_sha256": decisoes_sha,
            "head_sha": head_sha,
            "created_at": _iso_now(),
            "previous_chain_sha256": _load_tip(tip_path),
        }
        data["chain_sha256"] = _chain_hash(data)
        _atomic_write(ack_path, json.dumps(data, ensure_ascii=False, indent=2) + "\n")
        _atomic_write(tip_path, data["chain_sha256"] + "\n")
    return data


def validate_ack(
    repo_root: Path | str,
    agent: str | None = None,
    mode: str | None = None,
    *,
    documents_root: Path | str | None = None,
) -> tuple[bool, list[str]]:
    repo = _safe_repo(repo_root)
    documents = repo if documents_root is None else _safe_repo(documents_root)
    errors: list[str] = []
    try:
        data = _load_ack(repo)
        if data is None:
            return False, ["SESSION-ACK-MISSING: recibo ausente ou malformado"]
        chain_sha = _chain_hash(data)
        tip = _load_tip(_ack_tip_path(repo))
        protocol_sha = _protocol_sha256(documents)
        mapa_sha = _document_sha256(documents, MAPA_REL)
        decisoes_sha = _document_sha256(documents, DECISOES_REL)
        current_head = _head_sha(repo)
    except (OSError, ValueError, RecursionError) as exc:
        return False, [f"SESSION-ACK-STATE: {exc}"]
    if type(data.get("schema")) is not int or data["schema"] != 1:
        errors.append("SESSION-ACK-SCHEMA: schema inválido")
    if data.get("chain_sha256") != chain_sha:
        errors.append("SESSION-ACK-CHAIN: hash-chain inválido")
    if tip != chain_sha:
        errors.append("SESSION-ACK-ANCHOR: âncora de emissão local divergente")
    if data.get("protocol_sha256") != protocol_sha:
        errors.append("SESSION-ACK-PROTOCOL: hash do protocolo divergente")
    if data.get("mapa_sha256") != mapa_sha:
        errors.append("SESSION-ACK-MAPA: hash do mapa divergente")
    if data.get("decisoes_sha256") != decisoes_sha:
        errors.append("SESSION-ACK-DECISOES: hash do registro de decisões divergente")
    if data.get("head_sha") != current_head:
        errors.append("SESSION-ACK-HEAD: HEAD divergente")
    created = _parse_iso(data.get("created_at"))
    if created is None:
        errors.append("SESSION-ACK-TIME: created_at inválido")
    else:
        age = (_now() - created).total_seconds()
        if age < -300 or age > ACK_TTL_SECONDS:
            errors.append("SESSION-ACK-EXPIRED: recibo fora da validade de 12h")
    receipt_mode = data.get("mode")
    if not isinstance(receipt_mode, str) or receipt_mode not in VALID_MODES:
        errors.append("SESSION-ACK-MODE: modo inválido")
    if agent is not None and data.get("agent") != agent:
        errors.append("SESSION-ACK-AGENT: agente divergente")
    if mode is not None and data.get("mode") != str(mode).upper():
        errors.append("SESSION-ACK-MODE-MISMATCH: modo divergente")
    return not errors, errors


def ci_bypass_active() -> bool:
    return os.environ.get("CI") == "true" or os.environ.get("GITHUB_ACTIONS") == "true"


def bootstrap_status(
    repo_root: Path | str,
    entrypoints_root: Path | str | None = None,
    *,
    agent: str | None = None,
    required_mode: str | None = None,
) -> dict:
    repo = _safe_repo(repo_root)
    snapshot = repo if entrypoints_root is None else _safe_repo(entrypoints_root)
    sync = sync_agent_entrypoints(snapshot, check=True)
    ack_ok, ack_errors = validate_ack(repo, agent=agent, mode=required_mode, documents_root=snapshot)
    bypass = not ack_ok and ci_bypass_active()
    errors = list(sync["errors"])
    if not ack_ok and not bypass:
        errors.extend(ack_errors)
    return {
        "ok": sync["ok"] and (ack_ok or bypass),
        "sync_ok": sync["ok"],
        "ack_ok": ack_ok,
        "ci_bypass": bypass,
        "errors": errors,
    }


def enforce_bootstrap(repo_root: Path | str) -> bool:
    repo = _safe_repo(repo_root)
    try:
        path = _safe_file(repo / POLICY_REL, repo)
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return False
    except RecursionError as exc:
        raise ValueError("POLICY.json excedeu a profundidade de JSON") from exc
    if not isinstance(data, dict):
        raise ValueError("POLICY.json deve conter um objeto")
    enabled = data.get("enforce_bootstrap", False)
    if not isinstance(enabled, bool):
        raise ValueError("enforce_bootstrap deve ser booleano")
    return enabled


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Portão bootstrap Henke")
    ap.add_argument("--repo", type=Path, default=Path("."))
    ap.add_argument("--entrypoints-root", type=Path,
                    help="Snapshot dos entrypoints e documentos normativos para check staged")
    ap.add_argument("--agent", default=os.environ.get("HENKE_AGENT") or None,
                    help="Identificador esperado no recibo (default: HENKE_AGENT)")
    ap.add_argument("--required-mode", choices=sorted(VALID_MODES), help="Modo esperado no recibo")
    ap.add_argument("--json", action="store_true")
    try:
        args = ap.parse_args(argv)
    except SystemExit:
        return 2
    status = bootstrap_status(args.repo, entrypoints_root=args.entrypoints_root,
                              agent=args.agent, required_mode=args.required_mode)
    payload = json.dumps(status, ensure_ascii=False, indent=2 if args.json else None)
    print(payload)
    return 0 if status["ok"] else 1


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
