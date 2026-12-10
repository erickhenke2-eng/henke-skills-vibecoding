"""Testes bilaterais do Lote 1 — Custódia, Pacote Regular, Caminhos Windows,
Isolamento Hermético de Sidecars e IO Atômico (`spec-lote1-custodia-paths-io.md`).

Cobre os pares permitido vs hostil de RC-01, RC-02, RC-03, RC-05/VETO-05 e RC-06:
- Pacote regular `henke/__init__.py` + vínculo `setattr(henke, rs_*)` em Python 3.10–3.12;
- Normalização `8.3` / `\\\\?\\` (`resolve_filesystem_path`), `safe_regular_file` e `is_reparse_path`;
- Bloqueio de NTFS junctions (`mklink /J`) e hardlinks (`st_nlink > 1`) em runs/evidências/eventos;
- Rejeição de overrides relativos (`HENKE_STATE_DIR`, `HENKE_SECRET_DIR`, `HENKE_CACHE_DIR`, `HENKE_CONFIG_DIR`);
- Isolamento hermético de `rs_io._config_dir()` (zero sidecars em `%APPDATA%\\henke` quando isolado);
- Chaveamento composto `(repo_anchor_key, canonical_state_dir_hash)` nas 4 famílias
  (`exec-tips/`, `anchors/`, `evidence-manifest/`, `events-tips/`) + anti-truncamento;
- Escrita atômica sob 6 threads × 15 iterações, backoff curto em `WinError 5/32`,
  reap de lock órfão same-PID e fidelidade de `event_store.migrate` / `rebuild_derived`.
"""
from __future__ import annotations

import concurrent.futures
import ctypes
from datetime import datetime, timedelta, timezone
import importlib
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import henke  # noqa: E402
from henke.winpath import (  # noqa: E402
    PathSafetyError,
    canonical_path,
    is_reparse_path,
    resolve_filesystem_path,
    safe_regular_file,
)
from henke.state_paths import (  # noqa: E402
    cache_root,
    sanitized_child_env,
    secret_dir,
    secret_key_name,
    state_dir,
)
from henke.rs_io import (  # noqa: E402
    _UNLINK_FAILED,
    _atomic_write_json,
    _config_dir,
    _file_lock,
    _repo_root_for_run,
    atomic_write_bytes,
)
from henke.rs_git import git_clean  # noqa: E402
from henke.rs_custody import (  # noqa: E402
    _append_evidence_manifest,
    _evidence_manifest_path,
    _exec_tip_path,
    _exec_tip_path_legacy,
    _legacy_evidence_manifest_path,
    _load_evidence_manifest,
    _same_repo_path,
    _uses_default_state_dir,
    load_anchor_sidecar,
    load_exec_tip,
    record_exec_tip,
    verify_approval_token,
    write_anchor_sidecar,
)
from henke.rs_verify import derive_run_outcome, verify_run_file  # noqa: E402
from henke.rs_mutations import _validate_run_target, init_run, record_gate  # noqa: E402
from henke.cli_exec import record_gate_with_exec_link  # noqa: E402
from henke import _isoboot, auto_custody, event_store, henke_session, run_state  # noqa: E402


def _clean_tree(target: Path) -> None:
    if not target.exists() and not target.is_symlink():
        return
    if os.name == "nt":
        for root_s, dirs, _ in os.walk(str(target), topdown=True):
            keep: list[str] = []
            for d in dirs:
                dp = Path(root_s) / d
                if is_reparse_path(dp):
                    subprocess.run(["cmd.exe", "/c", "rmdir", str(dp)], capture_output=True)  # hazard-ok: SHELL-INJECTION — limpeza de junction NTFS de teste com argv fixo sem shell=True
                else:
                    keep.append(d)
            dirs[:] = keep

    def _onerror(func, p, _exc):
        try:
            os.chmod(p, 0o600)
            func(p)
        except OSError:
            pass

    shutil.rmtree(target, onerror=_onerror)


def _init_git_repo(repo: Path) -> str:
    repo.mkdir(parents=True, exist_ok=True)
    env = sanitized_child_env()
    env.update({
        "GIT_AUTHOR_NAME": "Fenix Test",
        "GIT_AUTHOR_EMAIL": "fenix@henke.local",
        "GIT_COMMITTER_NAME": "Fenix Test",
        "GIT_COMMITTER_EMAIL": "fenix@henke.local",
    })
    subprocess.run(["git", "init", "-q"], cwd=str(repo), env=env, check=True, capture_output=True)
    (repo / "README.md").write_text("# Fenix Repo\n", encoding="utf-8")
    subprocess.run(["git", "add", "README.md"], cwd=str(repo), env=env, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-qm", "init"], cwd=str(repo), env=env, check=True, capture_output=True)
    res = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=str(repo), env=env, check=True, capture_output=True, text=True
    )
    return res.stdout.strip()


