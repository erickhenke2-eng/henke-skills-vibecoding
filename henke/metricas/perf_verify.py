#!/usr/bin/env python3
"""perf_verify.py — Verificador diferencial e estatístico de performance (Marco 5).

Prova simultaneamente:
  1. Ausência de segredos/tokens nas fixtures (bloqueio fail-closed exit 2 sem ecoar valor);
  2. Equivalência comportamental estrita entre baseline e candidata sobre entradas da
     fixture, fronteiras algébricas obrigatórias (±2^63, -0.0/+0.0, NaN, ±Inf, Unicode
     vazio/CJK/ZWJ/NFD), não-mutação in-place de argumentos e holdout isolado de 20%
     persistido atomicamente fora do código produtivo;
  3. Ganho estatístico real acima da banda empírica de ruído A/A em R >= 5 rodadas
     pareadas rotacionadas [Orig, Control_AA, Cand] sob ChildSupervisor, reprovando
     Verdict::Noise ou regressão de tempo/CPU com exit 1.

Códigos de saída (AGENTS.md §4):
  0  equivalência 100% aprovada E change_q3 < -band_aa sem regressão de CPU
  1  divergência semântica/exceção, mutação in-place, regressão ou Verdict::Noise
  2  erro de uso, fixture ilegível, segredo detectado ou falha de infraestrutura
  3  n/a explícito quando invocado em escopo sem alvos elegíveis declarados
"""
from __future__ import annotations

import argparse
import copy
import hashlib
import importlib
import importlib.util
import json
import math
import os
from pathlib import Path
import random
import re
import statistics
import sys
import tempfile
import time
from typing import Any, Callable

for _s in (sys.stdout, sys.stderr, sys.stdin):
    if hasattr(_s, "reconfigure"):
        try:
            _s.reconfigure(encoding="utf-8", errors="replace")
        except (OSError, ValueError):
            pass

_PKG_ROOT = Path(__file__).resolve().parents[2]
if str(_PKG_ROOT) not in sys.path:
    sys.path.insert(0, str(_PKG_ROOT))

from henke.process_supervisor import ChildSupervisor, TIMEOUT_RETURNCODE  # noqa: E402
from henke.rs_io import _atomic_write_json  # noqa: E402
from henke.state_paths import sanitized_child_env, state_dir  # noqa: E402
from henke.winpath import is_reparse_path, resolve_filesystem_path  # noqa: E402

BOUNDARY_INTS: tuple[int, ...] = (
    0,
    1,
    -1,
    (1 << 63) - 1,
    1 << 63,
    -(1 << 63) - 1,
)
BOUNDARY_FLOATS: tuple[float, ...] = (
    -0.0,
    0.0,
    float("nan"),
    float("inf"),
    float("-inf"),
)
BOUNDARY_STRINGS: tuple[str, ...] = (
    "",
    "漢字テスト",
    "👩‍💻🏳️‍🌈",
    "e\u0301",
    "\u00e9",
)

