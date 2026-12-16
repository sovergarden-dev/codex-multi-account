"""Daily wall-clock slots for the selected IANA zone. All dispatch decisions use Unix time."""

from __future__ import annotations

import re
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

WINDOW = 5 * 3600
PREFLIGHT = 60


def valid(schedule):
    if not isinstance(schedule, dict) or set(schedule) != {"start", "count", "timezone", "catch_up"}:
        return False
    if type(schedule["count"]) is not int or not 1 <= schedule["count"] <= 4 or type(schedule["catch_up"]) is not bool:
        return False
    if not isinstance(schedule["start"], str) or not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", schedule["start"]):
        return False
    zone = schedule["timezone"]
    if not isinstance(zone, str) or not re.fullmatch(r"[A-Za-z0-9_+/-]{1,80}", zone):
        return False
    try:
        ZoneInfo(zone)
    except (ValueError, ZoneInfoNotFoundError, OSError):
        return False
    return True


def upcoming(schedule, after):
    zone = ZoneInfo(schedule["timezone"])
    local = datetime.fromtimestamp(after, zone)
    start = datetime.combine(local.date(), time.fromisoformat(schedule["start"]))
    slots = []
    for day in range(-1, 4):
        for i in range(schedule["count"]):
            naive = start + timedelta(days=day, seconds=i * WINDOW)
            stamp = naive.replace(tzinfo=zone, fold=0).timestamp()
            if stamp > after and datetime.fromtimestamp(stamp, zone).replace(tzinfo=None) == naive:
                slots.append(stamp)
    return slots[:schedule["count"]]


def grace_seconds(schedule):
    return 30 * 60 if schedule["catch_up"] else 60


def earliest(cfg, slot):
    return max(slot, cfg.get("last", 0) + WINDOW)


def target(cfg, now):
    schedule = cfg["schedule"]
    after = max(
        cfg["armed"], cfg.get("last_slot", 0), cfg.get("skipped_slot", 0),
        earliest(cfg, now) - grace_seconds(schedule),
    )
    return upcoming(schedule, after)[0]


def slot_end(cfg):
    return cfg["slot"] + grace_seconds(cfg["schedule"])


def in_slot(cfg, now):
    return cfg["slot"] <= now < slot_end(cfg)
