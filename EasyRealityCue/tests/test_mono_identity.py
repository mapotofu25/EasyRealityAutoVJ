"""Regression for CUE / AVJ mono PCM identity. Run with PYTHONPATH=src."""
from pathlib import Path
import tempfile
import wave

import numpy as np

from ercue.audio.player import AudioTrack
from ercue.model import fp_core, fp_pack
from ercue.ui import identity_scan
from ercue.ui.export_fingerprints import FingerprintExportMixin


def test_mono_identity():
    with tempfile.TemporaryDirectory() as tmp:
        rng = np.random.default_rng(114)
        for rate, channels in [(16000, 1), (44100, 1), (48000, 1), (44100, 2)]:
            path = str(Path(tmp) / f"demo-{rate}-{channels}.wav")
            pcm = rng.integers(-14000, 14000, (rate * 12, channels), dtype="<i2")
            with wave.open(path, "wb") as f:
                f.setparams((channels, 2, rate, 0, "NONE", ""))
                f.writeframes(pcm.tobytes())
            expected = (pcm.astype(np.float32) / 32768).mean(axis=1)
            mono, sr = identity_scan.decode_mono(path)
            assert sr == rate
            np.testing.assert_array_equal(mono, expected)
            play = AudioTrack(path, samplerate=rate).samples()
            assert play.shape == (2, len(expected))
            if channels == 1:
                for ch in play:
                    np.testing.assert_allclose(ch, expected * np.float32(2 ** -0.5), atol=1e-7)
            else:
                np.testing.assert_array_equal(play.T, pcm.astype(np.float32) / 32768)
            hashes, sig = fp_core.hashes_and_signature(expected, rate)
            assert hashes and sig
            assert identity_scan.IdentityScanWorker(path, 0).analyze()[2] == sig
            identity_scan.clear_hash_cache()
            packs, errors = FingerprintExportMixin._compute_fp_packs([(0, sig, path)])
            assert not errors and packs[sig] == fp_pack.pack_hashes(hashes)
            print("PASS", rate, channels, sig)


if __name__ == "__main__":
    test_mono_identity()
