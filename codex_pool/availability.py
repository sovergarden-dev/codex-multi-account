"""Account and model availability shared by the pool, seats and dashboard."""

from __future__ import annotations

import math
import os
import time
from contextlib import contextmanager
from dataclasses import replace
from datetime import datetime
from typing import Any

from agent.credential_pool import (
    EXHAUSTED_TTL_401_SECONDS, EXHAUSTED_TTL_429_SECONDS,
    EXHAUSTED_TTL_DEFAULT_SECONDS, EXHAUSTED_TTL_SOLE_CREDENTIAL_SECONDS,
    FAILURE_REASON_BILLING, FAILURE_REASON_BILLING_UNVERIFIED, STATUS_DEAD, STATUS_EXHAUSTED,
    PooledCredential, borrowed_pool_root, load_pool, persist_pool_entries, read_credential_pool,
)
from plugins.plugin_storage import plugin_data_dir

from . import CODEX_PROVIDER_ID, PLUGIN_ID

PARKED_REASON = "parked_by_user"
PARK_DURATION_SECONDS = 365 * 86400
PROACTIVE_QUOTA_REASON = "proactive_window_pause"
PROACTIVE_QUOTA_MSG_PREFIX = "Paused until OpenAI window reset ("
UNBOUNDED_EXHAUSTION_MAX_AGE_S = 3600
FAILED_FETCH_RETRY_COOLDOWN_S = 60


@contextmanager
def locked_pool():
    """Serialize plugin updates across the Gateway and CLI. Hermes locks its own credential writes."""
    with (plugin_data_dir(PLUGIN_ID) / "pool.lock").open("a+b") as handle:
        if os.name == "nt":
            import msvcrt

            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK, 1)
        else:
            import fcntl

            fcntl.flock(handle, fcntl.LOCK_EX)
        yield


def timestamp(raw: Any) -> float | None:
    if isinstance(raw, bool):
        return None
    try:
        value = float(raw)
    except (ValueError, TypeError, OverflowError):
        if not isinstance(raw, str):
            return None
        try:
            value = datetime.fromisoformat(raw.strip()).timestamp()
        except (ValueError, OverflowError, OSError):
            return None
    return value if 0 < value < 253402300800 else None  # ISO timestamps end at year 9999.


def valid_percent(value: Any) -> bool:
    return type(value) in (int, float) and 0 <= value <= 100


def inspect_quota(cached: dict | None, now: float, ttl_seconds: int = 300) -> dict:
    data = cached or {}
    fetched = timestamp(data.get("fetched_at")) or 0
    attempted = timestamp(data.get("last_attempt_at")) or 0
    due = fetched + ttl_seconds if fetched <= now else 0
    exhausted = []
    result = {}
    known = False
    for name, label in (("session", "5h"), ("weekly", "7d")):
        used = data.get(f"{name}_used_pct")
        reset = timestamp(data.get(f"{name}_reset_at"))
        full = valid_percent(used) and used >= 100
        deadline = reset
        if full and not deadline:
            deadline = fetched + UNBOUNDED_EXHAUSTION_MAX_AGE_S
        passed = deadline is not None and deadline <= now
        result[f"{name}_reset_passed"] = passed
        if deadline:
            due = min(due, deadline)
        if passed or not valid_percent(used):
            continue
        known = True
        if full:
            exhausted.append((deadline, label, reset))
    until, window, reset = max(exhausted, default=(None, None, None))
    if data.get("last_error") or not known:
        due = 0
    retry_at = attempted + FAILED_FETCH_RETRY_COOLDOWN_S
    next_check = max(due, retry_at)
    return {
        **result,
        "quota_exhausted": bool(exhausted),
        "exhausted_window": window,
        "exhausted_until": until,
        "exhausted_remaining": math.ceil(until - now) if reset else None,
        "is_stale": now >= next_check,
        "next_check_at": next_check,
        "uncertain": now >= due or not known,
    }


