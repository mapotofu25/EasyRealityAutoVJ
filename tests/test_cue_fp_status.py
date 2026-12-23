from types import SimpleNamespace

import pytest

from cue_page import CueSheetPanel
from i18n import lang, set_lang


@pytest.mark.parametrize('locale,local,added,empty', [
    ('zh', '复用本机 1 首', '新增 1 首 / 42 条', '包里没有指纹'),
    ('en', 'reused 1 local track', 'added 1 track(s) / 42 hash(es)', 'has none'),
])
def test_cue_import_status(locale, local, added, empty):
    previous = lang()
    set_lang(locale)
    try:
        def status(**result):
            job = SimpleNamespace(kind='ingest', pkg='Sample87.ercue', result=result)
            return CueSheetPanel._fp_text(job)

        old = dict(path='', n_query=0)
        hit = dict(path='track.mp3', n_query=16)
        new = dict(path='', n_query=50)
        same = {'fp2-1': 'track.mp3'}
        full = status(tracks=0, hashes=0, same=same, same_tracks=[hit])
        assert local in full and empty not in full and 'Sample87.ercue' in full
        partial = status(tracks=1, hashes=42, same=same, same_tracks=[hit, new, old])
        assert local in partial and added in partial
        assert empty in status(tracks=0, hashes=0, same={}, same_tracks=[old])
        assert local in status(tracks=0, hashes=0, same=same)
        # Similarity alone cannot mean a second track when one was imported.
        fresh = status(tracks=1, hashes=42, same=same, same_tracks=[hit])
        assert local not in fresh and '42' in fresh
    finally:
        set_lang(previous)