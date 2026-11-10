from contextlib import contextmanager
import os
import time


@contextmanager
def measure_resources():
    import psutil
    process = psutil.Process(os.getpid())
    start = time.perf_counter()
    before = process.memory_info().rss
    sample = {}
    yield sample
    sample.update({
        "latency_ms": round((time.perf_counter() - start) * 1000),
        "memory_delta_mb": round((process.memory_info().rss - before) / 1024 / 1024, 2),
        "cpu_percent": process.cpu_percent(interval=None),
        "gpu_usage": None,
    })
