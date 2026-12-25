"""Audio selection regression tests, without media dependencies."""
import ast
import unittest
from pathlib import Path
from typing import Any

SOURCE = Path(__file__).resolve().parents[1] / "app" / "censorarr.py"
tree = ast.parse(SOURCE.read_text(encoding="utf-8"))
node = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "select_audio_stream")
namespace = {"Any": Any}
exec(compile(ast.Module(body=[node], type_ignores=[]), str(SOURCE), "exec"), namespace)
select = namespace["select_audio_stream"]


def track(title, language="eng", **disposition):
    return {"codec_type": "audio", "tags": {"title": title, "language": language},
            "disposition": disposition}


def probe(*tracks):
    return {"streams": list(tracks)}


class AudioSelectionTests(unittest.TestCase):
    def test_commentary_first_is_skipped(self):
        main = track("Main audio")
        self.assertEqual(select(probe(track("Director Commentary", default=1), main)), (main, 1))

    def test_comment_disposition_is_skipped(self):
        main = track("Stereo")
        self.assertEqual(select(probe(track("English", comment=1), main)), (main, 1))

    def test_default_english_program_preferred(self):
        main = track("Surround", default=1)
        self.assertEqual(select(probe(track("Stereo"), main)), (main, 1))

    def test_existing_clean_is_not_used_as_source(self):
        main = track("Main")
        self.assertEqual(select(probe(track("English - CLEAN", default=1), main)), (main, 1))

    def test_explicit_index_preserved(self):
        commentary = track("Commentary")
        self.assertEqual(select(probe(commentary, track("Main")), 0), (commentary, 0))

    def test_only_commentary_requires_explicit_selection(self):
        with self.assertRaises(RuntimeError):
            select(probe(track("Director Commentary")))

    def test_language_fallback(self):
        original = track("Original", "jpn")
        self.assertEqual(select(probe(original)), (original, 0))


if __name__ == "__main__":
    unittest.main()
