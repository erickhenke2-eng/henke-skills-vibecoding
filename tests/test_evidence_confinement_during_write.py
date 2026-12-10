"""F-02 / §2.12 — confinamento da escrita de evidência **durante** a escrita.

O defeito (F-02): o produtor gravava a evidência por path
(``mkdir`` + ``write_bytes``) e a validação de reparse acontecia DEPOIS, no
``record_gate``. Uma junction no diretório de evidência fazia o stdout do
portão sobrescrever um arquivo EXTERNO — a recusa chegava tarde, com o byte
já no disco.

O contrato testado aqui:

1. o diretório de evidência é validado ANTES do ``mkdir`` (§2.12.1);
2. o destino é aberto sem seguir reparse (POSIX ``O_NOFOLLOW``; Windows:
   verificação de reparse **no HANDLE**) e a escrita acontece **via o
   handle** (§2.12.2);
3. um destino existente que seja reparse é recusado ANTES de escrever;
4. o arquivo externo permanece byte-idêntico **durante** e **depois**.

O caso "durante" é provado por um vigia concorrente que amostra o arquivo
externo enquanto a execução acontece — se a escrita escapasse, o vigia
veria a deviação.
"""
from __future__ import annotations

import os
import subprocess
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from henke.winpath import (
    PathSafetyError,
    ensure_confined_dir,
    is_reparse_entry,
    write_bytes_confined,
)

_WIN = os.name == "nt"
ORIGINAL = b"ORIGINAL\n"


def _make_junction(target: Path, link: Path) -> bool:
    """Cria uma junction (reparse point de diretório) — via sem privilégio."""
    if not _WIN:
        return False
    r = subprocess.run(  # hazard-ok: SHELL-INJECTION — mklink /J é a única via de junction no Windows; argv literal fixo, sem shell=True
        ["cmd", "/c", "mklink", "/J", str(link), str(target)],
        capture_output=True,
    )
    return r.returncode == 0 and link.exists()


def _make_file_symlink(target: Path, link: Path) -> bool:
    """Cria um symlink de ARQUIVO (exige privilégio no Windows)."""
    try:
        os.symlink(target, link)
    except OSError:
        return False
    return True


class _VictimWatcher(threading.Thread):
    """Amostra o arquivo externo durante a execução (prova do "durante")."""

    def __init__(self, path: Path) -> None:
        super().__init__(daemon=True)
        self.path = path
        self.stop = threading.Event()
        self.samples = 0
        self.deviations: list[bytes] = []

    def run(self) -> None:
        while not self.stop.is_set():
            try:
                data = self.path.read_bytes()
            except OSError:
                continue
            self.samples += 1
            if data != ORIGINAL:
                self.deviations.append(data)
            time.sleep(0.001)


