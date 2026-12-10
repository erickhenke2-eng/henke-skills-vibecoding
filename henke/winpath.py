r"""Caminhos canônicos, contenção e varredura segura de árvores (Wave 7 — R7).

Primitivas de higiene de caminhos usadas por scanners, manifestos, quarentena
e watch, sem dependências fora da stdlib:

* ``canonical_path``: absolutização lexical idempotente (``abspath`` +
  ``normpath``), sem seguir symlinks/junctions/reparse points. No Windows,
  aplica prefixo estendido ``\\?\`` (drive ``C:\`` → ``\\?\C:\``, UNC
  ``\\srv\shr`` → ``\\?\UNC\srv\shr``) sem duplicar prefixo existente.
* ``is_reserved_component`` / ``assert_safe_relative``: rejeição de nomes
  reservados Win32 e de caminhos relativos inseguros.
* ``is_within``: contenção lexical com ``os.path.normcase``.
* ``iter_tree``: varredura determinística por ``os.scandir`` + fila BFS
  explícita (sem ``os.walk``/``rglob``), nunca atravessando reparse points.
* ``sha256_file``: hash em blocos com detecção de arquivo instável e
  rejeição de reparse points.
* ``ensure_confined_dir`` / ``write_bytes_confined``: confinamento durante a
  escrita de evidência (§2.12) — o diretório é validado ANTES do ``mkdir``,
  o destino é aberto sem seguir reparse e a escrita acontece pelo handle.

Decisões conservadoras além do mínimo do §3.2 (todas fail-closed):

* ``assert_safe_relative`` também rejeita ``:`` (drive/ADS), componentes
  ``.``, componentes em branco e caracteres de controle.
* ``canonical_path`` rejeita ``\\.\`` em qualquer plataforma e ``..`` que
  escape de ``base``; ``..`` que permanece contido é normalizado.
* ``is_reserved_component`` também limpa espaços/pontos antes do primeiro
  ponto (``"com1 .txt"`` é tratado como reservado, como o Win32 faz).
* ``iter_tree`` emite diretórios em ``max_depth`` como ``skipped`` com
  reason ``"max_depth"`` em vez de fingir que estão vazios, e recusa raiz
  que seja reparse point via ``PathSafetyError``.
* ``sha256_file`` recusa não-regulares (diretório/fifo) e usa ``O_NOFOLLOW``
  quando disponível como defesa anti-TOCTOU.
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass
import errno
import hashlib
import os
from pathlib import Path, PurePath
import stat as stat_mod
import sys
from typing import Iterator, Literal

__all__ = [
    "PathSafetyError",
    "UnstableFileError",
    "TreeEntry",
    "FileDigest",
    "canonical_path",
    "resolve_filesystem_path",
    "safe_regular_file",
    "is_reparse_path",
    "is_reparse_entry",
    "is_reserved_component",
    "assert_safe_relative",
    "is_within",
    "iter_tree",
    "sha256_file",
    "ensure_confined_dir",
    "write_bytes_confined",
]

_IS_WIN = sys.platform == "win32"

# FILE_ATTRIBUTE_REPARSE_POINT (Win32): marca symlinks, junctions e demais
# pontos de reanálise em DirEntry.stat(follow_symlinks=False).st_file_attributes.
_FILE_ATTRIBUTE_REPARSE_POINT = 0x400

_EXT_PREFIX = "\\\\?\\"  # \\?\
_EXT_UNC_PREFIX = "\\\\?\\UNC\\"  # \\?\UNC\


class PathSafetyError(ValueError):
    """Caminho viola a política de segurança (contenção, namespace, reservado)."""


class UnstableFileError(OSError):
    """Arquivo mudou (size/mtime_ns ou tipo) entre as medições do hash."""


@dataclass(frozen=True)
class TreeEntry:
    path: Path
    relative_path: str
    kind: Literal["file", "directory", "skipped", "error"]
    size: int
    mtime_ns: int
    reason: str = ""


@dataclass(frozen=True)
class FileDigest:
    sha256: str
    size: int
    mtime_ns: int


def _lstat(path):
    """Wrapper injetável de ``os.lstat`` (fault injection determinística)."""
    return os.lstat(path)


# --------------------------------------------------------------------------
# Nomes reservados Win32
# --------------------------------------------------------------------------

_RESERVED_NAMES = frozenset(
    {"CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$"}
    | {f"COM{i}" for i in range(1, 10)}
    | {f"LPT{i}" for i in range(1, 10)}
    # Windows mapeia superscripts ¹²³ para COM1-3/LPT1-3 no namespace de
    # devices DOS (quirk documentado) — sem eles `COM¹` evadia a checagem.
    | {"COM¹", "COM²", "COM³", "LPT¹", "LPT²", "LPT³"}
)


def is_reserved_component(name: str) -> bool:
    """True se ``name`` é um nome reservado de dispositivo Win32.

    Comparação case-insensitive após remover espaços e pontos finais e
    considerar o texto antes do primeiro ponto (superset conservador: também
    limpa espaços/pontos imediatamente antes desse ponto, como o Win32 faz).
    """
    if not isinstance(name, str):
        name = os.fspath(name)
    stem = name.rstrip(" .").split(".", 1)[0].rstrip(" .")
    if not stem:
        return False
    return stem.upper() in _RESERVED_NAMES


# --------------------------------------------------------------------------
# Caminho canônico
# --------------------------------------------------------------------------


def _is_abs_win32(s: str) -> bool:
    """True para ``C:\\x``, ``\\srv\\shr[\\x]`` e ``\\?\\...`` já despojado."""
    if s.startswith("\\\\"):
        return True
    drive, rest = os.path.splitdrive(s)
    return bool(drive) and rest.startswith("\\")


def _strip_extended(s: str) -> str:
    """Remove ``\\?\\`` / ``\\?\\UNC\\`` já presentes (idempotência)."""
    if s[:8].upper() == _EXT_UNC_PREFIX:
        return "\\\\" + s[8:]
    if s[:4] == _EXT_PREFIX:
        return s[4:]
    return s


def _add_extended(s: str) -> str:
    """Aplica ``\\?\\`` (drive) ou ``\\?\\UNC\\`` (UNC) a caminho absoluto."""
    if s.startswith("\\\\"):
        return _EXT_UNC_PREFIX + s[2:]
    return _EXT_PREFIX + s


def _within_str(root_s: str, cand_s: str, sep: str) -> bool:
    """Contenção lexical com normcase; raiz e candidato já normalizados."""
    root_n = os.path.normcase(root_s).rstrip(sep)
    cand_n = os.path.normcase(cand_s)
    return cand_n == root_n or cand_n.startswith(root_n + sep)


def _check_not_device_ns(raw: str) -> None:
    """Rejeita o namespace de dispositivo ``\\.\\`` (todas as plataformas)."""
    probe = raw.replace("/", "\\")
    if probe == "\\\\." or probe.startswith("\\\\.\\"):
        raise PathSafetyError(f"namespace de dispositivo '\\\\.\\' rejeitado: {raw!r}")


def _canonical_win32(raw: str, base_raw: "str | None", extended: bool) -> str:
    s = _strip_extended(raw.replace("/", "\\"))
    if base_raw is not None:
        b = _strip_extended(base_raw.replace("/", "\\"))
        if not _is_abs_win32(b):
            b = os.path.abspath(b)
        b = os.path.normpath(b)
        joined = os.path.normpath(s if _is_abs_win32(s) else os.path.join(b, s))
        if not _within_str(b, joined, "\\"):
            raise PathSafetyError(
                f"{raw!r} escapa da base {base_raw!r} ('..' fora da contenção)"
            )
        out = joined
    else:
        if not _is_abs_win32(s):
            raise PathSafetyError(f"caminho relativo exige 'base': {raw!r}")
        out = os.path.normpath(s)
    if extended:
        out = _add_extended(out)
    return out


def _canonical_posix(raw: str, base_raw: "str | None") -> str:
    if base_raw is not None:
        b = base_raw if os.path.isabs(base_raw) else os.path.abspath(base_raw)
        b = os.path.normpath(b)
        joined = os.path.normpath(raw if os.path.isabs(raw) else os.path.join(b, raw))
        if not _within_str(b, joined, "/"):
            raise PathSafetyError(
                f"{raw!r} escapa da base {base_raw!r} ('..' fora da contenção)"
            )
        return joined
    if not os.path.isabs(raw):
        raise PathSafetyError(f"caminho relativo exige 'base': {raw!r}")
    return os.path.normpath(raw)


def canonical_path(
    path: Path | str, *, base: Path | None = None, extended: bool = True
) -> Path:
    """Absolutiza ``path`` lexicalmente, sem seguir links e sem exigir existência.

    - Com ``base``: resolve ``base / path`` e exige contenção (``..`` que
      escapa da base gera ``PathSafetyError``); ``path`` absoluto também é
      aceito, desde que permaneça dentro de ``base``.
    - Sem ``base``: exige ``path`` absoluto.
    - Windows: devolve ``\\?\\C:\\...`` ou ``\\?\\UNC\\...`` (idempotente;
      ``extended=False`` devolve a forma simples). Rejeita ``\\.\\``.
    - POSIX: devolve absoluto normalizado, sem prefixos Win32.
    """
    raw = os.fspath(path)
    if not isinstance(raw, str) or not raw:
        raise PathSafetyError("caminho vazio ou inválido")
    if "\x00" in raw:
        raise PathSafetyError("caminho contém byte NUL")
    base_raw: "str | None" = None
    if base is not None:
        base_raw = os.fspath(base)
        if not isinstance(base_raw, str) or not base_raw or "\x00" in base_raw:
            raise PathSafetyError("base vazia, inválida ou com NUL")
        _check_not_device_ns(base_raw)
    _check_not_device_ns(raw)
    if _IS_WIN:
        return Path(_canonical_win32(raw, base_raw, extended))
    return Path(_canonical_posix(raw, base_raw))


def resolve_filesystem_path(path: Path | str) -> Path:
    """Resolve ``path`` contra o filesystem real e remove prefixos ``\\\\?\\``.

    - Expande aliases curtos ``8.3`` (``RUNNER~1``, ``PROGRA~1``) e links nos
      ancestrais existentes via ``Path.resolve(strict=False)``, preservando
      segmentos folha/intermediários que ainda não existam em disco.
    - Remove ``\\\\?\\UNC\\`` e ``\\\\?\\`` na entrada e na saída para garantir
      comparação e chaveamento canônico uniforme entre grafias estendidas e
      caminhos normais.
    - Rejeita entrada vazia, NUL e namespace de dispositivo ``\\\\.\\``.
    """
    raw = os.fspath(path)
    if not isinstance(raw, str) or not raw:
        raise PathSafetyError("caminho vazio ou inválido")
    if "\x00" in raw:
        raise PathSafetyError("caminho contém byte NUL")
    _check_not_device_ns(raw)
    cleaned = _strip_extended(raw.replace("/", "\\")) if _IS_WIN else raw
    is_abs = _is_abs_win32(cleaned) if _IS_WIN else os.path.isabs(cleaned)
    abs_str = os.path.normpath(cleaned if is_abs else os.path.abspath(cleaned))
    try:
        resolved_str = str(Path(abs_str).resolve())
    except OSError:
        resolved_str = abs_str
    return Path(os.path.normpath(_strip_extended(resolved_str)) if _IS_WIN else resolved_str)


def assert_safe_relative(path: PurePath | str) -> str:
    """Valida um caminho relativo persistível e devolve a forma ``a/b/c``.

    Rejeita (``PathSafetyError``): caminhos absolutos (POSIX, drive Win32,
    UNC), ``..``, componentes vazios/``.``/em branco, ``:`` (drive/ADS),
    caracteres de controle e componentes reservados Win32. ``\\`` é
    normalizado para ``/`` antes da validação.
    """
    if isinstance(path, PurePath):
        text = path.as_posix()
    else:
        text = os.fspath(path)
        if not isinstance(text, str):
            raise PathSafetyError(f"tipo inválido: {type(path).__name__}")
        text = text.replace("\\", "/")
    if not text:
        raise PathSafetyError("caminho vazio")
    segs = text.split("/")
    for seg in segs:
        if seg == "" or seg == ".":
            raise PathSafetyError(
                f"componente vazio, '.' ou caminho absoluto em {text!r}"
            )
        if seg == "..":
            raise PathSafetyError(f"componente '..' em {text!r}")
        if seg.rstrip(" .") == "":
            raise PathSafetyError(f"componente em branco em {text!r}")
        if ":" in seg:
            raise PathSafetyError(f"':' (drive/ADS) em {text!r}")
        if any(ord(c) < 0x20 for c in seg):
            raise PathSafetyError(f"caractere de controle em {text!r}")
        if is_reserved_component(seg):
            raise PathSafetyError(f"componente reservado Win32 {seg!r} em {text!r}")
    return "/".join(segs)


def is_within(root: Path, candidate: Path) -> bool:
    """True se ``candidate`` está lexicalmente contido em ``root`` (inclusive).

    Ambos passam por ``canonical_path``; a comparação usa ``os.path.normcase``
    (case-insensitive no Windows). ``PathSafetyError`` propaga.
    """
    sep = "\\" if _IS_WIN else "/"
    root_s = str(canonical_path(root))
    cand_s = str(canonical_path(candidate))
    return _within_str(root_s, cand_s, sep)


# --------------------------------------------------------------------------
# Varredura segura de árvore
# --------------------------------------------------------------------------


def _st_is_reparse(st) -> bool:
    """True se o stat (sem seguir links) indica symlink/junction/reparse."""
    if _IS_WIN:
        return bool(
            getattr(st, "st_file_attributes", 0) & _FILE_ATTRIBUTE_REPARSE_POINT
        )
    return stat_mod.S_ISLNK(st.st_mode)


def _err_reason(exc: OSError) -> str:
    return f"{type(exc).__name__}: {exc}"


def is_reparse_path(path: Path) -> bool:
    """True se symlink/junction/reparse point — portável py3.10+
    (``Path.is_junction`` só existe em 3.12+). Inexistente -> False; erro de
    acesso/leitura -> True (fail-closed)."""
    p = Path(path)
    try:
        if p.is_symlink():
            return True
        st = _lstat(os.fspath(p))
    except FileNotFoundError:
        return False
    except OSError:
        return True
    return _st_is_reparse(st)


def is_reparse_entry(p: Path) -> bool:
    """True se a entrada é symlink (ambos) ou reparse point (Windows).

    Fail-closed: falha de leitura NUNCA é ausência segura de reparse.

    ``FileNotFoundError`` é a única exceção que prova ausência — a entrada não
    existe, logo não há o que atravessar. ``OSError`` genérico (permissão,
    handle inválido, corrida) não prova nada e presume presença.

    Medido no Windows: junction tem ``st_file_attributes = 0x410`` e
    ``is_symlink() = False`` — por isso o bit ``0x400`` é necessário.
    ``st_file_attributes`` não existe em POSIX; o guard é obrigatório.
    """
    try:
        if p.is_symlink():
            return True
        if os.name == "nt":
            # `p.lstat()` (não `os.lstat`) para que o ponto de injeção usado
            # pelos testes — `patch.object(Path, "lstat", ...)` — seja
            # respeitado. `os.lstat` direto contornava o patch e a junction
            # simulada era varrida.
            return bool(p.lstat().st_file_attributes & _FILE_ATTRIBUTE_REPARSE_POINT)
        return False
    except FileNotFoundError:
        return False
    except (OSError, AttributeError):
        return True   # falha de leitura NUNCA é ausência segura de reparse


# --------------------------------------------------------------------------
# Confinamento durante a escrita (F-02 / §2.12)
# --------------------------------------------------------------------------
#
# A validação tardia (no `record_gate`, depois da escrita) NÃO impede o
# overwrite externo: o byte já saiu. Por isso a contenção precisa acontecer
# ANTES de qualquer escrita e a escrita precisa acontecer pelo HANDLE — um
# path re-resolvido pode apontar para outro objeto no meio do caminho.
#
# Win32 (CreateFileW / GetFileInformationByHandleEx)
_WIN_GENERIC_READ = 0x80000000
_WIN_GENERIC_WRITE = 0x40000000
_WIN_FILE_SHARE_READ = 0x00000001
_WIN_FILE_SHARE_WRITE = 0x00000002
_WIN_CREATE_NEW = 1
_WIN_OPEN_ALWAYS = 4
_WIN_OPEN_EXISTING = 3
_WIN_FILE_ATTRIBUTE_NORMAL = 0x00000080
_WIN_FILE_FLAG_OPEN_REPARSE_POINT = 0x00200000
_WIN_FILE_FLAG_BACKUP_SEMANTICS = 0x02000000
_WIN_FILE_ATTRIBUTE_TAG_INFO = 9
_WIN_ERROR_FILE_EXISTS = 80


def _lstat_existing(path: Path):
    """``os.lstat`` que distingue "inexistente" de "erro de leitura".

    ``FileNotFoundError``/``NotADirectoryError`` provam ausência do nó;
    qualquer outro ``OSError`` é erro de leitura — fail-closed: propaga.
    """
    try:
        return _lstat(os.fspath(path))
    except (FileNotFoundError, NotADirectoryError):
        return None


def _dir_chain(path: Path) -> list[Path]:
    """Componentes do caminho absoluto, do mais externo ao mais interno.

    A raiz do volume é excluída: ela não pode ser reparse point.
    """
    parts = path.parts
    if not parts:
        return []
    if path.anchor:
        chain: list[Path] = []
        current = Path(path.anchor)
        for part in parts[1:]:
            current = current / part
            chain.append(current)
        return chain
    return [Path(p) for p in parts]


def ensure_confined_dir(path: Path | str, *, create: bool = True) -> Path:
    """Valida — e opcionalmente cria — um diretório de evidência CONFINADO.

    §2.12.1: a validação acontece ANTES do ``mkdir``. Um diretório de
    evidência que seja symlink/junction/reparse point, ou que esteja sob um
    ancestral reparse, é recusado **sem criar nada** — recusa tardia (depois
    da escrita) não impede o overwrite externo.

    - Cada componente existente da cadeia é inspecionado com
      ``is_reparse_entry`` (fail-closed: erro de leitura presume reparse) e
      tem de ser um diretório real.
    - Com ``create=True`` os diretórios ausentes são criados um a um
      (``os.mkdir``) e REVALIDADOS depois — um diretório que vire reparse
      durante a criação é recusado.
    - Com ``create=False`` nada é criado: só a cadeia existente é validada.
    """
    raw = Path(path)
    target = Path(os.path.abspath(os.fspath(raw)))
    missing: list[Path] = []
    for node in _dir_chain(target):
        if is_reparse_entry(node):
            raise PathSafetyError(
                f"diretório de evidência é symlink/junction/reparse point: {node}"
            )
        info = _lstat_existing(node)
        if info is None:
            missing.append(node)
            continue
        if not stat_mod.S_ISDIR(info.st_mode):
            raise PathSafetyError(f"componente do caminho não é diretório: {node}")
    if not missing or not create:
        return target
    for node in missing:
        try:
            os.mkdir(os.fspath(node), 0o700)
        except FileExistsError:
            pass  # corrida: outro criou — revalida abaixo
        except OSError as exc:
            raise PathSafetyError(
                f"não foi possível criar diretório de evidência: {node}: {exc}"
            ) from exc
        # Revalidação pós-criação (TOCTOU): o diretório criado tem de ser um
        # diretório real, não reparse.
        if is_reparse_entry(node):
            raise PathSafetyError(
                "diretório de evidência virou symlink/junction durante a "
                f"criação: {node}"
            )
        info = _lstat_existing(node)
        if info is None or not stat_mod.S_ISDIR(info.st_mode):
            raise PathSafetyError(f"diretório de evidência inseguro: {node}")
    return target


def _write_all(fd: int, data: bytes) -> None:
    """Escreve tudo no descritor (o Windows pode escrever em pedaços)."""
    view = memoryview(data)
    while len(view):
        written = os.write(fd, view)
        view = view[written:]


def _win_extended(path: str) -> str:
    """Prefixa ``\\\\?\\`` para o CreateFileW (caminhos absolutos longos)."""
    if path.startswith("\\\\?\\"):
        return path
    if path.startswith("\\\\"):
        return "\\\\?\\UNC\\" + path[2:]
    return "\\\\?\\" + path


def _win_open_handle(
    path: str, *, access: int, share: int, disposition: int, flags: int
):
    """Abre ``path`` no Windows e devolve o HANDLE bruto (falha → OSError)."""
    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    create = kernel32.CreateFileW
    create.argtypes = [
        wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
        wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE,
    ]
    create.restype = wintypes.HANDLE
    handle = create(
        _win_extended(path), access, share, None, disposition, flags, None
    )
    invalid = ctypes.c_void_p(-1).value
    if handle is None or handle == invalid:
        err = ctypes.get_last_error()
        raise OSError(err, ctypes.FormatError(err), path)
    return handle


def _win_handle_is_reparse(handle) -> bool:
    """True se o HANDLE aponta para um reparse point (symlink/junction).

    O atributo é lido **no handle** (não no path): com
    ``FILE_FLAG_OPEN_REPARSE_POINT`` o handle refere-se ao próprio reparse
    point, então a leitura é honesta.
    """
    import ctypes
    from ctypes import wintypes

    class _FILE_ATTRIBUTE_TAG_INFO(ctypes.Structure):
        _fields_ = [
            ("FileAttributes", wintypes.DWORD),
            ("ReparseTag", wintypes.DWORD),
        ]

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    get_info = kernel32.GetFileInformationByHandleEx
    get_info.argtypes = [
        wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD,
    ]
    get_info.restype = wintypes.BOOL
    info = _FILE_ATTRIBUTE_TAG_INFO()
    ok = get_info(
        handle, _WIN_FILE_ATTRIBUTE_TAG_INFO, ctypes.byref(info),
        ctypes.sizeof(info),
    )
    if not ok:
        err = ctypes.get_last_error()
        raise OSError(err, ctypes.FormatError(err))
    return bool(info.FileAttributes & _FILE_ATTRIBUTE_REPARSE_POINT)


def _win_close_handle(handle) -> None:
    """Fecha um HANDLE bruto (ignora falha de fechamento)."""
    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    close = kernel32.CloseHandle
    close.argtypes = [wintypes.HANDLE]
    close.restype = wintypes.BOOL
    close(handle)


def _win_error_code(exc: OSError) -> int:
    """Código de erro Win32 de uma ``OSError`` (``winerror`` ou ``errno``)."""
    code = getattr(exc, "winerror", None)
    if code is None:
        code = exc.errno
    try:
        return int(code or 0)
    except (TypeError, ValueError):
        return 0


def _win_write_confined(target: Path, data: bytes, *, exclusive: bool) -> None:
    """Escrita Windows: HANDLE do pai (sem delete share) + HANDLE do destino.

    O pai é aberto com ``FILE_FLAG_OPEN_REPARSE_POINT`` e verificado — se for
    junction/symlink, a escrita é recusada ANTES de qualquer byte. O share
    mode sem ``FILE_SHARE_DELETE`` impede que o diretório seja renomeado
    (trocado por junction) enquanto a escrita acontece. O destino é aberto
    com ``FILE_FLAG_OPEN_REPARSE_POINT`` e tem o reparse verificado **no
    handle**; a escrita acontece **via o handle**.
    """
    dir_handle = _win_open_handle(
        str(target.parent),
        access=_WIN_GENERIC_READ,
        share=_WIN_FILE_SHARE_READ | _WIN_FILE_SHARE_WRITE,
        disposition=_WIN_OPEN_EXISTING,
        flags=_WIN_FILE_FLAG_BACKUP_SEMANTICS | _WIN_FILE_FLAG_OPEN_REPARSE_POINT,
    )
    try:
        if _win_handle_is_reparse(dir_handle):
            raise PathSafetyError(
                "diretório de evidência é symlink/junction/reparse point: "
                f"{target.parent}"
            )
        handle = None
        try:
            # `CREATE_NEW` primeiro: um destino já existente NÃO é truncado
            # nem sobrescrito antes da checagem do HANDLE. `CREATE_NEW` falha
            # com ERROR_FILE_EXISTS quando o destino existe (inclusive se for
            # reparse) — nesse caso reabre para EXISTING e a checagem do
            # HANDLE recusa o reparse, antes de qualquer byte.
            try:
                handle = _win_open_handle(
                    str(target),
                    access=_WIN_GENERIC_WRITE,
                    share=_WIN_FILE_SHARE_READ,
                    disposition=_WIN_CREATE_NEW,
                    flags=_WIN_FILE_ATTRIBUTE_NORMAL | _WIN_FILE_FLAG_OPEN_REPARSE_POINT,
                )
            except OSError as exc:
                if _win_error_code(exc) != _WIN_ERROR_FILE_EXISTS:
                    raise
                if exclusive:
                    raise FileExistsError(
                        errno.EEXIST, os.strerror(errno.EEXIST), str(target)
                    ) from exc
                handle = _win_open_handle(
                    str(target),
                    access=_WIN_GENERIC_WRITE,
                    share=_WIN_FILE_SHARE_READ,
                    disposition=_WIN_OPEN_EXISTING,
                    flags=_WIN_FILE_ATTRIBUTE_NORMAL | _WIN_FILE_FLAG_OPEN_REPARSE_POINT,
                )
        except OSError:
            if handle is not None:
                _win_close_handle(handle)
            raise
        try:
            if _win_handle_is_reparse(handle):
                raise PathSafetyError(
                    f"destino é symlink/junction/reparse point: {target}"
                )
            import msvcrt  # pragma: no cover - só existe no Windows

            fd = msvcrt.open_osfhandle(handle, os.O_WRONLY | os.O_BINARY)
            handle = None  # o fd assume a posse do HANDLE
            try:
                os.ftruncate(fd, 0)
                _write_all(fd, data)
            finally:
                os.close(fd)
        finally:
            if handle is not None:
                _win_close_handle(handle)
    finally:
        _win_close_handle(dir_handle)


def _posix_write_confined(target: Path, data: bytes, *, exclusive: bool) -> None:
    """Escrita POSIX: diretório pai aberto por fd e criação relativa a ele.

    ``O_NOFOLLOW`` no fd do pai recusa um pai que seja symlink; ``dir_fd``
    faz a criação do arquivo relativa ao diretório JÁ ABERTO — o nome não é
    re-resolvido no meio do caminho. ``O_EXCL`` primeiro: um destino
    existente não é truncado antes da checagem; ``O_NOFOLLOW`` recusa um
    destino que seja symlink (ELOOP), sem escrever byte nenhum.
    """
    dir_flags = (
        os.O_RDONLY
        | getattr(os, "O_DIRECTORY", 0)
        | getattr(os, "O_NOFOLLOW", 0)
    )
    dir_fd = os.open(os.fspath(target.parent), dir_flags)
    try:
        flags = (
            os.O_WRONLY
            | getattr(os, "O_BINARY", 0)
            | getattr(os, "O_NOFOLLOW", 0)
        )
        try:
            fd = os.open(
                os.fspath(target.name), flags | os.O_CREAT | os.O_EXCL, 0o600,
                dir_fd=dir_fd,
            )
        except FileExistsError:
            if exclusive:
                raise
            fd = os.open(os.fspath(target.name), flags, 0o600, dir_fd=dir_fd)
        try:
            os.ftruncate(fd, 0)
            _write_all(fd, data)
        finally:
            os.close(fd)
    finally:
        os.close(dir_fd)


def write_bytes_confined(
    path: Path | str, data: bytes, *, exclusive: bool = False
) -> Path:
    """Escreve ``data`` em ``path`` sem seguir reparse points (§2.12.2).

    - A cadeia de diretórios é validada ANTES (nenhum componente reparse) e o
      diretório pai é aberto por HANDLE — assim ele não pode ser trocado por
      junction enquanto a escrita acontece.
    - Destino existente e reparse → recusa ANTES de escrever.
    - POSIX: ``os.open`` com ``O_NOFOLLOW`` e ``dir_fd`` (criação relativa ao
      diretório já aberto); ``O_EXCL`` quando ``exclusive``.
    - Windows: ``CreateFileW`` com ``FILE_FLAG_OPEN_REPARSE_POINT`` — o
      reparse é verificado **no HANDLE** e a escrita acontece **via o HANDLE**
      (nunca via path re-resolvido).

    Devolve o caminho gravado. Erros de política levantam
    ``PathSafetyError``; erros de I/O levantam ``OSError``.
    """
    target = Path(os.path.abspath(os.fspath(Path(path))))
    ensure_confined_dir(target.parent, create=False)
    # F-02 (c): destino existente e reparse → recusa ANTES de abrir, criar
    # ou escrever qualquer byte. A checagem no HANDLE (abaixo) continua
    # sendo a autoritativa contra a corrida entre a checagem e a abertura.
    if is_reparse_entry(target):
        raise PathSafetyError(
            f"destino é symlink/junction/reparse point: {target}"
        )
    payload = bytes(data)
    if _IS_WIN:
        _win_write_confined(target, payload, exclusive=exclusive)
    else:
        _posix_write_confined(target, payload, exclusive=exclusive)
    return target


def safe_regular_file(path: Path, root: Path) -> Path:
    """Valida que ``path`` está contido em ``root`` sem reparse points nem hardlinks.

    Percorre componente a componente a partir de ``root`` usando ``lstat``:
    - Rejeita se ``root`` ou qualquer diretório intermediário existente for
      symlink/junction/reparse point ou não for diretório.
    - Quando o arquivo folha já existe, exige arquivo regular (``S_ISREG``),
      sem atributo de reparse e com ``st_nlink == 1`` (bloqueando hardlinks).
    - Componentes finais ainda inexistentes são validados contra nomes vazios,
      ``..`` e dispositivos reservados Win32.
    """
    target = Path(path)
    base = Path(root)
    try:
        root_info = _lstat(os.fspath(base))
    except FileNotFoundError:
        root_info = None
    if root_info is not None:
        if _st_is_reparse(root_info):
            raise PathSafetyError(f"symlink/reparse point não é seguido: {base}")
        if not stat_mod.S_ISDIR(root_info.st_mode):
            raise PathSafetyError(f"tipo de arquivo inválido: {base}")

    try:
        rel_parts = target.relative_to(base).parts
        walk_root = base
    except ValueError:
        res_base = resolve_filesystem_path(base)
        res_target = resolve_filesystem_path(target)
        try:
            rel_parts = res_target.relative_to(res_base).parts
        except ValueError as exc:
            raise PathSafetyError(
                f"caminho '{target}' escapa da raiz '{base}'"
            ) from exc
        walk_root = res_base
        try:
            rb_info = _lstat(os.fspath(walk_root))
        except FileNotFoundError:
            rb_info = None
        if rb_info is not None and _st_is_reparse(rb_info):
            raise PathSafetyError(f"symlink/reparse point não é seguido: {walk_root}")

    if not rel_parts:
        raise PathSafetyError(f"tipo de arquivo inválido (é a própria raiz): {target}")

    current = walk_root
    last_idx = len(rel_parts) - 1
    for idx, part in enumerate(rel_parts):
        if part in ("", ".", "..") or is_reserved_component(part):
            raise PathSafetyError(f"componente inseguro {part!r} em {target}")
        current = current / part
        try:
            info = _lstat(os.fspath(current))
        except FileNotFoundError:
            for rem in rel_parts[idx + 1:]:
                if rem in ("", ".", "..") or is_reserved_component(rem):
                    raise PathSafetyError(f"componente inseguro {rem!r} em {target}")
            break
        if _st_is_reparse(info):
            raise PathSafetyError(f"symlink/reparse point não é seguido: {current}")
        if idx == last_idx:
            if not stat_mod.S_ISREG(info.st_mode):
                raise PathSafetyError(f"tipo de arquivo inválido: {current}")
            if info.st_nlink != 1:
                raise PathSafetyError(f"hardlink recusado: {current}")
        elif not stat_mod.S_ISDIR(info.st_mode):
            raise PathSafetyError(f"tipo de arquivo inválido: {current}")
    return target


def iter_tree(
    root: Path,
    *,
    prune_names: frozenset[str] = frozenset(),
    max_depth: int = 64,
) -> Iterator[TreeEntry]:
    """Varre ``root`` em BFS determinístico com ``os.scandir``, sem seguir links.

    - Ordem: filhos de cada diretório ordenados por ``name.casefold()`` e
      depois ``name``; diretórios visitados na ordem de descoberta.
    - Reparse points (symlink/junction) viram ``skipped``/``reparse_point``;
      nunca entram na fila — ciclos de junction terminam aqui.
    - Diretórios com nome em ``prune_names`` (case-insensitive) viram
      ``skipped``/``pruned`` e não são atravessados.
    - Profundidade: filhos do root têm depth 1; um diretório é atravessado
      somente se seu depth < ``max_depth``; no limite vira
      ``skipped``/``max_depth`` (nunca finge diretório vazio).
    - Falhas de leitura/desaparecimento viram ``error`` (consumidores de
      segurança tratam como exit 2, nunca como ausência de arquivo).
    - ``relative_path`` usa ``/`` e é relativo a ``root`` (``.`` na raiz em
      caso de erro). O próprio root não é emitido em caso de sucesso.
    """
    if max_depth < 1:
        raise ValueError("max_depth deve ser >= 1")
    root_s = os.fspath(root)
    try:
        st_root = _lstat(root_s)
    except OSError as exc:
        yield TreeEntry(Path(root_s), ".", "error", 0, 0, _err_reason(exc))
        return
    if _st_is_reparse(st_root):
        raise PathSafetyError(f"root é reparse point: {root_s!r}")
    if not stat_mod.S_ISDIR(st_root.st_mode):
        raise PathSafetyError(f"root não é diretório: {root_s!r}")

    prune_fold = frozenset(n.casefold() for n in prune_names)
    root_real = os.path.normcase(os.path.realpath(root_s))
    queue: deque[tuple[str, str, int]] = deque([(root_s, "", 0)])
    while queue:
        dir_s, rel_prefix, depth = queue.popleft()
        # TOCTOU (rodada 5): um diretório enfileirado como real pode ter sido
        # trocado por junction/symlink entre o stat na descoberta e este
        # scandir — scandir resolveria o alvo FORA da raiz. Revalida o nó
        # físico agora: reparse virou skip e realpath tem que continuar
        # contido na raiz real.
        try:
            st_dir = _lstat(dir_s)
        except OSError as exc:
            yield TreeEntry(
                Path(dir_s), rel_prefix or ".", "error", 0, 0, _err_reason(exc)
            )
            continue
        if _st_is_reparse(st_dir):
            yield TreeEntry(
                Path(dir_s), rel_prefix or ".", "skipped", 0,
                st_dir.st_mtime_ns, "reparse_point",
            )
            continue
        if not stat_mod.S_ISDIR(st_dir.st_mode):
            yield TreeEntry(
                Path(dir_s), rel_prefix or ".", "error", 0, 0,
                "diretório enfileirado não é mais diretório",
            )
            continue
        dir_real = os.path.normcase(os.path.realpath(dir_s))
        # rstrip evita sep duplo quando root já é raiz de filesystem
        # (`F:\`/`/`) — startswith em "F:\\" nunca casaria filho algum.
        if (dir_real != root_real
                and not dir_real.startswith(root_real.rstrip(os.sep) + os.sep)):
            yield TreeEntry(
                Path(dir_s), rel_prefix or ".", "error", 0, 0,
                "diretório resolve fora da raiz (escape físico)",
            )
            continue
        try:
            with os.scandir(dir_s) as it:
                entries = sorted(it, key=lambda e: (e.name.casefold(), e.name))
        except OSError as exc:
            yield TreeEntry(
                Path(dir_s), rel_prefix or ".", "error", 0, 0, _err_reason(exc)
            )
            continue
        for entry in entries:
            rel = entry.name if not rel_prefix else f"{rel_prefix}/{entry.name}"
            epath = Path(entry.path)
            try:
                st = entry.stat(follow_symlinks=False)
            except OSError as exc:
                yield TreeEntry(epath, rel, "error", 0, 0, _err_reason(exc))
                continue
            if _st_is_reparse(st):
                yield TreeEntry(
                    epath, rel, "skipped", st.st_size, st.st_mtime_ns,
                    "reparse_point",
                )
                continue
            if stat_mod.S_ISDIR(st.st_mode):
                if entry.name in prune_names or entry.name.casefold() in prune_fold:
                    yield TreeEntry(
                        epath, rel, "skipped", 0, st.st_mtime_ns, "pruned"
                    )
                    continue
                child_depth = depth + 1
                if child_depth >= max_depth:
                    yield TreeEntry(
                        epath, rel, "skipped", 0, st.st_mtime_ns, "max_depth"
                    )
                    continue
                yield TreeEntry(epath, rel, "directory", 0, st.st_mtime_ns)
                queue.append((entry.path, rel, child_depth))
            elif stat_mod.S_ISREG(st.st_mode):
                yield TreeEntry(
                    epath, rel, "file", st.st_size, st.st_mtime_ns
                )
            else:
                yield TreeEntry(
                    epath, rel, "skipped", st.st_size, st.st_mtime_ns,
                    "special_file",
                )


# --------------------------------------------------------------------------
# Hash estável de arquivo
# --------------------------------------------------------------------------


def sha256_file(path: Path, *, chunk_size: int = 1024 * 1024) -> FileDigest:
    """SHA-256 em blocos com verificação de estabilidade (size, mtime_ns).

    - Rejeita reparse points (``PathSafetyError``) e não-regulares.
    - Abre com ``O_RDONLY`` (+``O_BINARY`` no Windows, +``O_NOFOLLOW`` quando
      existir) e nunca devolve hash parcial: se ``(size, mtime_ns)`` ou o
      tipo mudar entre as medições, lança ``UnstableFileError``.
    """
    if chunk_size <= 0:
        raise ValueError("chunk_size deve ser > 0")
    path_s = os.fspath(path)
    st_before = _lstat(path_s)
    if _st_is_reparse(st_before):
        raise PathSafetyError(f"reparse point não é hasheado: {path_s!r}")
    if not stat_mod.S_ISREG(st_before.st_mode):
        raise PathSafetyError(f"não é arquivo regular: {path_s!r}")

    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
    digest = hashlib.sha256()
    fd = os.open(path_s, flags)
    try:
        while True:
            chunk = os.read(fd, chunk_size)
            if not chunk:
                break
            digest.update(chunk)
    finally:
        os.close(fd)

    st_after = _lstat(path_s)
    if _st_is_reparse(st_after) or not stat_mod.S_ISREG(st_after.st_mode):
        raise UnstableFileError(
            f"arquivo mudou de tipo durante a leitura: {path_s!r}"
        )
    if (st_after.st_size, st_after.st_mtime_ns) != (
        st_before.st_size,
        st_before.st_mtime_ns,
    ):
        raise UnstableFileError(
            f"arquivo instável durante a leitura: {path_s!r} "
            f"(size {st_before.st_size}->{st_after.st_size}, "
            f"mtime_ns {st_before.st_mtime_ns}->{st_after.st_mtime_ns})"
        )
    return FileDigest(
        sha256=digest.hexdigest(),
        size=st_before.st_size,
        mtime_ns=st_before.st_mtime_ns,
    )