class IsolatedSandboxCase(unittest.TestCase):
    """Garante isolamento total de APPDATA/HENKE_* em todos os testes do Lote 1."""

    def setUp(self):
        self.sbx = Path(tempfile.mkdtemp(prefix="fenix_l1_"))
        self.addCleanup(lambda: _clean_tree(self.sbx))
        self.appdata_sentinel = self.sbx / "real_appdata_sentinel"
        self.iso_root = self.sbx / "iso"
        self.sec_dir = self.iso_root / "secrets"
        self.cache_dir = self.iso_root / "cache"
        self.tmp_dir = self.sbx / "tmp"
        for d in (self.appdata_sentinel, self.sec_dir, self.cache_dir, self.tmp_dir):
            d.mkdir(parents=True, exist_ok=True)

        env_overrides = {
            "APPDATA": str(self.appdata_sentinel),
            "LOCALAPPDATA": str(self.appdata_sentinel),
            "XDG_CONFIG_HOME": str(self.appdata_sentinel),
            "HENKE_SECRET_DIR": str(self.sec_dir),
            "HENKE_CACHE_DIR": str(self.cache_dir),
            "TEMP": str(self.tmp_dir),
            "TMP": str(self.tmp_dir),
        }
        base_env = {
            k: v for k, v in os.environ.items()
            if k not in ("HENKE_STATE_DIR", "HENKE_MODE", "HENKE_CONFIG_DIR")
        }
        base_env.update(env_overrides)
        self._env_patch = patch.dict(os.environ, base_env, clear=True)
        self._env_patch.start()
        self.addCleanup(self._env_patch.stop)


class TestRegularPackageAndRunStateImports(IsolatedSandboxCase):
    """RC-01 / QUAL-01: pacote regular `henke` + vínculo de atributos `rs_*`."""

    def test_regular_package_and_mock_patch_on_all_submodules(self):
        self.assertIsNotNone(getattr(henke, "__file__", None))
        self.assertTrue(Path(henke.__file__).name == "__init__.py")
        importlib.reload(run_state)
        for sib in ("rs_io", "rs_custody", "rs_git", "rs_verify", "rs_mutations"):
            self.assertTrue(hasattr(henke, sib), f"henke.{sib} ausente no pacote pai")
            self.assertIs(getattr(henke, sib), sys.modules[f"henke.{sib}"])

        with patch("henke.rs_custody._atomic_write_json") as m_write:
            self.assertIsNotNone(m_write)
        with patch("henke.rs_io.os.write") as m_os_write:
            self.assertIsNotNone(m_os_write)

    def test_hostile_sys_path_rs_custody_is_reanchored_to_suite(self):
        hostile = self.sbx / "hostile_pkg"
        (hostile / "henke").mkdir(parents=True)
        fake_file = hostile / "henke" / "rs_custody.py"
        fake_file.write_text("FORGED = True\n", encoding="utf-8")

        orig_mod = sys.modules["henke.rs_custody"]
        try:
            sp_in = importlib.util.spec_from_file_location("henke.rs_custody", str(fake_file))
            forged_mod = importlib.util.module_from_spec(sp_in)
            sys.modules["henke.rs_custody"] = forged_mod
            sp_in.loader.exec_module(forged_mod)
            importlib.reload(run_state)
            self.assertFalse(hasattr(henke.rs_custody, "FORGED"))
        finally:
            sys.modules["henke.rs_custody"] = orig_mod
            setattr(henke, "rs_custody", orig_mod)
            importlib.reload(run_state)

        probe = (
            "import importlib.util, sys; "
            f"sys.path.insert(0, {str(hostile)!r}); "
            f"sys.path.insert(1, {str(ROOT)!r}); "
            f"sp = importlib.util.spec_from_file_location('henke.rs_custody', {str(fake_file)!r}); "
            "m = importlib.util.module_from_spec(sp); sys.modules['henke.rs_custody'] = m; sp.loader.exec_module(m); "
            "import henke.run_state; import henke; "
            "assert not hasattr(henke.rs_custody, 'FORGED'), 'módulo falso sobreviveu'; "
            "print('REANCHORED_OK')"
        )
        res = subprocess.run(
            [sys.executable, "-Es", "-c", probe],
            capture_output=True, text=True, timeout=30, env=dict(os.environ),
        )
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertIn("REANCHORED_OK", res.stdout)


