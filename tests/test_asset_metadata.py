import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import unittest
from unittest.mock import patch
import zipfile

from support import scratch
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from asset_metadata import MetadataConflict, read_metadata, write_metadata
from atomic_io import atomic_write_bytes, exclusive_lock


class MetadataTests(unittest.TestCase):
    def setUp(self):
        self.directory = scratch()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.source = self.root / "素材.mov"
        self.source.write_bytes(b"fixture media bytes")
        self.target = self.root / "素材.mov.eravjmeta"

    def write(self, **kwargs):
        return write_metadata(self.source, {"tags": ["high"], "score": .8},
                              kind="video", algorithm_version="dynamic-9", **kwargs)

    def test_verification_reports_bytes_and_can_cancel_between_chunks(self):
        self.source.write_bytes(b"video" * 600000)
        self.write()
        updates = []
        metadata = read_metadata(self.target, self.source,
                                 progress=lambda done, total: updates.append((done, total)))
        self.assertTrue(metadata.verified)
        self.assertEqual(updates[0], (0, self.source.stat().st_size))
        self.assertEqual(updates[-1], (self.source.stat().st_size,) * 2)
        self.assertTrue(any(0 < done < total for done, total in updates))
        cancelled = [False]

        def cancel_after_first_chunk(done, total):
            if done:
                cancelled[0] = True

        with self.assertRaises(InterruptedError):
            read_metadata(self.target, self.source, lambda: cancelled[0], progress=cancel_after_first_chunk)

    def test_roundtrip_moved_media_and_same_name_different_content(self):
        first = self.write(manual={"tags": ["mine"]}, attachments={"fingerprints.bin": b"123"})
        moved = self.root / "other" / "renamed.mov"
        moved.parent.mkdir()
        shutil.copyfile(self.source, moved)
        loaded = read_metadata(self.target, moved)
        self.assertTrue(loaded.verified)
        self.assertEqual(loaded.json_component("manual.json"), {"tags": ["mine"]})
        self.assertEqual(loaded.components["fingerprints.bin"], b"123")
        with self.assertRaises(MetadataConflict):
            self.write()
        second = self.write(expected_revision=first.revision)
        self.assertEqual(second.manifest["parent_revision"], first.revision)
        moved.write_bytes(b"different content!")
        with self.assertRaisesRegex(ValueError, "different source"):
            read_metadata(self.target, moved)

    def test_invalid_container_and_component_checksum_rejected(self):
        self.write()
        with zipfile.ZipFile(self.target) as package:
            original = {n: package.read(n) for n in package.namelist()}
        for mutation in ("checksum", "traversal", "asset", "descriptor", "version", "missing"):
            with self.subTest(mutation=mutation):
                entries = dict(original)
                manifest = json.loads(entries["manifest.json"])
                if mutation == "checksum":
                    entries["analysis.json"] = b'{}'
                elif mutation == "traversal":
                    entries["../outside"] = b"bad"
                elif mutation == "asset":
                    manifest["asset"] = []
                elif mutation == "descriptor":
                    manifest["components"]["analysis.json"] = []
                elif mutation == "version":
                    manifest["min_reader_version"] = "future"
                entries["manifest.json"] = json.dumps(manifest).encode()
                if mutation == "missing":
                    del entries["manifest.json"]
                memory = io.BytesIO()
                with zipfile.ZipFile(memory, "w") as package:
                    for name, value in entries.items():
                        package.writestr(name, value)
                with self.assertRaises(ValueError):
                    read_metadata(io.BytesIO(memory.getvalue()))

    def test_failed_replace_and_cancel_preserve_original(self):
        first = self.write()
        original = self.target.read_bytes()
        with patch("atomic_io.os.replace", side_effect=PermissionError("read only")):
            with self.assertRaises(PermissionError):
                self.write(expected_revision=first.revision)
        self.assertEqual(self.target.read_bytes(), original)
        self.assertFalse(list(self.root.glob("*.tmp")))
        with self.assertRaises(InterruptedError):
            self.write(cancelled=lambda: True)
        self.assertEqual(self.target.read_bytes(), original)
        with self.assertRaisesRegex(ValueError, "replace the source"):
            self.write(destination=self.source)

    def test_os_lock_busy_then_released_after_process_death(self):
        lock = self.root / "write.lock"
        env = dict(os.environ, PYTHONPATH=str(Path(__file__).resolve().parents[1] / "src"))
        code = ("from atomic_io import exclusive_lock; from pathlib import Path; import sys,time; "
                "lock=exclusive_lock(Path(sys.argv[1])); lock.__enter__(); "
                "print('locked',flush=True); time.sleep(30)")
        child = subprocess.Popen([sys.executable, "-u", "-c", code, str(lock)],
                                 env=env, stdout=subprocess.PIPE, text=True)
        try:
            self.assertEqual(child.stdout.readline().strip(), "locked")
            with self.assertRaises(BlockingIOError):
                with exclusive_lock(lock):
                    self.fail("second process acquired live lock")
        finally:
            child.kill()
            child.wait(timeout=10)
            child.stdout.close()
        with exclusive_lock(lock):
            atomic_write_bytes(self.target, b"recovered")
        self.assertEqual(self.target.read_bytes(), b"recovered")


if __name__ == "__main__":
    unittest.main()
