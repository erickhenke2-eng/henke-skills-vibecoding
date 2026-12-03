#!/usr/bin/env python3
"""Testes Wave 9 do portão ui_craft_scan."""
from __future__ import annotations

import json
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from henke.metricas.ui_craft_scan import (  # noqa: E402 — ponte contratual Wave 9
    scan_ui_craft_content,
    scan_ui_craft_path,
)

SCANNER = ROOT / "henke" / "metricas" / "ui_craft_scan.py"


def run_cli(*args: object) -> tuple[int, str]:
    res = subprocess.run(
        [sys.executable, str(SCANNER), *map(str, args)],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    return res.returncode, (res.stdout or "") + (res.stderr or "")


class TestUiCraftScan(unittest.TestCase):
    def test_gate_map_exposes_ui_craft_as_real_gate(self):
        from henke.cli_kernel import GATE_MAP
        self.assertIn("ui-craft", GATE_MAP)
        self.assertEqual(GATE_MAP["ui-craft"].name, "ui_craft_scan.py")
        self.assertTrue(GATE_MAP["ui-craft"].is_file())

    def make_dir(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        return Path(td.name)

    def test_scan_ui_craft_path_detects_all_five_rules_in_css(self):
        root = self.make_dir()
        target = root / "bad.css"
        target.write_text(
            ".card {\n"
            "  transition: all 180ms ease-in;\n"
            "}\n"
            "@keyframes enter {\n"
            "  from { opacity: 0; transform: scale(0); width: 10px; }\n"
            "  to { opacity: 1; transform: scale(1); width: 200px; }\n"
            "}\n",
            encoding="utf-8")
        scanned, findings, unreadable = scan_ui_craft_path(root)
        rules = {r for r, _, _ in findings}
        self.assertEqual(scanned, 1)
        self.assertEqual(unreadable, [])
        self.assertEqual({
            "UI-TRANSITION-ALL",
            "UI-EASE-IN-ENTER",
            "UI-SCALE-ZERO",
            "UI-LAYOUT-PROP-ANIM",
            "UI-KEYFRAMES-NO-REDUCED-MOTION",
        }, rules)

    def test_hyphenated_keyframes_follow_layout_and_reduced_motion_rules(self):
        # Wave 9, spec 3.3: layout animation and missing reduced motion.
        for at_rule, name in (
            ("keyframes", "slide-in"),
            ("keyframes", "-slide-in"),
            ("-webkit-keyframes", "--slide-in"),
        ):
            with self.subTest(name=name):
                base = f".panel {{ animation: {name} 180ms ease-out; }}\n"
                dirty = base + f"@{at_rule} {name} {{ from {{ left: 4px; }} to {{ left: 0; }} }}\n"
                findings = scan_ui_craft_content(dirty, "motion.css")
                self.assertEqual(
                    {(rule, loc) for rule, loc, _ in findings},
                    {
                        ("UI-LAYOUT-PROP-ANIM", "motion.css:2"),
                        ("UI-KEYFRAMES-NO-REDUCED-MOTION", "motion.css:2"),
                    },
                )
                clean = (
                    base
                    + f"@{at_rule} {name} {{ from {{ opacity: 0; }} to {{ opacity: 1; }} }}\n"
                    + "@media (prefers-reduced-motion: reduce) { .panel { animation: none; } }"
                )
                self.assertEqual(scan_ui_craft_content(clean, "motion.css"), [])

        malformed = "@keyframes -1slide { from { left: 4px; } }"
        self.assertEqual(scan_ui_craft_content(malformed, "motion.css"), [])

    def test_clean_motion_with_ease_out_cubic_bezier_and_reduced_motion_passes(self):
        findings = scan_ui_craft_content(
            ".card {\n"
            "  transition: opacity 180ms ease-out, transform 180ms cubic-bezier(.2,.8,.2,1);\n"
            "}\n"
            ".enter { transform: scale(0.98); }\n"
            "@keyframes enter {\n"
            "  from { opacity: 0; transform: translateY(4px) scale(0.98); }\n"
            "  to { opacity: 1; transform: translateY(0) scale(1); }\n"
            "}\n"
            "@media (prefers-reduced-motion: reduce) {\n"
            "  .enter { animation: none; transition: none; }\n"
            "}\n",
            "clean.css")
        self.assertEqual(findings, [])

    def test_exit_context_allows_ease_in_and_scale_zero(self):
        findings = scan_ui_craft_content(
            "@keyframes exit {\n"
            "  from { opacity: 1; transform: scale(1); animation-timing-function: ease-in; }\n"
            "  to { opacity: 0; transform: scale(0); }\n"
            "}\n"
            "@media (prefers-reduced-motion: reduce) { .exit { animation: none; } }\n",
            "exit.css")
        self.assertNotIn("UI-EASE-IN-ENTER", {r for r, _, _ in findings})
        self.assertNotIn("UI-SCALE-ZERO", {r for r, _, _ in findings})

    def test_entry_motion_is_checked_independently_of_adjacent_exit(self):
        # P5: a transição deve cobrir a propriedade da escala nas duas fases.
        findings = scan_ui_craft_content(
            ".dialog-leave-active { transition: transform 120ms ease-in; transform: scale(0); }\n"
            ".dialog-enter-active { transition: transform 120ms ease-in; transform: scale(0); }\n",
            "dialog.vue",
        )
        self.assertEqual(
            [("UI-EASE-IN-ENTER", "dialog.vue:2"), ("UI-SCALE-ZERO", "dialog.vue:2")],
            [(rule, location) for rule, location, _ in findings],
        )

    def test_vue_scale_zero_requires_matching_active_phase(self):
        # Wave 9 §3.3: a escala de entrada precisa corresponder ao motion da fase ativa.
        findings = scan_ui_craft_content(
            '<template><Transition name="panel"><div v-if="open" /></Transition></template>\n'
            "<style scoped>\n"
            ".panel-enter-active { transition: transform 180ms ease-out; }\n"
            ".panel-enter-from { transform: scale(0); }\n"
            ".badge-enter-from { transform: scale(0); }\n"
            ".badge-enter-active { transition: opacity 180ms ease-out; }\n"
            ".panel-leave-active { transition: transform 180ms ease-out; }\n"
            ".panel-leave-to { transform: scale(0); }\n"
            ".panel { transform: scale(0); }\n"
            "</style>\n",
            "panel.vue",
        )
        self.assertEqual(
            [("UI-SCALE-ZERO", "panel.vue:4")],
            [(rule, location) for rule, location, _ in findings],
        )

    def test_transition_shorthand_accepts_property_after_duration(self):
        findings = scan_ui_craft_content(
            ".panel { transition: 150ms ease-out width, transform 200ms ease-out; }\n"
            ".status { transition: 150ms opacity ease-out; }\n"
            '<div style={{ transition: "150ms opacity", background: "width" }} />\n',
            "panel.tsx",
        )
        self.assertEqual(
            [("UI-LAYOUT-PROP-ANIM", "panel.tsx:1")],
            [(rule, location) for rule, location, _ in findings],
        )

    def test_reduced_motion_must_cover_each_animation_consumer(self):
        findings = scan_ui_craft_content(
            "@keyframes reveal { from { opacity: 0 } to { opacity: 1 } }\n"
            "@keyframes highlight { from { opacity: 0 } to { opacity: 1 } }\n"
            ".card { animation: 180ms reveal; }\n"
            ".status { animation-name: highlight; animation-duration: 250ms; }\n"
            ".toast { animation: reveal 180ms; }\n"
            "@media (prefers-reduced-motion: reduce) {\n"
            "  .card, .status { animation: none; }\n"
            "}\n",
            "motion.css",
        )
        self.assertEqual(
            [("UI-KEYFRAMES-NO-REDUCED-MOTION", "motion.css:1")],
            [(rule, location) for rule, location, _ in findings],
        )
        self.assertIn("reveal", findings[0][2])

    def test_reduced_motion_follows_selector_priority_and_source_order(self):
        keyframes = "@keyframes reveal { from { opacity: 0 } to { opacity: 1 } }\n"
        source = ".card { animation: reveal 180ms; }\n"
        important_source = ".card { animation: reveal 180ms !important; }\n"
        cases = (
            (source, "* { animation: none; }", False, True),
            (source, "* { animation: none !important; }", True, False),
            (important_source, "* { animation: none !important; }", False, True),
            (source, ".card { animation: none; }", True, True),
            (source, ".card { animation: none; }", False, False),
            (source, ".card { animation-duration: 0ms; }", False, False),
            (source, ".card { animation-name: none, reveal; }", False, True),
        )
        for animation, rule, reduce_first, finding_expected in cases:
            with self.subTest(rule=rule, reduce_first=reduce_first, animation=animation):
                reduce = f"@media (prefers-reduced-motion: reduce) {{ {rule} }}\n"
                styles = reduce + animation if reduce_first else animation + reduce
                findings = scan_ui_craft_content(keyframes + styles, "motion.css")
                expected = ["UI-KEYFRAMES-NO-REDUCED-MOTION"] if finding_expected else []
                self.assertEqual([rule for rule, _, _ in findings], expected)

    def test_reduced_motion_covers_all_active_media_branches(self):
        keyframes = "@keyframes reveal { from { opacity: 0 } to { opacity: 1 } }\n"
        animation = ".card { animation: reveal 180ms; }"
        reduced = ".card { animation: none; }"
        wide = "(min-width: 800px)"
        landscape = "(orientation: landscape)"
        motion = "(prefers-reduced-motion: reduce)"
        cases = (
            (animation, f"@media {motion} and {wide} {{ {reduced} }}", True),
            (animation, f"@media {wide} {{ @media {motion} {{ {reduced} }} }}", True),
            (animation, f"@media {motion} {{ @media {wide} {{ {reduced} }} }}", True),
            (f"@media {wide} {{ {animation} }}", f"@media {motion} and {wide} {{ {reduced} }}", False),
            (f"@media {wide} {{ @media {landscape} {{ {animation} }} }}",
             f"@media{motion} and {wide} {{ {reduced} }}", False),
            (f"@media {wide} or {landscape} {{ {animation} }}",
             f"@media {motion} and {wide} {{ {reduced} }}", True),
            (f"@media {wide}, {landscape} {{ {animation} }}",
             f"@media {motion} and {wide}, {motion} and {landscape} {{ {reduced} }}", False),
            (animation, f"@media {motion} or {wide} {{ {reduced} }}", False),
            (animation, f"@media not screen and {motion} {{ {reduced} }}", True),
        )
        for source, reduction, finding_expected in cases:
            with self.subTest(source=source, reduction=reduction):
                findings = scan_ui_craft_content(f"{keyframes}{source}\n{reduction}\n", "motion.css")
                expected = ["UI-KEYFRAMES-NO-REDUCED-MOTION"] if finding_expected else []
                self.assertEqual([rule for rule, _, _ in findings], expected)

    def test_nested_reduced_motion_inherits_the_rule_selector_and_media(self):
        # Wave 9 §3.3: a redução precisa corresponder ao seletor e à condição do uso.
        keyframes = "@keyframes rise { from { opacity: 0; } to { opacity: 1; } }\n"
        animation = "animation: rise 250ms ease-out;"
        reduction = "@media (prefers-reduced-motion: reduce) { animation: none; }"
        cases = (
            (f".card {{ {animation} {reduction} }}", []),
            (f".card {{ {animation} }} .other {{ {reduction} }}", ["UI-KEYFRAMES-NO-REDUCED-MOTION"]),
            (f".card {{ {reduction} {animation} }}", ["UI-KEYFRAMES-NO-REDUCED-MOTION"]),
            (f".card {{ {animation} }} @media (min-width: 800px) {{ .card {{ {reduction} }} }}",
             ["UI-KEYFRAMES-NO-REDUCED-MOTION"]),
            (f"@media (min-width: 800px) {{ .card {{ {animation} {reduction} }} }}", []),
        )
        for styles, expected in cases:
            with self.subTest(styles=styles):
                findings = scan_ui_craft_content(keyframes + styles, "nested.css")
                self.assertEqual([rule for rule, _, _ in findings], expected)

    def test_tailwind_and_inline_style_layout_animation_in_tsx(self):
        findings = scan_ui_craft_content(
            "export function Bad() {\n"
            "  return <div className=\"transition-all ease-in scale-0 transition-[width]\""
            " style={{ transition: 'height 200ms ease-in' }}>x</div>\n"
            "}\n",
            "bad.tsx")
        rules = {r for r, _, _ in findings}
        self.assertIn("UI-TRANSITION-ALL", rules)
        self.assertIn("UI-EASE-IN-ENTER", rules)
        self.assertIn("UI-SCALE-ZERO", rules)
        self.assertIn("UI-LAYOUT-PROP-ANIM", rules)
        layout_hits = [f for f in findings if f[0] == "UI-LAYOUT-PROP-ANIM"]
        self.assertGreaterEqual(len(layout_hits), 2)

    def test_comments_do_not_create_findings(self):
        findings = scan_ui_craft_content(
            "/* Exemplo proibido: transition: all 1s ease-in; transform: scale(0); */\n"
            ".ok { transition: opacity 100ms ease-out; }\n",
            "doc.css")
        self.assertEqual(findings, [])

    def test_generated_content_is_text_and_neighboring_motion_is_scanned(self):
        # Wave 9 §3.3: inspect motion declarations in CSS and inline styles.
        findings = scan_ui_craft_content(
            '.label::before { content: "transition: all; transform: scale(0)"; }\n'
            'const label = css`.label { content: "transition: all"; }`;\n'
            'const motion = css`.panel { transition: all 120ms ease-out; }`;\n'
            "<div style='content: \"transition: all\"; transition: all 120ms ease-out' />\n"
            '<div className="transition-all" />\n'
            '<div style={{ transition: "all 120ms ease-out" }} />\n',
            "view.tsx",
        )
        self.assertEqual(
            sorted((rule, location) for rule, location, _ in findings),
            [("UI-TRANSITION-ALL", f"view.tsx:{line}") for line in range(3, 7)],
        )

    def test_plain_text_tokens_without_motion_context_do_not_create_findings(self):
        findings = scan_ui_craft_content(
            "export const helpText = 'ease-in, scale(0), transition-all e transition-[width] são termos explicados na documentação'\n",
            "copy.tsx")
        self.assertEqual(findings, [])

    def test_html_css_declarations_are_read_from_style_elements_and_attributes(self):
        # Wave 9 §3.3: texto HTML que descreve uma declaração não cria achado.
        findings = scan_ui_craft_content(
            "<p>Replace transition: all with a named property.</p>\n"
            '<p title="transition: all">Motion guidance</p>\n'
            '<div style="transition: all 180ms ease-out">Card</div>\n'
            '<div style="transition: opacity 180ms ease-out">Badge</div>\n'
            "<style>\n"
            ".panel { transition: all 180ms ease-out; }\n"
            ".notice { transition: opacity 180ms ease-out; }\n"
            "</style>\n",
            "copy.html",
        )
        self.assertEqual(
            [("UI-TRANSITION-ALL", "copy.html:3"), ("UI-TRANSITION-ALL", "copy.html:6")],
            [(rule, location) for rule, location, _ in findings],
        )

    def test_ui_craft_ok_and_hazard_ok_suppress_with_real_reasons(self):
        findings = scan_ui_craft_content(
            "/* ui-craft-ok: UI-TRANSITION-ALL — compatibilidade legada auditada */\n"
            ".legacy { transition: all 180ms ease-out; }\n"
            "// hazard-ok: UI-EASE-IN-ENTER — transição de fechamento validada\n"
            ".exit { transition: opacity 100ms ease-in; }\n",
            "sup.css")
        self.assertEqual(findings, [])

    def test_weak_or_malformed_suppression_is_not_accepted(self):
        findings = scan_ui_craft_content(
            "/* ui-craft-ok: UI-TRANSITION-ALL — wip */\n"
            ".legacy { transition: all 180ms ease-out; }\n",
            "weak.css")
        rules = {r for r, _, _ in findings}
        self.assertIn("UNJUSTIFIED-SUPPRESSION", rules)
        self.assertIn("UI-TRANSITION-ALL", rules)

    def test_long_placeholder_reason_stays_unjustified(self):
        findings = scan_ui_craft_content(
            "/* ui-craft-ok: UI-TRANSITION-ALL — todo fixme */\n"
            ".legacy { transition: all 180ms ease-out; }\n",
            "weak.css",
        )
        self.assertEqual(
            {"UNJUSTIFIED-SUPPRESSION", "UI-TRANSITION-ALL"},
            {rule for rule, _, _ in findings},
        )

    def test_incomplete_exit_keyframe_keeps_its_motion_context(self):
        findings = scan_ui_craft_content(
            "@keyframes fade-out {\n"
            "  from { transform: scale(1); }\n"
            "  to { transform: scale(0); }\n",
            "draft.css",
        )
        self.assertEqual(
            [("UI-KEYFRAMES-NO-REDUCED-MOTION", "draft.css:1")],
            [(rule, location) for rule, location, _ in findings],
        )

    def test_directory_with_reparse_metadata_is_not_scanned(self):
        root = self.make_dir()
        (root / "view.css").write_text(".x { transition: opacity 100ms ease-out; }", encoding="utf-8")
        junction = root / "junction"
        junction.mkdir()
        (junction / "external.css").write_text(".x { transition: all 1s ease-out; }", encoding="utf-8")
        original_lstat = Path.lstat

        def lstat_with_junction_flag(path):
            if path == junction:
                return SimpleNamespace(st_mode=stat.S_IFDIR, st_file_attributes=0x400)
            return original_lstat(path)

        with patch.object(Path, "lstat", lstat_with_junction_flag):
            self.assertEqual(scan_ui_craft_path(root), (1, [], []))

    def test_exclude_and_skip_dirs_are_honored(self):
        root = self.make_dir()
        (root / "ignored.css").write_text(".x{transition:all 1s ease-in;}\n", encoding="utf-8")
        node_modules = root / "node_modules"
        node_modules.mkdir()
        (node_modules / "dep.css").write_text(".x{transition:all 1s ease-in;}\n", encoding="utf-8")
        scanned, findings, unreadable = scan_ui_craft_path(root, excludes=["ignored.css"])
        self.assertEqual((scanned, findings, unreadable), (0, [], []))

    def test_cli_exit_codes_and_json_contract(self):
        root = self.make_dir()
        empty = root / "empty"
        empty.mkdir()
        (empty / "app.py").write_text("x = 1\n", encoding="utf-8")
        rc, out = run_cli(empty)
        self.assertEqual(rc, 3)
        self.assertIn("N/A", out)

        clean = root / "clean.css"
        clean.write_text(".x { transition: opacity 100ms ease-out; }\n", encoding="utf-8")
        rc, out = run_cli(clean)
        self.assertEqual(rc, 0)

        dirty = root / "dirty.css"
        dirty.write_text(".x { transition: all 100ms ease-out; }\n", encoding="utf-8")
        rc, out = run_cli(dirty, "--json")
        self.assertEqual(rc, 1)
        payload = json.loads(out)
        self.assertEqual(payload["files_scanned"], 1)
        self.assertEqual(payload["findings"][0]["rule"], "UI-TRANSITION-ALL")

        rc, _ = run_cli(root / "missing")
        self.assertEqual(rc, 2)

        rc, out = run_cli("--help")
        self.assertEqual(rc, 0)
        self.assertIn("--staged", out)

    def test_cli_scale_zero_requires_motion_context(self):
        # P5: a escala zero estática é válida, mesmo próxima de motion real.
        root = self.make_dir()
        static = root / "static.css"
        static.write_text(
            ".indicator[hidden] { transform: scale(0); }\n"
            ".pulse { transition: transform 180ms ease-out; }\n"
            ".marker { scale: 0; transition: none; animation: none; }\n",
            encoding="utf-8",
        )
        rc, out = run_cli(static, "--json")
        self.assertEqual(rc, 0, out)
        self.assertEqual(json.loads(out)["findings"], [])

        opacity = root / "opacity.css"
        opacity.write_text(
            ".badge { transform: scale(0); transition: opacity 180ms ease-out; }\n"
            ".lamp { scale: 0; transition-property: opacity; transition-duration: 180ms; }\n",
            encoding="utf-8",
        )
        rc, out = run_cli(opacity, "--json")
        self.assertEqual(rc, 0, out)
        self.assertEqual(json.loads(out)["findings"], [])

        entry = root / "entry.css"
        entry.write_text(
            ".enter { transform: scale(0); transition: 180ms ease-out transform; }\n"
            ".marker { scale: 0; transition-property: scale; transition-duration: 180ms; }\n"
            ".panel { transform: scale(0); transition: 180ms ease-out; }\n",
            encoding="utf-8",
        )
        rc, out = run_cli(entry, "--json")
        self.assertEqual(rc, 1, out)
        self.assertEqual(
            [(finding["rule"], finding["location"]) for finding in json.loads(out)["findings"]],
            [("UI-SCALE-ZERO", f"entry.css:{line}") for line in range(1, 4)],
        )

    def test_scale_zero_class_requires_motion_utility(self):
        # P5: utility de escala zero só entra no portão com motion no elemento.
        findings = scan_ui_craft_content(
            '<span class="scale-0"></span>\n'
            '<span class="transition-opacity scale-0"></span>\n'
            '<span class="transition-all scale-0"></span>\n'
            '<span class="motion-safe:transition-transform scale-0"></span>\n',
            "view.html",
        )
        self.assertEqual(
            [(rule, location) for rule, location, _ in findings],
            [("UI-TRANSITION-ALL", "view.html:3"), ("UI-SCALE-ZERO", "view.html:3"),
             ("UI-SCALE-ZERO", "view.html:4")],
        )

    @unittest.skipIf(shutil.which("git") is None, "git indisponível")
    def test_staged_scans_index_content_not_unstaged_worktree_edit(self):
        repo = self.make_dir() / "repo"
        repo.mkdir()
        subprocess.run(["git", "init"], cwd=repo, capture_output=True, check=True)
        target = repo / "component.css"
        target.write_text(".x { transition: all 100ms ease-out; }\n", encoding="utf-8")
        subprocess.run(["git", "add", "component.css"], cwd=repo, check=True)
        # Worktree foi limpo depois do add; --staged precisa continuar vendo a versão suja do índice.
        target.write_text(".x { transition: opacity 100ms ease-out; }\n", encoding="utf-8")
        rc, out = run_cli(repo, "--staged")
        self.assertEqual(rc, 1)
        self.assertIn("UI-TRANSITION-ALL", out)
        subprocess.run(["git", "add", "component.css"], cwd=repo, check=True)
        rc, _ = run_cli(repo, "--staged")
        self.assertEqual(rc, 0)

        target.write_bytes(b".x { content: '\xff'; }\n")
        subprocess.run(["git", "add", "component.css"], cwd=repo, check=True)
        for args in ((target,), (repo, "--staged")):
            rc, out = run_cli(*args)
            self.assertEqual(rc, 2)
            self.assertIn("component.css", out)


if __name__ == "__main__":
    unittest.main()
