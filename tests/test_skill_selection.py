"""Contratos de seleção e do contexto efetivamente entregue ao driver."""
import copy
import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from henke import auto_driver, cli_base
from henke.auto_policy import _normalize_route
from henke.henke_router import MODE_GATES, route_request


class SelectionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.prompt = "crie uma landing page"
        self.names = ["henke-ui-" + s for s in ("antislop", "tipografia", "responsivo")]
        for name in self.names:
            path = self.root / name / "SKILL.md"
            path.parent.mkdir()
            path.write_bytes("conteúdo\r\n".encode())
        scope = patch.object(auto_driver, "SUITE_ROOT", self.root)
        scope.start()
        self.addCleanup(scope.stop)

    def route(self):
        return route_request(self.prompt, suite_root=self.root)

    def build(self, route):
        return auto_driver._build_envelope(self.prompt, route, {}, {}, self.root, "teste", "echo")

    def test_skill_bytes_equality_and_one_byte_over(self):
        path = self.root / self.names[0] / "SKILL.md"
        other = sum((self.root / n / "SKILL.md").stat().st_size for n in self.names[1:])
        path.write_bytes(b"x" * (98304 - other - 2) + "á".encode())
        route = self.route()
        env, err = self.build(route)
        self.assertEqual(err, "")
        self.assertEqual(env["skills"][0]["sha256"], hashlib.sha256(path.read_bytes()).hexdigest())
        self.assertEqual(sum(len(s["content"].encode()) for s in env["skills"]), 98304)
        with path.open("ab") as f:
            f.write(b"!")
        with self.assertRaisesRegex(ValueError, "98304"):
            self.route()

    def test_full_json_budget_and_rework(self):
        route = self.route()
        def build(padding):
            return auto_driver._build_envelope(self.prompt, route, {"text": padding}, {},
                                                self.root, "teste", "echo")
        clock = patch.object(auto_driver, "_now_iso", return_value="2026-01-01T00:00:00+00:00")
        clock.start()
        self.addCleanup(clock.stop)
        env, err = build("")
        self.assertEqual(err, "")
        # O arquivo persistido (indentação + LF) também precisa caber.
        stored = json.dumps(env, ensure_ascii=False, indent=2) + "\n"
        size = len(stored.replace("\n", os.linesep).encode())
        padding = "á" * ((262144 - size) // 2) + "x" * ((262144 - size) % 2)
        env, err = build(padding)
        self.assertEqual(err, "")
        self.assertIn("262144", build(padding + "x")[1])
        dest = self.root / "envelope.json"
        result, err, rc = auto_driver._dispatch_driver("echo", env, dest, self.root, 1,
                                                      findings=[{"detail": "rework"}])
        self.assertIsNone(result)
        self.assertEqual(rc, 2)
        self.assertIn("262144", err)
        self.assertFalse(dest.exists())

    def test_resume_and_tampered_selection(self):
        route = self.route()
        for change in ("missing", "duplicate", "path", "edge", "hash", "strip", "reverse"):
            with self.subTest(change=change):
                bad = copy.deepcopy(route)
                skills = bad["skills"]
                if change == "missing":
                    skills.pop()
                elif change == "duplicate":
                    skills.append(skills[0])
                elif change == "path":
                    skills[0]["path"] = skills[1]["path"]
                elif change == "edge":
                    skills[0]["dependencies"] = []
                elif change == "hash":
                    skills[0]["sha256"] = "0" * 64
                elif change == "strip":
                    skills.clear()
                else:
                    skills.reverse()
                env, err = self.build(bad)
                self.assertTrue(err)
                self.assertIsNone(env)
        (self.root / self.names[0] / "SKILL.md").write_bytes(b"changed")
        self.assertIsNone(self.build(route)[0])

    def test_actual_dispatch_rechecks_content(self):
        env, err = self.build(self.route())
        self.assertEqual(err, "")
        env["skills"][0]["content"] += "!"
        result, err, rc = auto_driver._dispatch_driver("echo", env, self.root / "env", self.root, 1)
        self.assertIsNone(result)
        self.assertTrue(err)
        self.assertEqual(rc, 2)

    def test_compound_preserves_each_requested_operation(self):
        for prompt, expected in (
            ("cria login e adiciona observabilidade com logs estruturados",
             ["henke-code-autentica", "henke-ops-observa"]),
            ("adicione logs estruturados e crie o login",
             ["henke-ops-observa", "henke-code-autentica"]),
            ("adiciona observabilidade com logs estruturados sem criar login",
             ["henke-ops-observa"]),
        ):
            with self.subTest(prompt=prompt):
                self.assertEqual([s["name"] for s in route_request(prompt)["skills"]], expected)

    def test_nominal_complements_join_composition(self):
        for prompt, expected in (
            ("crie uma tela com banco de dados",
             ["henke-ui-antislop", "henke-arch-banco", "henke-ui-tipografia", "henke-ui-estados"]),
            ("crie um site com envio de email",
             ["henke-ui-antislop", "henke-code-integracao", "henke-ui-tipografia", "henke-ui-responsivo"]),
            ("crie uma tela com logs estruturados",
             ["henke-ui-antislop", "henke-ops-observa", "henke-ui-tipografia", "henke-ui-estados"]),
            ("crie uma tela sem banco de dados",
             ["henke-ui-antislop", "henke-ui-tipografia", "henke-ui-estados"]),
            ("crie um site sem envio de email",
             ["henke-ui-antislop", "henke-ui-tipografia", "henke-ui-responsivo"]),
            ("crie uma tela com banco de madeira",
             ["henke-ui-antislop", "henke-ui-tipografia", "henke-ui-estados"]),
        ):
            with self.subTest(prompt=prompt):
                self.assertEqual([s["name"] for s in route_request(prompt, scope_paths=[])["skills"]], expected)

    def test_imperative_audit_performance_uses_perf_skill(self):
        for prompt, expected in (
            ("audite a performance", ["henke-audit-perf"]),
            ("audita a performance", ["henke-audit-perf"]),
            ("audite a performance e crie uma tela",
             ["henke-audit-perf", "henke-ui-antislop", "henke-ui-tipografia", "henke-ui-estados"]),
            ("audita a performance e crie uma tela",
             ["henke-audit-perf", "henke-ui-antislop", "henke-ui-tipografia", "henke-ui-estados"]),
        ):
            with self.subTest(prompt=prompt):
                self.assertEqual([s["name"] for s in route_request(prompt, scope_paths=[])["skills"]], expected)

    def test_named_seven_and_compound_dependency_overflow(self):
        for prompt in (
            "use " + " ".join("henke-ui-" + s for s in
                              ("estresse", "antislop", "estados", "tipografia", "feedback",
                               "responsivo", "paleta")),
            "crie uma landing page com formulário, paleta, login e feedback visual",
        ):
            with self.subTest(prompt=prompt), self.assertRaisesRegex(ValueError, "SKILL-LIMIT"):
                route_request(prompt)

    def test_composed_roots_close_dependencies_before_limit(self):
        # Spec §9: unir tarefas antes de fechar dependências e aplicar o teto.
        prompt = "crie um site e crie login e banco de dados"
        route = route_request(prompt, scope_paths=[])
        self.assertEqual([s["name"] for s in route["skills"]], [
            "henke-ui-antislop", "henke-code-autentica", "henke-arch-banco",
            "henke-ui-tipografia", "henke-ui-responsivo", "henke-ui-estados",
        ])
        self.assertEqual(route["skills"][1]["dependencies"], ["henke-ui-estados"])
        self.assertEqual(route["gates_required"], list(MODE_GATES["EXECUTAR"]))
        for overflow in (prompt + " e envie email",
                         "envie email e banco de dados e crie login e crie um site"):
            with self.subTest(prompt=overflow), self.assertRaisesRegex(ValueError, "SKILL-LIMIT: 7 > 6"):
                route_request(overflow, scope_paths=[])

    def test_negated_tasks_do_not_rank_as_affirmative(self):
        # Spec §9: exclusões de tarefas não são sintomas de falha no produto.
        for prompt in ("não crie login e crie um site",
                       "crie um site e não crie login",
                       "sem logs estruturados e crie um site",
                       "não envie email e crie um site"):
            with self.subTest(prompt=prompt):
                route = route_request(prompt, scope_paths=[])
                self.assertEqual([s["name"] for s in route["skills"]], self.names)
        route = route_request("o logout não funciona", scope_paths=[])
        self.assertEqual([s["name"] for s in route["skills"]], ["henke-code-autentica"])

    def test_missing_cycle_dedup_and_limit(self):
        from henke.skill_selection import resolve_selection
        names = list("abcdefg")
        edges = {"a": ["b", "c"], "b": ["c"]}
        self.assertEqual(resolve_selection(["a", "a"], edges, set(names)), ["a", "b", "c"])
        self.assertEqual(resolve_selection(names[:6], {}, set(names)), names[:6])
        for roots, graph, allowed in [(["a"], edges, {"a", "b"}),
                                      (["a"], {"a": ["b"], "b": ["a"]}, set(names)),
                                      (names[:6], {"a": ["g"]}, set(names))]:
            with self.subTest(graph=graph), self.assertRaises(ValueError):
                resolve_selection(roots, graph, allowed)
        (self.root / self.names[-1] / "SKILL.md").unlink()
        with self.assertRaisesRegex(ValueError, "responsivo"):
            self.route()

    def test_compact_cli_round_trip(self):
        import contextlib
        import io
        out = io.StringIO()
        with patch.object(cli_base, "SUITE_ROOT", self.root), contextlib.redirect_stdout(out):
            self.assertEqual(cli_base._cmd_route(self.prompt, self.root, compact=True), 0)
        compact = json.loads(out.getvalue())
        self.assertEqual(compact["skills"], self.names)
        route = _normalize_route(compact)
        self.assertEqual(route, self.route())
        self.assertEqual(self.build(route)[1], "")


class AuthTargetTests(unittest.TestCase):
    def test_auth_target_is_requested_operation(self):
        root = Path(__file__).resolve().parents[1]
        rows = [json.loads(line) for line in
                (root / "evals/router_corpus.jsonl").read_text(encoding="utf-8").splitlines()]
        rows = [row for row in rows if row.get("auth_target")]
        self.assertTrue(rows)
        for row in rows:
            with self.subTest(prompt=row["prompt"]):
                route = route_request(row["prompt"], scope_paths=[])
                names = [skill["name"] for skill in route["skills"]]
                self.assertEqual(names, row["expect_skills"])
                self.assertEqual(route["mode"], row["expect_mode"])
                self.assertEqual(route["requires_human_auth"], row["expect_auth"])
                self.assertEqual(route["gates_required"], list(MODE_GATES[row["expect_mode"]]))
                edges = [(s["name"][6:], dep[6:]) for s in route["skills"]
                         for dep in s["dependencies"]]
                self.assertEqual(edges, [tuple(edge) for edge in row["expect_dependencies"]])
                envelope, error = auto_driver._build_envelope(row["prompt"], route, {}, {},
                                                              root, "auth-target", "echo")
                self.assertEqual(error, "")
                self.assertEqual([s["name"] for s in envelope["skills"]], names)
                for skill in envelope["skills"]:
                    raw = (root / skill["name"] / "SKILL.md").read_bytes()
                    self.assertEqual(skill["content"].encode("utf-8"), raw)
                    self.assertEqual(skill["sha256"], hashlib.sha256(raw).hexdigest())