class TestEvidenceDirValidation(unittest.TestCase):
    """§2.12.1 — validar o diretório de evidência ANTES do ``mkdir``."""

    def test_reparse_dir_is_refused_and_nothing_is_created(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            outside = base / "outside"
            outside.mkdir()
            victim = outside / "hazard_scan.out"
            victim.write_bytes(ORIGINAL)
            ev_parent = base / "evidence"
            ev_parent.mkdir()
            ev_run = ev_parent / "run"
            if not _make_junction(outside, ev_run):
                self.skipTest("sem privilégio para criar junction")
            self.assertTrue(
                is_reparse_entry(ev_run),
                "a junction tem de ser detectada por is_reparse_entry",
            )
            with self.assertRaises(PathSafetyError):
                ensure_confined_dir(ev_run)
            # Nada foi criado dentro do alvo externo e a vítima não foi tocada.
            self.assertEqual(
                sorted(p.name for p in outside.iterdir()),
                ["hazard_scan.out"],
                "nada pode ser criado dentro do alvo externo",
            )
            self.assertEqual(victim.read_bytes(), ORIGINAL)

    def test_write_into_reparse_dir_is_refused(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            outside = base / "outside"
            outside.mkdir()
            victim = outside / "hazard_scan.out"
            victim.write_bytes(ORIGINAL)
            ev_parent = base / "evidence"
            ev_parent.mkdir()
            ev_run = ev_parent / "run"
            if not _make_junction(outside, ev_run):
                self.skipTest("sem privilégio para criar junction")
            with self.assertRaises((PathSafetyError, OSError)):
                write_bytes_confined(ev_run / "gate.out", b"INVASION")
            self.assertEqual(victim.read_bytes(), ORIGINAL)
            self.assertFalse((outside / "gate.out").exists())

    def test_missing_dir_is_created_after_validation(self) -> None:
        """Caminho honesto: diretório ausente é criado depois de validado."""
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            target = base / "evidence" / "run"
            created = ensure_confined_dir(target)
            self.assertTrue(created.is_dir())
            self.assertFalse(is_reparse_entry(created))
            out = write_bytes_confined(created / "gate.out", b"OK")
            self.assertEqual(out.read_bytes(), b"OK")

    def test_regular_write_is_not_broken(self) -> None:
        """Canário: o confinamento não pode virar "não escreve nada"."""
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            d = base / "evidence"
            d.mkdir()
            out = write_bytes_confined(d / "gate.out", b"conteudo")
            self.assertEqual(out.read_bytes(), b"conteudo")
            # reescrita do mesmo destino (não exclusivo) é permitida
            out2 = write_bytes_confined(d / "gate.out", b"v2")
            self.assertEqual(out2.read_bytes(), b"v2")

    def test_exclusive_write_refuses_existing_file(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            d = Path(td) / "evidence"
            d.mkdir()
            f = d / "gate.out"
            write_bytes_confined(f, b"v1")
            with self.assertRaises(FileExistsError):
                write_bytes_confined(f, b"v2", exclusive=True)
            self.assertEqual(f.read_bytes(), b"v1")


class TestEvidenceDestinationReparse(unittest.TestCase):
    """§2.12.2 — destino existente e reparse é recusado ANTES de escrever."""

    def test_existing_reparse_destination_is_refused_before_write(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            d = base / "evidence"
            d.mkdir()
            victim = base / "alvo.txt"
            victim.write_bytes(ORIGINAL)
            link = d / "gate.out"
            if _make_file_symlink(victim, link):
                # Host com privilégio: symlink REAL de arquivo.
                with self.assertRaises((PathSafetyError, OSError)):
                    write_bytes_confined(link, b"INVASION")
                self.assertEqual(victim.read_bytes(), ORIGINAL)
                return
            # Host SEM privilégio de symlink (WinError 1314): o mesmo
            # caminho é exercitado injetando o veredito de reparse — a
            # garantia medida é a ORDEM (nenhum byte do payload escrito).
            from henke import winpath

            real_is_reparse = winpath.is_reparse_entry

            def fake_is_reparse(p):
                if Path(p) == link:
                    return True
                return real_is_reparse(p)

            # (a) recusa pelo pré-check: nada é criado, nada é escrito
            with mock.patch.object(winpath, "is_reparse_entry", fake_is_reparse):
                with self.assertRaises(PathSafetyError):
                    write_bytes_confined(link, b"INVASION")
            self.assertEqual(victim.read_bytes(), ORIGINAL)
            self.assertFalse(link.exists(), "nenhum arquivo pode ser criado")

            # (b) recusa pelo HANDLE (a checagem autoritativa): o handle do
            # destino é reporta como reparse — nenhum byte do payload sai.
            real_handle_check = winpath._win_handle_is_reparse
            calls = {"n": 0}

            def fake_handle_check(handle):
                calls["n"] += 1
                return False if calls["n"] == 1 else True

            with mock.patch.object(
                winpath, "_win_handle_is_reparse", fake_handle_check
            ):
                with self.assertRaises(PathSafetyError):
                    write_bytes_confined(link, b"INVASION")
            self.assertEqual(victim.read_bytes(), ORIGINAL)
            if link.exists():
                self.assertEqual(
                    link.read_bytes(), b"",
                    "nenhum byte do payload pode ter sido escrito",
                )


class TestProducerEvidenceConfinement(unittest.TestCase):
    """F-02 ponta a ponta: o produtor (`run_gates`) não escreve fora."""

    def _repo(self, td: str):
        repo = Path(td) / "repo"
        repo.mkdir(parents=True, exist_ok=True)
        (repo / "safe.py").write_text("x = 1\n", encoding="utf-8")
        subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
        subprocess.run(["git", "add", "safe.py"], cwd=repo, check=True)
        subprocess.run(
            ["git", "-c", "user.name=T", "-c", "user.email=t@example.invalid",
             "commit", "-q", "-m", "init"],
            cwd=repo, check=True,
        )
        return repo

    @unittest.skipUnless(_WIN, "junction é exclusivo do Windows")
    def test_run_gates_refuses_junction_before_writing(self) -> None:
        from henke.henke_gates import run_gates
        from henke.run_state import init_run

        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            repo = self._repo(td)
            outside = base / "outside"
            outside.mkdir()
            victim = outside / "hazard_scan.out"
            victim.write_bytes(ORIGINAL)
            env = mock.patch.dict(
                os.environ,
                {
                    "HENKE_CONFIG_DIR": str(base / "config"),
                    "HENKE_SECRET_DIR": str(base / "secrets"),
                    "HENKE_CACHE_DIR": str(base / "cache"),
                    "HENKE_MODE": "",
                    "HENKE_STATE_DIR": "",
                    "PYTHONDONTWRITEBYTECODE": "1",
                },
            )
            env.start()
            self.addCleanup(env.stop)
            run_path = init_run(
                repo, "poc-run", mode="EXECUTAR",
                mandatory_gates=["hazard_scan"],
            )
            evidence_root = run_path.parent.parent / "evidence"
            evidence_root.mkdir(parents=True, exist_ok=True)
            if not _make_junction(outside, evidence_root / "poc-run"):
                self.skipTest("sem privilégio para criar junction")

            watcher = _VictimWatcher(victim)
            watcher.start()
            refused = ""
            try:
                run_gates(str(repo), ["hazard"], run_id="poc-run", record=True)
            except ValueError as exc:
                refused = str(exc)
            finally:
                watcher.stop.set()
                watcher.join(timeout=5)

            after = victim.read_bytes()

            self.assertTrue(
                refused, "a escrita em diretório reparse NÃO foi recusada"
            )
            self.assertGreater(watcher.samples, 0, "o vigia não amostrou nada")
            self.assertEqual(
                watcher.deviations, [],
                "o arquivo externo mudou DURANTE a execução — escrita escapou",
            )
            self.assertEqual(after, ORIGINAL, "o arquivo externo mudou DEPOIS")
            self.assertEqual(
                sorted(p.name for p in outside.iterdir()),
                ["hazard_scan.out"],
                "nada pode ser criado dentro do alvo externo",
            )


if __name__ == "__main__":
    unittest.main()
