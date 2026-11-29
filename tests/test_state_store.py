import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

from support import scratch
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from state_store import StateConflict, StateStore


class StateStoreTests(unittest.TestCase):
    def test_failure_does_not_switch_partial_state_and_other_writer_rejected(self):
        with scratch() as directory:
            root = Path(directory)
            store = StateStore(root)
            first = {"library": ["old.mov"], "clip_tags": {"old.mov": ["high"]},
                     "audio": {"device_name": "private"}, "future": {"values": [1, 2]}}
            store.save(first)
            other = StateStore(root)
            self.assertEqual(other.load(), first)
            import state_store
            real_write = state_store.atomic_write_json
            def interrupt(path, value):
                if path == store.head_path:
                    raise OSError("injected disk full before switch")
                return real_write(path, value)
            with patch("state_store.atomic_write_json", side_effect=interrupt):
                with self.assertRaises(OSError):
                    store.save({"library": ["new.mov"]})
            self.assertEqual(StateStore(root).load(), first)
            store.save({"library": ["new.mov"]})
            with self.assertRaises(StateConflict):
                other.save(first)
            current = json.loads(store.head_path.read_text())["current"]
            damaged = store.root / "states" / current["revision"] / "project.json"
            damaged.write_text("{}")
            self.assertEqual(StateStore(root).load(), first)
            self.assertLessEqual(len(list((store.root / "states").iterdir())), 3)

    def test_invalid_head_recovers_backup_and_can_save(self):
        with scratch() as directory:
            store = StateStore(Path(directory))
            store.save({"library": ["first"]})
            store.save({"library": ["second"]})
            store.head_path.write_text("broken", encoding="utf-8")
            recovered = StateStore(Path(directory))
            self.assertEqual(recovered.load()["library"], ["first"])
            recovered.save({"library": ["third"]})
            self.assertEqual(StateStore(Path(directory)).load()["library"], ["third"])
