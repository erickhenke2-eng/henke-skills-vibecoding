#!/usr/bin/env python3
"""Testes Wave 9 dos detectores defensivos desktop de hazard_scan."""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from henke.metricas.hazard_scan import scan_path  # noqa: E402 — ponte contratual Wave 9


class TestDesktopHardeningDetectors(unittest.TestCase):
    def scan_one(self, name: str, content: str):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        path = Path(td.name) / name
        path.write_text(content, encoding="utf-8")
        scanned, findings, oversize = scan_path(path)
        self.assertEqual(scanned, 1)
        self.assertEqual(oversize, 0)
        return findings

    def test_electron_insecure_config_expanded_and_devtools_prod(self):
        findings = self.scan_one(
            "main.ts",
            "const win = new BrowserWindow({webPreferences: {\n"
            "  nodeIntegration: true,\n"
            "  contextIsolation: false,\n"
            "  sandbox: false,\n"
            "  webSecurity: false,\n"
            "  allowRunningInsecureContent: true,\n"
            "  enableRemoteModule: true,\n"
            "  experimentalFeatures: true,\n"
            "}})\n"
            "win.webContents.openDevTools()\n",
        )
        rules = [r for r, _, _, _ in findings]
        self.assertIn("ELECTRON-DEVTOOLS-PROD", rules)
        electron_hits = [f for f in findings if f[0] == "ELECTRON-INSECURE-CONFIG"]
        self.assertGreaterEqual(len(electron_hits), 7)

    def test_electron_secure_config_and_guarded_devtools_pass(self):
        findings = self.scan_one(
            "main.ts",
            "const win = new BrowserWindow({webPreferences: {\n"
            "  nodeIntegration: false, contextIsolation: true,\n"
            "  sandbox: true, webSecurity: true, devTools: false,\n"
            "}})\n"
            "if (!app.isPackaged) {\n"
            "  win.webContents.openDevTools()\n"
            "}\n",
        )
        rules = {r for r, _, _, _ in findings}
        self.assertNotIn("ELECTRON-INSECURE-CONFIG", rules)
        self.assertNotIn("ELECTRON-DEVTOOLS-PROD", rules)

    def test_quoted_electron_options_are_checked_as_code_only(self):
        findings = self.scan_one(
            "main.ts",
            "const win = new BrowserWindow({webPreferences: {\n"
            '  "sandbox": false,\n'
            "  'webSecurity': false,\n"
            '  "nodeIntegration": true,\n'
            '  "contextIsolation": false,\n'
            '  "allowRunningInsecureContent": true,\n'
            '  "enableRemoteModule": true,\n'
            '  "experimentalFeatures": true,\n'
            "}})\n"
            'const valid = { "sandbox": true, "webSecurity": true }\n'
            'const label = `Configuration: { "sandbox": false }`\n'
            "const hint = 'Example: { \"webSecurity\": false }'\n",
        )
        hits = [scope for rule, _, scope, _ in findings if rule == "ELECTRON-INSECURE-CONFIG"]
        self.assertEqual(hits, [f"line:{line}" for line in range(2, 9)])

    def test_devtools_scope_stays_inside_the_development_branch(self):
        content = (
            "if (process.env.NODE_ENV === 'development') {\n"
            + "  prepareDiagnostics()\n" * 6
            + "  win.webContents.openDevTools()\n"
            "}\n"
            "if (!app.isPackaged) { prepareDiagnostics() }\n"
            "win.webContents.openDevTools()\n"
        )
        hits = [f for f in self.scan_one("main.ts", content) if f[0] == "ELECTRON-DEVTOOLS-PROD"]
        self.assertEqual([(rule, scope) for rule, _, scope, _ in hits], [("ELECTRON-DEVTOOLS-PROD", "line:11")])

    def test_devtools_guard_requires_development_for_the_entire_condition(self):
        # Wave 9 §3.2: a development check must be required to reach DevTools.
        environment = "process.env.NODE_ENV === 'development'"
        alternate = "app.isReady() || process.env.DEBUG_GUI === '1'"
        cases = {
            f"{environment} && ({alternate})": [],
            f"({alternate}) && ({environment})": [],
            f"({environment} && ({alternate}))": [],
            "(import.meta.env.DEV && (ready || debug)) && available": [],
            "available && ((ready || debug) && (import.meta.env.DEV && visible))": [],
            "((import.meta.env.DEV && ready) || debug) && available": ["line:2"],
            "((import.meta.env.DEV && ready) ? debug : ready) && available": ["line:2"],
            f"{environment} && {alternate}": ["line:2"],
            f"({environment} && app.isReady()) || app.isPackaged": ["line:2"],
            f"{environment} && app.isReady() ? diagnostics : status": ["line:2"],
        }
        for condition, expected in cases.items():
            with self.subTest(condition=condition):
                findings = self.scan_one(
                    "main.ts", f"if ({condition}) {{\n  win.webContents.openDevTools();\n}}\n"
                )
                self.assertEqual(
                    [scope for rule, _, scope, _ in findings if rule == "ELECTRON-DEVTOOLS-PROD"],
                    expected,
                )

    def test_devtools_short_circuit_guard_accepts_a_nested_disjunction(self):
        # Wave 9 §3.2: also applies when the call is the final conjunct.
        findings = self.scan_one(
            "main.ts",
            "import.meta.env.DEV && (app.isReady() || diagnostics) && win.webContents.openDevTools();\n"
            "(import.meta.env.DEV && (ready || debug)) && available && win.webContents.openDevTools();\n"
            "import.meta.env.DEV && app.isReady() || diagnostics && win.webContents.openDevTools();\n",
        )
        self.assertEqual(
            [scope for rule, _, scope, _ in findings if rule == "ELECTRON-DEVTOOLS-PROD"],
            ["line:3"],
        )

    def test_devtools_group_with_yield_is_treated_conservatively(self):
        findings = self.scan_one(
            "main.ts",
            "function* prepareWindow() {\n"
            "  if ((yield ready && import.meta.env.DEV) && available) {\n"
            "    win.webContents.openDevTools();\n"
            "  }\n"
            "}\n",
        )
        self.assertEqual(
            [scope for rule, _, scope, _ in findings if rule == "ELECTRON-DEVTOOLS-PROD"],
            ["line:3"],
        )

    def test_production_early_return_guards_the_rest_of_the_same_block(self):
        cases = (
            ("function showTools(win) {\n"
             "  if (app.isPackaged) return;\n"
             "  prepareDiagnostics();\n"
             "  win.webContents.openDevTools();\n"
             "}\n", []),
            ("function showTools(win) {\n"
             "  if (process.env.NODE_ENV !== 'development') { return }\n"
             "  win.webContents.openDevTools()\n"
             "}\n"
             "function showWindow(win) {\n"
             "  win.webContents.openDevTools()\n"
             "}\n", ["line:6"]),
            ("function showTools(win) {\n"
             "  if (app.isPackaged) return\n"
             "  win.webContents.openDevTools()\n"
             "}\n", []),
            ("function showTools(win, diagnostics) {\n"
             "  if (diagnostics) {\n"
             "    if (app.isPackaged) return;\n"
             "  }\n"
             "  win.webContents.openDevTools()\n"
             "}\n", ["line:5"]),
            ("function showTools(win, diagnostics) {\n"
             "  if (diagnostics)\n"
             "    if (app.isPackaged) return;\n"
             "  win.webContents.openDevTools()\n"
             "}\n", ["line:4"]),
        )
        for code, expected in cases:
            with self.subTest(code=code):
                hits = self.scan_one("main.ts", code)
                self.assertEqual([scope for rule, _, scope, _ in hits if rule == "ELECTRON-DEVTOOLS-PROD"], expected)

    def test_desktop_wildcard_bind_polyglot(self):
        zero = "0" + ".0.0.0"
        cases = {
            "server.py": "import uvicorn\nuvicorn.run(app, host=\"" + zero + "\", port=8000)\n",
            "main.rs": "fn main() { std::net::TcpListener::bind(\"" + zero + ":8787\").unwrap(); }\n",
            "main.go": "package main\nimport \"net/http\"\nfunc main() { http.ListenAndServe(\"" + zero + ":8080\", nil) }\n",
            "server.ts": "app.listen(3000, \"" + zero + "\")\n",
        }
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            for name, content in cases.items():
                (root / name).write_text(content, encoding="utf-8")
            scanned, findings, oversize = scan_path(root)
        self.assertEqual(scanned, 4)
        self.assertEqual(oversize, 0)
        hits = [f for f in findings if f[0] == "DESKTOP-WILDCARD-BIND"]
        self.assertEqual(len(hits), 4)

    def test_wildcard_constant_without_bind_callsite_is_not_flagged(self):
        zero = "0" + ".0.0.0"
        findings = self.scan_one(
            "constants.ts",
            "export const documentationExample = \"" + zero + "\"\n"
            "app.listen(3000, '127.0.0.1')\n",
        )
        self.assertNotIn("DESKTOP-WILDCARD-BIND", {r for r, _, _, _ in findings})

    def test_client_license_trust_storage_and_renderer_env(self):
        is_pro = "is" + "Pro"
        license_valid = "license" + "Valid"
        is_premium = "is" + "Premium"
        plan_type = "plan" + "Type"
        content = (
            "const a = localStorage.getItem('" + is_pro + "')\n"
            "const b = sessionStorage.getItem('" + license_valid + "')\n"
            "const c = import.meta.env.VITE_" + is_premium.upper() + "\n"
            "const d = process.env.NEXT_PUBLIC_" + plan_type.upper() + "\n"
        )
        findings = self.scan_one("renderer.ts", content)
        hits = [f for f in findings if f[0] == "CLIENT-LICENSE-TRUST"]
        self.assertEqual(len(hits), 4)

    def test_signed_payload_cache_and_backend_private_env_pass(self):
        is_pro = "is" + "Pro"
        findings = self.scan_one(
            "renderer.ts",
            "const payload = localStorage.getItem('licensePayload')\n"
            "const entitled = verifyLicenseSignature(payload)\n"
            "const backendOnly = process.env.LICENSE_PRIVATE_KEY\n"
            "localStorage.setItem('" + is_pro + "', String(entitled));\n"
            "sessionStorage['" + is_pro + "'] = String(entitled);\n",
        )
        self.assertNotIn("CLIENT-LICENSE-TRUST", {r for r, _, _, _ in findings})

    def test_license_help_text_does_not_count_as_a_storage_read(self):
        # Wave 9 §3.2: only executable reads of client flags count.
        key = "is" + "Pro"
        findings = self.scan_one(
            "renderer.ts",
            f'''const help = "Example: localStorage.getItem('{key}')";\n'''
            f"const hint = `Example: sessionStorage['{key}']`;\n"
            f"const status = localStorage.getItem(`{key}`);\n"
            f"const caption = `Status: ${{sessionStorage.getItem('{key}')}}`;\n",
        )
        hits = [scope for rule, _, scope, _ in findings if rule == "CLIENT-LICENSE-TRUST"]
        self.assertEqual(hits, ["line:3", "line:4"])

    def test_license_read_uses_bracket_and_dot_properties(self):
        is_pro = "is" + "Pro"
        content = (
            "const a = localStorage['" + is_pro + "'];\n"
            "const b = sessionStorage." + is_pro + " === 'true';\n"
        )
        hits = [f for f in self.scan_one("renderer.ts", content) if f[0] == "CLIENT-LICENSE-TRUST"]
        self.assertEqual([scope for _, _, scope, _ in hits], ["line:1", "line:2"])

    def test_hazard_ok_suppresses_each_desktop_rule_with_reason(self):
        zero = "0" + ".0.0.0"
        is_pro = "is" + "Pro"
        content = (
            "// hazard-ok: ELECTRON-DEVTOOLS-PROD — ferramenta de diagnóstico controlada por suporte\n"
            "win.webContents.openDevTools()\n"
            "// hazard-ok: DESKTOP-WILDCARD-BIND — exposição LAN controlada e documentada\n"
            "app.listen(3000, \"" + zero + "\")\n"
            "const pro = localStorage.getItem('" + is_pro + "') // hazard-ok: CLIENT-LICENSE-TRUST — migração temporária auditada\n"
        )
        findings = self.scan_one("main.ts", content)
        self.assertNotIn("ELECTRON-DEVTOOLS-PROD", {r for r, _, _, _ in findings})
        self.assertNotIn("DESKTOP-WILDCARD-BIND", {r for r, _, _, _ in findings})
        self.assertNotIn("CLIENT-LICENSE-TRUST", {r for r, _, _, _ in findings})

    def test_weak_suppression_reason_is_rejected(self):
        content = (
            "win.webContents.openDevTools() // hazard-ok: ELECTRON-DEVTOOLS-PROD — wip\n"
        )
        findings = self.scan_one("main.ts", content)
        rules = {r for r, _, _, _ in findings}
        self.assertIn("UNJUSTIFIED-SUPPRESSION", rules)
        self.assertIn("ELECTRON-DEVTOOLS-PROD", rules)


if __name__ == "__main__":
    unittest.main()
