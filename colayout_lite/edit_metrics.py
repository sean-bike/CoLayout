"""Per-batch counters. Nested phase timings are inclusive, in seconds."""
from contextlib import contextmanager
from contextvars import ContextVar
from time import perf_counter
import sys


current = ContextVar('edit_metrics', default=None)


@contextmanager
def recording(metrics):
    token = current.set(metrics)
    try:
        yield
    finally:
        current.reset(token)


def elapsed(metrics, key, start):
    if metrics is not None:
        metrics[key] = metrics.get(key, 0.) + perf_counter() - start


def peak_bytes():
    """OS process high-water mark, not a per-allocation estimate."""
    if sys.platform != 'win32':
        import resource
        peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        return peak if sys.platform == 'darwin' else peak * 1024
    import ctypes as ct

    class Counters(ct.Structure):
        _fields_ = [('size', ct.c_uint32), ('faults', ct.c_uint32),
                    ('peak', ct.c_size_t), ('remaining', ct.c_size_t * 7)]

    info = Counters()
    if ct.windll.psapi.GetProcessMemoryInfo(ct.c_void_p(-1), ct.byref(info), ct.sizeof(info)):
        return info.peak