def model_limits(entry: PooledCredential, now: float) -> list[dict]:
    limits = []
    for model, until in (entry.model_cooldowns or {}).items():
        if isinstance(until, (float, int)) and math.isfinite(until) and until > now:
            kind = (getattr(entry, "model_cooldown_kinds", None) or {}).get(model)
            entitlement = kind == "entitlement" or (not kind and until - now > 32 * 86400)
            limits.append({"model": model, "until": until, "kind": "entitlement" if entitlement else "window"})
    return limits


def is_quota_pause(entry: PooledCredential) -> bool:
    return entry.last_status == STATUS_EXHAUSTED and (
        entry.last_error_reason == PROACTIVE_QUOTA_REASON
        or str(entry.last_error_message or "").startswith(PROACTIVE_QUOTA_MSG_PREFIX)
    )


def runtime_deadline(entry: PooledCredential, sole: bool) -> float | None:
    if entry.last_error_reason == PARKED_REASON or is_quota_pause(entry):
        return None
    if entry.last_status != STATUS_EXHAUSTED:
        return None
    reset = timestamp(entry.last_error_reset_at)
    started = timestamp(entry.last_status_at)
    if reset or not started:
        return reset
    code = entry.last_error_code
    if code == 401:
        return started + EXHAUSTED_TTL_401_SECONDS
    ttl = EXHAUSTED_TTL_429_SECONDS if code == 429 else EXHAUSTED_TTL_DEFAULT_SECONDS
    if getattr(entry, "cooldown_kind", None) == "transient":
        from agent.credential_pool import transient_bench_seconds

        ttl = transient_bench_seconds(entry.transient_strikes)
    if code != 402 and (entry.failure_reason == FAILURE_REASON_BILLING_UNVERIFIED or (sole and entry.failure_reason != FAILURE_REASON_BILLING)):
        ttl = min(ttl, EXHAUSTED_TTL_SOLE_CREDENTIAL_SECONDS)
    return started + ttl


def account_status(entry: PooledCredential, parked_ids: set[str], now: float, *, cached_q=None, sole_credential=False):
    if entry.last_error_reason == PARKED_REASON or entry.id in parked_ids:
        return "parked", None, None
    if entry.last_status == STATUS_DEAD:
        return "dead", None, None
    quota = inspect_quota(cached_q, now)
    until = runtime_deadline(entry, sole_credential)
    if until and until > max(now, quota["exhausted_until"] or 0):
        return "exhausted", math.ceil(until - now), "runtime_cooldown"
    if quota["quota_exhausted"]:
        return "quota_exhausted", quota["exhausted_remaining"], quota["exhausted_window"]
    if is_quota_pause(entry) and (timestamp(entry.last_error_reset_at) or 0) > now and not (cached_q or {}).get("fetched_at"):
        return "quota_exhausted", math.ceil(timestamp(entry.last_error_reset_at) - now), None
    return "ok", None, None


def _clear_pause(entry: PooledCredential, now: float) -> PooledCredential:
    return replace(
        entry, last_status=None, last_status_at=None, last_error_code=None, last_error_reason=None,
        last_error_message=None, last_error_reset_at=None, status_cleared_at=max(now, (entry.last_status_at or 0) + 0.001),
        extra={k: v for k, v in entry.extra.items() if k != "failure_reason"},
    )


def _paused(entry: PooledCredential, reason: str, message: str, until: float, now: float):
    return replace(
        entry, last_status=STATUS_EXHAUSTED,
        last_status_at=max(now, max(entry.status_cleared_at or 0, entry.last_status_at or 0) + 0.001),
        last_error_code=503, last_error_reason=reason, last_error_message=message, last_error_reset_at=until,
        extra={k: v for k, v in entry.extra.items() if k != "failure_reason"},
    )


