"""Read-only, per-device Linux block I/O measurements independent of ClickHouse."""
import asyncio
import re
import time
from collections import deque
from datetime import datetime, timezone
from pathlib import Path
from threading import Lock
from backend.device_selection import configured_cache_mount

INTERVAL_SECONDS = 1
MAX_GAP_SECONDS = 5
MAX_DEVICES = 128
SECTOR_BYTES = 512  # Linux block stat sectors are always 512 bytes.


def parse_diskstats(text):
    counters = {}
    for line in text.splitlines():
        fields = line.split()
        if len(fields) < 14:
            continue
        name = fields[2]
        if (not re.fullmatch(r"[a-zA-Z0-9_.!+-]{1,128}", name)
                or name.startswith(("loop", "ram", "zram"))):
            continue
        try:
            major, minor = int(fields[0]), int(fields[1])
            values = tuple(int(fields[i]) for i in (3, 5, 7, 9, 6, 10, 12))
        except ValueError:
            continue
        if min(major, minor, *values) >= 0:
            counters[name] = ((major, minor), values)
    return dict(sorted(counters.items(), key=lambda entry: (entry[1][0], entry[0]))[:MAX_DEVICES])


class StorageSampler:
    def __init__(self, path="/host/proc/diskstats", clock=time.monotonic, cache_mount=configured_cache_mount):
        self.path = Path(path)
        self.clock = clock
        self.observed_at = None
        self.lock = Lock()
        self.previous = {}
        self.history = {}
        self.last_time = None
        self.default_device = ""
        self.error = "Waiting for host block device counters"
        self.cache_mount=cache_mount
        self.cache_identity=None
        self.cache_device=None
        self.cache_error="Waiting for cache filesystem mount metadata"
        self.cache_history=deque(maxlen=120)
        self.selection_epoch=0

    def sample(self, counters, now, stamp, cache_identity=None, cache_error="Cache filesystem mount identity unavailable"):
        with self.lock:
            elapsed = now - self.last_time if self.last_time is not None else 0
            self.history = {name: points for name, points in self.history.items() if name in counters}
            for name, (identity, values) in counters.items():
                points = self.history.setdefault(name, deque(maxlen=120))
                prior = self.previous.get(name)
                if (prior is None or prior[0] != identity or not 0 < elapsed <= MAX_GAP_SECONDS
                        or any(a < b for a, b in zip(values, prior[1]))):
                    points.clear()
                    continue
                reads, read_sectors, writes, write_sectors, read_ms, write_ms, busy_ms = (a - b for a, b in zip(values, prior[1]))
                busy_pct = busy_ms / (10 * elapsed)
                points.append({
                    "timestamp": stamp,
                    "read_bps": read_sectors * SECTOR_BYTES / elapsed,
                    "write_bps": write_sectors * SECTOR_BYTES / elapsed,
                    "read_iops": reads / elapsed,
                    "write_iops": writes / elapsed,
                    # Wall time doing I/O, not maximum throughput or proof of saturation.
                    "busy_pct": busy_pct if 0 <= busy_pct <= 100 else None,
                    "read_await_ms": read_ms / reads if reads else None,
                    "write_await_ms": write_ms / writes if writes else None,
                })
            if self.default_device not in counters:
                self.default_device = max(counters, key=lambda n: counters[n][1][1] + counters[n][1][3], default="")
            selected=[name for name,(identity,_) in counters.items()
                      if cache_identity and identity==cache_identity[:2]]
            name=selected[0] if len(selected)==1 else None
            prior_identity,prior_name=self.cache_identity,self.cache_device
            self.cache_identity,self.cache_device=cache_identity,name
            self.cache_error=cache_error or ("" if name else "Mounted cache device counters unavailable or ambiguous")
            latest=self.history.get(name)
            if (prior_identity!=cache_identity or prior_name!=name or not name
                    or not latest or latest[-1].get("timestamp")!=stamp):
                if prior_identity!=cache_identity or prior_name!=name or self.cache_history:
                    self.selection_epoch+=1
                self.cache_history.clear()
            else:
                self.cache_history.append(latest[-1])
            self.previous = counters
            self.last_time = now
            self.observed_at = self.clock()
            self.error = "" if counters else "No host block devices found"

    def read(self):
        try:
            counters = parse_diskstats(self.path.read_text(encoding="ascii"))
        except (OSError, UnicodeError):
            with self.lock:
                self.previous = {}
                self.history = {}
                self.last_time = None
                self.observed_at = None
                self.default_device = ""
                self.error = "Host block device counters unavailable"
                self.cache_identity=None
                self.cache_device=None
                self.cache_history.clear()
                self.selection_epoch+=1
            return
        identity,error=self.cache_mount()
        self.sample(counters, self.clock(), datetime.now(timezone.utc).isoformat(),identity,error)

    async def run(self):
        while True:
            await asyncio.to_thread(self.read)
            await asyncio.sleep(INTERVAL_SECONDS)

    def snapshot(self, device=""):
        with self.lock:
            selected = device or self.default_device
            points = list(self.history.get(selected, ()))
            stale = self.observed_at is not None and not 0 <= self.clock() - self.observed_at <= MAX_GAP_SECONDS
            if stale:
                points = []
            available = not stale and not self.error and selected in self.previous
            return {
                "available": available,
                "error": self.error or ("Host block device counters stale" if stale else ("" if available else "Selected block device unavailable")),
                "interval_seconds": INTERVAL_SECONDS,
                "device": selected,
                "devices": [
                    {"name": name, "major": major, "minor": minor}
                    for name, ((major, minor), _) in self.previous.items()
                ],
                "current": points[-1] if points else None,
                "points": points,
            }

    def appliance_snapshot(self):
        with self.lock:
            stale=self.observed_at is None or not 0<=self.clock()-self.observed_at<=MAX_GAP_SECONDS
            available=bool(not stale and not self.error and self.cache_device)
            points=list(self.cache_history) if available else []
            return {"available":available,
                    "error":self.error or ("Host block device counters stale" if stale else self.cache_error),
                    "scope":"appliance","selection_epoch":self.selection_epoch,
                    "interval_seconds":INTERVAL_SECONDS,
                    "device":self.cache_device if available else "",
                    "devices":[{"name":self.cache_device,"major":self.cache_identity[0],"minor":self.cache_identity[1]}] if available else [],
                    "source":"Mounted cache filesystem (logical block device)" if available else None,
                    "current":points[-1] if points else None,"points":points}
