"""Offline review only. Thresholds are fitted on the 114 reviewed phrases."""
from functools import lru_cache
from pathlib import Path
import sys
import numpy as np


def accept(score, vocal, peak, seconds, strong):
    clear = (peak >= .90) & (seconds >= 3.) & (strong >= .8)
    supported = (clear & (score >= .25)) | ((score >= .60) & (peak >= .50))
    return supported & ((vocal >= .006) | (score >= .73))


@lru_cache(maxsize=1)
def classifier():
    import onnxruntime as ort
    root = Path(getattr(sys, '_MEIPASS', Path(__file__).resolve().parents[2]))
    folder = root/'assets/models/build_voice'
    opts = ort.SessionOptions()
    opts.intra_op_num_threads = 2
    opts.inter_op_num_threads = 1
    model = ort.InferenceSession(str(folder/'yamnet.onnx'),opts,providers=['CPUExecutionProvider'])
    with np.load(folder/'build_voice_v1.npz', allow_pickle=False) as f:
        weights = f['weights']
        bias = float(f['bias'])
    if weights.shape != (1024,) or not np.all(np.isfinite(weights)) or not np.isfinite(bias):
        raise ValueError('Invalid Build Up classifier')
    return model, weights, bias


def review(sig, sr, ev):
    if not np.isfinite(sig).all() or ev[0] < .50:
        return False
    model, weights, bias = classifier()
    wave = np.interp(np.arange(0,len(sig),sr/16000),np.arange(len(sig)),sig).astype('f')
    scores, embedding = model.run(['output_0','output_1'],{'waveform':wave})
    pooled = embedding.mean(axis=0)
    score = float((pooled/max(np.linalg.norm(pooled),1e-6)) @ weights + bias)
    # YAMNet class indices for speech and singing. Neither alone is a cue.
    return bool(accept(score, float(scores[:,[0,24]].max()), *ev))
