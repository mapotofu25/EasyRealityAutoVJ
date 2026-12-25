# ProDJ Link protocol sources used by AutoVJ

- `python-prodj-link` — Frank Flesniak — Apache-2.0
  - Source: https://github.com/flesniak/python-prodj-link
  - Reference revision: `b08921e91a72f0f170916f425ad79e8ed4bd153b` (2025-05-11)
  - Used for the dbserver binary message schema and metadata field decoder in
    `src/prodjlink_protocol.py` (`prodj/network/packets.py` and
    `prodj/data/dbclient.py` at that revision).
  - Changes: retained only the read-only subset AutoVJ needs (CDJ status is
    decoded directly; request/response rendering, metadata and artwork).
    Python 2-style logging and unused list/waveform requests were removed.
  - The original Apache-2.0 text is in `LICENSE` in this directory.
- Protocol and tuned timing references:
  - Deep Symmetry's DJ Link Ecosystem Analysis: https://djl-analysis.deepsymmetry.org/
  - Beat Link C++ / VJVision's read-only ProDJ Link worker notes — used as
    protocol and latency reference (HELLO then number claim, 0x06 keep-alive
    template, 120 ms claim steps, no unused media-query flood). No Beat Link
    source is included in this tree.

The adapter connects to the DJ LAN as a read-only virtual player. It never
issues load, fader, cue, NFS-write, library-edit or file-write requests.
