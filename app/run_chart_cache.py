"""Short-lived per-app cache that also shares identical in-flight requests."""
import copy
import time
import threading
from collections import OrderedDict
from concurrent.futures import Future


class RunChartCache:
    def __init__(self, ttl=30, max_entries=32):
        self.ttl = max(0, ttl)
        self.max_entries = max_entries
        self.cache = OrderedDict()
        self.pending = {}
        self.lock = threading.Lock()

    def get(self, key, produce):
        if not self.ttl:
            return produce(), None
        with self.lock:
            now = time.monotonic()
            for expired in [k for k, item in self.cache.items() if now - item[0] >= self.ttl]:
                del self.cache[expired]
            if key in self.cache:
                created, data = self.cache[key]
                self.cache.move_to_end(key)
                return copy.deepcopy(data), round(now - created, 1)
            owner = key not in self.pending
            future = self.pending.setdefault(key, Future())
        if not owner:
            return copy.deepcopy(future.result()), 0
        try:
            data = produce()
            with self.lock:
                if not data.get("timed_out") and not data.get("partial"):
                    self.cache[key] = (time.monotonic(), copy.deepcopy(data))
                    while len(self.cache) > self.max_entries:
                        self.cache.popitem(last=False)
                self.pending.pop(key, None)
                future.set_result(copy.deepcopy(data))
            return data, None
        except BaseException as error:
            with self.lock:
                self.pending.pop(key, None)
                future.set_exception(error)
            raise
