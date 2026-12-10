"""E2 §2.7 / C-02 eixos 1, 2, 5 — níveis de revisão e transição do legado.

`goldfish_certified` continua VÁLIDO na leitura (runs RC2 não quebram) e é
tratado como `recorded`. Revisão registrada ≠ revisão aprovada.
"""
from __future__ import annotations

import unittest

from henke.rs_custody import _REVIEW_LEVELS, review_approved_of, review_level_of


class TestApprovalLevels(unittest.TestCase):
    def test_levels_vocabulary(self) -> None:
        self.assertEqual(
            _REVIEW_LEVELS, frozenset({"none", "recorded", "approved", "external-evidence"})
        )

    def test_absent_review_is_none(self) -> None:
        self.assertEqual(review_level_of({}), "none")
        self.assertEqual(review_level_of(None), "none")

    def test_legacy_goldfish_certified_reads_as_recorded(self) -> None:
        self.assertEqual(review_level_of({"review_status": "goldfish_certified"}), "recorded")

    def test_legacy_unavailable_reads_as_none(self) -> None:
        self.assertEqual(review_level_of({"review_status": "goldfish_unavailable"}), "none")
        self.assertEqual(review_level_of({"review_status": "not_required"}), "none")

    def test_explicit_review_level_wins(self) -> None:
        self.assertEqual(review_level_of({"review_level": "approved"}), "approved")
        self.assertEqual(
            review_level_of({"review_level": "external-evidence",
                             "review_status": "goldfish_certified"}),
            "external-evidence",
        )

    def test_unknown_review_level_falls_back_to_legacy(self) -> None:
        self.assertEqual(
            review_level_of({"review_level": "bogus", "review_status": "goldfish_certified"}),
            "recorded",
        )

    def test_registered_is_not_approved(self) -> None:
        # Eixo 1 ≠ eixo 5: o registro não implica aprovação.
        self.assertEqual(review_level_of({"review_status": "goldfish_certified"}), "recorded")
        self.assertFalse(review_approved_of({"review_status": "goldfish_certified"}))
        self.assertFalse(review_approved_of({"review_level": "approved"}))
        self.assertTrue(review_approved_of({"review_approved": True}))
        self.assertFalse(review_approved_of({"review_approved": "true"}))


if __name__ == "__main__":
    unittest.main()
