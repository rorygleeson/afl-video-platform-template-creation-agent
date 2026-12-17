"""Structured Runtime events for CloudWatch; never log prompts, images, or secrets."""
import json
import time
from datetime import datetime, timezone


def event(name, *, started=None, usage=None, **fields):
    entry = {"timestamp": datetime.now(timezone.utc).isoformat(), "event": name, **fields}
    if started is not None:
        entry["duration_ms"] = round((time.monotonic() - started) * 1000)
    if isinstance(usage, dict):
        entry["usage"] = {k: v for k, v in usage.items() if type(v) is int}
    print(json.dumps(entry, ensure_ascii=True, separators=(",", ":")), flush=True)