class TestPathsReparseHardlinksAndOverrides(IsolatedSandboxCase):
    """RC-02 & RC-03: `8.3`, `\\\\?\\`, overrides relativos, junctions `mklink /J` e hardlinks."""

    def test_relative_overrides_rejected_and_analisar_bytecode_suppressed(self):
        repo = self.sbx / "repo_overrides"
        repo.mkdir()
        for var, fn in (
            ("HENKE_STATE_DIR", lambda: state_dir(repo)),
            ("HENKE_SECRET_DIR", lambda: secret_dir(repo)),
            ("HENKE_CACHE_DIR", lambda: cache_root(repo)),
            ("HENKE_CONFIG_DIR", _config_dir),
        ):
            with self.subTest(var=var):
                with patch.dict(os.environ, {var: "caminho/relativo"}):
                    with self.assertRaises(ValueError):
                        fn()

        repo_git = self.sbx / "repo_cfg_inside"
        _init_git_repo(repo_git)
        old_cwd = Path.cwd()
        os.chdir(repo_git)
        try:
            with patch.dict(os.environ, {"HENKE_CONFIG_DIR": str(repo_git / "inside_cfg")}):
                with self.assertRaises(ValueError):
                    _config_dir()
        finally:
            os.chdir(old_cwd)

        with patch.dict(os.environ, {"HENKE_MODE": "ANALISAR"}):
            child_env = sanitized_child_env(repo_git)
            self.assertEqual(child_env.get("PYTHONDONTWRITEBYTECODE"), "1")
            argv_iso = _isoboot.python_argv("script.py", "--check")
            self.assertIn("B", argv_iso[1])

        self.assertEqual(secret_dir(repo_git), resolve_filesystem_path(self.sec_dir))
        self.assertEqual(cache_root(repo_git), resolve_filesystem_path(self.cache_dir))
        self.assertTrue(secret_key_name(repo_git).endswith(".key"))
        env_no_override = {
            k: v for k, v in os.environ.items()
            if k not in ("HENKE_SECRET_DIR", "HENKE_CACHE_DIR", "HENKE_STATE_DIR")
        }
        with patch.dict(os.environ, env_no_override, clear=True):
            def_sec = secret_dir(repo_git)
            def_cache = cache_root(repo_git)
            self.assertEqual(def_sec, resolve_filesystem_path(self.appdata_sentinel / "henke" / "secrets"))
            self.assertEqual(def_cache.parent, resolve_filesystem_path(self.appdata_sentinel / "henke" / "cache"))

    @unittest.skipUnless(os.name == "nt", "aliases 8.3 e prefixo \\\\?\\ específicos do Windows")
    def test_win32_8dot3_and_extended_prefix_normalize_without_split_brain(self):
        short_buf = ctypes.create_unicode_buffer(1024)
        n = ctypes.windll.kernel32.GetShortPathNameW(r"C:\Program Files", short_buf, 1024)
        if n and short_buf.value:
            short_leaf = Path(short_buf.value) / "nonexistent_parent_xyz" / "LEDGER.json"
            long_leaf = Path(r"C:\Program Files") / "nonexistent_parent_xyz" / "LEDGER.json"
            self.assertEqual(resolve_filesystem_path(short_leaf), resolve_filesystem_path(long_leaf))
            self.assertFalse(str(resolve_filesystem_path(short_leaf)).startswith("\\\\?\\"))

        repo = self.sbx / "repo_ext"
        _init_git_repo(repo)
        ext_henke = str(canonical_path(repo / ".henke", extended=True))
        self.assertTrue(ext_henke.startswith("\\\\?\\"))
        with patch.dict(os.environ, {"HENKE_STATE_DIR": ext_henke}):
            self.assertTrue(event_store._uses_default_state(repo))
            ev1 = event_store.append_event(repo, "exec", {"step": 1})
            tip_ext = event_store._tip_path(repo)

        self.assertTrue(event_store._uses_default_state(repo))
        self.assertEqual(tip_ext, event_store._tip_path(repo))
        self.assertEqual(event_store.verify(repo), [])
        ev2 = event_store.append_event(repo, "exec", {"step": 2})
        self.assertEqual(ev2["prev_hash"], ev1["entry_hash"])
        self.assertEqual(event_store.verify(repo), [])

    def test_safe_regular_file_and_hardlinks_rejected(self):
        repo = self.sbx / "repo_hl"
        _init_git_repo(repo)
        regular = repo / ".henke" / "runs" / "ok.json"
        regular.parent.mkdir(parents=True, exist_ok=True)
        regular.write_text("{}", encoding="utf-8")
        self.assertEqual(safe_regular_file(regular, repo), regular)

        outside_victim = self.sbx / "victim.json"
        outside_victim.write_text('{"secret": 1}\n', encoding="utf-8")
        linked = repo / ".henke" / "runs" / "linked.json"
        os.link(outside_victim, linked)
        with self.assertRaises(PathSafetyError):
            safe_regular_file(linked, repo)

        ok, reasons = verify_run_file(linked)
        self.assertFalse(ok)
        self.assertTrue(any("HARDLINK" in r for r in reasons), reasons)

        # Casos de borda de verify_run_file e derive_run_outcome:
        ok_miss, r_miss = verify_run_file(repo / ".henke" / "runs" / "inexistente.json")
        self.assertIs(ok_miss, False)
        self.assertTrue(any("RUN-FILE-MISSING" in r for r in r_miss), r_miss)

        ok_dir, r_dir = verify_run_file(repo / ".henke" / "runs")
        self.assertIs(ok_dir, False)
        self.assertTrue(any("não é arquivo regular" in r for r in r_dir), r_dir)

        with patch("henke.rs_verify.is_reparse_path", return_value=False), patch.object(
            Path, "lstat", side_effect=PermissionError("negado")
        ):
            ok_perm, r_perm = verify_run_file(regular)
        self.assertIs(ok_perm, False)
        self.assertTrue(any("RUN-FILE-MISSING" in r for r in r_perm), r_perm)

        bad_outcome = repo / ".henke" / "runs" / "bad_out.json"
        bad_outcome.write_text(json.dumps({"run_id": "bad_out", "outcome": "hacked", "gates": {}}), encoding="utf-8")
        ok_unk, r_unk = verify_run_file(bad_outcome)
        self.assertIs(ok_unk, False)
        self.assertTrue(any("OUTCOME-UNKNOWN" in r for r in r_unk), r_unk)

        d_exec, r_exec = derive_run_outcome({
            "run_id": "x",
            "mode": "EXECUTAR",
            "gates": {
                "hazard_scan": {
                    "exit_code": 0, "command": "hs", "evidence_file": "f", "evidence_sha256": "a" * 64
                }
            },
        }, repo_root=repo)
        self.assertEqual(d_exec, "blocked")
        self.assertTrue(any("assertless_scan" in r for r in r_exec), r_exec)

    @unittest.skipUnless(os.name == "nt", "mklink /J exige Windows NTFS")
    def test_ntfs_junction_blocked_across_run_state_and_auto_custody(self):
        repo = self.sbx / "repo_junc"
        outside = self.sbx / "outside_junc" / ".henke"
        _init_git_repo(repo)
        outside.mkdir(parents=True)
        junc = repo / ".henke"
        mk = subprocess.run(  # hazard-ok: SHELL-INJECTION — mklink /J com argv literal fixo sem shell=True
            ["cmd.exe", "/c", "mklink", "/J", str(junc), str(outside)],
            capture_output=True, text=True,
        )
        self.assertEqual(mk.returncode, 0, mk.stderr)
        self.assertIs(is_reparse_path(repo / "inexistente.txt"), False)
        self.assertIs(is_reparse_path(junc), True)
        with patch("henke.winpath._lstat", side_effect=PermissionError("bloqueado")):
            self.assertIs(is_reparse_path(repo / "qualquer"), True)
        with patch.object(Path, "resolve", side_effect=OSError("falha resolve")):
            fallback_p = resolve_filesystem_path(repo / "sub" / "arq.txt")
            self.assertTrue(str(fallback_p).endswith("arq.txt"))

        with self.assertRaises(ValueError):
            init_run(repo, "jrun1")
        self.assertFalse((outside / "runs" / "jrun1.json").exists())

        ok_j, reasons_j = verify_run_file(junc / "runs" / "jrun1.json")
        self.assertIs(ok_j, False)
        self.assertTrue(any("RUN-UNSAFE-PATH" in r for r in reasons_j), reasons_j)

        self.assertEqual(auto_custody._check_henke_confinement(repo), 2)
        _, _, rc_res = auto_custody._validate_resume(repo, "jrun1", "echo", {}, {})
        self.assertEqual(rc_res, 2)


