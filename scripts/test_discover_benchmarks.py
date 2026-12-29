import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "discover_benchmarks.py"
COMMIT = "a" * 40


def release(model, highlights, revision="2"):
    return {
        "key": "org/" + model, "model": model,
        "report": {
            "id": "arxiv:1234.56789", "kind": "technical report",
            "url": "https://arxiv.org/abs/1234.56789v" + revision,
            "revision": revision, "highlights": highlights,
        },
    }


class DiscoveryTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.reports = self.root / "catalog.json"
        self.catalog = self.root / "benchmarks.json"
        self.catalog.write_text(json.dumps([
            {"id": "automation", "name": "AutomationBench"},
            {"id": "terminal", "name": "Terminal-Bench 2.0", "family": "Terminal-Bench"},
            {"id": "swe", "name": "SWE-bench Verified"},
            {"id": "live", "name": "LiveCodeBench"},
        ]))
        self.save([release("a", "MPDocBench and MarathonDocBench.")])

    def save(self, releases):
        self.reports.write_text(json.dumps({"releases": releases, "version": 1}))

    def run_cli(self, *args, check=True):
        return subprocess.run(
            [sys.executable, str(SCRIPT), "--reports", str(self.reports), "--catalog", str(self.catalog),
             "--reports-commit", COMMIT, *args],
            cwd=self.root, text=True, capture_output=True, check=check,
        )

    def test_same_report_keeps_distinct_names_and_all_model_references(self):
        text = "MPDocBench and MarathonDocBench."
        self.save([release("a", text), release("b", text), release("c", text, "3")])
        result = json.loads(self.run_cli().stdout)
        self.assertEqual({r["name"] for r in result["candidates"]}, {"MPDocBench", "MarathonDocBench"})
        for row in result["candidates"]:
            self.assertEqual(row["status"], "pending_review")
            self.assertEqual(len(row["evidence"]), 2)
            first, second = row["evidence"]
            self.assertEqual(first["report_revision"], "2")
            self.assertEqual(second["report_revision"], "3")
            self.assertEqual([r["key"] for r in first["releases"]], ["org/a", "org/b"])
            self.assertEqual(first["releases"][0]["pointer"], "/releases/0/report/highlights")
            start, end = first["span"]
            self.assertEqual(text[start:end], row["name"])
            self.assertIn("v2", first["url"])

    def test_known_aliases_versions_and_variants_remain_separate(self):
        self.save([release("x", "SWE-Bench Verified, Terminal-Bench 2.0, Terminal-Bench-Science 0.1, "
                               "Terminal-Bench 4.0, 3DCodeBench and AutomationBench-AA."),
                   release("y", "automationBench_AA and 3DCodeBench v1.1")])
        result = json.loads(self.run_cli().stdout)
        rows = {(r["name"], r["version"]): r for r in result["candidates"]}
        self.assertEqual(len(rows), 5)
        self.assertEqual(rows["Terminal-Bench-Science", "0.1"]["queue"], "new_benchmark")
        self.assertEqual(rows["Terminal-Bench", "4.0"]["queue"], "protocol_review")
        self.assertEqual(rows["AutomationBench-AA", None]["queue"], "protocol_review")
        self.assertEqual(rows["AutomationBench-AA", None]["related_ids"], ["automation"])
        self.assertEqual(len(rows["AutomationBench-AA", None]["evidence"]), 2)
        self.assertEqual(rows["3DCodeBench", None]["queue"], "new_benchmark")
        self.assertIn(("3DCodeBench", "1.1"), rows)
        self.assertEqual(result["stats"]["known_mentions"], 2)

    def test_scores_and_generic_words_do_not_create_versions_or_candidates(self):
        self.save([release("x", "Retrieval and per-benchmark results. LiveCodeBench 26.9 → 48.6, "
                               "SecEval 60.6 → 62.1, SecEval 60.6%, LiveCodeBench 26.9 vs. 48.6, "
                               "SecEval 12.4 points, SecEval-v2.1 and SecEval v2.1.")])
        rows = json.loads(self.run_cli().stdout)["candidates"]
        self.assertCountEqual([(r["name"], r["version"]) for r in rows], [("SecEval", None), ("SecEval", "2.1")])

    def test_read_only_repeatable_and_auditable(self):
        self.save([release("x", "FirstBench."), {"key": "org/y", "model": "y"},
                   release("z", "")])
        before = {p.name: p.read_bytes() for p in self.root.iterdir()}
        raw = self.run_cli().stdout
        self.assertEqual(raw, self.run_cli().stdout)
        payload = json.loads(raw)
        self.assertEqual(payload["inputs"]["reports_commit"], COMMIT)
        self.assertEqual(payload["inputs"]["reports_sha256"], hashlib.sha256(before["catalog.json"]).hexdigest())
        self.assertEqual(payload["inputs"]["catalog_sha256"], hashlib.sha256(before["benchmarks.json"]).hexdigest())
        self.assertEqual(payload["stats"]["with_highlights"], 1)
        self.assertEqual(payload["stats"]["releases"], 3)
        md = self.run_cli("--format", "markdown").stdout
        self.assertIn("FirstBench", md)
        self.assertIn("https://arxiv.org/abs/1234.56789v2", md)
        self.assertNotEqual(self.run_cli("--write", check=False).returncode, 0)
        self.assertEqual(before, {p.name: p.read_bytes() for p in self.root.iterdir()})

    def test_invalid_sources_fail_closed(self):
        for raw in ("{", '{"version":2,"releases":[]}', '{"version":1, "releases":[{}]}'):
            self.reports.write_text(raw)
            failed = self.run_cli(check=False)
            self.assertNotEqual(failed.returncode, 0)
            self.assertFalse(failed.stdout)
        row = release("x", "TestBench")
        row["report"]["url"] = "javascript:alert(1)"
        self.save([row])
        self.assertNotEqual(self.run_cli(check=False).returncode, 0)
        self.save([release("x", "TestBench")])
        self.catalog.write_text("[]")
        self.assertNotEqual(self.run_cli(check=False).returncode, 0)
