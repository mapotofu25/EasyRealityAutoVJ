"""Path isolation is required before any GUI or migration tests run."""
import os
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch
from support import scratch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import app_paths


class DataRootTests(unittest.TestCase):
    def test_source_and_frozen_roots_are_separate(self):
        with scratch() as directory:
            with patch.dict(os.environ, {"LOCALAPPDATA": directory}, clear=True):
                with patch.object(sys, "frozen", False, create=True):
                    self.assertEqual(app_paths.data_root(), Path(directory) / "AutoVJ-dev")
                with patch.object(sys, "frozen", True, create=True):
                    self.assertEqual(app_paths.data_root(), Path(directory) / "AutoVJ")

    def test_override_is_inherited_by_child_and_config(self):
        with scratch() as directory:
            target = Path(directory) / "isolated"
            env = dict(os.environ, AUTO_VJ_DATA_DIR=str(target))
            env["PYTHONPATH"] = str(Path(app_paths.__file__).parent)
            result = subprocess.run(
                [sys.executable, "-c", "import config; print(config.CONFIG_FILE)"],
                env=env, check=True, capture_output=True, text=True,
            )
            self.assertEqual(Path(result.stdout.strip()), target / "config.json")
            self.assertTrue(target.is_dir())

    def test_reject_relative_override(self):
        with patch.dict(os.environ, {"AUTO_VJ_DATA_DIR": "relative"}):
            with self.assertRaises(ValueError):
                app_paths.data_root()

    def test_corrupt_layout_recovers_validated_previous_generation(self):
        from data_migration import migrate_data
        with scratch() as directory:
            root = Path(directory)
            layout = migrate_data(root)
            (root / "layout.json").write_text("broken",encoding="utf-8")
            self.assertEqual(app_paths.read_layout(root)["active"],layout["active"])
            (root / "layout.previous.json").write_text('{"active":"../../outside"}',encoding="utf-8")
            with self.assertRaises(ValueError):
                app_paths.read_layout(root)


if __name__ == "__main__":
    unittest.main()
