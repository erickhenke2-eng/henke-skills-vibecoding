"""E2 §2.7 / C-02 — transição do campo `review_status` (nunca renomeado).

Leitura de run RC2 continua válida (`goldfish_certified` → `recorded`);
escrita nova grava `review_status` + `review_level` explícito; com prova L2 o
nível público é `external-evidence`.
"""
from __future__ import annotations

import unittest

from henke.rs_custody import review_level_of


class TestGoldfishTransition(unittest.TestCase):
    def test_field_name_is_preserved(self) -> None:
        # A transição é de LEITURA/rotulagem: o campo continua `review_status`.
        legacy = {"review_status": "goldfish_certified"}
        self.assertEqual(review_level_of(legacy), "recorded")
        self.assertEqual(legacy["review_status"], "goldfish_certified")

    def test_rc2_run_without_level_is_valid(self) -> None:
        for status in ("goldfish_certified", "goldfish_unavailable",
                       "not_required", "pending", "approved"):
            self.assertIsInstance(review_level_of({"review_status": status}), str)

    def test_new_write_has_status_and_level(self) -> None:
        new = {"review_status": "goldfish_certified", "review_level": "recorded"}
        self.assertEqual(review_level_of(new), "recorded")

    def test_public_level_external_evidence_with_l2(self) -> None:
        l2 = {"review_status": "goldfish_certified",
              "review_level": "external-evidence"}
        self.assertEqual(review_level_of(l2), "external-evidence")

    def test_unknown_level_never_crashes(self) -> None:
        self.assertEqual(review_level_of({"review_level": None}), "none")
        self.assertEqual(review_level_of({"review_level": 3}), "none")
        self.assertEqual(review_level_of("nao-dict"), "none")  # type: ignore[arg-type]


if __name__ == "__main__":
    unittest.main()
