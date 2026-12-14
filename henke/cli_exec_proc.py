"""cli_exec_proc.py — Parser determinístico de test runners e supervisão de árvore de processos do `henke exec`."""
from __future__ import annotations

import json
import math
import os
from pathlib import Path
import re
import subprocess

from henke.cli_kernel import _PYTEST_FAIL_RE

_STDLIB_POPEN = subprocess.Popen

_PYTEST_RE = re.compile(r"(?i)\b(\d+)\s+passed\b")
_UNITTEST_RAN_RE = re.compile(r"Ran\s+(\d+)\s+tests?\s+in\s+", flags=re.I)
_UNITTEST_FAIL_RE = re.compile(r"FAILED\s*\(([^)]+)\)", flags=re.I)
# banca r4 — H10: skipped aparece em "OK (skipped=N)" / "FAILED (..., skipped=N)".
_UNITTEST_SKIP_RE = re.compile(r"\bskipped=(\d+)", flags=re.I)
# banca r4 — F2: "expected failures" (xfail que falhou = conhecido-quebrado,
# não executa asserção que passa) e "unexpected successes" (xfail que passou;
# unittest conta como FALHA e sai != 0).
_UNITTEST_XFAIL_RE = re.compile(r"expected\s+failures=(\d+)", flags=re.I)
_UNITTEST_USUCCESS_RE = re.compile(r"unexpected\s+successes=(\d+)", flags=re.I)
_ANSI_RE = re.compile(
    r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\)|[@-Z\\-_])"
)
_JEST_VITEST_LINE_RE = re.compile(
    r"(?im)^[ \t]*(?:•[ \t]+)?Tests(?::[ \t]*|[ \t]{2,})([^\r\n]+)$"
)
_VITEST_EMPTY_RE = re.compile(
    r"(?m)^[ \t]*Test Files[ \t]+(?:\d+[ \t]+(?:passed|failed|skipped|todo)|no tests)\b"
    r"|^[ \t]*Tests[ \t]{2,}no tests\b"
)
_JV_FAILED_RE = re.compile(r"\b(\d+)\s+(?:failed|errors?)\b", flags=re.I)
_JV_PASSED_RE = re.compile(r"\b(\d+)\s+passed\b", flags=re.I)
_JV_COUNT_RE = re.compile(
    r"\b\d+\s+(?:failed|passed|skipped|todo|total|errors?)\b",
    flags=re.I,
)
_CARGO_TEST_RE = re.compile(
    r"test result:\s+\w+\.\s+(\d+)\s+passed;\s+(\d+)\s+failed",
    flags=re.I,
)
_NODE_TEST_BLOCK_RE = re.compile(
    r"(?m)^[ \t]*(?:#|\u2139)[ \t]+tests[ \t]+(\d+)[ \t]*\n"
    r"(?:[ \t]*(?:#|\u2139)[ \t]+suites[ \t]+\d+[ \t]*\n)?"
    r"[ \t]*(?:#|\u2139)[ \t]+pass[ \t]+(\d+)[ \t]*\n"
    r"[ \t]*(?:#|\u2139)[ \t]+fail[ \t]+(\d+)[ \t]*\n"
    r"[ \t]*(?:#|\u2139)[ \t]+cancelled[ \t]+(\d+)[ \t]*\n"
    r"[ \t]*(?:#|\u2139)[ \t]+skipped[ \t]+(\d+)[ \t]*\n"
    r"[ \t]*(?:#|\u2139)[ \t]+todo[ \t]+(\d+)[ \t]*$"
)
_GO_TEST_OK_RE = re.compile(r"(?m)^ok\s+\S+")
_GO_TEST_FAIL_RE = re.compile(r"(?m)^FAIL\s+\S+")
_CANARY_RE = re.compile(r"(\d+)/(\d+)\s+can[aá]rios\s+aprovados", flags=re.I)


