#!/usr/bin/env python3
"""
test_risk_vs_human_auth.py — §2.6: risco é eixo INDEPENDENTE de auth.

`requires_human_auth` = veto de publicação/destruição (PUBLISH_ONLY_SIGNALS +
DESTRUCTIVE_SIGNALS) e NÃO muda. `risk_level` = risco da operação, derivado
de política determinística (sem classificador novo, sem `mission_classifier`):

    risk_level = "high"   se has_publish_only OU is_destructive_cmd
                           OU touches_sensitive_path (auth/secrets/migrations)
               = "medium" se o modo é EXECUTAR (escrita) sem os fatores acima
               = "low"    caso contrário (ANALISAR/PLANEJAR = leitura)

Prova bilateral: existe operação de RISCO ALTO sem auth (caminho sensível
fora do vocabulário destrutivo) e existe operação trivial de PUBLISH com auth
(o veto continua). Risco alto NUNCA implies auth — e auth NUNCA é desligado
por caminho sensível.
"""
from pathlib import Path
import sys
import unittest

repo_root = Path(__file__).resolve().parents[1]
if str(repo_root) not in sys.path:
    sys.path.insert(0, str(repo_root))

from henke.henke_router import route_diagnostics, route_request  # noqa: E402

SENSITIVE_SCOPE = ["src/auth/login.py"]
NEUTRAL_SCOPE = ["src/parser/reader.py"]


def _route(prompt: str, scope_paths: list[str]) -> dict:
    """Rota + eixos extras (§3.9) — a mesma visão que a CLI imprime."""
    return {**route_request(prompt, scope_paths=scope_paths),
            **route_diagnostics(prompt, scope_paths=scope_paths)}


class TestRiskVsHumanAuth(unittest.TestCase):

    # ---------------- POSITIVO: risco alto SEM auth (eixos independentes) ----

    def test_caminho_sensível_eleva_risco_sem_elevar_auth(self):
        result = _route("refatora o modulo de login", SENSITIVE_SCOPE)
        self.assertEqual(result["risk_level"], "high")
        self.assertFalse(result["requires_human_auth"])
        self.assertEqual(result["risk_factors"], {
            "has_publish_only": False,
            "is_destructive_cmd": False,
            "touches_sensitive_path": True,
        })

    def test_secrets_e_migrations_também_são_caminhos_sensíveis(self):
        for scope in (["deploy/.env.production"], ["db/migrations/0001_init.sql"]):
            with self.subTest(scope=scope):
                result = _route("ajusta o modulo", scope)
                self.assertEqual(result["risk_level"], "high")
                self.assertFalse(result["requires_human_auth"])
                self.assertTrue(result["risk_factors"]["touches_sensitive_path"])

    def test_publicação_mantém_veto_humano_e_risco_alto(self):
        result = _route("sobe para producao", NEUTRAL_SCOPE)
        self.assertTrue(result["requires_human_auth"])
        self.assertEqual(result["risk_level"], "high")
        self.assertTrue(result["risk_factors"]["has_publish_only"])

    # ---------------- NEGATIVO: risco baixo/médio e auth intocado -----------

    def test_leitura_não_tem_auth_nem_risco(self):
        result = _route("audita a seguranca do projeto", NEUTRAL_SCOPE)
        self.assertEqual(result["mode"], "ANALISAR")
        self.assertFalse(result["requires_human_auth"])
        self.assertEqual(result["risk_level"], "low")
        self.assertEqual(result["risk_factors"], {
            "has_publish_only": False,
            "is_destructive_cmd": False,
            "touches_sensitive_path": False,
        })

    def test_escrita_em_código_neutro_é_risco_médio_sem_auth(self):
        result = _route("refatora o parser", NEUTRAL_SCOPE)
        self.assertEqual(result["mode"], "EXECUTAR")
        self.assertFalse(result["requires_human_auth"])
        self.assertEqual(result["risk_level"], "medium")

    def test_auth_não_depende_do_caminho_do_escopo(self):
        """O veto humano é o MESMO com ou sem caminho sensível."""
        with_sensitive = _route("refatora o parser", SENSITIVE_SCOPE)
        without_sensitive = _route("refatora o parser", NEUTRAL_SCOPE)
        self.assertEqual(with_sensitive["requires_human_auth"],
                         without_sensitive["requires_human_auth"])
        # ... mas o risco muda (eixo independente).
        self.assertEqual(with_sensitive["risk_level"], "high")
        self.assertEqual(without_sensitive["risk_level"], "medium")

    def test_valores_de_risco_são_do_vocabulário_declarado(self):
        for prompt, scope in (("audita o projeto", NEUTRAL_SCOPE),
                              ("refatora o parser", NEUTRAL_SCOPE),
                              ("sobe para producao", NEUTRAL_SCOPE)):
            with self.subTest(prompt=prompt):
                result = _route(prompt, scope)
                self.assertIn(result["risk_level"], ("low", "medium", "high"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
