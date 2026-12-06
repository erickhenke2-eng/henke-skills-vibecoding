"""Spec skills-visuais-selecao-61 §3: inventário e descrições distribuídos."""
from pathlib import Path
import ast
import re
import unittest
import yaml

from henke.skills_manifest import SKILL_MANIFEST, disk_skill_names


ROOT = Path(__file__).resolve().parents[1]


def _package_data() -> dict:
    # O projeto suporta Python 3.10, anterior a tomllib; as listas são literais.
    text = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    return {name: ast.literal_eval(value) for name, value in re.findall(
        r'(?m)^"(henke_data/henke-[^"]+)"\s*=\s*(\[[^\n]+\])$', text)}


def _frontmatter(path: Path) -> str:
    lines = []
    with path.open(encoding="utf-8") as source:
        if source.readline().strip() != "---":
            return ""
        for line in source:
            if line.strip() == "---":
                break
            lines.append(line.rstrip())
    return "\n".join(lines)


def _description(frontmatter: str) -> str:
    return " ".join(yaml.safe_load(frontmatter)["description"].split())


class TestSkillCatalog(unittest.TestCase):
    def test_manifest_disk_and_package_are_the_same_62(self):
        self.assertEqual(len(SKILL_MANIFEST), 62)
        self.assertEqual(disk_skill_names(ROOT), set(SKILL_MANIFEST))
        targets = _package_data()
        packaged = {key.removeprefix("henke_data/") for key in targets if key.startswith("henke_data/henke-")}
        self.assertEqual(packaged, set(SKILL_MANIFEST))

    def test_readme_catalog_matches_each_frontmatter_description(self):
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        catalog = readme.split("## 🧭 O Catálogo das 62 Macro-Skills", 1)[1]
        rows = dict(re.findall(r"(?m)^\* \[`(henke-[a-z0-9-]+)`\]\([^\n]+?\): (.+)$", catalog))
        self.assertEqual(set(rows), set(SKILL_MANIFEST))
        for name in SKILL_MANIFEST:
            with self.subTest(skill=name):
                frontmatter = _frontmatter(ROOT / name / "SKILL.md")
                self.assertRegex(frontmatter, rf"(?m)^name: {re.escape(name)}$")
                description = _description(frontmatter)
                self.assertTrue(description)
                self.assertEqual(" ".join(rows[name].split()), description)

    def test_active_prompts_and_map_do_not_advertise_stale_counts_or_fixed_three(self):
        paths = ["README.md", "HUB_DE_PROMPTS_HENKE.md", ".henke/MAPA.md",
                 "henke-skills/SKILL.md", "prompts/01-mega-sprint-360-universal.md",
                 "prompts/02-mega-sprint-360-autopilot.md"]
        for rel in paths:
            with self.subTest(path=rel):
                text = (ROOT / rel).read_text(encoding="utf-8")
                self.assertIsNone(re.search(r"(?i)\b(?:53|58|61)\s+(?:macro-)?skills\b", text), rel)
                self.assertFalse("0..3" in text, rel)
                self.assertFalse("1 a 3 skills" in text, rel)
        protocol = (ROOT / "PROTOCOLO.md").read_text(encoding="utf-8").split("## Emendas", 1)[0]
        self.assertNotRegex(protocol, r"(?i)\b(?:53|58|61)\s+(?:macro-)?skills\b")

    def test_demolab_attribution_and_license_are_packaged(self):
        skill = ROOT / "henke-ui-antislop"
        notice = (skill / "NOTICE.demolab").read_text(encoding="utf-8")
        self.assertIn("Google Gemini", notice)
        self.assertIn("6a5e364114af46a31afd64f833a41e3d83271da6", notice)
        license_text = (skill / "LICENSE.demolab").read_text(encoding="utf-8")
        self.assertIn("Apache License", license_text)
        self.assertIn("TERMS AND CONDITIONS", license_text)
        payload = _package_data()["henke_data/henke-ui-antislop"]
        self.assertIn("henke-ui-antislop/LICENSE.demolab", payload)
        self.assertIn("henke-ui-antislop/NOTICE.demolab", payload)


if __name__ == "__main__":
    unittest.main()
