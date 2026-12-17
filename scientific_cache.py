import copy
import threading
import time

from collections import OrderedDict


CACHE_TTL_SECONDS = 6 * 60 * 60

MAX_CACHE_ENTRIES = 256


class ScientificCache:

    def __init__(
        self,
        ttl=CACHE_TTL_SECONDS,
        max_entries=MAX_CACHE_ENTRIES,
    ):

        if ttl <= 0 or max_entries <= 0:

            raise ValueError(
                "Invalid cache configuration"
            )

        self.ttl = ttl

        self.max_entries = max_entries

        self.entries = OrderedDict()

        self.lock = threading.RLock()

    def get(self, key):

        with self.lock:

            entry = self.entries.get(key)

            if entry is None:
                return None

            expires_at, value = entry

            if time.monotonic() >= expires_at:

                self.entries.pop(key, None)

                return None

            self.entries.move_to_end(key)

            return copy.deepcopy(value)

    def set(self, key, value):

        with self.lock:

            self.entries[key] = (
                time.monotonic() + self.ttl,
                copy.deepcopy(value),
            )

            self.entries.move_to_end(key)

            while (
                len(self.entries)
                > self.max_entries
            ):

                self.entries.popitem(
                    last=False
                )

    def clear(self):

        with self.lock:

            self.entries.clear()


SCIENCE_CACHE = ScientificCache()