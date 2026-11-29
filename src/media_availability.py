"""Background file-presence snapshots for automatic playback (no media reads)."""
import logging
import os
import stat
import threading


def _paths(item):
    source = str(getattr(item, "path", "") or "")
    proxy = (str(getattr(item, "proxy_path", "") or "")
             if getattr(item, "kind", "") == "video" else "")
    return source, proxy


class MediaAvailability:
    """One bounded worker owns filesystem calls; consumers only read snapshots.

    Unknown paths stay out of automatic selection until checked. Missing media
    remain watched so reconnecting a drive does not require reimport/analysis.
    """
    def __init__(self, items=(), interval=1.0):
        self._interval = interval
        self._wanted = frozenset(_paths(item) for item in items)
        self._snapshot = {}
        self.revision = 0
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._thread = threading.Thread(target=self._run, name="autovj-media-presence",
                                        daemon=True)
        self._thread.start()

    def set_items(self, items):
        wanted = frozenset(_paths(item) for item in items)
        if wanted != self._wanted:
            self._wanted = wanted
            self._wake.set()

    def status(self, item):
        """True / False / None (not checked yet); never performs disk I/O."""
        return self._snapshot.get(_paths(item))

    def is_available(self, item):
        return self.status(item) is True

    def _run(self):
        while not self._stop.is_set():
            wanted = self._wanted
            snapshot, errors = {}, []
            for key in wanted:
                if self._stop.is_set():
                    return
                source, proxy = key
                present = False
                reason = "empty path"
                for path in (proxy, source) if proxy else (source,):
                    if not path:
                        continue
                    try:
                        present = stat.S_ISREG(os.stat(path).st_mode)
                        reason = "not a regular file"
                    except OSError as exc:
                        reason = str(exc)
                    if present:
                        break
                snapshot[key] = present
                if not present and self._snapshot.get(key) is not False:
                    errors.append((source, reason))
            # A changed watch list must not publish a stale pass over old paths.
            if wanted is not self._wanted:
                continue
            if snapshot != self._snapshot:
                if errors:
                    logging.getLogger(__name__).warning(
                        "Automatic playback: %d newly unavailable media; first: %s (%s)",
                        len(errors), *errors[0])
                self._snapshot = snapshot
                self.revision += 1
            self._wake.wait(self._interval)
            self._wake.clear()

    def close(self):
        self._stop.set()
        self._wake.set()
        # A disconnected filesystem can stall stat(). Never hold shutdown on it.
        self._thread.join(timeout=0.2)
        if self._thread.is_alive():
            logging.getLogger(__name__).warning("Media presence worker still in filesystem call at shutdown")