class TestSidecarCompositeIsolationAndAnalisar(IsolatedSandboxCase):
    """RC-05 & VETO-05: `_config_dir` hermético, chaveamento composto nas 4 famílias e modo `ANALISAR`."""

    def test_zero_appdata_leak_and_external_analisar_custody(self):
        repo = self.sbx / "repo_analisar"
        ext_state = self.sbx / "ext_state"
        _init_git_repo(repo)

        with patch.dict(os.environ, {"HENKE_MODE": "ANALISAR"}):
            with self.assertRaises(ValueError):
                init_run(repo, "forbidden_local")
            with self.assertRaises(ValueError):
                event_store.append_event(repo, "exec", {"x": 1})
            self.assertFalse((repo / ".henke").exists())

        with patch.dict(os.environ, {"HENKE_MODE": "ANALISAR", "HENKE_STATE_DIR": str(ext_state)}):
            run_p = init_run(repo, "ext_run_1", mode="ANALISAR", mandatory_gates=["hazard_scan"])
            self.assertTrue(str(run_p).startswith(str(resolve_filesystem_path(ext_state))))
            ev_out = self.sbx / "hazard.out"
            ev_out.write_text("OK: 0 findings\n", encoding="utf-8")
            record_gate_with_exec_link(
                run_p, "hazard_scan", 0, "clean",
                command="hazard_scan .", evidence_file=ev_out, manual=False,
            )
            ok, reasons = verify_run_file(run_p)
            self.assertTrue(ok, reasons)

            record_exec_tip(repo, "a" * 64, state_root=ext_state)
            self.assertEqual(load_exec_tip(repo, state_root=ext_state), "a" * 64)
            self.assertIsNone(load_exec_tip(repo, state_root=repo / ".henke"))

            event_store.append_event(repo, "exec", {"cmd": "unittest", "exit": 0})
            self.assertEqual(event_store.verify(repo), [])
            self.assertFalse((repo / ".henke").exists())

        # Nenhum arquivo pode ter vazado para o APPDATA sentinela:
        self.assertEqual(list(self.appdata_sentinel.iterdir()), [])
        for fam in ("anchors", "evidence-manifest", "exec-tips", "events-tips"):
            self.assertTrue((self.iso_root / fam).is_dir(), f"família {fam} não gravada em _config_dir isolado")

    def test_multi_clone_same_root_commit_never_collides_across_4_families(self):
        clone_a = self.sbx / "clone_a"
        clone_b = self.sbx / "clone_b"
        _init_git_repo(clone_a)
        subprocess.run(
            ["git", "clone", "-q", str(clone_a), str(clone_b)],
            env=sanitized_child_env(), check=True, capture_output=True,
        )

        # 1. exec-tips: gravar em clone_a não contamina clone_b recém-clonado
        record_exec_tip(clone_a, "1" * 64)
        self.assertEqual(load_exec_tip(clone_a), "1" * 64)
        self.assertIsNone(load_exec_tip(clone_b))
        record_exec_tip(clone_b, "2" * 64)
        self.assertEqual(load_exec_tip(clone_a), "1" * 64)
        self.assertEqual(load_exec_tip(clone_b), "2" * 64)
        # Reset EXPLICITO das ancoras de ponta: a politica anti-forge recusa
        # genesis de exec_log quando ja existe ancor (log apagado = forja).
        # Este teste exercita exec_log novo, entao a ancor precisa sair antes.
        for _clone in (clone_a, clone_b):
            _exec_tip_path(_clone).unlink(missing_ok=True)
            _exec_tip_path_legacy(_clone).unlink(missing_ok=True)
        self.assertIsNone(load_exec_tip(clone_a))
        self.assertIsNone(load_exec_tip(clone_b))

        # 2. events-tips: cadeias independentes + anti-truncamento preservado na mesma state_dir
        ev_a = event_store.append_event(clone_a, "exec", {"clone": "a"})
        ev_b = event_store.append_event(clone_b, "exec", {"clone": "b"})
        self.assertEqual(ev_a["seq"], 1)
        self.assertEqual(ev_b["seq"], 1)
        self.assertEqual(event_store.verify(clone_a), [])
        self.assertEqual(event_store.verify(clone_b), [])
        event_store.events_path(clone_a).write_text("", encoding="utf-8")
        self.assertTrue(event_store.verify(clone_a))
        self.assertEqual(event_store.verify(clone_b), [])

        # 3 & 4. anchors + evidence-manifest: runs homônimas em clone_a e clone_b não colidem
        run_a = init_run(clone_a, "same_id", mandatory_gates=["hazard_scan"])
        run_b = init_run(clone_b, "same_id", mandatory_gates=["hazard_scan"])
        out_a = self.sbx / "a.out"
        out_b = self.sbx / "b.out"
        out_a.write_text("ok-a\n", encoding="utf-8")
        out_b.write_text("fail-b\n", encoding="utf-8")
        record_gate_with_exec_link(run_a, "hazard_scan", 0, "ok", command="hs", evidence_file=out_a, manual=False)
        record_gate_with_exec_link(run_b, "hazard_scan", 1, "fail", command="hs", evidence_file=out_b, manual=False)

        ok_a, reasons_a = verify_run_file(run_a)
        ok_b, reasons_b = verify_run_file(run_b)
        self.assertTrue(ok_a, reasons_a)
        self.assertFalse(ok_b)
        self.assertIsNotNone(load_anchor_sidecar("same_id", repo_root=clone_a))
        self.assertNotEqual(
            _evidence_manifest_path("same_id", run_a, repo_root=clone_a),
            _evidence_manifest_path("same_id", run_b, repo_root=clone_b),
        )
        # Cópia bruta de clone_a para copy_c não herda manifesto alheio nem sidecar de outro path
        copy_c = self.sbx / "copy_c"
        shutil.copytree(clone_a, copy_c)
        ok_c, reasons_c = verify_run_file(copy_c / ".henke" / "runs" / "same_id.json")
        self.assertFalse(ok_c)
        self.assertTrue(any("SIDECAR" in r or "UNMANIFESTED" in r for r in reasons_c), reasons_c)
        _append_evidence_manifest("probe", "g", None, None, None, 0, True, repo_root=clone_a)

        # Valida _uses_default_state_dir, _same_repo_path, verify_approval_token e fallback legado
        self.assertIs(_uses_default_state_dir(clone_a), True)
        self.assertIs(_uses_default_state_dir(clone_a, self.sbx / "other_state"), False)
        self.assertIs(_same_repo_path(None, resolve_filesystem_path(clone_a)), False)
        self.assertIs(_same_repo_path(str(clone_b), resolve_filesystem_path(clone_a)), False)
        self.assertEqual(verify_approval_token({"run_id": "x"}), (True, ""))
        self.assertIs(
            verify_approval_token({"run_id": "x", "approval_binding": {"repo": None}}, repo_root=clone_a)[0],
            False,
        )

        # Fallback legado de exec-tips funciona apenas quando primary ausente e repo_root coincide
        record_exec_tip(clone_a, "1" * 64)
        primary_tip = _exec_tip_path(clone_a)
        primary_tip.unlink()
        self.assertEqual(load_exec_tip(clone_a), "1" * 64)
        self.assertIsNone(load_exec_tip(clone_a, state_root=self.sbx / "other_state"))

        # Fallback legado de evidence-manifest no .henke padrão
        leg_mf = _legacy_evidence_manifest_path("leg1", clone_a / ".henke" / "runs" / "leg1.json")
        self.assertIsNotNone(leg_mf)
        leg_mf.parent.mkdir(parents=True, exist_ok=True)
        leg_mf.write_text(json.dumps({"run_id": "leg1", "entries": {"hazard_scan": {"exit_code": 0}}}), encoding="utf-8")
        loaded_leg = _load_evidence_manifest("leg1", clone_a / ".henke" / "runs" / "leg1.json", repo_root=clone_a)
        self.assertIsNotNone(loaded_leg)
        self.assertEqual(loaded_leg["entries"]["hazard_scan"]["exit_code"], 0)


