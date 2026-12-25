"""Dependency-free tests for the web side of the subtitles-only "Clean subtitles" job."""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from test_worker_controls import PC_CONSTANTS, extract


class FakeHTTPException(Exception):
    def __init__(self, status_code, detail):
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


def _json_io():
    def read_json(path, default):
        return json.loads(path.read_text()) if path.exists() else default

    def write_json(path, data):
        path.write_text(json.dumps(data))
    return read_json, write_json


class QueueMediaJobTests(unittest.TestCase):
    def _ns(self, reason=None, rows=None):
        queued = []
        ns = extract("queue_media_job", variables={
            "HTTPException": FakeHTTPException,
            "CONFIG": Path("config.yaml"),
            "pc": SimpleNamespace(**PC_CONSTANTS, load_config=lambda _p: {}, clean_subtitle_unavailable_reason=lambda _cfg: reason,
                                  clean_subtitles_decline_reason=lambda e: "Title is awaiting review"
                                  if (e or {}).get("status") == "awaiting-review" else None),
            "state_row_for": lambda p: {Path(k): v for k, v in (rows or {}).items()}.get(p, {}),
            "queue_process": lambda p, mode="process": queued.append((p, mode)) or {"path": str(p), "mode": mode},
        })
        return ns["queue_media_job"], queued

    def test_clean_subtitles_queues_the_subtitles_only_mode(self):
        queue, queued = self._ns()
        job = queue(Path("/media/Movie.mkv"), "clean-subtitles")
        self.assertEqual(queued, [(Path("/media/Movie.mkv"), "clean-subtitles")])
        self.assertEqual(job["mode"], "clean-subtitles")

    def test_default_mode_is_process(self):
        queue, queued = self._ns()
        queue(Path("/media/Movie.mkv"), None)
        self.assertEqual(queued, [(Path("/media/Movie.mkv"), "process")])

    def test_clean_subtitles_refused_with_reason_when_unavailable(self):
        queue, queued = self._ns(reason="CLEAN subtitles are disabled")
        with self.assertRaises(FakeHTTPException) as err:
            queue(Path("/media/Movie.mkv"), "clean-subtitles")
        self.assertEqual(err.exception.status_code, 409)
        self.assertIn("disabled", err.exception.detail)
        self.assertEqual(queued, [])

    def test_clean_subtitles_refused_for_a_title_awaiting_review(self):
        queue, queued = self._ns(rows={"/media/Movie.mkv": {"status": "awaiting-review"}})
        with self.assertRaises(FakeHTTPException) as err:
            queue(Path("/media/Movie.mkv"), "clean-subtitles")
        self.assertEqual(err.exception.status_code, 409)
        self.assertIn("review", err.exception.detail)
        self.assertEqual(queued, [])
        queue(Path("/media/Movie.mkv"), None)  # a normal Process is still allowed
        self.assertEqual(queued, [(Path("/media/Movie.mkv"), "process")])

    def test_unknown_mode_rejected(self):
        queue, queued = self._ns()
        with self.assertRaises(FakeHTTPException) as err:
            queue(Path("/media/Movie.mkv"), "apply-report")
        self.assertEqual(err.exception.status_code, 400)
        self.assertEqual(queued, [])


class StopCleanSubtitlesJobTests(unittest.TestCase):
    def test_stop_keeps_the_audio_record_and_does_not_block_scanning(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            movie = root / "movie.mkv"
            movie.write_bytes(b"sample")
            read_json, write_json = _json_io()
            files = {
                "HEARTBEAT": root / "heartbeat.json", "QUEUE": root / "queue.json",
                "CANCELLED": root / "cancelled.json", "STATE": root / "state.json",
                "CONFIG": root / "config.yaml", "VERSION": "test",
                "read_json": read_json, "write_json": write_json,
                "pc": SimpleNamespace(**PC_CONSTANTS, load_config=lambda _: {}, fingerprint=lambda _: "fp"),
                "remote_asr": SimpleNamespace(enabled=lambda _: False),
            }
            write_json(files["HEARTBEAT"], {"current": str(movie), "status": "remuxing"})
            write_json(files["QUEUE"], [{"id": "a", "path": str(movie), "mode": "clean-subtitles"}])
            write_json(files["STATE"], {"files": {str(movie): {"status": "applied", "fingerprint": "fp"}}})
            worker = extract("WorkerSupervisor", variables=files)["WorkerSupervisor"]()
            worker.stop_process = lambda graceful_seconds: None
            worker.start = lambda: None
            self.assertTrue(worker.stop_current()["ok"])
            entry = read_json(files["STATE"], {})["files"][str(movie)]
            self.assertEqual(entry["status"], "applied")
            self.assertEqual(entry["clean_subtitle"]["status"], "cancelled")
            self.assertNotIn(str(movie), read_json(files["CANCELLED"], {}))
            self.assertEqual(read_json(files["QUEUE"], []), [])


if __name__ == "__main__":
    unittest.main()