def _parse_jv_stream(stream_text: str) -> tuple[int, int] | None:
    """Extrai (descobertos, passados) da última linha de sumário Jest/Vitest."""
    matches = [
        m for m in _JEST_VITEST_LINE_RE.finditer(stream_text)
        if _JV_COUNT_RE.search(m.group(1))
    ]
    if not matches:
        return None
    tail = matches[-1].group(1)
    failed = sum(int(m.group(1)) for m in _JV_FAILED_RE.finditer(tail))
    m_pass = _JV_PASSED_RE.search(tail)
    passed = int(m_pass.group(1)) if m_pass else 0
    if failed == 0 and passed == 0:
        return 0, 0
    return passed + failed, passed


def _parse_unittest_output(combined: str) -> tuple[int, int] | None:
    """Extrai (descobertos, passados) do sumário Python unittest."""
    m_ut = list(_UNITTEST_RAN_RE.finditer(combined))
    if not m_ut:
        return None
    ran = int(m_ut[-1].group(1))
    failed_count = 0
    for m_f in _UNITTEST_FAIL_RE.finditer(combined):
        # lookbehind barra "expected failures=" de contar como failures=.
        for num in re.findall(r"(?<!expected )(?:failures|errors)=(\d+)", m_f.group(1), flags=re.I):
            failed_count += int(num)
    # banca r4 — H10: "Ran N" inclui os pulados, mas skip não executa
    # asserção — suíte 100% skip é vitória por tautologia. Pulados saem
    # dos descobertos E dos passados.
    skipped = sum(int(n) for n in _UNITTEST_SKIP_RE.findall(combined))
    # banca r4 — F2: expected failures fora dos descobertos (irmão do skip);
    # unexpected successes contam como falha (unittest sai != 0 neles).
    xfail = sum(int(n) for n in _UNITTEST_XFAIL_RE.findall(combined))
    usucc = sum(int(n) for n in _UNITTEST_USUCCESS_RE.findall(combined))
    discovered = max(0, ran - skipped - xfail)
    passed = max(0, discovered - failed_count - usucc)
    return discovered, passed


def _parse_node_test_output(combined: str) -> tuple[int, int] | None:
    """Extrai (descobertos, passados) de blocos `node --test` (spec `ℹ` ou TAP `#`)."""
    blocks = list(_NODE_TEST_BLOCK_RE.finditer(combined))
    if not blocks:
        return None
    passed = sum(int(m.group(2)) for m in blocks)
    failed = sum(int(m.group(3)) + int(m.group(4)) for m in blocks)
    return passed + failed, passed


