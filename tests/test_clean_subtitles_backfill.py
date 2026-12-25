"""Dependency-free tests for the bulk "Clean subtitles" action and the library backfill."""
from __future__ import annotations

import unittest
from pathlib import Path
from types import SimpleNamespace

from test_worker_controls import PC_CONSTANTS, extract


class FakeHTTPException(Exception):
    def __init__(self, status_code, detail):
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


def _decline(entry):
    return "Title is awaiting review" if (entry or {}).get("status") == "awaiting-review" else None


def _pc(reason=None):
    return SimpleNamespace(**PC_CONSTANTS, load_config=lambda _p: {}, clean_subtitle_unavailable_reason=lambda _cfg: reason,
                           clean_subtitles_decline_reason=_decline)


class BulkCleanSubtitlesTests(unittest.TestCase):
    def _ns(self, reason=None, rows=None):
        queued, reset = [], []
        ns = extract("run_bulk_action", "queue_clean_subtitles", variables={
            "HTTPException": FakeHTTPException, "CONFIG": Path("config.yaml"), "pc": _pc(reason),
            "state_row_for": lambda p: {Path(k): v for k, v in (rows or {}).items()}.get(p, {}),
            "queue_process": lambda p, mode="process": queued.append((p, mode)) or {"path": str(p), "mode": mode},
            "reset_one": reset.append,
        })
        return ns["run_bulk_action"], queued, reset

    def test_queues_one_clean_subtitles_job_per_selected_title(self):
        bulk, queued, _ = self._ns()
        paths = [Path("/media/A.mkv"), Path("/media/B.mp4")]
        result = bulk("clean-subtitles", paths)
        self.assertEqual(queued, [(Path("/media/A.mkv"), "clean-subtitles"), (Path("/media/B.mp4"), "clean-subtitles")])
        self.assertEqual(result["count"], 2)

    def test_refused_with_reason_and_nothing_queued_when_unavailable(self):
        bulk, queued, _ = self._ns(reason="CLEAN subtitles need Subtitle Assist, which is disabled")
        with self.assertRaises(FakeHTTPException) as err:
            bulk("clean-subtitles", [Path("/media/A.mkv")])
        self.assertEqual(err.exception.status_code, 409)
        self.assertIn("Subtitle Assist", err.exception.detail)
        self.assertEqual(queued, [])

    def test_titles_awaiting_review_are_skipped_with_a_reason(self):
        bulk, queued, _ = self._ns(rows={"/media/A.mkv": {"status": "awaiting-review"}})
        result = bulk("clean-subtitles", [Path("/media/A.mkv"), Path("/media/B.mkv")])
        self.assertEqual(queued, [(Path("/media/B.mkv"), "clean-subtitles")])
        self.assertEqual(result["count"], 1)
        self.assertEqual([x["path"] for x in result["skipped"]], [str(Path("/media/A.mkv"))])
        self.assertIn("review", result["skipped"][0]["reason"])

    def test_existing_actions_still_work(self):
        bulk, queued, reset = self._ns()
        bulk("reprocess", [Path("/media/A.mkv")])
        bulk("reset", [Path("/media/B.mkv")])
        self.assertEqual(queued, [(Path("/media/A.mkv"), "process")])
        self.assertEqual(reset, [Path("/media/B.mkv")])
        with self.assertRaises(FakeHTTPException) as err:
            bulk("explode", [])
        self.assertEqual(err.exception.status_code, 400)


HISTORY = {
    "/media/Applied.mkv": {"status": "applied"},
    "/media/NoDetections.mkv": {"status": "no-detections"},
    "/media/CleanExists.mkv": {"status": "clean-exists"},
    "/media/Dialogue.mkv": {"status": "dialogue-applied"},
    "/media/AlreadyClean.mkv": {"status": "applied", "clean_subtitle": {"status": "clean-subtitles-applied"}},
    "/media/NoSource.mkv": {"status": "no-detections", "clean_subtitle": {"status": "no-subtitle-source"}},
    "/media/Cancelled.mkv": {"status": "applied", "clean_subtitle": {"status": "cancelled"}},
    "/media/Failed.mkv": {"status": "error"},
    "/media/Review.mkv": {"status": "awaiting-review"},
    "/media/Waiting.mkv": {"status": "waiting-subtitle"},
    "/media/Skipped.mkv": {"status": "skipped-rating"},
    "/media/DryRun.mkv": {"status": "dry-run"},
}


