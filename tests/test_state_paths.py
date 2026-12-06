"""Testes do diretório de estado Henke (`henke/state_paths.py`).

Contrato (RC-03 / spec-lote1 §2.2, AGENTS.md §2, PROTOCOLO.md §5):
`HENKE_STATE_DIR` absoluto redireciona `.henke` retornando o caminho canônico
expandido (`resolve_filesystem_path`); relativo ou symlink/junction é erro de
uso explícito (`ValueError`); ausente, o estado fica em `<repo>/.henke`.
"""
from __future__ import annotations

import ctypes
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

SUITE_ROOT = Path(__file__).resolve().parents[1]
if str(SUITE_ROOT) not in sys.path:
    sys.path.insert(0, str(SUITE_ROOT))

from henke.state_paths import state_dir
from henke.winpath import resolve_filesystem_path


class TestStateDir(unittest.TestCase):
    """Resolução de state_dir com e sem HENKE_STATE_DIR."""

    def test_default_is_repo_dot_henke(self):
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            with patch.dict(os.environ, {}, clear=False):
                os.environ.pop("HENKE_STATE_DIR", None)
                self.assertEqual(state_dir(repo), repo.resolve() / ".henke")

    def test_absolute_override_redirects(self):
        with tempfile.TemporaryDirectory() as td, tempfile.TemporaryDirectory() as ext:
            repo = Path(td)
            with patch.dict(os.environ, {"HENKE_STATE_DIR": ext}):
                self.assertEqual(state_dir(repo), resolve_filesystem_path(ext))

    def test_relative_override_raises(self):
        with tempfile.TemporaryDirectory() as td:
            with patch.dict(os.environ, {"HENKE_STATE_DIR": "relative/dir"}):
                with self.assertRaises(ValueError):
                    state_dir(Path(td))

    def test_override_does_not_silently_fall_back(self):
        """Override inválido nunca redireciona para dentro do repo."""
        with tempfile.TemporaryDirectory() as td:
            with patch.dict(os.environ, {"HENKE_STATE_DIR": ".henke"}):
                with self.assertRaises(ValueError):
                    state_dir(Path(td))

    def test_short_alias_expands_canonically_and_reparse_override_is_rejected(self):
        """Par bilateral RC-03: alias curto 8.3/\\\\?\\ expande para o caminho real;
        junction/symlink em HENKE_STATE_DIR é recusado com ValueError."""
        with tempfile.TemporaryDirectory(prefix="state alias long ") as td, \
             tempfile.TemporaryDirectory(prefix="state target long ") as ext:
            repo = Path(td).resolve()
            ext_path = Path(ext).resolve()
            aliases = [Path(ext)]
            if os.name == "nt":
                aliases.append(Path("\\\\?\\" + str(ext_path)))
                buf = ctypes.create_unicode_buffer(32768)
                if ctypes.windll.kernel32.GetShortPathNameW(str(ext_path), buf, len(buf)) and buf.value:
                    aliases.append(Path(buf.value))
                prog_files = os.environ.get("ProgramFiles")
                if prog_files and Path(prog_files).is_dir():
                    pbuf = ctypes.create_unicode_buffer(32768)
                    if ctypes.windll.kernel32.GetShortPathNameW(prog_files, pbuf, len(pbuf)) and pbuf.value:
                        short_pf = Path(pbuf.value) / "henke-readonly-probe"
                        with patch.dict(os.environ, {"HENKE_STATE_DIR": str(short_pf)}):
                            self.assertEqual(state_dir(repo), resolve_filesystem_path(short_pf))

            for alias in aliases:
                with self.subTest(alias=str(alias)), patch.dict(os.environ, {"HENKE_STATE_DIR": str(alias)}):
                    self.assertEqual(state_dir(repo), ext_path)

            link_dir = repo / "linked-state"
            if os.name == "nt":
                res = subprocess.run(  # hazard-ok: SHELL-INJECTION — mklink /J com argv fixo em tempdir isolado
                    ["cmd.exe", "/d", "/c", "mklink", "/J", str(link_dir), str(ext_path)],
                    capture_output=True, text=True, timeout=30,
                )
                self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            else:
                link_dir.symlink_to(ext_path, target_is_directory=True)
            with patch.dict(os.environ, {"HENKE_STATE_DIR": str(link_dir)}):
                with self.assertRaises(ValueError):
                    state_dir(repo)


if __name__ == "__main__":
    unittest.main()
