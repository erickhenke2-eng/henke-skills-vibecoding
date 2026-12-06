import contextlib
import importlib.util
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("detect_candidate", ROOT / "henke" / "henke_detect.py")
detect = importlib.util.module_from_spec(spec)
spec.loader.exec_module(detect)


class DetectionRefactorTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()

    def write(self, name, content=""):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")

    def test_competing_manifests_preserve_precedence_and_evidence_order(self):
        self.write("package.json", json.dumps({"packageManager": "yarn@4",
                   "scripts": {"test": "echo no test specified", "build": "build"},
                   "dependencies": {"react": "1", "next": "1"},
                   "devDependencies": {"typescript": "1", "vitest": "1", "jest": "1"}}))
        for name, content in [("tsconfig.json", "{}"), ("vitest.config.ts", ""),
                              ("jest.config.js", ""), ("pyproject.toml", "pytest django\n[tool.poetry]"),
                              ("requirements.txt", "flask\n"), ("Cargo.toml", ""),
                              ("go.mod", ""), ("Makefile", "test:\nlint:\n"), ("Dockerfile", "")]:
            self.write(name, content)
        result = detect.detect_project(str(self.root))
        self.assertEqual(result["framework"], "next")
        self.assertEqual((result["test_cmd"], result["build_cmd"], result["lint_cmd"]),
                         ("yarn vitest run", "yarn build", "make lint"))
        self.assertEqual(result["source"], ["package.json", "tsconfig.json", "vitest.config.ts",
                         "jest.config.js", "pyproject.toml", "requirements.txt", "Cargo.toml",
                         "go.mod", "Makefile", "Dockerfile"])
        self.assertEqual(result["linguagens"], ["javascript", "typescript", "python", "rust", "go"])

    def test_malformed_package_warns_and_uses_jest_config(self):
        self.write("package.json", "{broken")
        self.write("jest.config.js")
        errors = io.StringIO()
        with contextlib.redirect_stderr(errors):
            result = detect.detect_project(str(self.root))
        self.assertEqual(result["test_cmd"], "npx jest")
        self.assertEqual(result["source"], ["package.json", "jest.config.js"])
        self.assertIn("WARN: package.json malformado", errors.getvalue())

    def test_unreadable_package_keeps_fingerprint_and_config(self):
        self.write("package.json", "{}")
        self.write("vitest.config.js")
        with patch.object(detect, "_read", return_value=None):
            result = detect.detect_project(str(self.root))
        self.assertEqual(result["test_cmd"], "npx vitest run")
        self.assertEqual(result["source"], ["package.json", "vitest.config.js"])

    def test_unittest_fallback_and_census_skip_hidden_directories(self):
        self.write("tests/test_a.py")
        self.write(".hidden/a.js")
        self.write("node_modules/a.ts")
        result = detect.detect_project(str(self.root))
        self.assertEqual(result["test_cmd"], "python -m unittest discover -s tests")
        self.assertEqual(result["source"], ["tests"])
        self.assertEqual(result["linguagens"], ["python"])

    def test_reparse_or_inaccessible_directory_is_excluded_from_census(self):
        self.write("blocked/a.js")
        self.write("safe/a.py")
        original = detect._is_reparse_dir

        def classify(path):
            return path.name == "blocked" or original(path)
        with patch.object(detect, "_is_reparse_dir", side_effect=classify):
            self.assertEqual(detect._ext_census(self.root), {"python": 1})
        blocked = self.root / "blocked"
        with patch.object(Path, "is_symlink", return_value=False), patch.object(Path, "lstat", side_effect=OSError("denied")):
            self.assertTrue(detect._is_reparse_dir(blocked))

    def test_write_failure_is_reported_and_invalid_root_rejected(self):
        errors = io.StringIO()
        with contextlib.redirect_stderr(errors), patch.object(detect, "write_project", side_effect=OSError("denied")):
            self.assertEqual(detect.main([str(self.root), "--write"]), 2)
        self.assertIn("denied", errors.getvalue())
        with self.assertRaises(NotADirectoryError):
            detect.detect_project(str(self.root / "missing"))


if __name__ == "__main__":
    unittest.main()