class TestAtomicityLocksSessionAndDerivedViews(IsolatedSandboxCase):
    """RC-06: concorrência multi-thread, backoff WinError 5/32, lock órfão same-PID e `event_store`."""

    def test_multithread_atomic_writes_zero_errors_and_winerror5_backoff(self):
        target = self.sbx / "concurrent.json"
        with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
            futs = [
                pool.submit(_atomic_write_json, target, {"worker": i, "seq": i * 3})
                for i in range(90)
            ]
            for f in futs:
                self.assertIsNone(f.result())
        parsed = json.loads(target.read_text(encoding="utf-8"))
        self.assertIn("worker", parsed)
        self.assertEqual(list(target.parent.glob("*.tmp")), [])

        if os.name == "nt":
            real_replace = os.replace
            calls = {"n": 0}

            def flaky_replace(src, dst):
                calls["n"] += 1
                if calls["n"] <= 2:
                    err = PermissionError(5, "Acesso negado")
                    err.winerror = 5
                    raise err
                return real_replace(src, dst)

            target_retry = self.sbx / "retry_win5.bin"
            with patch("henke.rs_io.os.replace", side_effect=flaky_replace):
                atomic_write_bytes(target_retry, b"ok-after-retry")
            self.assertEqual(calls["n"], 3)
            self.assertEqual(target_retry.read_bytes(), b"ok-after-retry")

            # Esgotar as 6 tentativas (WinError 32) deve propagar PermissionError e limpar .tmp
            always_locked_calls = {"n": 0}

            def always_locked(src, dst):
                always_locked_calls["n"] += 1
                err = PermissionError(32, "Arquivo em uso")
                err.winerror = 32
                raise err

            target_exhaust = self.sbx / "exhaust_win32.bin"
            with patch("henke.rs_io.os.replace", side_effect=always_locked), patch("henke.rs_io.time.sleep"):
                with self.assertRaises(PermissionError):
                    atomic_write_bytes(target_exhaust, b"never")
            self.assertEqual(always_locked_calls["n"], 6)
            self.assertEqual(list(self.sbx.glob("*.tmp")), [])

            # WinError diferente de 5/32 não faz retry
            other_calls = {"n": 0}

            def other_perm(src, dst):
                other_calls["n"] += 1
                err = PermissionError(13, "Permissão negada")
                err.winerror = 13
                raise err

            with patch("henke.rs_io.os.replace", side_effect=other_perm):
                with self.assertRaises(PermissionError):
                    atomic_write_bytes(self.sbx / "other_perm.bin", b"never")
            self.assertEqual(other_calls["n"], 1)
            self.assertEqual(list(self.sbx.glob("*.tmp")), [])

        # Gravação parcial (os.write -> 0) aborta com OSError e remove .tmp
        with patch("henke.rs_io.os.write", return_value=0):
            with self.assertRaises(OSError):
                atomic_write_bytes(self.sbx / "partial_zero.bin", b"payload")
        self.assertEqual(list(self.sbx.glob("*.tmp")), [])

    def test_same_pid_orphan_lock_reaped_while_live_process_lock_blocks(self):
        target = self.sbx / "lock_target.json"
        lock_file = Path(str(resolve_filesystem_path(target)) + ".lock")
        lock_file.write_text(f"pid={os.getpid()}\n", encoding="utf-8")

        with _file_lock(target, timeout=0.5):
            self.assertTrue(lock_file.is_file())
            with self.assertRaises(TimeoutError):
                with _file_lock(target, timeout=0.12):
                    pass
        self.assertFalse(lock_file.exists())

        # Simula falha transitória de unlink no finally (registrada em _UNLINK_FAILED)
        real_unlink = Path.unlink
        fail_once = {"done": False}

        def unlink_fail_once(self_p, *a, **kw):
            if resolve_filesystem_path(self_p) == lock_file and not fail_once["done"]:
                fail_once["done"] = True
                raise PermissionError("simulated AV lock")
            return real_unlink(self_p, *a, **kw)

        with patch.object(Path, "unlink", unlink_fail_once):
            with _file_lock(target, timeout=0.5, pinned_parent=True):
                pass
        self.assertTrue(lock_file.exists())
        self.assertTrue(_UNLINK_FAILED)
        with _file_lock(target, timeout=0.5, pinned_parent=True):
            self.assertTrue(lock_file.is_file())
        self.assertFalse(lock_file.exists())

        # Processo filho vivo segurando o lock DEVE bloquear até TimeoutError sem ser roubado
        holder_ready = self.sbx / "holder.ready"
        holder_stop = self.sbx / "holder.stop"
        child_code = (
            "import sys, time; from pathlib import Path; "
            f"sys.path.insert(0, {str(ROOT)!r}); "
            "from henke.rs_io import _file_lock; "
            f"t = Path({str(target)!r}); "
            "ctx = _file_lock(t, timeout=5.0); ctx.__enter__(); "
            f"Path({str(holder_ready)!r}).write_text('1'); "
            f"deadline = time.monotonic() + 5.0\n"
            f"while not Path({str(holder_stop)!r}).exists() and time.monotonic() < deadline:\n"
            "    time.sleep(0.02)\n"
            "ctx.__exit__(None, None, None)\n"
        )
        proc = subprocess.Popen([sys.executable, "-Es", "-c", child_code], env=dict(os.environ))
        try:
            deadline = time.monotonic() + 5.0
            while not holder_ready.exists() and time.monotonic() < deadline:
                time.sleep(0.02)
            self.assertTrue(holder_ready.exists())
            with self.assertRaises(TimeoutError):
                with _file_lock(target, timeout=0.2):
                    pass
        finally:
            holder_stop.write_text("1", encoding="utf-8")
            proc.wait(timeout=5)

    def test_session_atomic_writes_and_event_store_migrate_rebuild_fidelity(self):
        repo = self.sbx / "repo_ev"
        ext_state = self.sbx / "ext_ev_state"
        _init_git_repo(repo)
        (repo / ".henke").mkdir(parents=True)
        (repo / ".henke" / "exec_log.jsonl").write_text(
            json.dumps({"cmd": "local_contaminated", "exit": 0, "testes_descobertos": 9, "entry_hash": "loc"}) + "\n",
            encoding="utf-8",
        )

        with patch.dict(os.environ, {"HENKE_STATE_DIR": str(ext_state), "HENKE_WORKSPACE": str(repo)}):
            sent = henke_session.start_session("custodia", repo, "r1")
            s_path = ext_state / "sessions" / f"{sent.session_id}.sentinel.json"
            data = json.loads(s_path.read_text(encoding="utf-8"))
            data["heartbeat_expires_at"] = (datetime.now(timezone.utc) - timedelta(hours=2)).isoformat()
            s_path.write_text(json.dumps(data), encoding="utf-8")
            self.assertEqual(henke_session.session_gc(repo, now=datetime.now(timezone.utc)), 1)
            self.assertEqual(list((ext_state / "sessions").glob("*.tmp")), [])

            # migrate() em estado externo NÃO puxa <repo>/.henke/exec_log.jsonl
            stats = event_store.migrate(repo)
            self.assertEqual(stats["exec"], 0)

            ctx_entry = {
                "cmd": "python -m unittest",
                "args": ["python", "-m", "unittest"],
                "cwd": str(resolve_filesystem_path(repo)),
                "shell": False,
                "executavel_resolvido": sys.executable,
                "argv_resolvido": [sys.executable, "-m", "unittest"],
                "snapshot": "f" * 64,
                "exit": 0,
                "testes_descobertos": 4,
                "testes_passados": 4,
                "stdout_sha256": "e" * 64,
                "entry_hash": "d" * 64,
            }
            event_store.append_event(repo, "exec", {"origin": "exec_log", "entry": ctx_entry})
            event_store.append_event(repo, "gate_result", {"origin": "gate_cache", "entry": {"key": "gk1", "exit_code": 0}})
            out = event_store.rebuild_derived(repo)
            self.assertEqual(out, {"ledger_entries": 1, "gate_entries": 1})

            rebuilt_ledger = json.loads((ext_state / "LEDGER.json").read_text(encoding="utf-8"))
            for k in ("args", "cwd", "shell", "executavel_resolvido", "argv_resolvido", "snapshot"):
                self.assertEqual(rebuilt_ledger[0][k], ctx_entry[k])
            self.assertTrue((cache_root(repo) / "gate_cache.json").is_file())
            self.assertFalse((ext_state / "cache" / "gate_cache.json").exists())

            # Adulterar events.jsonl deve bloquear rebuild_derived via verify(repo)
            ev_p = event_store.events_path(repo)
            ev_p.write_text("corrompido\n", encoding="utf-8")
            with self.assertRaises(ValueError):
                event_store.rebuild_derived(repo)

        # Valida helper puro git_clean (permitido vs comando inválido)
        head_res = git_clean(repo, "rev-parse", "HEAD")
        self.assertEqual(len(head_res.stdout.strip()), 40)
        with self.assertRaises(RuntimeError):
            git_clean(repo, "rev-parse", "--verify", "commit-inexistente-xyz")

    def test_external_cwd_init_run_spec_hash_verify_and_untrusted_repo_root(self):
        """DF-02 & DF-03: init_run(spec relativa) e run_state verify --json a partir de CWD externo neutro,
        sem jamais confiar em run_data['repo_root'] cru sem sidecar."""
        repo = self.sbx / "repo_df02"
        neutral_cwd = self.sbx / "neutral_external_cwd"
        ext_state = self.sbx / "ext_df03_state"
        untrusted_state = self.sbx / "untrusted_ext_state"
        neutral_cwd.mkdir(parents=True)
        _init_git_repo(repo)

        spec_rel = "docs/designs/feat-df02.md"
        spec_abs = repo / spec_rel
        spec_abs.parent.mkdir(parents=True, exist_ok=True)
        spec_abs.write_text(
            "# Spec DF02\n\n## 4. Escopo Declarado\n\n- `README.md`\n",
            encoding="utf-8",
        )
        from henke.spec_drift import compute_spec_hash
        expected_spec_sha = compute_spec_hash(resolve_filesystem_path(spec_abs))

        prev_cwd = Path.cwd()
        os.chdir(neutral_cwd)
        self.addCleanup(lambda: os.chdir(prev_cwd))

        # 1) Run interna (<repo>/.henke/runs/) inicializada e verificada a partir de CWD externo neutro
        rc_init = run_state.main([
            "init", "--repo", str(repo), "--run-id", "df02_local",
            "--mode", "EXECUTAR", "--spec", spec_rel,
            "--mandatory-gates", "hazard_scan",
        ])
        self.assertEqual(rc_init, 0)
        local_run = repo / ".henke" / "runs" / "df02_local.json"
        local_doc = json.loads(local_run.read_text(encoding="utf-8"))
        self.assertEqual(local_doc["spec_sha256"], expected_spec_sha)

        ev_local = repo / ".henke" / "runs" / "ev_hs.log"
        ev_local.write_text("0 findings\n", encoding="utf-8")
        record_gate_with_exec_link(local_run, "hazard_scan", 0, "ok", command="hazard_scan .", evidence_file=ev_local)

        buf = io.StringIO()
        with patch("sys.stdout", buf):
            rc_ver = run_state.main(["verify", "--run", str(local_run), "--json"])
        self.assertEqual(rc_ver, 0, buf.getvalue())
        ver_out = json.loads(buf.getvalue())
        self.assertIs(ver_out["verified"], True)
        self.assertEqual(ver_out["derived_outcome"], "verified")

        # 2) Run em HENKE_STATE_DIR externo legítima (com sidecar em anchors/) verificada de CWD neutro
        with patch.dict(os.environ, {"HENKE_STATE_DIR": str(ext_state)}):
            ext_run = init_run(
                repo, "df03_ext_ok", mode="EXECUTAR",
                spec_path=spec_rel, mandatory_gates=["hazard_scan"],
            )
            ext_doc = json.loads(ext_run.read_text(encoding="utf-8"))
            self.assertEqual(ext_doc["spec_sha256"], expected_spec_sha)
            ev_ext = ext_state / "runs" / "ev_ext.log"
            ev_ext.write_text("0 findings\n", encoding="utf-8")
            record_gate_with_exec_link(ext_run, "hazard_scan", 0, "ok", command="hazard_scan .", evidence_file=ev_ext)

            buf_ext = io.StringIO()
            with patch("sys.stdout", buf_ext):
                rc_ext = run_state.main(["verify", "--run", str(ext_run), "--json"])
            self.assertEqual(rc_ext, 0, buf_ext.getvalue())
            ver_ext = json.loads(buf_ext.getvalue())
            self.assertIs(ver_ext["verified"], True)
            self.assertEqual(ver_ext["derived_outcome"], "verified")

        # 3) Fronteira de segurança: run externa plantada SEM sidecar não engana _repo_root_for_run
        forged_run = untrusted_state / "runs" / "forged_no_sidecar.json"
        forged_run.parent.mkdir(parents=True, exist_ok=True)
        forged_payload = dict(ext_doc)
        forged_payload["run_id"] = "forged_no_sidecar"
        forged_payload["repo_root"] = str(resolve_filesystem_path(repo))
        forged_payload["outcome"] = "verified"
        forged_run.write_text(json.dumps(forged_payload), encoding="utf-8")
        self.assertIsNone(_repo_root_for_run(forged_run))

        buf_forged = io.StringIO()
        with patch("sys.stdout", buf_forged):
            rc_forged = run_state.main(["verify", "--run", str(forged_run), "--json"])
        self.assertEqual(rc_forged, 1)
        ver_forged = json.loads(buf_forged.getvalue())
        self.assertIs(ver_forged["verified"], False)
        self.assertEqual(ver_forged["derived_outcome"], "blocked")

        # 4) Cobertura bilateral de _validate_run_target sem repo_root (regular vs hardlink/dir)
        self.assertEqual(_validate_run_target(local_run, repo_root=None), resolve_filesystem_path(local_run))
        hl_run = untrusted_state / "runs" / "hl_forged.json"
        os.link(forged_run, hl_run)
        with self.assertRaises(ValueError):
            _validate_run_target(hl_run, repo_root=None)
        with self.assertRaises(ValueError):
            _validate_run_target(untrusted_state / "runs", repo_root=None)


if __name__ == "__main__":
    unittest.main()
