"""F-04 — ``tree_sha256`` não pode atravessar reparse point.

§2.11: ``rglob`` atravessa antes de filtrar. Uma junction para fora do
diretório auditado fazia o hash cobrir o alvo externo, e mutar esse alvo
mudava o ``tree_sha256`` de uma cópia que deveria ser isolada.

Oráculo negativo: a RC2 congelada acusa o defeito (count e hash mudam);
a RC3 poda a junction e mantém ambos estáveis.
"""
from __future__ import annotations

import os
import subprocess
import tempfile
import unittest
from pathlib import Path

from henke.cli_ops import _audit_tree_hash

_WIN = os.name == "nt"


def _make_junction(target: Path, link: Path) -> bool:
    if not _WIN:
        return False
    r = subprocess.run(  # hazard-ok: SHELL-INJECTION — mklink /J e a unica via de junction no Windows; argv literal fixo, sem shell=True
        ["cmd", "/c", "mklink", "/J", str(link), str(target)],
        capture_output=True,
    )
    return r.returncode == 0 and link.exists()


class TestTreeHashReparse(unittest.TestCase):
    @unittest.skipUnless(_WIN, "junction é exclusivo do Windows")
    def test_external_target_mutation_does_not_change_hash(self) -> None:
        """TESTE A — mutar alvo externo não muda ``tree_sha256``."""
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            out = root / "copia"
            out.mkdir()
            (out / "a.txt").write_text("interno", encoding="utf-8")

            ext = root / "externo"
            ext.mkdir()
            (ext / "payload.txt").write_text("v1", encoding="utf-8")

            if not _make_junction(ext, out / "junc"):
                self.skipTest("sem privilégio para criar junction")

            c1, h1 = _audit_tree_hash(out)
            self.assertEqual(c1, 1, "apenas o arquivo interno deve contar")

            (ext / "payload.txt").write_text("MUTADO-EXTERNO", encoding="utf-8")
            (ext / "novo.txt").write_text("novo", encoding="utf-8")

            c2, h2 = _audit_tree_hash(out)
            self.assertEqual(c1, c2, "count não pode mudar por mutação externa")
            self.assertEqual(h1, h2, "tree_sha256 não pode mudar por mutação externa")

    @unittest.skipUnless(_WIN, "junction é exclusivo do Windows")
    def test_junction_content_never_counted(self) -> None:
        """O conteúdo do alvo externo nunca entra no hash."""
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            out = root / "copia"
            out.mkdir()
            ext = root / "externo"
            ext.mkdir()
            (ext / "segredo.txt").write_text("segredo", encoding="utf-8")
            if not _make_junction(ext, out / "junc"):
                self.skipTest("sem privilégio para criar junction")
            count, _ = _audit_tree_hash(out)
            self.assertEqual(count, 0, "junction não pode contributes arquivos")

    def test_plain_tree_hashes_stably(self) -> None:
        """Sem reparse, o hash cobre tudo e é determinístico."""
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "copia"
            (out / "sub").mkdir(parents=True)
            (out / "a.txt").write_text("x", encoding="utf-8")
            (out / "sub" / "b.txt").write_text("y", encoding="utf-8")
            c1, h1 = _audit_tree_hash(out)
            c2, h2 = _audit_tree_hash(out)
            self.assertEqual(c1, 2)
            self.assertEqual(h1, h2, "hash deve ser determinístico")

    def test_internal_mutation_does_change_hash(self) -> None:
        """Canário bilateral: o hash ainda detecta mutação interna.

        Sem este caso, a poda poderia ter virado "ignora tudo" e o gate
        passaria a não detectar nada — falso-verde.
        """
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "copia"
            out.mkdir()
            (out / "a.txt").write_text("v1", encoding="utf-8")
            _, h1 = _audit_tree_hash(out)
            (out / "a.txt").write_text("v2-MUTADO", encoding="utf-8")
            _, h2 = _audit_tree_hash(out)
            self.assertNotEqual(h1, h2, "mutação interna DEVE mudar o hash")


if __name__ == "__main__":
    unittest.main()
