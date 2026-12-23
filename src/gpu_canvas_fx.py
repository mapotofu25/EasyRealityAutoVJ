"""Bounded GPU post-processing for QPainter canvases, including Mapping.

Only the worker owns GL. The caller commits a completed image or uses the
original CPU plan. Never let delayed results from a different screen leak in.
"""
from collections import OrderedDict
from concurrent.futures import Future
from queue import Queue
from threading import Thread

from PySide6.QtGui import QImage


class CanvasEffects:
    def __init__(self):
        self.jobs = Queue(maxsize=1)
        self.ready = Future()
        self.pending = None
        self.error = None
        self.completed = 0
        self.timeouts = self._late = 0
        self.last_timed_out = False
        self._closed = False
        self.thread = Thread(target=self._run, name="AVJ-canvas-fx", daemon=True)
        self.thread.start()

    def _run(self):
        cache = OrderedDict()
        ctx = None
        try:
            import moderngl
            from gpu_postprocess import GpuPostprocess
            ctx = moderngl.create_standalone_context(require=330)
            renderer = ctx.info["GL_RENDERER"]
            if any(s in renderer.lower() for s in ("llvmpipe", "softpipe", "software", "gdi generic")):
                raise RuntimeError("software GL")
            self.ready.set_result(renderer)
            while not self._closed:
                job = self.jobs.get()
                if job is None:
                    break
                future, image, plan, alpha = job
                try:
                    size = image.width(), image.height()
                    if size not in cache:
                        if len(cache) >= 3:
                            cache.popitem(last=False)[1].close()
                        cache[size] = GpuPostprocess(ctx)
                    fx = cache[size]
                    cache.move_to_end(size)
                    src = fx.target("canvas", size)
                    src.color_attachments[0].write(image.constBits(), alignment=1)
                    result = fx.apply(src, plan, mapping_alpha=alpha, final_alpha_only=True)
                    output = QImage(*size, image.format())
                    result.read_into(output.bits(), components=4, alignment=1)
                    future.set_result(output)
                except Exception as exc:
                    self.error = str(exc)
                    future.set_exception(exc)
                    break
                finally:
                    del job, image, future
        except Exception as exc:
            self.error = str(exc)
            if not self.ready.done():
                self.ready.set_exception(exc)
        finally:
            for fx in cache.values():
                fx.close()
            if ctx is not None:
                ctx.release()

    def apply(self, image, plan, alpha=False, timeout=.016):
        self.last_timed_out = False
        if self._closed or self.error is not None or not self.ready.done():
            return False
        if self.pending is not None and not self.pending.done():
            return False
        # An overdue result belongs only to its original future.
        future = self.pending = Future()
        self.jobs.put_nowait((future, QImage(image), plan, alpha))
        try:
            result = future.result(timeout=timeout)
        except TimeoutError:
            # 1080p GPU postfx including transfers measures ~8.5ms median /
            # ~10ms p95 on this class of machine; a few slow frames should only
            # skip one GPU result, not shut the worker down permanently.
            self.last_timed_out = True
            self.timeouts += 1
            self._late += 1
            return False
        except Exception:
            return False
        self._late = 0
        self.completed += 1
        image.swap(result)
        return True

    def close(self):
        self._closed = True
        if self.jobs.empty():
            self.jobs.put_nowait(None)
        self.thread.join(.25)
