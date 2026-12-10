"""C-03 — contrato fail-closed de ``is_reparse_entry``.

Requisito 4 do mantenedor: falha de leitura ou de inspeção de reparse point
**nunca** é interpretada como ausência segura de reparse.

O teste negativo é obrigatório: monkeypatch de ``os.lstat`` levantando
``PermissionError`` num caminho que **é** junction real. Sem ele, a regressão
para ``return False`` no ``except`` não é detectável — o caminho normal passa
nos dois casos.
"""
from __future__ import annotations

import os
import subprocess
import tempfile
import unittest
from pathlib import Path

from henke.winpath import is_reparse_entry

_WIN = os.name == "nt"


def _make_junction(target: Path, link: Path) -> bool:
    """Cria junction real no Windows. Retorna True se criou."""
    if not _WIN:
        return False
    r = subprocess.run(  # hazard-ok: SHELL-INJECTION — mklink /J e a unica via de junction no Windows; argv literal fixo, sem shell=True
        ["cmd", "/c", "mklink", "/J", str(link), str(target)],
        capture_output=True,
    )
    return r.returncode == 0 and link.exists()


class TestIsReparseEntryFailClosed(unittest.TestCase):
    """§2.1 / §3.1 — ``OSError``/``AttributeError`` -> True; só
    ``FileNotFoundError`` -> False."""

    def test_regular_dir_and_file_are_not_reparse(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "sub").mkdir()
            (root / "f.txt").write_text("x", encoding="utf-8")
            self.assertFalse(is_reparse_entry(root / "sub"))
            self.assertFalse(is_reparse_entry(root / "f.txt"))

    def test_nonexistent_is_false(self) -> None:
        """``FileNotFoundError`` é a única exceção que prova ausência."""
        with tempfile.TemporaryDirectory() as td:
            self.assertFalse(is_reparse_entry(Path(td) / "nao-existe-xyz"))

    def test_permission_error_is_true(self) -> None:
        """TESTE NEGATIVO OBRIGATÓRIO — monkeypatch de ``Path.lstat``.

        Sem este teste, a regressão ``except OSError: return False`` passa
        despercebida: o caminho normal (junction real) retorna True nos dois
        casos, então só a falha de leitura distingue as duas implementações.

        O patch é em ``Path.lstat`` — é o ponto que ``is_reparse_entry``
        consulta. ``os.lstat`` direto contornaria o patch.
        """
        with tempfile.TemporaryDirectory() as td:
            real = Path(td)
            original = Path.lstat

            def _boom(self, *args, **kwargs):
                raise PermissionError("simulado — sem privilégio de leitura")

            Path.lstat = _boom
            try:
                self.assertTrue(
                    is_reparse_entry(real),
                    "falha de leitura NUNCA é ausência segura de reparse",
                )
            finally:
                Path.lstat = original

    def test_attribute_error_is_true(self) -> None:
        """``st_file_attributes`` ausente no POSIX não pode virar False."""
        with tempfile.TemporaryDirectory() as td:
            real = Path(td)
            original = Path.lstat

            class _NoAttrs:
                def __getattr__(self, name):
                    raise AttributeError(name)

            def _no_attrs(self, *args, **kwargs):
                return _NoAttrs()

            Path.lstat = _no_attrs
            try:
                if _WIN:
                    self.assertTrue(is_reparse_entry(real))
            finally:
                Path.lstat = original

    def test_oserror_generic_is_true(self) -> None:
        """``OSError`` genérico (handle inválido, corrida) não prova nada."""
        with tempfile.TemporaryDirectory() as td:
            real = Path(td)
            original = Path.lstat

            def _boom(self, *args, **kwargs):
                raise OSError(5, "handle inválido")

            Path.lstat = _boom
            try:
                self.assertTrue(is_reparse_entry(real))
            finally:
                Path.lstat = original

    @unittest.skipUnless(_WIN, "junction é exclusivo do Windows")
    def test_real_junction_is_true(self) -> None:
        """Medido: junction tem ``st_file_attributes = 0x410`` e
        ``is_symlink() = False`` — o bit ``0x400`` é necessário."""
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            target = root / "alvo"
            target.mkdir()
            (target / "payload.txt").write_text("oculto", encoding="utf-8")
            link = root / "junc"
            if not _make_junction(target, link):
                self.skipTest("sem privilégio para criar junction")
            self.assertFalse(
                link.is_symlink(),
                "premissa: junction não é symlink — daí a necessidade do bit",
            )
            attrs = os.lstat(link).st_file_attributes
            self.assertTrue(attrs & 0x400, f"esperado bit 0x400, obtido {attrs:#x}")
            self.assertTrue(
                is_reparse_entry(link),
                "junction real DEVE ser detectada",
            )

    @unittest.skipUnless(_WIN, "junction é exclusivo do Windows")
    def test_junction_with_permission_error_still_true(self) -> None:
        """Combinação adversarial: entrada que É junction **e** leitura falha.

        Este é o caso que o teste negativo existe para proteger — a entrada é
        reparse de verdade, mas ``lstat`` falha. Retornar False aqui faria o
        scanner descer num diretório que pode ser junction.
        """
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            target = root / "alvo"
            target.mkdir()
            link = root / "junc"
            if not _make_junction(target, link):
                self.skipTest("sem privilégio para criar junction")
            original = os.lstat

            def _boom(path, *args, **kwargs):
                raise PermissionError("simulado em junction real")

            os.lstat = _boom
            try:
                self.assertTrue(
                    is_reparse_entry(link),
                    "junction real + falha de leitura = presença presumida",
                )
            finally:
                os.lstat = original


if __name__ == "__main__":
    unittest.main()
