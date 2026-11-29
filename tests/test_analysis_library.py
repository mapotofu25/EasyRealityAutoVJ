import copy
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

from support import scratch
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from analysis_library import AnalysisLibrary
from analysis_records import apply_audio, apply_video, audio_record, video_record
from asset_metadata import read_metadata, write_metadata


class AnalysisLibraryTests(unittest.TestCase):
    def setUp(self):
        self.directory = scratch()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.source = self.root / "clip.mov"
        self.source.write_bytes(b"media")
        self.library = AnalysisLibrary(self.root / "local")
        self.analysis = {"clip_tags": ["high"], "clip_score": .8,
                         "clip_scanned": True, "dyn_tag_ver": 9}

    def publish(self, **kwargs):
        return self.library.publish(self.source, self.analysis, kind="video",
                                    algorithm_version="dynamic-9", **kwargs)

    def test_readonly_keeps_local_data_and_explicit_retry_succeeds(self):
        import analysis_library
        real_write = analysis_library.atomic_write_bytes
        def fail_external(path, value):
            if path == Path(str(self.source) + ".eravjmeta"):
                raise PermissionError("read-only media drive")
            return real_write(path, value)
        with patch("analysis_library.atomic_write_bytes", side_effect=fail_external):
            self.assertEqual(self.publish(), "pending")
        row = self.library.status()[0]
        self.assertIn("read-only", row["error"])
        self.assertEqual(self.publish(), "synced")
        external = read_metadata(Path(str(self.source) + ".eravjmeta"), self.source)
        self.assertEqual(external.json_component("analysis.json"), self.analysis)

    def test_external_manual_fork_is_preserved(self):
        self.assertEqual(self.publish(manual={"x": 1}), "synced")
        target = Path(str(self.source) + ".eravjmeta")
        prior = read_metadata(target)
        write_metadata(self.source, self.analysis, kind="video", algorithm_version="dynamic-9",
                       manual={"x": 2}, expected_revision=prior.revision)
        original = target.read_bytes()
        self.assertEqual(self.publish(manual={"x": 3}), "conflict")
        self.assertEqual(target.read_bytes(), original)
        self.assertEqual(self.library.status()[0]["status"], "conflict")
        selected = self.library.resolve_local(self.source)
        self.assertEqual(selected.json_component("manual.json"), {"x": 3})
        self.assertEqual(self.library.status()[0]["status"], "synced")

    def test_same_content_manual_forks_at_different_paths_require_choice(self):
        import shutil
        from asset_metadata import MetadataConflict, companion_path
        self.publish(manual={"x": 1})
        moved = self.root / "moved.mov"
        shutil.copy2(self.source, moved)
        write_metadata(moved, self.analysis, kind="video", algorithm_version="dynamic-9", manual={"x": 2})
        with self.assertRaises(MetadataConflict):
            self.library.load_companion(moved)
        conflict = next(row for row in self.library.status() if row["path"] == str(moved.resolve()))
        self.assertEqual(conflict["status"],"conflict")
        local = self.library.resolve_local(moved)
        self.assertEqual(local.json_component("manual.json"),{"x":1})
        write_metadata(moved, self.analysis, kind="video", algorithm_version="dynamic-9", manual={"x":2},
                       expected_revision=local.revision)
        picked = self.library.load_companion(moved, accept_manual=True)
        self.assertEqual(picked.json_component("manual.json"), {"x": 2})

    def test_bridge_preserves_project_usage_and_music_manual_changes(self):
        path = str(self.source)
        state = {"clip_scanned": {path: True}, "clip_tags": {path: ["high"]},
                 "clip_roles": {path: {"fg": True}}, "clip_excluded": {path: True},
                 "dyn_tag_ver": 9, "clip_adj": {path: {"x": .4}}}
        before = copy.deepcopy(state)
        record = video_record(state, path)
        self.assertNotIn("clip_roles", record)
        apply_video(state, path, record)
        self.assertEqual(state, before)
        music = {"music_meta": {path: {"cover": "C:/private.jpg", "grid": {"beat_len": .5},
                                      "grid_manual": {"bpm": 121}}}}
        auto, manual = audio_record(music, path)
        self.assertNotIn("cover", auto)
        target = {}
        apply_audio(target, path, auto, manual)
        self.assertEqual(target["music_meta"][path]["grid_manual"], {"bpm": 121})
        with self.assertRaisesRegex(ValueError, "conflict"):
            apply_audio(target, path, auto, {"grid_manual": {"bpm": 122}})
