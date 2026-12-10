"""§2.1 — guard POSIX de ``is_reparse_entry``.

``st_file_attributes`` não existe em POSIX; o guard ``os.name == "nt"`` é
obrigatório, senão ``AttributeError`` dispararia em todo caminho.

Estes testes exercitam o ramo POSIX **simulando** ``os.name`` — a sessão é
100% Windows (§8: "POSIX — não exercitado"), então o caminho real não roda
aqui. O que se prova é que o guard não acessa atributo inexistente.
"""
from __future__ import annotations

import os
import unittest
from pathlib import Path
from unittest import mock

from henke import winpath
from henke.winpath import is_reparse_entry


class TestIsReparseEntryPosixGuard(unittest.TestCase):
    def test_posix_regular_path_does_not_touch_attributes(self) -> None:
        """Com ``os.name != 'nt'``, ``st_file_attributes`` não pode ser lido.

        Se o guard faltasse, ``os.lstat(p).st_file_attributes`` levantaria
        ``AttributeError`` em todo caminho — e o ``except`` fail-closed
        transformaria todo arquivo regular em "reparse", marcando cobertura
        incompleta em massa.
        """
        with mock.patch.object(winpath.os, "name", "posix"):
            with mock.patch.object(winpath.os, "lstat") as lstat:
                lstat.side_effect = AssertionError(
                    "ramo POSIX não deve chamar lstat para atributos"
                )
                # symlink=False -> retorna False sem tocar st_file_attributes
                with mock.patch.object(Path, "is_symlink", return_value=False):
                    self.assertFalse(is_reparse_entry(Path("qualquer")))

    def test_posix_symlink_is_true(self) -> None:
        with mock.patch.object(winpath.os, "name", "posix"):
            with mock.patch.object(Path, "is_symlink", return_value=True):
                self.assertTrue(is_reparse_entry(Path("link")))

    def test_posix_nonexistent_is_false(self) -> None:
        """``FileNotFoundError`` prova ausência em qualquer SO."""
        with mock.patch.object(winpath.os, "name", "posix"):
            with mock.patch.object(Path, "is_symlink", return_value=False):
                self.assertFalse(is_reparse_entry(Path("nao-existe-xyz-999")))

    def test_is_symlink_failure_is_fail_closed(self) -> None:
        """Falha em ``is_symlink`` também é presença presumida."""
        with mock.patch.object(Path, "is_symlink", side_effect=OSError("boom")):
            self.assertTrue(
                is_reparse_entry(Path("seja-o-que-for")),
                "falha de leitura NUNCA é ausência segura",
            )


if __name__ == "__main__":
    unittest.main()
