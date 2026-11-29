import copy
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from data_schema import join_state, split_state


class StateSchemaTests(unittest.TestCase):
    def test_round_trip_keeps_unknown_fields_and_empty_sections(self):
        state = {"audio": {"device_name": "local"}, "output": {}, "cue": {},
                 "ui": {"favorites": [{"clips": ["old.mov"]}], "preview": {"on": True}},
                 "clip_tags": {"old.mov": ["high"]}, "clip_roles": {"old.mov": {"fg": True}},
                 "future_extension": {"nested": [1, {"unknown": True}]}, "_migration": True}
        original = copy.deepcopy(state)
        parts = split_state(state)
        self.assertEqual(join_state(parts), state)
        self.assertIn("audio", parts.settings)
        self.assertIn("clip_tags", parts.shared)
        self.assertIn("clip_roles", parts.project)
        parts.project["future_extension"]["nested"].append(2)
        self.assertEqual(state, original)

    def test_physical_devices_stay_local_and_cue_sources_shared(self):
        state = {"output": {"screen": 2, "width": 1280, "configs": [
            {"id": "a", "screens": [{"id": "s", "display": 1, "uv": [0, 0, 1, 1]}]},
            {"id": "b", "screens": [{"id": "s", "display": 2}]}]},
            "cue": {"recent": ["a.ercue"], "sheets": [{"path": "a.ercue"}],
                    "fp_songs": {"id": {"song_id": 42}}, "fp_same": {"id": "a.wav"}}}
        parts = split_state(state)
        self.assertEqual(join_state(parts), state)
        self.assertNotIn("display", parts.project["output"]["configs"][0]["screens"][0])
        self.assertEqual(parts.devices["1"]["0"], 2)
        self.assertIn("fp_songs", parts.shared["cue"])
        self.assertIn("sheets", parts.project["cue"])

    def test_legacy_duplicate_ids_and_malformed_sections_survive(self):
        for configs in (None, {}, [{"screens": None}], [{"screens": [
                {"display": 1}, {"display": 2}]}]):
            state = {"output": {"configs": configs}, "_screen_devices": {"old": 42}}
            self.assertEqual(join_state(split_state(state)), state)


if __name__ == "__main__":
    unittest.main()
