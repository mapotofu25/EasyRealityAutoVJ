"""Recognise a deck's file by its sound when its tags and digests say nothing.

Works across formats (MP3, M4A, FLAC...): the fingerprints scanned for live
recognition also tell whether another file is the same recording on the same
timeline. Decodes a whole file, so never call it from the DJ or render loop.
"""
from contextlib import closing
from pathlib import Path
import sqlite3

from audio_decode import decode_mono
from fp import HOP_SIZE, SAMPLE_RATE, fingerprint_audio

WINDOW_S = 10.0
SLACK = 6               # hops, about 0.28 s: encoder delay plus quantisation
MIN_SCORE = 0.05        # copies scored 0.077 and up, other songs 0.002 at most


def _votes(db, hashes, start, wanted):
    """Aligned votes per wanted song, counting only the expected timeline."""
    offsets, votes = {}, {}
    for key, at in hashes:
        offsets.setdefault(key, []).append(at)
    keys = list(offsets)
    for i in range(0, len(keys), 500):
        part = keys[i:i + 500]
        for key, sid, at in db.execute(
                "SELECT hash, song_id, offset FROM fingerprints WHERE hash IN (%s)"
                % ",".join("?" * len(part)), part):
            if sid in wanted:
                near = sum(abs(at - q - start) <= SLACK for q in offsets[key])
                votes[sid] = votes.get(sid, 0) + near
    return votes


def scores(path, wanted, db_path):
    """Share of the file's fingerprints found in each song at the same position."""
    signal, rate, _ = decode_mono(path)
    totals, count = {}, 0
    with closing(sqlite3.connect(Path(db_path).as_uri() + "?mode=ro", uri=True)) as db:
        for part in (0.25, 0.5, 0.75):
            first = int(len(signal) * part)
            hashes = fingerprint_audio(signal[first:first + int(WINDOW_S * rate)], rate)
            count += len(hashes)
            start = first / rate * SAMPLE_RATE / HOP_SIZE
            for sid, n in _votes(db, hashes, start, wanted).items():
                totals[sid] = totals.get(sid, 0) + n
    return {sid: n / count for sid, n in totals.items()} if count else {}


def same_recording(path, wanted, db_path):
    """Song ids that sound the same at the same time; more than one is ambiguous."""
    found = scores(path, wanted, db_path)
    best = max(found.values(), default=0.0)
    return [sid for sid, n in found.items() if n >= MIN_SCORE and n * 3 >= best]
