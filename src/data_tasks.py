"""Bounded progress delivery for cancellable data I/O outside the Qt thread."""
from queue import Empty, Full, Queue
import threading


def run_task(parent, title, operation):
    from PySide6.QtCore import QTimer, Qt
    from PySide6.QtWidgets import QProgressDialog
    from i18n import T, Tf
    updates, results, errors = Queue(maxsize=1), [], []
    cancelled = threading.Event()

    def progress(done, total, name):
        try:
            updates.get_nowait()
        except Empty:
            pass
        try:
            updates.put_nowait((done, total, name))
        except Full:
            pass

    def work():
        try:
            results.append(operation(progress, cancelled.is_set))
        except BaseException as exc:
            errors.append(exc)

    dialog = QProgressDialog(title, T("取消"), 0, 0, parent)
    dialog.setWindowTitle(title)
    dialog.setWindowModality(Qt.ApplicationModal)
    dialog.setAutoClose(False)
    dialog.setMinimumDuration(0)
    dialog.setProperty("_i18nDynamic", True)
    worker = threading.Thread(target=work, name="data-operation", daemon=True)
    timer = QTimer(dialog)

    def tick():
        if dialog.wasCanceled():
            cancelled.set()
        try:
            done, total, name = updates.get_nowait()
            dialog.setLabelText(Tf("正在处理：{}（{}/{}）", name, done, total))
        except Empty:
            pass
        if not worker.is_alive():
            timer.stop()
            dialog.done(0)

    # QProgressDialog.cancel hides its native dialog. Keep a nested event loop until I/O stops.
    from PySide6.QtCore import QEventLoop
    loop = QEventLoop()
    timer.timeout.connect(tick)
    timer.timeout.connect(lambda: loop.quit() if not worker.is_alive() else None)
    dialog.canceled.connect(cancelled.set)
    worker.start()
    timer.start(30)
    dialog.show()
    loop.exec()
    timer.stop()
    dialog.close()
    if errors:
        raise errors[0]
    return results[0]
