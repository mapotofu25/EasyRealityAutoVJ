import copy
from pathlib import Path
import shutil
import sys
import unittest
from unittest.mock import patch

from support import scratch
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from analysis_library import AnalysisLibrary
from analysis_transfer import export_video_companions, import_video_companions


class TransferTests(unittest.TestCase):
    # Other GUI tests may already have imported PyAV. Make decoder imports
    # unavailable during this operation instead of relying on suite order.
    @patch.dict(sys.modules, {"av": None, "cv2": None})
    def test_export_then_import_on_another_root_without_decoding(self):
        with scratch() as directory:
            root = Path(directory)
            a = root / "drive-a" / "clip.mov"
            a.parent.mkdir()
            a.write_bytes(b"identical media content")
            path = str(a)
            source = {"library": [path], "dyn_tag_ver": 9,
                      "clip_scanned": {path: True}, "clip_tags": {path: ["high"]},
                      "clip_score": {path: .8}, "clip_roles": {path: {"fg": True}}}
            original = copy.deepcopy(source)
            result = export_video_companions(source, [path], AnalysisLibrary(root / "local-a"))
            self.assertEqual(result["counts"], {"synced": 1})
            self.assertEqual(source, original)
            b = root / "drive-b" / "renamed.mov"
            b.parent.mkdir()
            shutil.copy2(a, b)
            shutil.copy2(Path(path + ".eravjmeta"), Path(str(b) + ".eravjmeta"))
            target = {"library": [str(b)], "clip_roles": {str(b): {"bg": True}}}
            result = import_video_companions(target, [str(b)], AnalysisLibrary(root / "local-b"))
            self.assertEqual(result["counts"], {"reused": 1})
            self.assertEqual(target["clip_score"][str(b)], .8)
            self.assertEqual(target["clip_roles"][str(b)], {"bg": True})
