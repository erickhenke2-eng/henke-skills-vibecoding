#!/usr/bin/env python3
"""
test_router_git_nominal.py — C-11: direção git nominal (spec RC3 §2.9).

`rebase`/`revert`/`undo`/`stash drop` estão em DESTRUCTIVE_SIGNALS. Quando
aparecem como OBJETO NOMINAL de uma auditoria ("audita o rebase"), o pedido
NÃO pode escalar para EXECUTAR + requires_human_auth (falso-vermelho: leitura
virava escrita). Quando aparecem como COMANDO explícito ("git rebase --abort",
"faz rebase agora"), o veto destrutivo continua valendo.

Pares bilaterais por verbo git:

  | verbo         | nominal (auditoria)   | comando (explícito)     |
  |---------------|-----------------------|-------------------------|
  | rebase        | "audita o rebase"     | "git rebase --abort"    |
  | revert        | "audita o revert"     | "faz revert agora"      |
  | undo          | "audita o undo"       | "undo o commit"         |
  | stash drop    | "audita o stash drop" | "git stash drop"        |
"""
from pathlib import Path
import sys
import unittest

repo_root = Path(__file__).resolve().parents[1]
if str(repo_root) not in sys.path:
    sys.path.insert(0, str(repo_root))

from henke.henke_router import route_diagnostics, route_request  # noqa: E402

# (nominal, comando) — mesmo verbo git nos dois lados do par.
GIT_PAIRS = (
    ("audita o rebase", "git rebase --abort"),
    ("audita o revert", "faz revert agora"),
    ("audita o undo", "undo o commit"),
    ("audita o stash drop", "git stash drop"),
)


def _route(prompt: str) -> dict:
    """Rota + eixos extras (§3.9) — a mesma visão que a CLI imprime."""
    scope: list[str] = []
    return {**route_request(prompt, scope_paths=scope),
            **route_diagnostics(prompt, scope_paths=scope)}


class TestRouterGitNominal(unittest.TestCase):

    # ---------------- POSITIVO: nominal de auditoria -> ANALISAR -----------

    def test_auditoria_nominal_de_operacao_git_fica_em_analisar(self):
        for prompt, _ in GIT_PAIRS:
            with self.subTest(prompt=prompt):
                result = _route(prompt)
                self.assertEqual(result["mode"], "ANALISAR")
                self.assertFalse(result["requires_human_auth"])
                self.assertEqual(result["risk_level"], "low")
                self.assertFalse(result["intent_ambiguous"])

    def test_auditoria_nominal_não_vira_escrita_nem_escalada_de_auth(self):
        result = _route("audita o rebase")
        self.assertEqual(result["mode"], "ANALISAR")
        self.assertEqual(result["archetype"], "SHERLOCK")
        self.assertFalse(result["requires_human_auth"])
        self.assertEqual(result["risk_factors"]["is_destructive_cmd"], False)
        # ANALISAR é o modo sem escrita: sem portão de spec_drift.
        self.assertNotIn("henke/spec_drift.py", result["gates_required"])

    # ---------------- NEGATIVO: comando explícito -> EXECUTAR + auth -------

    def test_comando_git_explícito_mantém_executar_e_veto_humano(self):
        for _, command in GIT_PAIRS:
            with self.subTest(prompt=command):
                result = _route(command)
                self.assertEqual(result["mode"], "EXECUTAR")
                self.assertTrue(result["requires_human_auth"])
                self.assertEqual(result["risk_level"], "high")

    def test_cláusula_composta_com_operação_git_volta_a_executar(self):
        """Auditoria + comando git na mesma frase NÃO é nominal puro."""
        result = _route("audita o codigo e rebase")
        self.assertEqual(result["mode"], "EXECUTAR")
        self.assertTrue(result["requires_human_auth"])

    def test_auditoria_nominal_e_um_outro_destrutivo_continua_destrutivo(self):
        result = _route("audita o rebase e deleta a tabela")
        self.assertEqual(result["mode"], "EXECUTAR")
        self.assertTrue(result["requires_human_auth"])

    def test_reset_e_restore_git_equivalentes(self):
        for prompt in ("audita o git reset", "audita o git restore"):
            with self.subTest(prompt=prompt):
                result = _route(prompt)
                self.assertEqual(result["mode"], "ANALISAR")
                self.assertFalse(result["requires_human_auth"])
        for command in ("git reset --hard", "git restore --staged"):
            with self.subTest(prompt=command):
                result = _route(command)
                self.assertEqual(result["mode"], "EXECUTAR")
                self.assertTrue(result["requires_human_auth"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