_SECRET_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("OPENAI_OR_API_KEY", re.compile(r"\bsk-[A-Za-z0-9_-]{16,}\b")),
    ("GITHUB_TOKEN", re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{16,}|github_pat_[A-Za-z0-9_]{16,})\b")),
    ("AWS_ACCESS_KEY", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")),
    ("GOOGLE_API_KEY", re.compile(r"\bAIza[0-9A-Za-z_-]{30,}\b")),
    ("SLACK_TOKEN", re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{12,}\b")),
    ("JWT_TOKEN", re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b")),
    ("PRIVATE_KEY_PEM", re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----")),
    ("BEARER_CREDENTIAL", re.compile(r"(?i)\bbearer\s+[A-Za-z0-9_\-./+=]{12,}")),
    (
        "CREDENTIAL_ASSIGNMENT",
        re.compile(
            r"(?i)\b(?:api[_-]?key|secret[_-]?key|access[_-]?token|auth[_-]?token|"
            r"client[_-]?secret|password|passwd|private[_-]?key)\b\s*[:=]\s*['\"]?[A-Za-z0-9_\-./+=]{8,}"
        ),
    ),
)
_SENSITIVE_DICT_KEYS = frozenset({
    "password", "passwd", "secret", "secret_key", "api_key", "apikey",
    "access_token", "auth_token", "private_key", "client_secret", "authorization",
})


class PerfUsageError(ValueError):
    """Erro de uso, fixture inválida ou segredo bloqueado (exit 2)."""


def find_secret_violations(payload: Any, raw_text: str = "") -> list[str]:
    """Retorna apenas os códigos das regras de segredo acionadas, nunca o valor."""
    hits: set[str] = set()
    if raw_text:
        for rule_id, pat in _SECRET_RULES:
            if pat.search(raw_text):
                hits.add(rule_id)

    def _walk(node: Any) -> None:
        if isinstance(node, str):
            for rule_id, pat in _SECRET_RULES:
                if pat.search(node):
                    hits.add(rule_id)
        elif isinstance(node, dict):
            for k, v in node.items():
                key_norm = str(k).strip().lower().replace("-", "_")
                if key_norm in _SENSITIVE_DICT_KEYS and isinstance(v, str) and len(v.strip()) >= 6:
                    hits.add("SENSITIVE_FIELD_KEY")
                _walk(k)
                _walk(v)
        elif isinstance(node, (list, tuple, set, frozenset)):
            for item in node:
                _walk(item)

    _walk(payload)
    return sorted(hits)


def _encode_json_safe(value: Any) -> Any:
    if isinstance(value, float):
        if math.isnan(value):
            return {"__perf_float__": "nan"}
        if math.isinf(value):
            return {"__perf_float__": "inf" if value > 0 else "-inf"}
        if value == 0.0 and math.copysign(1.0, value) < 0.0:
            return {"__perf_float__": "-0.0"}
        return value
    if isinstance(value, tuple):
        return {"__perf_tuple__": [_encode_json_safe(x) for x in value]}
    if isinstance(value, list):
        return [_encode_json_safe(x) for x in value]
    if isinstance(value, dict):
        return {str(k): _encode_json_safe(v) for k, v in value.items()}
    return value


def _decode_json_safe(value: Any) -> Any:
    if isinstance(value, dict):
        if set(value.keys()) == {"__perf_float__"}:
            tag = value["__perf_float__"]
            if tag == "-0.0":
                return -0.0
            if tag == "nan":
                return float("nan")
            if tag == "inf":
                return float("inf")
            if tag == "-inf":
                return float("-inf")
        if set(value.keys()) == {"__perf_tuple__"} and isinstance(value["__perf_tuple__"], list):
            return tuple(_decode_json_safe(x) for x in value["__perf_tuple__"])
        return {k: _decode_json_safe(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_decode_json_safe(x) for x in value]
    return value


def strict_equal(a: Any, b: Any, *, float_rel_tol: float = 0.0) -> bool:
    """Comparador estrito: type(a) is type(b), sinal de -0.0/+0.0 e NaN==NaN."""
    if type(a) is not type(b):
        return False
    if isinstance(a, float):
        if math.isnan(a) and math.isnan(b):
            return True
        if math.isnan(a) or math.isnan(b):
            return False
        if a == 0.0 and b == 0.0:
            return math.copysign(1.0, a) == math.copysign(1.0, b)
        if math.isinf(a) or math.isinf(b):
            return a == b
        if float_rel_tol > 0.0:
            return math.isclose(a, b, rel_tol=float_rel_tol, abs_tol=float_rel_tol)
        return a == b
    if isinstance(a, (list, tuple)):
        return len(a) == len(b) and all(
            strict_equal(x, y, float_rel_tol=float_rel_tol) for x, y in zip(a, b)
        )
    if isinstance(a, dict):
        if len(a) != len(b):
            return False
        b_items = list(b.items())
        used = [False] * len(b_items)
        for ka, va in a.items():
            matched = False
            for idx, (kb, vb) in enumerate(b_items):
                if not used[idx] and strict_equal(ka, kb) and strict_equal(
                    va, vb, float_rel_tol=float_rel_tol
                ):
                    used[idx] = True
                    matched = True
                    break
            if not matched:
                return False
        return True
    if isinstance(a, (set, frozenset)):
        if len(a) != len(b) or a != b:
            return False
        return all(
            any(strict_equal(x, y) for y in b) for x in a
        )
    return a == b


def _normalize_case(entry: Any) -> tuple[tuple[Any, ...], dict[str, Any]]:
    decoded = _decode_json_safe(entry)
    if isinstance(decoded, dict) and ("args" in decoded or "kwargs" in decoded):
        raw_args = decoded.get("args", [])
        raw_kwargs = decoded.get("kwargs", {})
        if not isinstance(raw_args, (list, tuple)) or not isinstance(raw_kwargs, dict):
            raise PerfUsageError("Cada caso deve conter 'args' (lista) e 'kwargs' (objeto).")
        return tuple(raw_args), dict(raw_kwargs)
    if isinstance(decoded, (list, tuple)):
        return tuple(decoded), {}
    return (decoded,), {}


def _boundary_variants_for_value(val: Any, rng: random.Random) -> list[Any]:
    if isinstance(val, bool):
        return [False, True]
    if isinstance(val, int):
        return list(BOUNDARY_INTS) + [rng.randint(10_000, 99_999)]
    if isinstance(val, float):
        return list(BOUNDARY_FLOATS)
    if isinstance(val, str):
        return list(BOUNDARY_STRINGS)
    if isinstance(val, (list, tuple)):
        ctor = tuple if isinstance(val, tuple) else list
        out: list[Any] = [ctor()]
        sample = next((x for x in val if x is not None), 0)
        if isinstance(sample, bool):
            out.append(ctor([False, True, False]))
        elif isinstance(sample, int):
            out.append(ctor(BOUNDARY_INTS))
            out.append(ctor([1 << 63, 1 << 63, -(1 << 63) - 1, 0, 1, -1]))
            pert = [rng.randint(-5000, 5000) for _ in range(max(8, min(len(val), 64)))]
            out.append(ctor(pert))
        elif isinstance(sample, float):
            out.append(ctor(BOUNDARY_FLOATS))
            out.append(ctor([-0.0, 0.0, 1.5, -1.5]))
        elif isinstance(sample, str):
            out.append(ctor(BOUNDARY_STRINGS))
        return out
    return []


def synthesize_boundary_cases(
    cases: list[tuple[tuple[Any, ...], dict[str, Any]]],
) -> tuple[list[tuple[tuple[Any, ...], dict[str, Any]]], list[tuple[tuple[Any, ...], dict[str, Any]]]]:
    """Gera casos de fronteira algébrica obrigatória e sondas fora-da-amostra."""
    rng = random.Random(0x48454E4B)
    if not cases:
        scalars = [*BOUNDARY_INTS, *BOUNDARY_FLOATS, *BOUNDARY_STRINGS]
        return ([((v,), {}) for v in scalars], [])

    boundaries: list[tuple[tuple[Any, ...], dict[str, Any]]] = []
    out_of_sample: list[tuple[tuple[Any, ...], dict[str, Any]]] = []
    template_args, template_kwargs = cases[0]

    for pos, val in enumerate(template_args):
        variants = _boundary_variants_for_value(val, rng)
        for idx, rep in enumerate(variants):
            mut_args = list(copy.deepcopy(template_args))
            mut_args[pos] = rep
            item = (tuple(mut_args), copy.deepcopy(template_kwargs))
            if idx == len(variants) - 1 and isinstance(val, (int, list, tuple)):
                out_of_sample.append(item)
            else:
                boundaries.append(item)

    for key, val in sorted(template_kwargs.items()):
        for rep in _boundary_variants_for_value(val, rng):
            mut_kw = copy.deepcopy(template_kwargs)
            mut_kw[key] = rep
            boundaries.append((copy.deepcopy(template_args), mut_kw))

    return boundaries, out_of_sample


def load_cases_file(cases_path: Path) -> list[tuple[tuple[Any, ...], dict[str, Any]]]:
    p = Path(cases_path)
    if not p.is_file() or is_reparse_path(p):
        raise PerfUsageError(f"Arquivo de casos inválido ou inexistente: {p}")
    try:
        raw_text = p.read_text(encoding="utf-8")
        data = json.loads(raw_text)
    except (OSError, ValueError) as exc:
        raise PerfUsageError(f"Falha ao ler JSON de casos ({type(exc).__name__}).") from exc

    secret_hits = find_secret_violations(data, raw_text=raw_text)
    if secret_hits:
        raise PerfUsageError(
            f"SECRET-IN-FIXTURE: padrões sensíveis detectados ({', '.join(secret_hits)}); "
            "valores omitidos por segurança."
        )

    raw_list = data.get("cases") if isinstance(data, dict) and "cases" in data else data
    if not isinstance(raw_list, list) or not raw_list:
        raise PerfUsageError("A fixture de casos deve conter uma lista não-vazia.")
    return [_normalize_case(item) for item in raw_list]


def partition_and_persist_holdout(
    cases: list[tuple[tuple[Any, ...], dict[str, Any]]],
    holdout_path: Path,
) -> tuple[list[tuple[tuple[Any, ...], dict[str, Any]]], list[tuple[tuple[Any, ...], dict[str, Any]]]]:
    """Particiona 20% determinístico para holdout e persiste via _atomic_write_json."""
    if is_reparse_path(holdout_path):
        raise PerfUsageError("Caminho de holdout não pode ser symlink/junction.")

    hold_indices = {i for i in range(len(cases)) if i % 5 == 4}
    if not hold_indices and len(cases) >= 2:
        hold_indices = {len(cases) - 1}

    train = [c for i, c in enumerate(cases) if i not in hold_indices]
    holdout = [c for i, c in enumerate(cases) if i in hold_indices]
    if not train:
        train = list(cases)

    extra_holdout: list[tuple[tuple[Any, ...], dict[str, Any]]] = []
    if holdout_path.is_file():
        try:
            raw_hold = holdout_path.read_text(encoding="utf-8")
            parsed_hold = json.loads(raw_hold)
        except (OSError, ValueError) as exc:
            raise PerfUsageError(f"Holdout existente ilegível ({type(exc).__name__}).") from exc
        sec = find_secret_violations(parsed_hold, raw_text=raw_hold)
        if sec:
            raise PerfUsageError(
                f"SECRET-IN-HOLDOUT: padrões sensíveis detectados ({', '.join(sec)}); "
                "valores omitidos por segurança."
            )
        entries = parsed_hold.get("holdout_cases", []) if isinstance(parsed_hold, dict) else parsed_hold
        if isinstance(entries, list):
            extra_holdout = [_normalize_case(e) for e in entries]

    combined_holdout: list[tuple[tuple[Any, ...], dict[str, Any]]] = []
    encoded_cases: list[dict[str, Any]] = []
    seen_holdout_keys: set[str] = set()
    for a, kw in holdout + extra_holdout:
        enc_item = {"args": _encode_json_safe(list(a)), "kwargs": _encode_json_safe(kw)}
        canon_key = json.dumps(enc_item, sort_keys=True, separators=(",", ":"))
        if canon_key not in seen_holdout_keys:
            seen_holdout_keys.add(canon_key)
            combined_holdout.append((a, kw))
            encoded_cases.append(enc_item)

    payload = {
        "schema_version": "1.0",
        "holdout_count": len(combined_holdout),
        "holdout_cases": encoded_cases,
    }
    _atomic_write_json(holdout_path, payload)
    return train, combined_holdout


def _invoke_guarded(fn: Callable[..., Any], args: tuple[Any, ...], kwargs: dict[str, Any]) -> tuple[str, Any, tuple[Any, ...], dict[str, Any]]:
    call_args = copy.deepcopy(args)
    call_kwargs = copy.deepcopy(kwargs)
    try:
        val = fn(*call_args, **call_kwargs)
        return ("return", val, call_args, call_kwargs)
    except Exception as exc:
        return ("exception", type(exc), call_args, call_kwargs)
    except BaseException as exc:
        return ("base_exception", type(exc).__name__, call_args, call_kwargs)


def _describe_safe_type(val: Any) -> str:
    if isinstance(val, float):
        if math.isnan(val):
            return "float(nan)"
        if val == 0.0:
            return "float(-0.0)" if math.copysign(1.0, val) < 0 else "float(+0.0)"
    return type(val).__name__


def evaluate_equivalence(
    base_fn: Callable[..., Any],
    cand_fn: Callable[..., Any],
    buckets: list[tuple[str, list[tuple[tuple[Any, ...], dict[str, Any]]], bool]],
    *,
    float_rel_tol: float = 0.0,
) -> dict[str, Any]:
    """Executa verificação diferencial completa (train + fronteiras + holdout redigido)."""
    total_checked = 0
    failures: list[dict[str, Any]] = []

    for bucket_name, case_list, redact in buckets:
        for idx, (args, kwargs) in enumerate(case_list):
            total_checked += 1
            snap_args = copy.deepcopy(args)
            snap_kwargs = copy.deepcopy(kwargs)

            b_kind, b_out, b_post_a, b_post_kw = _invoke_guarded(base_fn, args, kwargs)
            c_kind, c_out, c_post_a, c_post_kw = _invoke_guarded(cand_fn, args, kwargs)

            if b_kind == "base_exception" or c_kind == "base_exception":
                failures.append({
                    "bucket": bucket_name,
                    "case_index": idx,
                    "reason": "non_exception_base_raised",
                    "detail": "<redacted>" if redact else f"base={b_kind}, cand={c_kind}",
                })
                continue

            base_mutated = not (
                strict_equal(b_post_a, snap_args) and strict_equal(b_post_kw, snap_kwargs)
            )
            cand_matches_post = (
                strict_equal(c_post_a, b_post_a) and strict_equal(c_post_kw, b_post_kw)
            )
            if (not base_mutated and not (
                strict_equal(c_post_a, snap_args) and strict_equal(c_post_kw, snap_kwargs)
            )) or (base_mutated and not cand_matches_post):
                failures.append({
                    "bucket": bucket_name,
                    "case_index": idx,
                    "reason": "in_place_argument_mutation",
                    "detail": "<holdout-redacted>" if redact else "candidata mutou argumentos de entrada in-place",
                })
                continue

            if b_kind != c_kind:
                failures.append({
                    "bucket": bucket_name,
                    "case_index": idx,
                    "reason": "exception_vs_return_mismatch",
                    "detail": "<holdout-redacted>" if redact else f"base={b_kind}, cand={c_kind}",
                })
                continue

            if b_kind == "exception":
                if b_out is not c_out:
                    failures.append({
                        "bucket": bucket_name,
                        "case_index": idx,
                        "reason": "exception_class_mismatch",
                        "detail": (
                            "<holdout-redacted>"
                            if redact
                            else f"base={b_out.__name__}, cand={c_out.__name__}"
                        ),
                    })
                continue

            if not strict_equal(b_out, c_out, float_rel_tol=float_rel_tol):
                failures.append({
                    "bucket": bucket_name,
                    "case_index": idx,
                    "reason": "value_or_type_mismatch",
                    "detail": (
                        "<holdout-redacted>"
                        if redact
                        else f"base_type={_describe_safe_type(b_out)}, cand_type={_describe_safe_type(c_out)}"
                    ),
                })

    return {
        "ok": len(failures) == 0,
        "total_cases_checked": total_checked,
        "failures_count": len(failures),
        "failures": failures[:10],
    }


def load_callable_target(spec_str: str) -> Callable[..., Any]:
    """Carrega `<arquivo.py>::<func>` ou `<modulo.python>::<func>`."""
    sep = "::" if "::" in spec_str else (":" if ":" in spec_str and not Path(spec_str).is_file() else "")
    if sep == ":" and len(spec_str) > 2 and spec_str[1] == ":" and "::" not in spec_str:
        # Caminho Windows C:\foo\bar.py:func
        last_colon = spec_str.rfind(":")
        if last_colon <= 1:
            raise PerfUsageError(f"Alvo inválido (use <arquivo.py>::<funcao>): {spec_str}")
        mod_part, fn_name = spec_str[:last_colon], spec_str[last_colon + 1 :]
    elif sep:
        mod_part, fn_name = spec_str.split(sep, 1)
    else:
        raise PerfUsageError(f"Alvo inválido (use <arquivo.py>::<funcao>): {spec_str}")

    mod_part = mod_part.strip()
    fn_name = fn_name.strip()
    if not mod_part or not fn_name:
        raise PerfUsageError(f"Alvo incompleto: {spec_str}")

    cand_file = Path(mod_part)
    if cand_file.suffix == ".py" or cand_file.is_file():
        if not cand_file.is_file() or is_reparse_path(cand_file):
            raise PerfUsageError(f"Módulo-alvo inexistente ou inseguro: {cand_file}")
        resolved = resolve_filesystem_path(cand_file)
        mod_hash = hashlib.sha256(str(resolved).encode("utf-8")).hexdigest()[:12]
        spec = importlib.util.spec_from_file_location(f"_perf_target_{mod_hash}", resolved)
        if spec is None or spec.loader is None:
            raise PerfUsageError(f"Não foi possível carregar spec de {resolved}")
        module = importlib.util.module_from_spec(spec)
        parent_str = str(resolved.parent)
        added = False
        if parent_str not in sys.path:
            sys.path.insert(0, parent_str)
            added = True
        try:
            spec.loader.exec_module(module)
        finally:
            if added and parent_str in sys.path:
                sys.path.remove(parent_str)
    else:
        try:
            module = importlib.import_module(mod_part)
        except Exception as exc:
            raise PerfUsageError(f"Falha ao importar módulo '{mod_part}': {type(exc).__name__}") from exc

    fn = getattr(module, fn_name, None)
    if not callable(fn):
        raise PerfUsageError(f"Símbolo '{fn_name}' não é invocável em '{mod_part}'.")
    return fn


def _quartiles(values: list[float]) -> tuple[float, float, float]:
    ordered = sorted(values)
    n = len(ordered)
    if n == 0:
        return (0.0, 0.0, 0.0)
    if n == 1:
        v = ordered[0]
        return (v, v, v)
    med = float(statistics.median(ordered))
    mid = n // 2
    lower = ordered[:mid]
    upper = ordered[mid + (1 if n % 2 == 1 else 0) :]
    q1 = float(statistics.median(lower)) if lower else ordered[0]
    q3 = float(statistics.median(upper)) if upper else ordered[-1]
    return (q1, med, q3)


def _measure_inproc_slice(
    fn: Callable[..., Any],
    cases: list[tuple[tuple[Any, ...], dict[str, Any]]],
    iters: int,
) -> tuple[int, int]:
    prepared = [
        ([copy.deepcopy(a) for a, _ in cases], [copy.deepcopy(kw) for _, kw in cases])
        for _ in range(iters)
    ]
    c0 = time.process_time_ns()
    w0 = time.perf_counter_ns()
    for args_list, kw_list in prepared:
        for a, kw in zip(args_list, kw_list):
            fn(*a, **kw)
    wall_ns = max(1, time.perf_counter_ns() - w0)
    cpu_ns = max(0, time.process_time_ns() - c0)
    return wall_ns, cpu_ns


def _calibrate_iters(
    fn: Callable[..., Any],
    cases: list[tuple[tuple[Any, ...], dict[str, Any]]],
    target_ns: int = 25_000_000,
) -> int:
    wall_1, _ = _measure_inproc_slice(fn, cases, 1)
    if wall_1 >= target_ns:
        return 1
    est = max(1, min(5000, int(target_ns // max(wall_1, 1))))
    return est


def _run_worker_bench(target_spec: str, cases_file: Path, iters: int) -> int:
    fn = load_callable_target(target_spec)
    cases = load_cases_file(cases_file)
    _measure_inproc_slice(fn, cases, 1)
    used_iters = _calibrate_iters(fn, cases) if iters <= 0 else iters
    wall_ns, cpu_ns = _measure_inproc_slice(fn, cases, used_iters)
    print(json.dumps({"wall_ns": wall_ns, "cpu_ns": cpu_ns, "iters": used_iters}))
    return 0


def _measure_supervised_worker(
    sup: ChildSupervisor,
    target_spec: str,
    cases_file: Path,
    iters: int,
    cwd: Path,
    env: dict[str, str],
    timeout_sec: float,
) -> tuple[int, int, int]:
    cmd = [
        sys.executable,
        "-EsB",
        str(Path(__file__).resolve()),
        "--_worker-bench",
        "--target",
        target_spec,
        "--cases-file",
        str(cases_file),
        "--iters",
        str(iters),
    ]
    child = sup.start(cmd, cwd=cwd, env=env)
    res = sup.wait(child, timeout_sec=timeout_sec)
    if res.timed_out or res.returncode == TIMEOUT_RETURNCODE:
        raise PerfUsageError(f"Benchmark excedeu timeout ({timeout_sec}s) sob ChildSupervisor.")
    if res.returncode != 0:
        raise PerfUsageError(f"Worker de benchmark falhou (exit {res.returncode}).")
    try:
        payload = json.loads((res.stdout or "").strip().splitlines()[-1])
        return int(payload["wall_ns"]), int(payload["cpu_ns"]), int(payload["iters"])
    except (IndexError, KeyError, ValueError) as exc:
        raise PerfUsageError("Saída malformada do worker supervisionado.") from exc


def run_paired_benchmark(
    baseline: str | Callable[..., Any],
    candidate: str | Callable[..., Any],
    bench_cases: list[tuple[tuple[Any, ...], dict[str, Any]]],
    *,
    rounds: int = 5,
    timeout_sec: float = 60.0,
    repo_root: Path | None = None,
) -> dict[str, Any]:
    """Executa warm-up descartado + R >= 5 rodadas rotacionadas [Orig, Control_AA, Cand]."""
    if int(rounds) < 5:
        raise PerfUsageError(f"--rounds deve ser >= 5 para validade estatística (recebido {rounds}).")
    n_rounds = int(rounds)
    cwd = resolve_filesystem_path(repo_root) if repo_root else Path.cwd()

    orig_walls: list[int] = []
    ctrl_walls: list[int] = []
    cand_walls: list[int] = []
    orig_cpus: list[int] = []
    cand_cpus: list[int] = []

    use_subproc = isinstance(baseline, str) and isinstance(candidate, str)
    if use_subproc:
        env = sanitized_child_env(cwd)
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        with tempfile.TemporaryDirectory(prefix="henke_perf_bench_") as td, ChildSupervisor() as sup:
            cases_file = resolve_filesystem_path(Path(td)) / "bench_cases.json"
            _atomic_write_json(
                cases_file,
                {
                    "cases": [
                        {"args": _encode_json_safe(list(a)), "kwargs": _encode_json_safe(kw)}
                        for a, kw in bench_cases
                    ]
                },
            )
            # Warm-up descartado + calibração de iterações sobre o baseline.
            _, _, iters = _measure_supervised_worker(
                sup, str(baseline), cases_file, 0, cwd, env, timeout_sec
            )
            _measure_supervised_worker(
                sup, str(candidate), cases_file, iters, cwd, env, timeout_sec
            )

            base_order = ["orig", "control_aa", "cand"]
            for r in range(n_rounds):
                rot = r % 3
                order = base_order[rot:] + base_order[:rot]
                round_res: dict[str, tuple[int, int]] = {}
                for side in order:
                    spec_str = str(candidate) if side == "cand" else str(baseline)
                    w_ns, c_ns, _ = _measure_supervised_worker(
                        sup, spec_str, cases_file, iters, cwd, env, timeout_sec
                    )
                    round_res[side] = (w_ns, c_ns)
                orig_walls.append(round_res["orig"][0])
                orig_cpus.append(round_res["orig"][1])
                ctrl_walls.append(round_res["control_aa"][0])
                cand_walls.append(round_res["cand"][0])
                cand_cpus.append(round_res["cand"][1])
    else:
        base_fn = load_callable_target(baseline) if isinstance(baseline, str) else baseline
        cand_fn = load_callable_target(candidate) if isinstance(candidate, str) else candidate
        iters = _calibrate_iters(base_fn, bench_cases)
        _measure_inproc_slice(base_fn, bench_cases, iters)
        _measure_inproc_slice(cand_fn, bench_cases, iters)

        base_order = ["orig", "control_aa", "cand"]
        for r in range(n_rounds):
            rot = r % 3
            order = base_order[rot:] + base_order[:rot]
            round_res = {}
            for side in order:
                fn = cand_fn if side == "cand" else base_fn
                round_res[side] = _measure_inproc_slice(fn, bench_cases, iters)
            orig_walls.append(round_res["orig"][0])
            orig_cpus.append(round_res["orig"][1])
            ctrl_walls.append(round_res["control_aa"][0])
            cand_walls.append(round_res["cand"][0])
            cand_cpus.append(round_res["cand"][1])

    aa_pcts = [
        ((ctrl - orig) / max(orig, 1)) * 100.0
        for orig, ctrl in zip(orig_walls, ctrl_walls)
    ]
    change_pcts = [
        ((cand - orig) / max(orig, 1)) * 100.0
        for orig, cand in zip(orig_walls, cand_walls)
    ]

    aa_q1, aa_med, aa_q3 = _quartiles(aa_pcts)
    ch_q1, ch_med, ch_q3 = _quartiles(change_pcts)
    band_aa = max(abs(aa_q1), abs(aa_q3), 1.0)

    orig_med_ns = float(statistics.median(orig_walls))
    cand_med_ns = float(statistics.median(cand_walls))
    orig_cpu_med = float(statistics.median(orig_cpus))
    cand_cpu_med = float(statistics.median(cand_cpus))

    looks_faster = bool(ch_q3 < -band_aa and ch_med < -band_aa)
    cpu_regression = bool(
        looks_faster
        and orig_cpu_med >= 35_000_000
        and cand_cpu_med > max(orig_cpu_med * 1.35, orig_cpu_med + 35_000_000)
    )
    if cpu_regression:
        verdict = "cpu_regression"
    elif looks_faster:
        verdict = "faster"
    elif ch_q1 > band_aa:
        verdict = "slower"
    else:
        verdict = "noise"

    speedup = round(orig_med_ns / max(cand_med_ns, 1.0), 3)
    return {
        "rounds": n_rounds,
        "iters_per_round": iters,
        "supervised_subprocess": use_subproc,
        "baseline_median_ms": round(orig_med_ns / 1_000_000.0, 4),
        "candidate_median_ms": round(cand_med_ns / 1_000_000.0, 4),
        "speedup": speedup,
        "aa_iqr_pct": {"q1": round(aa_q1, 3), "median": round(aa_med, 3), "q3": round(aa_q3, 3)},
        "change_iqr_pct": {"q1": round(ch_q1, 3), "median": round(ch_med, 3), "q3": round(ch_q3, 3)},
        "band_aa_pct": round(band_aa, 3),
        "cpu_median_ms": {
            "baseline": round(orig_cpu_med / 1_000_000.0, 4),
            "candidate": round(cand_cpu_med / 1_000_000.0, 4),
        },
        "cpu_regression": cpu_regression,
        "verdict": verdict,
    }


def _default_holdout_path(repo_root: Path | None, label: str) -> Path:
    base = state_dir(repo_root or Path.cwd())
    slug = hashlib.sha256(label.encode("utf-8")).hexdigest()[:16]
    return base / "perf-holdout" / f"{slug}.holdout.json"


def verify_performance(
    baseline: str | Callable[..., Any] | None,
    candidate: str | Callable[..., Any] | None,
    cases: list[Any] | Path | str | None = None,
    *,
    holdout_path: Path | str | None = None,
    rounds: int = 5,
    float_rel_tol: float = 0.0,
    timeout_sec: float = 60.0,
    repo_root: Path | None = None,
) -> dict[str, Any]:
    """API principal de verificação diferencial + estatística do Marco 5."""
    if baseline is None and candidate is None:
        return {
            "status": "not_applicable",
            "exit_code": 3,
            "reason": "no_eligible_targets",
        }
    if baseline is None or candidate is None:
        raise PerfUsageError("Ambos 'baseline' e 'candidate' são obrigatórios.")

    if isinstance(cases, (Path, str)):
        norm_cases = load_cases_file(Path(cases))
    elif isinstance(cases, list):
        sec = find_secret_violations(cases)
        if sec:
            raise PerfUsageError(
                f"SECRET-IN-FIXTURE: padrões sensíveis detectados ({', '.join(sec)}); "
                "valores omitidos por segurança."
            )
        if not cases:
            raise PerfUsageError("A lista de casos não pode ser vazia.")
        norm_cases = [_normalize_case(c) for c in cases]
    else:
        raise PerfUsageError("Uma fixture 'cases' (arquivo JSON ou lista) é obrigatória.")

    base_fn = load_callable_target(baseline) if isinstance(baseline, str) else baseline
    cand_fn = load_callable_target(candidate) if isinstance(candidate, str) else candidate
    if not callable(base_fn) or not callable(cand_fn):
        raise PerfUsageError("Alvos baseline/candidate devem ser invocáveis.")

    label = f"{baseline}|{candidate}"
    resolved_holdout = (
        Path(holdout_path) if holdout_path is not None else _default_holdout_path(repo_root, label)
    )
    train_cases, holdout_cases = partition_and_persist_holdout(norm_cases, resolved_holdout)
    boundary_cases, perturbed_holdout = synthesize_boundary_cases(norm_cases)

    eq = evaluate_equivalence(
        base_fn,
        cand_fn,
        [
            ("train", train_cases, False),
            ("algebraic_boundaries", boundary_cases, False),
            ("holdout", holdout_cases, True),
            ("perturbed_holdout", perturbed_holdout, True),
        ],
        float_rel_tol=float_rel_tol,
    )
    if not eq["ok"]:
        return {
            "status": "failed_equivalence",
            "exit_code": 1,
            "holdout_path": str(resolved_holdout),
            "equivalence": eq,
            "benchmark": None,
        }

    bench = run_paired_benchmark(
        baseline,
        candidate,
        train_cases,
        rounds=rounds,
        timeout_sec=timeout_sec,
        repo_root=repo_root,
    )
    passed = bench["verdict"] == "faster"
    return {
        "status": "verified" if passed else f"failed_{bench['verdict']}",
        "exit_code": 0 if passed else 1,
        "holdout_path": str(resolved_holdout),
        "equivalence": eq,
        "benchmark": bench,
    }


def main(argv: list[str] | None = None) -> int:
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    if "--_worker-bench" in raw_argv:
        wp = argparse.ArgumentParser(add_help=False)
        wp.add_argument("--_worker-bench", action="store_true")
        wp.add_argument("--target", required=True)
        wp.add_argument("--cases-file", type=Path, required=True)
        wp.add_argument("--iters", type=int, default=0)
        wargs = wp.parse_args(raw_argv)
        return _run_worker_bench(wargs.target, wargs.cases_file, wargs.iters)

    ap = argparse.ArgumentParser(
        description="Portão determinístico de equivalência diferencial e benchmark pareado A/A."
    )
    ap.add_argument("--baseline", default=None, help="Alvo de referência (<arquivo.py>::<func>)")
    ap.add_argument("--candidate", default=None, help="Alvo candidato (<arquivo.py>::<func>)")
    ap.add_argument("--cases", type=Path, default=None, help="Arquivo JSON de casos sintéticos")
    ap.add_argument("--holdout", type=Path, default=None, help="Arquivo externo de holdout (20%)")
    ap.add_argument("--rounds", type=int, default=5, help="Rodadas rotacionadas (mínimo 5)")
    ap.add_argument("--float-rel-tol", type=float, default=0.0, help="Tolerância relativa opt-in p/ float")
    ap.add_argument("--timeout", type=float, default=60.0, help="Timeout por subprocesso (s)")
    ap.add_argument("--repo", type=Path, default=None, help="Raiz do repositório (opcional)")
    ap.add_argument("--no-targets", action="store_true", help="Declara escopo sem alvos elegíveis (exit 3)")
    ap.add_argument("--json", action="store_true", help="Emite relatório JSON completo")
    args = ap.parse_args(raw_argv)

    if args.no_targets or (args.baseline is None and args.candidate is None and args.cases is None):
        report = {
            "status": "not_applicable",
            "exit_code": 3,
            "reason": "no_eligible_targets",
        }
        if args.json:
            print(json.dumps(report, ensure_ascii=False, indent=2))
        else:
            print("N/A: nenhum alvo elegível de performance declarado no escopo.")
        return 3

    try:
        report = verify_performance(
            args.baseline,
            args.candidate,
            args.cases,
            holdout_path=args.holdout,
            rounds=args.rounds,
            float_rel_tol=args.float_rel_tol,
            timeout_sec=args.timeout,
            repo_root=args.repo,
        )
    except PerfUsageError as exc:
        if args.json:
            print(json.dumps({"status": "error", "exit_code": 2, "error": str(exc)}, ensure_ascii=False))
        else:
            print(f"ERRO: {exc}", file=sys.stderr)
        return 2

    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        eq = report["equivalence"]
        bench = report["benchmark"]
        if bench is None:
            print(
                f"REPROVADO (equivalência): {eq['failures_count']} falha(s) em "
                f"{eq['total_cases_checked']} casos — {eq['failures'][0]['reason']} "
                f"({eq['failures'][0]['bucket']})."
            )
        else:
            print(
                f"{'APROVADO' if report['exit_code'] == 0 else 'REPROVADO'} "
                f"(verdict={bench['verdict']}): speedup={bench['speedup']}x | "
                f"change_q3={bench['change_iqr_pct']['q3']}% vs -band_aa=-{bench['band_aa_pct']}% | "
                f"equivalência={eq['total_cases_checked']}/{eq['total_cases_checked']}."
            )
    return int(report["exit_code"])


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
    try:
        _code = main()
    except SystemExit as _exc:
        _code = _exc.code if isinstance(_exc.code, int) else (0 if _exc.code is None else 1)
    except KeyboardInterrupt:
        _code = 2
    except BaseException as _exc:
        try:
            print(f"error: internal failure: {type(_exc).__name__}: {_exc}", file=sys.stderr)
        except BaseException:
            pass
        _code = 2
    for _stream, _fd in ((sys.stdout, 1), (sys.stderr, 2)):
        try:
            if _stream is not None:
                _stream.flush()
        except BaseException:
            if _code in (0, 1):
                _code = 2
            try:
                os.dup2(os.open(os.devnull, os.O_WRONLY), _fd)
            except BaseException:
                pass
    sys.exit(_code)