def parse_test_runner_output(stdout: str, stderr: str) -> tuple[int, int]:
    """Extrai deterministicamente (testes_descobertos, testes_passados) da saída de um test runner."""
    out_clean = _ANSI_RE.sub("", (stdout or "").replace("\r\n", "\n").replace("\r", "\n"))
    err_clean = _ANSI_RE.sub("", (stderr or "").replace("\r\n", "\n").replace("\r", "\n"))
    combined = out_clean + "\n" + err_clean

    # 1. Python unittest ("Ran N tests in X.XXXs" — usa a última ocorrência).
    # banca r4 — H12: verificado ANTES do Jest. Um teste pode IMPRIMIR
    # "Tests: N passed" na saída; o regex do Jest, rodando primeiro sobre
    # stdout+stderr, casaria essa linha e inflaria a contagem de uma run
    # unittest. "Ran N tests in" é assinatura inequívoca de unittest.
    ut_res = _parse_unittest_output(combined)
    if ut_res is not None:
        return ut_res

    # 2. Jest / Vitest ("Tests: 1 failed, 4 passed, 5 total" ou Vitest 5
    # "Tests  53 failed | 5006 passed | 138 skipped (5197)").
    # Analisa ambos stdout e stderr de forma independente e escolhe fail-closed
    # se ambos emitirem linhas sumário (evita isca em qualquer dos streams).
    jv_cands = [res for res in (_parse_jv_stream(out_clean), _parse_jv_stream(err_clean)) if res is not None]
    if jv_cands:
        # Fail-closed: mais falhas (disc - pass) vence; empate prioriza (0, 0) / menor passed.
        return max(jv_cands, key=lambda pair: (pair[0] - pair[1], 1 if pair == (0, 0) else 0, -pair[1]))
    if _VITEST_EMPTY_RE.search(combined):
        return 0, 0

    # 3. Cargo test ("test result: ok. 12 passed; 0 failed")
    m_cargo = list(_CARGO_TEST_RE.finditer(combined))
    if m_cargo:
        passed = sum(int(m.group(1)) for m in m_cargo)
        failed = sum(int(m.group(2)) for m in m_cargo)
        return passed + failed, passed

    # 3b. Node.js native test runner (`node --test`, spec `ℹ` ou TAP `#`).
    node_res = _parse_node_test_output(combined)
    if node_res is not None:
        return node_res

    # 4. Canários Henke ("5/5 canários aprovados") — ÚLTIMO match: um
    # "N/M canários" plantado antes do placar real não pode inflar o total.
    m_can = list(_CANARY_RE.finditer(combined))
    if m_can:
        passed = int(m_can[-1].group(1))
        total = int(m_can[-1].group(2))
        return total, passed

    # 5. Pytest ("12 passed, 1 failed") — ÚLTIMO 'N passed': o sumário do
    # pytest é a última ocorrência na saída; primeiro-match inflava com
    # linha plantada antes dele.
    m_py = list(_PYTEST_RE.finditer(combined))
    if m_py:
        passed = int(m_py[-1].group(1))
        failed = sum(int(m.group(1)) for m in _PYTEST_FAIL_RE.finditer(combined))
        return passed + failed, passed

    # 6. Go test ("ok   pkg/foo 0.012s")
    go_ok = len(_GO_TEST_OK_RE.findall(combined))
    go_fail = len(_GO_TEST_FAIL_RE.findall(combined))
    if go_ok > 0 or go_fail > 0:
        return go_ok + go_fail, go_ok

    return 0, 0


_TEST_CMD_RE = re.compile(
    r"\b(pytest|jest|vitest|mocha|cargo\s+test|go\s+test|unittest|node(?:js)?(?:\.(?:exe|cmd|bat|com))?\s+(?:-\S+\s+)*--test(?![-\w])|npm\s+test|bun\s+test|pnpm\s+test|yarn\s+test)\b",
    re.IGNORECASE,
)

_NON_TEST_CMDS = {
    "echo", "print", "printf", "cat", "type", "git", "dir", "ls", "find", "grep",
    "head", "tail", "curl", "wget", "touch", "rm", "del", "mkdir", "cd", "cp",
    "mv", "copy", "move", "tar", "zip", "unzip", "sed", "awk",
}

_AL_MOD_CACHE = None


def _audit_ledger_mod():
    """audit_ledger por path explícito (fonte única de is_test_cmd — A13 v16)."""
    global _AL_MOD_CACHE
    if _AL_MOD_CACHE is not None:
        return _AL_MOD_CACHE
    try:
        import importlib.util as _ilu
        _p = Path(__file__).resolve().with_name("audit_ledger.py")
        _sp = _ilu.spec_from_file_location("henke_audit_ledger2", str(_p))
        _m = _ilu.module_from_spec(_sp) if _sp else None
        if _m is not None:
            _sp.loader.exec_module(_m)  # type: ignore[union-attr]
        _AL_MOD_CACHE = _m
    except Exception:
        _AL_MOD_CACHE = None
    return _AL_MOD_CACHE


def is_test_command(cmd_tokens: list[str], cmd_str: str) -> bool:
    """P1-02: classificador ÚNICO — audit_ledger.is_test_cmd via path
    explícito. O fallback local (~75 linhas de heurística própria) era a
    segunda fonte que o audit flagou: classificadores divergentes mintavam
    num caminho e não no outro. _al indisponível → False (nunca minta,
    fail-closed; o caller zera contagens de qualquer forma).
    `cmd_tokens` permanece na assinatura p/ compat dos call-sites."""
    del cmd_tokens  # classificação é por cmd_str — tokens eram do fallback
    _al = _audit_ledger_mod()
    if _al is not None and hasattr(_al, "is_test_cmd"):
        try:
            return bool(_al.is_test_cmd(cmd_str))
        except Exception:
            return False
    return False


