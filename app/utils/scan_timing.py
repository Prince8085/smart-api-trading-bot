"""
Scan timing: where does a scan spend its time?

A scan runs on one thread, so the work it triggers (REST calls, throttle waits, retry sleeps) is
counted into that thread's open record. Nothing here changes behaviour; it only measures.
Each record has wall-clock stamps for every stage plus counters for REST calls, time inside REST,
time waiting for the rate-limit gap, and retry sleeps.
"""
import json
import os
import threading
import time
from datetime import datetime

_tl = threading.local()
LOG_FILE = os.path.join("logs", "scan_timing.jsonl")


def wall():
    return datetime.now().strftime("%H:%M:%S.%f")[:-3]


_wall = wall


_tally = {}
_tally_lock = threading.Lock()


def tally(method, rate_limited=False):
    """Count every Angel REST call by (thread, method) for the whole process, to see who competes for the rate limit."""
    key = f"{threading.current_thread().name}:{method}"
    with _tally_lock:
        row = _tally.setdefault(key, {"calls": 0, "rate_limited": 0, "first": wall()})
        row["calls"] += 1
        row["rate_limited"] += int(rate_limited)
        row["last"] = wall()


def tally_snapshot():
    with _tally_lock:
        return {k: dict(v) for k, v in _tally.items()}


def begin(label):
    _tl.cur = {"label": label, "t0": time.perf_counter(), "start": _wall(), "marks": {}, "count": {}}
    return _tl.cur


def mark(name):
    c = getattr(_tl, "cur", None)
    if c is not None:
        c["marks"][name] = {"at": _wall(), "t": round(time.perf_counter() - c["t0"], 3)}


def add(key, value=1):
    c = getattr(_tl, "cur", None)
    if c is not None:
        c["count"][key] = round(c["count"].get(key, 0) + value, 3)


def end():
    c = getattr(_tl, "cur", None)
    _tl.cur = None
    if c is None:
        return None
    c["end"] = _wall()
    c["total_s"] = round(time.perf_counter() - c.pop("t0"), 3)
    return c


def stage_seconds(rec):
    """Seconds between consecutive marks, in the order they happened."""
    out, prev = {}, 0.0
    for name, m in sorted(rec["marks"].items(), key=lambda kv: kv[1]["t"]):
        out[name] = round(m["t"] - prev, 3)
        prev = m["t"]
    return out


def append_log(row):
    try:
        os.makedirs(os.path.dirname(LOG_FILE), exist_ok=True)
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(json.dumps(row) + "\n")
    except Exception:
        pass
