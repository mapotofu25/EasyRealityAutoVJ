"""Set the calling thread's Win32 scheduling priority without changing process defaults."""
import os


def set_current_priority(priority):
    if os.name != "nt":
        return False
    import ctypes
    try:
        # Use a private DLL object. Other modules can change the shared windll
        # prototypes and a 64-bit pseudo-handle must not be passed as c_int.
        kernel = ctypes.WinDLL("kernel32")
        current = kernel.GetCurrentThread
        current.argtypes = ()
        current.restype = ctypes.c_void_p
        apply = kernel.SetThreadPriority
        apply.argtypes = (ctypes.c_void_p, ctypes.c_int)
        apply.restype = ctypes.c_int
        return bool(apply(current(), priority))
    except (AttributeError, OSError, ctypes.ArgumentError):
        return False
