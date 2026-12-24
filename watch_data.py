"""Watch-only metrics. Dates are local to this PC. No phone substitution."""
from __future__ import annotations

import json
import math
from dataclasses import dataclass
from datetime import date, datetime


@dataclass(frozen=True)
class Metrics:
    day: date
    bpm: int | None = None
    steps: int | None = None
    kcal: int | None = None
    minutes: int | None = None
    hr_at: int = 0
    steps_at: int = 0
    kcal_at: int = 0
    sleep_at: int = 0
    ambiguous: bool = False
    phone_only: bool = False


def read_hr(data: bytes) -> int | None:
    """Bluetooth Heart Rate Measurement, including 16-bit values and contact flag."""
    if not data or (data[0] & 6) == 4:
        return None
    size = 2 if data[0] & 1 else 1
    if len(data) < 1 + size:
        return None
    bpm = int.from_bytes(data[1:1+size], 'little')
    return bpm if 0 < bpm <= 300 else None


def _sleep_intervals(start, end, value):
    # On supported watches duration already excludes awake minutes. A nap may have no stages.
    duration = value.get("duration")
    if duration is None:
        duration = (end - start) // 60 - int(value.get("sleep_awake_duration") or 0)
    seconds = min(end - start, int(duration) * 60)
    if seconds <= 0:
        return []
    stages = []
    for s in value.get("items") or []:
        if isinstance(s, dict) and s.get('state') in (2, 3, 4):
            left = max(start, int(s.get("start_time") or 0))
            right = min(end, int(s.get("end_time") or 0))
            if right > left:
                stages.append((left, right))
    if stages and sum(b-a for a, b in stages) == seconds:
        return stages
    return [(end - seconds, end)]


def _union_minutes(intervals):
    total = tail = 0
    for start, end in sorted(intervals):
        total += max(0, end - max(start, tail))
        tail = max(tail, end)
    return total // 60 if total else None


def aggregate(records, now: float) -> Metrics:
    day = datetime.fromtimestamp(now).date()
    devices = set()
    phone = False
    samples = {}
    for key, rows in records.items():
        for row in rows:
            try:
                sid = str(row.get("sid") or "")
                value = row["value"]
                if isinstance(value, str):
                    value = json.loads(value)
                if not isinstance(value, dict):
                    continue
                at = int(value.get("time") or row["time"])
                if key == "sleep":
                    if value.get("is_uncomplete"):
                        continue
                    at = int(value.get("wake_up_time") or value.get("device_wake_up_time")
                             or value.get("out_bed_timestamp") or at)
                if at > now or datetime.fromtimestamp(at).date() != day:
                    continue
                if not sid.isdigit():
                    phone |= key in ("steps", "calories") and sid.startswith("hlth.gen_")
                    continue
                if key == "sleep":
                    start = int(value.get("bedtime") or value.get("device_bedtime")
                                or value.get("bed_timestamp") or 0)
                    if not 0 < at - start <= 86400:
                        continue
                    amount = _sleep_intervals(start, at, value)
                    if not amount:
                        continue
                else:
                    field = "bpm" if key in ("heart_rate", "single_heart_rate") else key
                    amount = float(value[field])
                    if not math.isfinite(amount) or amount < 0:
                        continue
                    if field == "bpm" and not 0 < amount <= 300:
                        continue
                revision = int(row.get("update_time") or 0)
                devices.add(sid)
                ident = key, at
                if ident not in samples or revision >= samples[ident][0]:
                    samples[ident] = revision, amount
            except (ValueError, KeyError, TypeError, OSError, OverflowError):
                continue

    if len(devices) > 1:
        return Metrics(day, ambiguous=True)
    heart, steps, kcal, sleep = {}, {}, {}, {}
    for (key, at), (_, amount) in samples.items():
        if key == "sleep":
            sleep[at] = amount
        elif key == "steps":
            steps[at] = amount
        elif key == "calories":
            kcal[at] = amount
        else:
            heart[at] = int(amount)
    hr_at = max(heart, default=0)
    return Metrics(day, heart.get(hr_at), int(sum(steps.values())) if steps else None,
                   round(math.fsum(kcal.values())) if kcal else None,
                   _union_minutes([span for spans in sleep.values() for span in spans]),
                   hr_at, max(steps, default=0), max(kcal, default=0), max(sleep, default=0),
                   phone_only=phone and not steps and not kcal)