def _kill_process_tree(proc: subprocess.Popen) -> None:
    """Derruba `proc` e todos os descendentes — subprocess.run(timeout)
    mata só o filho direto e abandona netos vivos (DS-12)."""
    if proc.poll() is not None:
        return
    if os.name == "nt":
        try:
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                           capture_output=True, timeout=20)
        except (OSError, subprocess.SubprocessError):
            try:
                proc.kill()
            except OSError:
                pass
    else:
        # start_new_session: o filho é líder do próprio grupo — killpg só
        # atinge a árvore dele, nunca o nosso (DS-15 do relatório wave6).
        try:
            import signal
            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
        except (ProcessLookupError, PermissionError, OSError):
            try:
                proc.kill()
            except OSError:
                pass


def _run_capture_tree(argv: list[str], *, cwd: Path, env: dict,
                      timeout_sec: float) -> tuple[int, bytes, bytes, bool]:
    """Executa comando sob ChildSupervisor (Job Object no Windows / PGID próprio no POSIX).
    Retorna (rc, stdout_bytes, stderr_bytes, timed_out) — o chamador registra o timeout
    no exec_log em vez de sair sem rastro (DS-12)."""
    child_env = dict(env) if env is not None else {}
    if os.name == "nt":
        for k in ("SystemRoot", "windir", "ComSpec", "PATHEXT"):
            if k in os.environ:
                child_env.setdefault(k, os.environ[k])
    if subprocess.Popen is not _STDLIB_POPEN:
        proc = subprocess.Popen(
            argv, cwd=str(cwd), env=child_env,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        )
        try:
            out, err = proc.communicate(timeout=float(timeout_sec))
            return int(proc.returncode or 0), out or b"", err or b"", False
        except subprocess.TimeoutExpired:
            _kill_process_tree(proc)
            return 124, b"", b"", True

    from henke.process_supervisor import ChildSupervisor

    with ChildSupervisor() as supervisor:
        handle = supervisor.start(argv, cwd=Path(cwd), env=child_env, max_output_bytes=None)
        res = supervisor.wait(handle, timeout_sec=float(timeout_sec))
    return res.returncode, res.raw_stdout, res.raw_stderr, res.timed_out


def _resolve_exec_timeout(repo_root: Path, cli_timeout: float | None) -> float:
    """Resolve o teto de timeout do `henke exec`.

    Ordem de precedência honesta:
      1. flag `--timeout N` (quando > 0);
      2. campo `timeout_sec` de `.henke/PROJECT.json` (quando numérico e > 0);
      3. fallback fixo de 180s.
    """
    # B1 (banca v13): --timeout nan/inf passava nas checagens e o subprocesso
    # nunca expirava — finito+positivo em ambas as fontes.
    # A13 (banca v14): timeout controlado pelo repo podia ser 1e9 — o stage
    # pendurava ~31 anos. Teto honesto de 1h.
    _CAP = 3600.0
    if (cli_timeout is not None and math.isfinite(cli_timeout)
            and cli_timeout > 0):
        return min(float(cli_timeout), _CAP)
    project_json = repo_root / ".henke" / "PROJECT.json"
    try:
        pdata = json.loads(project_json.read_text(encoding="utf-8"))
        val = pdata.get("timeout_sec") if isinstance(pdata, dict) else None
        if (isinstance(val, (int, float)) and not isinstance(val, bool)
                and math.isfinite(val) and val > 0):
            return min(float(val), _CAP)
    except Exception:
        pass  # PROJECT.json ausente/inválido -> fallback silencioso para 180s
    return 180.0
