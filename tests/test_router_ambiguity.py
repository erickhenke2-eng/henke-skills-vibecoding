#!/usr/bin/env python3
"""
test_router_ambiguity.py — C-10: ambiguidade BLOQUEIA (spec RC3 §2.9).

Contrato verificado (bilateral):

  | pedido                       | modo     | sinal INTENT-AMBIGUOUS |
  |------------------------------|----------|------------------------|
  | "lixeira" (só termo vago)    | ANALISAR | SIM                    |
  | "refatorar" / "documentar"   | ANALISAR | NÃO                    |

A ambiguidade nunca concede escrita: o pedido ambíguo fica em ANALISAR
(sem escrita) e a saída declara `INTENT-AMBIGUOUS: <termo> — esclareça ou
aprove explicitamente`. Um pedido com intenção explícita (verbo, pergunta,
auditoria) NÃO é ambíguo, mesmo que contenha termo vago.
"""
from pathlib import Path
import json
import subprocess
import sys
import unittest

repo_root = Path(__file__).resolve().parents[1]
if str(repo_root) not in sys.path:
    sys.path.insert(0, str(repo_root))

from henke.henke_router import route_diagnostics, route_request  # noqa: E402

EXPECTED_MESSAGE = ("INTENT-AMBIGUOUS: lixeira — esclareça ou aprove "
                     "explicitamente")


def _route(prompt: str) -> dict:
    """Rota + eixos extras (§3.9) — a mesma visão que a CLI imprime."""
    scope: list[str] = []
    return {**route_request(prompt, scope_paths=scope),
            **route_diagnostics(prompt, scope_paths=scope)}


class TestRouterAmbiguity(unittest.TestCase):

    # ---------------- POSITIVO: ambiguidade é reportada e bloqueia ----------

    def test_termo_vago_isolado_marca_ambiguidade_e_trava_em_analisar(self):
        result = _route("lixeira")
        self.assertEqual(result["mode"], "ANALISAR")
        self.assertTrue(result["intent_ambiguous"])
        self.assertEqual(result["intent_ambiguous_terms"], ["lixeira"])
        self.assertEqual(result["intent_ambiguous_message"], EXPECTED_MESSAGE)
        # Ambiguidade não concede escrita nem autoriza operação destrutiva.
        self.assertFalse(result["requires_human_auth"])
        self.assertEqual(result["risk_level"], "low")
        self.assertNotIn("henke/spec_drift.py", result["gates_required"])

    def test_termo_vago_com_artigo_também_é_ambíguo(self):
        result = _route("a lixeira")
        self.assertEqual(result["mode"], "ANALISAR")
        self.assertTrue(result["intent_ambiguous"])
        self.assertEqual(result["intent_ambiguous_terms"], ["lixeira"])
        self.assertIn("INTENT-AMBIGUOUS", result["intent_ambiguous_message"])

    def test_vários_termos_vagos_são_listados_em_ordem_determinística(self):
        result = _route("lixeira e treta")
        self.assertTrue(result["intent_ambiguous"])
        self.assertEqual(result["intent_ambiguous_terms"], ["lixeira", "treta"])
        self.assertIn("INTENT-AMBIGUOUS: lixeira, treta",
                      result["intent_ambiguous_message"])

    # ---------------- NEGATIVO: intenção explícita NÃO é ambígua ------------

    def test_verbos_de_intenção_clara_não_são_ambíguos(self):
        for prompt in ("refatorar", "documentar", "explicar"):
            with self.subTest(prompt=prompt):
                result = _route(prompt)
                self.assertEqual(result["mode"], "ANALISAR")
                self.assertFalse(result["intent_ambiguous"])
                self.assertEqual(result["intent_ambiguous_terms"], [])
                self.assertEqual(result["intent_ambiguous_message"], "")

    def test_termo_vago_com_verbo_explícito_não_é_ambíguo(self):
        # "arruma a lixeira" declara intenção (verbo de execução): não há
        # ambiguidade a reportar — o roteamento normal decide.
        result = _route("arruma a lixeira")
        self.assertFalse(result["intent_ambiguous"])
        self.assertEqual(result["intent_ambiguous_message"], "")

    def test_auditoria_com_termo_vago_não_é_ambígua(self):
        result = _route("audita a lixeira do projeto")
        self.assertEqual(result["mode"], "ANALISAR")
        self.assertFalse(result["intent_ambiguous"])
        self.assertEqual(result["intent_ambiguous_message"], "")

    def test_ambiguidade_nunca_concede_escrita(self):
        """Nenhum pedido ambíguo pode sair em EXECUTAR/PLANEJAR."""
        for prompt in ("lixeira", "a lixeira", "lixo", "treta", "coisa"):
            with self.subTest(prompt=prompt):
                result = _route(prompt)
                self.assertEqual(result["mode"], "ANALISAR")
                self.assertFalse(result["requires_human_auth"])

    def test_cli_json_expõe_o_sinal_intent_ambiguous(self):
        """A SAÍDA do CLI (`python -m henke.henke_router`) carrega o contrato
        da spec §3.9: `intent_ambiguous`, `intent_ambiguous_terms`,
        `risk_level` e a mensagem `INTENT-AMBIGUOUS`."""
        proc = subprocess.run(
            [sys.executable, "-m", "henke.henke_router",
             "--prompt", "lixeira", "--repo", str(repo_root)],
            cwd=str(repo_root), capture_output=True, timeout=180,
            # O router reconfigura stdout para UTF-8; decodificar no locale
            # (cp1252 no Windows) corromperia "—"/"ç" e o assert seria falso.
            encoding="utf-8", errors="replace",
        )
        self.assertEqual(proc.returncode, 0, proc.stderr[-800:])
        payload = json.loads(proc.stdout)
        self.assertEqual(payload["mode"], "ANALISAR")
        self.assertTrue(payload["intent_ambiguous"])
        self.assertEqual(payload["intent_ambiguous_terms"], ["lixeira"])
        self.assertEqual(payload["intent_ambiguous_message"], EXPECTED_MESSAGE)
        self.assertIn(payload["risk_level"], ("low", "medium", "high"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
