"""Bound thumbnail I/O/decode concurrency without queueing an entire library."""
import logging
from queue import Empty, Queue
import threading
import time


def generate_thumbnails(items, interrupted, *, paused=None):
    """Yield completed (item, success); observe list additions made during imports."""
    pending, index = {}, 0
    completed = Queue(maxsize=2)

    def generate(token, item):
        try:
            success = bool(item.ensure_thumbnail() and item.resolve_thumb(validate=True))
        except Exception:
            logging.getLogger(__name__).exception("Cannot generate thumbnail for %s", item.path)
            success = False
        completed.put((token, item, success))

    try:
        while pending or index < len(items):
            if interrupted():
                break
            hold = paused is not None and paused()
            while not hold and index < len(items) and len(pending) < 2:
                item = items[index]
                token = index
                index += 1
                thread = threading.Thread(target=generate, args=(token, item),
                                          name="thumbnail", daemon=True)
                pending[token] = thread
                thread.start()
            if not pending:
                # This wait is cancellable and holds no GUI/engine locks.
                time.sleep(.05)
                continue
            try:
                token, item, success = completed.get(timeout=.05)
            except Empty:
                continue
            pending.pop(token)
            yield item, success
    finally:
        # A stalled native decoder must not make application/interpreter exit wait forever.
        # Jobs retain only MediaItems and this bounded result queue, never GUI objects.
        deadline = time.monotonic() + 1.
        for thread in pending.values():
            thread.join(timeout=max(0., deadline - time.monotonic()))