def _reconcile(entry, state, now, sole, unpark_id):
    if entry.last_status == STATUS_DEAD:
        return entry
    parked = entry.last_error_reason == PARKED_REASON
    held = state["runtime_until"]
    if parked and entry.id != unpark_id and entry.id not in state["parked_ids"]:
        return entry
    native = runtime_deadline(entry, sole)
    if not parked and not is_quota_pause(entry):
        held.pop(entry.id, None)
    if entry.id in state["parked_ids"]:
        if parked and (timestamp(entry.last_error_reset_at) or 0) > now + 86400:
            return entry
        if native and native > now:
            held[entry.id] = native
        return _paused(entry, PARKED_REASON, "Parked via Codex Multi-Account", now + PARK_DURATION_SECONDS, now)
    if parked:
        entry = _clear_pause(entry, now)
    cached = state["quota_cache"].get(entry.id)
    if is_quota_pause(entry) and (timestamp(entry.last_error_reset_at) or 0) > now:
        if not cached or not (cached.get("fetched_at") or cached.get("invalidated_at")):
            return entry
    quota = inspect_quota(cached, now)
    until = quota["exhausted_until"]
    runtime = max(native or 0, held.get(entry.id, 0))
    if runtime > now and runtime >= (until or 0):
        held.pop(entry.id, None)
        if runtime == native:
            return entry
        return _paused(entry, "runtime_cooldown", "Resuming prior cooldown", runtime, now)
    if until:
        if native and native > now:
            held[entry.id] = native
        if is_quota_pause(entry) and entry.last_error_reset_at == until:
            return entry
        return _paused(entry, PROACTIVE_QUOTA_REASON, f"{PROACTIVE_QUOTA_MSG_PREFIX}{quota['exhausted_window']})", until, now)
    held.pop(entry.id, None)
    if is_quota_pause(entry):
        return _clear_pause(entry, now)
    return entry


def save_pool_changes(before: list[PooledCredential], changed: list[PooledCredential], *, clear_ids=()) -> set[str]:
    """Apply field changes by ID, leaving membership, order and unrelated fields to the owner store."""
    originals = {entry.id: entry for entry in before}
    updates = {}
    for entry in changed:
        old = originals[entry.id].to_dict()
        new = entry.to_dict()
        if old != new:
            updates[entry.id] = (old, new)
    if not updates:
        return set()
    applied = set()
    bases = {entry.id: (entry.access_token, entry.refresh_token) for entry in before}
    owner = borrowed_pool_root(CODEX_PROVIDER_ID)

    def latest_rows():
        # Hermes consumes the iterable under its store lock. Eager materialization here would race a native remove or move.
        if borrowed_pool_root(CODEX_PROVIDER_ID) != owner:
            raise RuntimeError("The Codex pool owner changed. Refresh and retry.")
        for row in read_credential_pool(CODEX_PROVIDER_ID):
            entry_id = row.get("id")
            if entry_id not in updates:
                yield row
                continue
            old, new = updates[entry_id]
            current = PooledCredential.from_dict(CODEX_PROVIDER_ID, row).to_dict()
            fields = {k for k in old.keys() | new.keys() if old.get(k) != new.get(k)}
            watched = fields | {"access_token", "refresh_token", "last_status_at", "status_cleared_at"}
            if any(current.get(k) != old.get(k) for k in watched):
                raise RuntimeError("The Codex account changed. Refresh and retry.")
            merged = dict(row)
            for field in fields:
                if field in new:
                    merged[field] = new[field]
                else:
                    merged.pop(field, None)
            applied.add(entry_id)
            yield merged

    written = persist_pool_entries(
        CODEX_PROVIDER_ID, latest_rows(), status_cleared_ids=clear_ids, token_bases=bases, preserve_disk_order=True,
    )
    if written is None:
        raise OSError("Could not save the Codex account changes.")
    return applied


def reconcile_pauses(state: dict, entries: list[PooledCredential] | None = None, *, unpark_id: str | None = None) -> bool:
    """Apply only plugin-owned pauses under locked_pool(), preserving every model restriction."""
    if entries is None:
        entries = load_pool(CODEX_PROVIDER_ID).entries()
    now = time.time()
    sole = sum(e.last_status != STATUS_DEAD for e in entries) <= 1
    updated = [_reconcile(e, state, now, sole, unpark_id) for e in entries]
    if updated == entries:
        return False
    cleared = [e.id for old, e in zip(entries, updated, strict=True) if old != e and not e.last_status]
    return bool(save_pool_changes(entries, updated, clear_ids=cleared))
