"""state_paths.py — resolução do diretório de estado Henke (PROTOCOLO v5.0, Wave 7).

`HENKE_STATE_DIR`, quando definido como caminho absoluto, redireciona `.henke` para
auditoria e testes. Sem ele, o estado fica em `<repo>/.henke`. Um override relativo
é erro de uso explícito, nunca um redirecionamento silencioso para dentro do repo.
"""
from __future__ import annotations

import hashlib
import os
from pathlib import Path

from henke.winpath import is_reparse_path, resolve_filesystem_path


def _validated_override(env_name: str) -> Path | None:
    override = os.environ.get(env_name)
    if not override:
        return None
    raw = Path(override)
    if not raw.is_absolute() and not str(override).startswith("\\\\?\\"):
        raise ValueError(f"{env_name} deve ser absoluto")
    if is_reparse_path(raw):
        raise ValueError(f"{env_name} não pode ser symlink/junction: {override}")
    return resolve_filesystem_path(raw)


def state_dir(repo_root: Path) -> Path:
    override = _validated_override("HENKE_STATE_DIR")
    if override is not None:
        return override
    return resolve_filesystem_path(repo_root) / ".henke"


def secret_dir(repo_root: Path) -> Path:
    """Diretório de segredos FORA da árvore auditada (DS-5).

    A chave HMAC do gate cache / scan-manifest não pode morar em `.henke/`
    do próprio repo: um zip/tarball entregue com `.cache_secret` embutido
    assinaria manifestos com os achados zerados e o verificador aceitaria.
    O segredo vive no perfil do usuário, chaveado pelo repo auditado.

    `HENKE_SECRET_DIR` (absoluto) redireciona para testes/auditoria.
    """
    override = _validated_override("HENKE_SECRET_DIR")
    if override is not None:
        return override
    if os.name == "nt":
        base = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
    else:
        base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return resolve_filesystem_path(Path(base) / "henke" / "secrets")


def secret_key_name(repo_root: Path) -> str:
    """Nome de arquivo estável por repo — repos distintos nunca compartilham chave."""
    canon = os.path.normcase(str(resolve_filesystem_path(repo_root)))
    digest = hashlib.sha256(canon.encode("utf-8")).hexdigest()
    return f"{digest[:24]}.key"


def cache_root(repo_root: Path) -> Path:
    """Raiz de cache de portões FORA do repo auditado (DS-14): `henke check`
    não pode escrever `.henke/cache` na árvore sob análise — suja git status
    e viola ANALISAR. Keyed por repo, ao lado do dir de segredos."""
    override = _validated_override("HENKE_CACHE_DIR")
    if override is not None:
        return override
    canon = os.path.normcase(str(resolve_filesystem_path(repo_root)))
    digest = hashlib.sha256(canon.encode("utf-8")).hexdigest()[:24]
    base = secret_dir(repo_root).parent  # <profile>/henke/
    return resolve_filesystem_path(base / "cache" / digest)


def custody_dir(repo_root: Path | str | None = None) -> Path:
    """Localização canônica da custódia local do repo auditado.

    Fonte única do LUGAR da custódia: delega para ``rs_io._config_dir``, que
    aplica a precedência (HENKE_CONFIG_DIR > HENKE_SECRET_DIR.parent > perfil
    do SO) e RECUSA custódia dentro do repositório auditado. ``repo_root`` é o
    repo AUDITADO, nunca o CWD. Import tardio: ``state_paths`` é a base de
    caminhos e não deve puxar a camada de I/O de run no import.
    """
    from henke.rs_io import _config_dir

    return _config_dir(repo_root)


# Banca-Adversarial 2: helper único de env para TODOS os subprocessos.
# Combina a escova de loader-hooks do process_runner com o filtro de PATH
# do run_state._git_env_for — um `git`/shim plantado no repo (ou PATH com
# entrada relativa) resolvia binário hostil dentro do custodiante.
_CHILD_ENV_STRIP_PREFIX = (
    "GIT_", "PYTHON", "LD_", "DYLD_", "NODE_", "NPM_CONFIG", "PERL5",
    "RUBYOPT", "DOTNET_", "JAVA_", "MAVEN_", "GRADLE_", "SBT_", "PHP",
    "GOFLAGS", "RUST", "VIRTUAL_ENV", "CARGO_", "GEM_HOME", "BUNDLE_",
)
_CHILD_ENV_STRIP_EXACT = frozenset({
    "BASH_ENV", "ENV", "ZDOTDIR", "CDPATH", "PSModulePath", "ComSpec",
    "PATHEXT", "_JAVA_OPTIONS", "JDK_JAVA_OPTIONS", "NODE_OPTIONS",
    "PERL5OPT", "PERL5LIB", "DOTNET_STARTUP_HOOKS",
})


def sanitized_child_env(repo_root: Path | None = None) -> dict:
    """os.environ escovado para filhos: sem loader-hooks/GIT_* e com PATH
    sem entradas relativas nem dentro do repo auditado."""
    # Comparação case-insensitive: npm lê npm_config_* minúsculo no POSIX
    # (cli_exec já filtrava ambos); no Windows o env é case-insensitive.
    env = {
        k: v for k, v in os.environ.items()
        if not (k.upper().startswith(_CHILD_ENV_STRIP_PREFIX)
                or k.upper() in _CHILD_ENV_STRIP_EXACT)}
    if repo_root is not None:
        try:
            rr = resolve_filesystem_path(repo_root)
        except OSError:
            rr = Path(repo_root)
        keep = []
        for d in env.get("PATH", "").split(os.pathsep):
            if not d or not os.path.isabs(d):
                continue
            try:
                dr = resolve_filesystem_path(d)
            except OSError:
                continue
            if dr == rr or rr in dr.parents:
                continue
            keep.append(d)
        env["PATH"] = os.pathsep.join(keep)
    env.setdefault("PYTHONUTF8", "1")
    env.setdefault("PYTHONIOENCODING", "utf-8")
    if os.environ.get("HENKE_MODE", "").strip().upper() == "ANALISAR":
        env["PYTHONDONTWRITEBYTECODE"] = "1"
    # banca-v18 (rev A-1/2/3/4): a trava do CreateProcess só existia se o
    # PROCESSO-PAI já tivesse no env — os 12 módulos que a setam em nível de
    # os.environ não cobrem entry-points standalone (henke_router,
    # henke_gates, gate_cache, test_impact). Sem ela no BLOCO DO FILHO,
    # `git` com cwd=<repo hostil> busca CWD primeiro → `git.exe` plantado
    # executa dentro do custodiante. Injeta aqui: uma linha cobre todos os
    # chamadores.
    env["NoDefaultCurrentDirectoryInExePath"] = "1"
    if os.name == "nt":
        # F-09: PATHEXT/ComSpec são variáveis de RESOLUÇÃO do SO, não
        # loader-hooks — removê-las quebrava filhos legítimos (install.ps1
        # não achava `python`; cmd não resolvia .exe). Reintroduz os defaults
        # do SO: substituímos, não preservamos — nenhuma extensão/caminho
        # injetado sobrevive à escova.
        env.setdefault("PATHEXT", ".COM;.EXE;.BAT;.CMD")
        _sysroot = env.get("SystemRoot") or os.environ.get("SystemRoot")
        env.setdefault(
            "ComSpec",
            str(Path(_sysroot) / "System32" / "cmd.exe") if _sysroot else "cmd.exe",
        )
    return env