class BackfillCandidateTests(unittest.TestCase):
    def setUp(self):
        self.candidates = extract("clean_subtitle_backfill_candidates", variables={"pc": _pc()})["clean_subtitle_backfill_candidates"]

    def test_counts_processed_titles_without_a_clean_subtitle_including_no_detections(self):
        self.assertEqual(sorted(self.candidates(HISTORY)), [
            "/media/Applied.mkv", "/media/Cancelled.mkv", "/media/CleanExists.mkv",
            "/media/Dialogue.mkv", "/media/NoDetections.mkv", "/media/NoSource.mkv",
        ])

    def test_subtitle_only_clean_without_a_recorded_subtitle_counts_as_processed(self):
        self.assertEqual(self.candidates({"/m/S.mkv": {"status": "subtitle-only-clean"}}), ["/m/S.mkv"])

    def test_legacy_clean_exists_status_counts_as_processed(self):
        self.assertEqual(self.candidates({"/m/Old.mkv": {"status": "skipped-clean-exists"}}), ["/m/Old.mkv"])


class BackfillEndpointTests(unittest.TestCase):
    def _ns(self, reason=None, history=None):
        queued = []
        ns = extract("clean_subtitle_backfill_status", "queue_clean_subtitle_backfill",
                     "clean_subtitle_backfill_candidates", "queue_clean_subtitles", variables={
            "HTTPException": FakeHTTPException, "CONFIG": Path("config.yaml"), "pc": _pc(reason),
            "queue_process": lambda p, mode="process": queued.append((p, mode)) or {"path": str(p), "mode": mode},
            "_clean_subtitle_backfill_history": lambda _cfg: dict(HISTORY if history is None else history),
            "state_row_for": lambda p: {Path(k): v for k, v in (HISTORY if history is None else history).items()}.get(p, {}),
        })
        return ns, queued

    def test_status_reports_count_without_queueing(self):
        ns, queued = self._ns()
        status = ns["clean_subtitle_backfill_status"]()
        self.assertEqual(status, {"available": True, "reason": None, "count": 6})
        self.assertEqual(queued, [])

    def test_availability_only_status_skips_the_library_scan(self):
        ns, _ = self._ns()
        ns["_clean_subtitle_backfill_history"] = lambda _cfg: self.fail("library scanned")
        self.assertEqual(ns["clean_subtitle_backfill_status"](count=False), {"available": True, "reason": None, "count": None})

    def test_status_reports_reason_when_unavailable(self):
        ns, _ = self._ns(reason="CLEAN subtitles are disabled")
        status = ns["clean_subtitle_backfill_status"]()
        self.assertFalse(status["available"])
        self.assertIn("disabled", status["reason"])

    def test_nothing_is_queued_without_confirmation(self):
        ns, queued = self._ns()
        with self.assertRaises(FakeHTTPException) as err:
            ns["queue_clean_subtitle_backfill"](confirm=False)
        self.assertEqual(err.exception.status_code, 400)
        self.assertEqual(queued, [])

    def test_confirmed_backfill_queues_every_candidate_as_clean_subtitles_jobs(self):
        ns, queued = self._ns()
        result = ns["queue_clean_subtitle_backfill"](confirm=True)
        self.assertEqual(result["count"], 6)
        self.assertEqual({mode for _, mode in queued}, {"clean-subtitles"})
        self.assertEqual(sorted(p for p, _ in queued), sorted(map(Path, [
            "/media/Applied.mkv", "/media/Cancelled.mkv", "/media/CleanExists.mkv",
            "/media/Dialogue.mkv", "/media/NoDetections.mkv", "/media/NoSource.mkv",
        ])))

    def test_confirmed_backfill_refused_when_unavailable(self):
        ns, queued = self._ns(reason="CLEAN subtitles are disabled")
        with self.assertRaises(FakeHTTPException) as err:
            ns["queue_clean_subtitle_backfill"](confirm=True)
        self.assertEqual(err.exception.status_code, 409)
        self.assertEqual(queued, [])


if __name__ == "__main__":
    unittest.main()
