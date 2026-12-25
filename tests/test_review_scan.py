"""Regression tests for automatic scans of pending review reports."""

import ast
import logging
import time
import tempfile
import unittest
from pathlib import Path

SOURCE = Path(__file__).resolve().parents[1] / "app" / "censorarr.py"


class ReviewScanTests(unittest.TestCase):
    def setUp(self):
        # Extract the real daemon handlers, avoiding heavyweight media dependencies.
        tree = ast.parse(SOURCE.read_text(encoding="utf-8"))
        daemon = next(n for n in tree.body
                      if isinstance(n, ast.FunctionDef) and n.name == "daemon")
        handlers = [n for n in daemon.body if isinstance(n, ast.FunctionDef)
                    and n.name in {"handle_one", "handle_review_apply"}]
        self.assertEqual(len(handlers), 2)
        self.path = Path("movie.mkv")
        self.row = {"fingerprint": "fp", "config_signature": "sig",
                    "status": "awaiting-review", "report": "original.json"}
        self.state = {"files": {str(self.path): self.row.copy()}}
        self.calls = []
        self.ns = {
            "Path": Path, "logging": logging, "time": time,
            "state": self.state, "state_path": Path("state.json"),
            "cfg": {}, "sig": "sig", "fingerprint": lambda p: "fp",
            "clear_cancelled": lambda p: self.calls.append("clear_cancelled"),
            "cancelled_matches": lambda p: False,
            "marker_matches": lambda p, cfg: False,
            "rating_decision": self.rating_decision,
            "media_type_for": lambda p, cfg: "movie",
            "state_save": lambda p, state: self.calls.append("save"),
        }
        exec(compile(ast.Module(body=handlers, type_ignores=[]),
                     str(SOURCE), "exec"), self.ns)
        self.handle = self.ns["handle_one"]

    def rating_decision(self, p, cfg):
        # Reaching this gate means normal analysis was not skipped.
        self.calls.append("rating")
        return "wait", None, "test"

    def test_repeated_scans_preserve_pending_report(self):
        for _ in range(20):
            self.handle(self.path)
        self.assertEqual(self.calls, [])
        self.assertEqual(self.state["files"][str(self.path)], self.row)

    def test_dry_run_still_skips_unchanged_file(self):
        self.state["files"][str(self.path)]["status"] = "dry-run"
        self.handle(self.path)
        self.assertEqual(self.calls, [])

    def test_manual_reprocess_bypasses_skip(self):
        self.handle(self.path, force=True)
        self.assertEqual(self.calls, ["clear_cancelled", "rating", "save"])

    def test_changed_file_bypasses_skip(self):
        self.ns["fingerprint"] = lambda p: "new-fp"
        self.handle(self.path)
        self.assertEqual(self.calls, ["rating", "save"])

    def test_changed_config_bypasses_skip(self):
        self.ns["sig"] = "new-sig"
        self.handle(self.path)
        self.assertEqual(self.calls, ["rating", "save"])

    def test_other_status_is_not_skipped_by_review_guard(self):
        self.state["files"][str(self.path)]["status"] = "waiting-rating"
        self.handle(self.path)
        self.assertEqual(self.calls, ["rating", "save"])

    def test_review_approval_still_applies_saved_report(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "movie.mkv"
            path.touch()
            self.state["files"][str(path)] = self.row.copy()
            self.ns.update({
                "matcher": object(),
                "SUBTITLE_ONLY_STATUS": "subtitle-only-clean",
                "embedded_clean_subtitle_record": lambda result: None,
                "apply_report_to_file": lambda p, report, cfg, excluded, **kwargs:
                    self.calls.append(("apply", report, excluded)) or
                    {"status": "applied", "report": report},
                "marker_write": lambda *args, **kwargs: self.calls.append("marker"),
                "after_success": lambda *args: self.calls.append("success"),
                "update_heartbeat": lambda status: self.calls.append(status),
            })
            self.ns["handle_review_apply"]({"path": str(path), "excluded_indices": [1]})
            self.assertEqual(self.calls, [
                ("apply", "original.json", [1]), "save", "marker", "success", "idle"
            ])
            row = self.state["files"][str(path)]
            self.assertEqual(row["status"], "applied")
            self.assertTrue(row["review_applied"])


if __name__ == "__main__":
    unittest.main()
