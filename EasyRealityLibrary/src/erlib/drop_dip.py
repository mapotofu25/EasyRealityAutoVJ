"""Detect an eight-beat bass dip at a Drop onset. This is not a show cue."""
import numpy as np


def dip_db(audio, sr, beat):
    # Use per-beat power so a single kick cannot hide a quiet opening.
    n = round(sr * beat)
    if n < 128 or len(audio) < 16*n:
        return None
    frames = audio[:16*n].reshape(16, n)
    if not np.isfinite(frames).all():
        return None
    bins = np.fft.rfftfreq(n, 1/sr)
    energy = np.abs(np.fft.rfft(frames,axis=1)[:,(bins>=30)&(bins<=180)])**2
    levels = 10*np.log10(1e-12 + energy.sum(1)/(n*n))
    recovery = float(np.median(levels[8:]))
    difference = recovery - float(np.median(levels[:8]))
    if (recovery > -32 and difference >= 6 and
            all(np.median(levels[k:k+4]) < recovery-3 for k in (0,4)) and
            np.sum(levels[8:] >= recovery-3) >= 6):
        return round(difference, 2)
    return 0.0

def clear_release(sig, sr, beat):
    n = round(sr * beat)
    if len(sig) < 16*n or not np.isfinite(sig).all():
        return False
    frames = sig[:16*n].reshape(16,n)
    bins = np.fft.rfftfreq(n, 1/sr)
    power = np.abs(np.fft.rfft(frames,axis=1)[:,(bins>=30)&(bins<=180)])**2
    db = 10*np.log10(1e-12 + power.sum(1)/(n*n))
    base = np.median(db[:8])
    peak = np.median(db[8:])
    return peak > -32 and peak-base >= 3 and np.sum(db[8:]>=peak-4)>=6


def annotations(rows, audio, sr, bpm):
    beat = 60 / bpm
    audio = np.asarray(audio)
    if audio.ndim == 2:
        audio = audio.mean(axis=1)
    result = []
    for t,u,k,v in rows:
        if k != 'drop' or v < 72 or u-t < beat*23.99:
            continue
        db = dip_db(audio[round(sr*t):], sr, beat)
        if db:
            result.append(dict(start=t, end=t+8*beat, beats=8, bass_drop_db=db))
    return result
