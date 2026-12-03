"""Integration checks against temporary destinations; no real user installation."""
import hashlib
import importlib.util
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
spec = importlib.util.spec_from_file_location("installer", ROOT / "henke/install_skills.py")
installer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(installer)
TARGETS = (".agents/skills", ".gemini/config/skills", ".gemini/skills", ".claude/skills")


def snapshot(root):
    return {p.relative_to(root): p.read_bytes() for p in root.rglob("*") if p.is_file()}


def _run_resource_retry(command):
    """F-09: sob a suíte completa, CreateProcess falha com WinError 1455
    (page file) — flake de recurso do host, não defeito do instalador.
    Retry curto torna o veredito determinístico sem mascarar falha real:
    só WinError 8/1455 (memória/página) são elegíveis."""
    for attempt in range(4):
        try:
            return subprocess.run(
                command, capture_output=True, text=True, errors="replace")
        except OSError as exc:
            if getattr(exc, "winerror", None) not in (8, 1455) or attempt == 3:
                raise
            time.sleep(1.0 + attempt)
    raise AssertionError("unreachable")


class InstallTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.user = Path(self.temp.name)
        for name in TARGETS:
            target = self.user / name
            (target / "henke-skills").mkdir(parents=True)
            (target / "PROTOCOLO.md").write_text("old protocol")
            (target / "henke-skills/SKILL.md").write_text("old skill")
            (target / "unrelated.txt").write_text("preserve")

    def test_platform_wrapper_installs_valid_package(self):
        if sys.platform == "win32":
            command = ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(ROOT / "install.ps1"), "-UserRoot", str(self.user)]
        else:
            command = ["bash", str(ROOT / "install.sh"), "--user-root", str(self.user)]
        result = _run_resource_retry(command)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        for name in TARGETS:
            target = self.user / name
            self.assertEqual((target / "PROTOCOLO.md").read_bytes(), (ROOT / "PROTOCOLO.md").read_bytes())
            for skill in ROOT.glob("henke-*/SKILL.md"):
                self.assertEqual((target / skill.relative_to(ROOT)).read_bytes(), skill.read_bytes())
            # [HENKE-PATCH] portões métricos instalados junto às skills
            self.assertTrue((target / "henke/metricas/fence_check.py").is_file())
            self.assertTrue((target / "henke/metricas/polyglot.py").is_file())
            self.assertTrue((target / "henke/repo_signals.py").is_file())
            self.assertTrue((target / "henke" / "henke_router.py").is_file())
            self.assertTrue((target / "henke" / "metricas" / "hazard_scan.py").is_file())
            self.assertTrue((target / "henke" / "metricas" / "coverage_ledger.py").is_file())
            self.assertTrue((target / "henke" / "metricas" / "contract_closure.py").is_file())
            self.assertTrue((target / "henke" / "metricas" / "a11y_scan.py").is_file())
            self.assertTrue((target / "henke" / "metricas" / "mutant_hunt.py").is_file())
            self.assertTrue((target / "henke" / "henke_cli.py").is_file())
            self.assertTrue((target / "henke" / "run_state.py").is_file())
            self.assertTrue((target / "docs" / "designs" / "TEMPLATE.md").is_file())
            self.assertEqual((target / "unrelated.txt").read_text(), "preserve")
            self.assertFalse(list(target.glob(".henke-install-*")))

    def test_failure_after_partial_publish_restores_all_targets(self):
        before = snapshot(self.user)
        replace = os.replace
        calls = 0
        def fail_once(source, destination):
            nonlocal calls
            calls += 1
            if calls == 4:
                raise OSError("simulated disk failure")
            return replace(source, destination)
        with patch.object(installer.os, "replace", side_effect=fail_once):
            with self.assertRaisesRegex(OSError, "simulated"):
                installer.install(ROOT, self.user)
        self.assertGreater(calls, 4)  # Recovery ran after the failed write.
        self.assertEqual(snapshot(self.user), before)
        self.assertFalse(list(self.user.rglob(".henke-install-*")))

    def test_collision_does_not_replace_protocol(self):
        (self.user / TARGETS[-1] / "henke-arch-banco").write_text("collision")
        before = snapshot(self.user)
        with self.assertRaises(OSError):
            installer.install(ROOT, self.user)
        self.assertEqual(snapshot(self.user), before)

    def test_install_lock_blocks_parallel_installer(self):
        """Lock .henke-install.lock por destino bloqueia instalador concorrente."""
        lock = self.user / ".henke-install.lock"
        lock.write_text("pid=999999\n", encoding="utf-8")
        try:
            with self.assertRaisesRegex(RuntimeError, "Lock"):
                installer.install(ROOT, self.user, lock_timeout=0.2)
        finally:
            lock.unlink(missing_ok=True)
        # Destino intacto: nada foi publicado nem removido sob lock alheio.
        self.assertEqual((self.user / TARGETS[0] / "PROTOCOLO.md").read_text(), "old protocol")

    def test_missing_dependency_has_actionable_error(self):
        result = subprocess.run([sys.executable, "-S", str(ROOT / "henke/validate_skills.py")], capture_output=True, text=True, encoding="utf-8")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("pip install -r requirements.txt", result.stderr)
        self.assertNotIn("Traceback", result.stderr)

    def test_bootstrap_example_matches_preference_contract(self):
        import json
        import re
        text = (ROOT / "henke-prepara/SKILL.md").read_text(encoding="utf-8")
        config = json.loads(re.search(r"```json\s*(.*?)```", text, re.S).group(1))
        for skill in ("caveman", "ponytail"):
            self.assertIn(config["economia_tokens"][skill], ("auto", "on", "off"))
            self.assertNotIn(skill + "_ativo", config["economia_tokens"])
        for name in ("henke-skills", "henke-debug-sanidade"):
            self.assertNotIn(".henke/ESTADO.json", (ROOT / name / "SKILL.md").read_text(encoding="utf-8"))

    def test_cli_without_home_env_honors_explicit_root(self):
        """r5 (laudo Caronte r4): `default=Path.home()` rodava ANTES do parse —
        sem USERPROFILE/HOME, até --dry-run e --user-root explícito saíam com
        RuntimeError. Default normal preservado; sem default, erro útil."""
        tmp = self.user / "r5-home"
        home = tmp / "home"
        home.mkdir(parents=True)
        cases = (
            ("dry-run-explicito", ["--dry-run", "--user-root", tmp / "u1"], None),
            ("install-explicito", ["--user-root", tmp / "u2"], None),
            ("dry-run-default", ["--dry-run"], home),
            ("sem-default", ["--dry-run"], None),
        )
        for name, args, user_home in cases:
            if name == "sem-default" and os.name != "nt":
                # POSIX sem HOME: Path.home() cai em pwd.getpwuid().pw_dir —
                # remover variáveis não deixa o home indeterminado.
                with self.subTest(caso=name):
                    self.skipTest("home indeterminado só se reproduz no Windows")
                continue
            env = {k: v for k, v in os.environ.items()
                   if k.upper() not in ("USERPROFILE", "HOME", "HOMEDRIVE", "HOMEPATH")}
            if user_home is not None:
                env["USERPROFILE"] = env["HOME"] = str(user_home)
            res = subprocess.run(
                [sys.executable, str(ROOT / "henke/install_skills.py"), *map(str, args)],
                capture_output=True, text=True, encoding="utf-8", errors="replace",
                env=env, timeout=300)
            with self.subTest(caso=name):
                self.assertNotIn("Traceback", res.stderr)
                if name == "sem-default":
                    self.assertNotEqual(res.returncode, 0)
                    self.assertIn("--user-root", res.stderr)
                    continue
                self.assertEqual(res.returncode, 0, res.stderr[-600:])
                if name == "dry-run-explicito":
                    self.assertIn(str((tmp / "u1").resolve()), res.stdout)
                    self.assertFalse((tmp / "u1").exists())
                elif name == "install-explicito":
                    self.assertTrue((tmp / "u2" / ".agents/skills/PROTOCOLO.md").is_file())
                else:
                    self.assertIn(str(home.resolve()), res.stdout)

    def test_dry_run_leaves_missing_destination_absent(self):
        target = self.user / "new-user"
        installer.install(ROOT, target, dry_run=True)
        self.assertFalse(target.exists())

    def test_manifest_written_and_zombies_removed(self):
        """F4: segunda instalação remove arquivos do manifesto anterior fora do inventário."""
        installer.install(ROOT, self.user)
        for name in TARGETS:
            target = self.user / name
            manifest_path = target / ".henke-manifest.json"
            self.assertTrue(manifest_path.is_file(), f"manifesto ausente em {name}")
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            self.assertIn("PROTOCOLO.md", manifest["files"])
            self.assertIn("henke-skills/SKILL.md", manifest["files"])
            # Simula skill renomeada: zumbi registrado no manifesto anterior.
            zombie_dir = target / "henke-zumbi"
            zombie_dir.mkdir()
            (zombie_dir / "SKILL.md").write_text("skill removida nesta versão")
            (zombie_dir / "references").mkdir()
            (zombie_dir / "references" / "velho.md").write_text("zumbi")
            manifest["files"] += ["henke-zumbi/SKILL.md", "henke-zumbi/references/velho.md"]
            for rel in ("henke-zumbi/SKILL.md", "henke-zumbi/references/velho.md"):
                manifest.setdefault("hashes", {})[rel] = hashlib.sha256((target / rel).read_bytes()).hexdigest()
            manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
        installer.install(ROOT, self.user)
        expected = {rel.as_posix() for rel in installer.inventory(ROOT)}
        for name in TARGETS:
            target = self.user / name
            self.assertFalse((target / "henke-zumbi").exists(), f"zumbi sobreviveu em {name}")
            self.assertEqual((target / "unrelated.txt").read_text(), "preserve")
            final = json.loads((target / ".henke-manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(set(final["files"]), expected)

    def test_subdirectories_installed_and_caches_skipped(self):
        """F3: pacote completo copia references/ e ignora __pycache__/.git."""
        repo_copy = self.user / "repo-src"
        shutil.copytree(ROOT, repo_copy, ignore=shutil.ignore_patterns(".git", ".henke", "__pycache__", "tests"))
        (repo_copy / "henke-blindagem" / "references").mkdir()
        (repo_copy / "henke-blindagem" / "references" / "guia.md").write_text("ref")
        (repo_copy / "henke-blindagem" / "agents").mkdir()
        aux = repo_copy / "henke-blindagem" / "agents" / "aux.sh"
        aux.write_text("#!/bin/sh\nexit 0\n")
        if os.name == "posix":
            aux.chmod(0o755)
        (repo_copy / "henke-blindagem" / "__pycache__").mkdir()
        (repo_copy / "henke-blindagem" / "__pycache__" / "lixo.pyc").write_text("cache")
        dest_user = self.user / "dest"
        installer.install(repo_copy, dest_user)
        target = dest_user / TARGETS[0]
        self.assertEqual((target / "henke-blindagem" / "references" / "guia.md").read_text(), "ref")
        self.assertTrue((target / "henke-blindagem" / "agents" / "aux.sh").is_file())
        self.assertFalse((target / "henke-blindagem" / "__pycache__").exists())
        manifest = json.loads((target / ".henke-manifest.json").read_text(encoding="utf-8"))
        self.assertIn("henke-blindagem/references/guia.md", manifest["files"])
        self.assertNotIn("henke-blindagem/__pycache__/lixo.pyc", manifest["files"])
        if os.name == "posix":
            self.assertTrue(os.access(target / "henke-blindagem" / "agents" / "aux.sh", os.X_OK))

    def test_manifest_traversal_entry_rejected(self):
        """F4: entrada '../' no manifesto não deleta nada fora do destino."""
        installer.install(ROOT, self.user)
        target = self.user / TARGETS[0]
        protected = self.user / ".agents" / "protegido.txt"
        protected.write_text("não tocar")
        manifest_path = target / ".henke-manifest.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        manifest["files"].append("../protegido.txt")
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
        with self.assertRaises(ValueError):
            installer.install(ROOT, self.user)
        self.assertEqual(protected.read_text(), "não tocar")


if __name__ == "__main__":
    unittest.main()
