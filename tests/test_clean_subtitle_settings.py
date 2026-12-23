"""Dependency-free tests: clean_subtitle settings are shown and saved by the web settings API."""
from __future__ import annotations

import json
import unittest
from types import SimpleNamespace

from test_worker_controls import extract


def _payload_fn():
    ns = extract("settings_payload", variables={
        "json": json,
        "secret_store": SimpleNamespace(statuses=lambda _spec: {}),
        "_secret_spec": lambda _cfg: {},
    })
    return ns["settings_payload"]


def _save_fn():
    return extract("_bool_into", "clean_subtitle_settings_into", variables={
        "pc": SimpleNamespace(DEFAULT_CONFIG={"clean_subtitle": {
            "enabled": False, "title": "English - CLEAN", "language": "eng", "mask_style": "asterisks",
            "make_default": False, "place_first": True}}),
        "subassist": SimpleNamespace(MASK_STYLES=("asterisks", "first_letter", "remove")),
    })["clean_subtitle_settings_into"]


class CleanSubtitleSettingsTests(unittest.TestCase):
    def test_payload_exposes_clean_subtitle_section(self):
        section = {"enabled": True, "title": "Clean", "language": "eng", "mask_style": "remove",
                   "make_default": True, "place_first": False}
        payload = _payload_fn()({"clean_subtitle": section})
        self.assertEqual(payload["clean_subtitle"], section)

    def test_every_option_round_trips_through_the_config(self):
        raw = {}
        body = {"enabled": True, "title": " My CLEAN ", "language": "spa", "mask_style": "first_letter",
                "make_default": True, "place_first": False}
        _save_fn()(raw, body)
        self.assertEqual(raw["clean_subtitle"], {"enabled": True, "title": "My CLEAN", "language": "spa",
                                                 "mask_style": "first_letter", "make_default": True,
                                                 "place_first": False})
        self.assertEqual(_payload_fn()(raw)["clean_subtitle"], raw["clean_subtitle"])

    def test_blank_title_unknown_style_and_partial_updates(self):
        raw = {"clean_subtitle": {"enabled": True, "mask_style": "remove", "place_first": False}}
        _save_fn()(raw, {"title": "  ", "mask_style": "bogus", "make_default": 1})
        self.assertEqual(raw["clean_subtitle"], {"enabled": True, "mask_style": "asterisks", "place_first": False,
                                                 "title": "English - CLEAN", "make_default": True})


if __name__ == "__main__":
    unittest.main()
