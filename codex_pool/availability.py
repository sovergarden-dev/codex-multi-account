"""Account and model availability shared by the pool, seats and dashboard."""

from __future__ import annotations

import hashlib
import math
import os
import time
from contextlib import contextmanager
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from typing import Any

import agent.credential_pool as _credential_pool
from agent.credential_pool import (
    EXHAUSTED_TTL_401_SECONDS, EXHAUSTED_TTL_429_SECONDS,
    EXHAUSTED_TTL_DEFAULT_SECONDS, EXHAUSTED_TTL_SOLE_CREDENTIAL_SECONDS,
    FAILURE_REASON_BILLING, FAILURE_REASON_BILLING_UNVERIFIED, STATUS_DEAD, STATUS_EXHAUSTED, STATUS_OK,
    PooledCredential, load_pool, persist_pool_entries, read_credential_pool,
)
from plugins.plugin_storage import plugin_data_dir

from . import CODEX_PROVIDER_ID, PLUGIN_ID
from .jwt_meta import extract_account_identity

PARKED_REASON = "parked_by_user"
PARK_DURATION_SECONDS = 365 * 86400
PROACTIVE_QUOTA_REASON = "proactive_window_pause"
PROACTIVE_QUOTA_MSG_PREFIX = "Paused until OpenAI window reset ("
UNBOUNDED_EXHAUSTION_MAX_AGE_S = 3600
FAILED_FETCH_RETRY_COOLDOWN_S = 60
QUOTA_AUTH_ERROR = "Quota check returned HTTP 401. Sign in again."
QUOTA_AUTH_RECHECK_S = 30 * 60
AUTH_FAILURE_REASON = "auth"
AUTH_PAUSE_MESSAGE = "HTTP 401. Sign in again."
_AUTH_CACHE_KEYS = ("auth_failed_at", "auth_token_fp", "auth_refresh_fp", "auth_bench_at")


class PoolConflict(RuntimeError):
    """The Hermes credential pool changed while an update was prepared."""


class PoolSaveError(OSError):
    """Hermes could not persist the updated credential pool entries."""


def borrowed_pool_root(provider: str = CODEX_PROVIDER_ID) -> Path | None:
    resolver = getattr(_credential_pool, "borrowed_pool_root", None)
    if callable(resolver):
        return resolver(provider)
    owns = getattr(_credential_pool, "_profile_owns_pool_provider", None)
    root = getattr(_credential_pool, "_borrowed_single_use_pool_root", None)
    if callable(owns) and callable(root):
        return None if owns(provider) else root()
    return None


def _transient_bench_seconds(strikes: Any) -> int:
    resolver = getattr(_credential_pool, "transient_bench_seconds", None)
    if callable(resolver):
        return resolver(strikes)
    exhausted_ttl = getattr(_credential_pool, "_exhausted_ttl", None)
    if callable(exhausted_ttl):
        return exhausted_ttl(429, cooldown_kind="transient", transient_strikes=strikes)
    step = strikes if isinstance(strikes, int) and strikes > 0 else 1
    return (30, 120, 300)[min(step, 3) - 1]


@contextmanager
def _profile_lock(name, *, blocking):
    with (plugin_data_dir(PLUGIN_ID) / name).open("a+b") as handle:
        try:
            if os.name == "nt":
                import msvcrt

                handle.seek(0)
                mode = msvcrt.LK_LOCK if blocking else msvcrt.LK_NBLCK
                msvcrt.locking(handle.fileno(), mode, 1)
            else:
                import fcntl

                mode = fcntl.LOCK_EX if blocking else fcntl.LOCK_EX | fcntl.LOCK_NB
                fcntl.flock(handle, mode)
        except OSError:
            if blocking:
                raise
            yield False
            return
        yield True


def locked_pool():
    """Serialize plugin updates across the Gateway and CLI. Hermes locks its own credential writes."""
    return _profile_lock("pool.lock", blocking=True)


def try_profile_lock(name):
    return _profile_lock(name, blocking=False)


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


def secret_fingerprint(secret: Any) -> str | None:
    text = secret.strip() if isinstance(secret, str) else ""
    if not text:
        return None
    return "sha256:" + hashlib.sha256(text.encode("utf-8", errors="surrogatepass")).hexdigest()[:16]


def has_auth_episode(cached: dict | None) -> bool:
    if not isinstance(cached, dict):
        return False
    return bool(timestamp(cached.get("auth_failed_at"))) or cached.get("last_error") == QUOTA_AUTH_ERROR


def is_auth_pause(entry: PooledCredential) -> bool:
    return is_quota_pause(entry) and (
        entry.failure_reason == AUTH_FAILURE_REASON
        or entry.last_error_message in (AUTH_PAUSE_MESSAGE, QUOTA_AUTH_ERROR)
    )


def is_empty_refresh_bench(entry: PooledCredential) -> bool:
    return (
        entry.last_status == STATUS_EXHAUSTED
        and entry.last_status_at is not None
        and entry.last_error_code is None
        and entry.last_error_reason is None
        and entry.last_error_message is None
        and entry.last_error_reset_at is None
        and entry.failure_reason is None
        and getattr(entry, "cooldown_kind", None) is None
    )


def matches_own_refresh_bench(entry: PooledCredential, cached: dict | None) -> bool:
    if not isinstance(cached, dict) or not is_empty_refresh_bench(entry):
        return False
    bench_at = timestamp(cached.get("auth_bench_at"))
    if not bench_at or entry.last_status_at != bench_at:
        return False
    return (
        cached.get("auth_token_fp") == secret_fingerprint(entry.access_token)
        and cached.get("auth_refresh_fp") == secret_fingerprint(entry.refresh_token)
    )


def normalize_quota_cache(entry: PooledCredential | None, cached: dict | None) -> tuple[dict, bool, bool]:
    if not isinstance(cached, dict) or not cached:
        return {}, False, False
    if entry is None:
        return dict(cached), False, False
    cached_principal = cached.get("principal") if isinstance(cached.get("principal"), str) else ""
    entry_principal = extract_account_identity(entry.access_token).principal_key
    if cached_principal and entry_principal and cached_principal != entry_principal:
        return {}, True, has_auth_episode(cached)
    if not has_auth_episode(cached):
        return dict(cached), False, False
    recorded_fp = cached.get("auth_token_fp") if isinstance(cached.get("auth_token_fp"), str) else ""
    current_fp = secret_fingerprint(entry.access_token)
    if recorded_fp:
        token_replaced = bool(current_fp and current_fp != recorded_fp)
    else:
        # Legacy fingerprint-less 401 records keep an owned pause until verified and revalidate once cleared.
        token_replaced = not is_quota_pause(entry) and entry.last_status in (None, STATUS_OK)
    if not token_replaced:
        return dict(cached), False, False
    cleaned = {k: v for k, v in cached.items() if k not in _AUTH_CACHE_KEYS and k not in ("last_error", "last_attempt_at")}
    cleaned["recheck_required"] = True
    return cleaned, True, True


def inspect_quota(cached: dict | None, now: float, ttl_seconds: int = 300, *, entry: PooledCredential | None = None) -> dict:
    data, _, _ = normalize_quota_cache(entry, cached)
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
    if data.get("last_error") or data.get("recheck_required") or not known:
        due = 0
    auth_failed = has_auth_episode(data)
    auth_at = timestamp(data.get("auth_failed_at")) or attempted
    auth_until = auth_at + QUOTA_AUTH_RECHECK_S if auth_failed else 0
    next_check = max(due, auth_until, attempted + FAILED_FETCH_RETRY_COOLDOWN_S)
    return {
        **result,
        "auth_failed": auth_failed,
        "auth_until": auth_until,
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
        ttl = _transient_bench_seconds(entry.transient_strikes)
    if code != 402 and (entry.failure_reason == FAILURE_REASON_BILLING_UNVERIFIED or (sole and entry.failure_reason != FAILURE_REASON_BILLING)):
        ttl = min(ttl, EXHAUSTED_TTL_SOLE_CREDENTIAL_SECONDS)
    return started + ttl


def account_status(entry: PooledCredential, parked_ids: set[str], now: float, *, cached_q=None, sole_credential=False):
    if entry.last_error_reason == PARKED_REASON or entry.id in parked_ids:
        return "parked", None, None
    if entry.last_status == STATUS_DEAD:
        return "dead", None, None
    cached, cache_changed, _ = normalize_quota_cache(entry, cached_q)
    quota = inspect_quota(cached, now, entry=entry)
    if quota["auth_failed"]:
        return "dead", None, "quota_401"
    until = None if matches_own_refresh_bench(entry, cached) else runtime_deadline(entry, sole_credential)
    if until and until > max(now, quota["exhausted_until"] or 0):
        return "exhausted", math.ceil(until - now), "runtime_cooldown"
    if quota["quota_exhausted"]:
        return "quota_exhausted", quota["exhausted_remaining"], quota["exhausted_window"]
    if is_quota_pause(entry) and (timestamp(entry.last_error_reset_at) or 0) > now and not cache_changed and not cached.get("fetched_at"):
        if is_auth_pause(entry):
            return "dead", None, "quota_401"
        return "quota_exhausted", math.ceil(timestamp(entry.last_error_reset_at) - now), None
    return "ok", None, None


def _clear_pause(entry: PooledCredential, now: float) -> PooledCredential:
    return replace(
        entry, last_status=None, last_status_at=None, last_error_code=None, last_error_reason=None,
        last_error_message=None, last_error_reset_at=None, status_cleared_at=max(now, (entry.last_status_at or 0) + 0.001),
        extra={k: v for k, v in entry.extra.items() if k != "failure_reason"},
    )


def _paused(entry: PooledCredential, reason: str, message: str, until: float, now: float, *, failure_reason: str | None = None):
    extra = {k: v for k, v in entry.extra.items() if k != "failure_reason"}
    if failure_reason:
        extra["failure_reason"] = failure_reason
    return replace(
        entry, last_status=STATUS_EXHAUSTED,
        last_status_at=max(now, max(entry.status_cleared_at or 0, entry.last_status_at or 0) + 0.001),
        last_error_code=503, last_error_reason=reason, last_error_message=message, last_error_reset_at=until,
        extra=extra,
    )


def _reconcile(entry, state, now, sole, unpark_id):
    if entry.last_status == STATUS_DEAD:
        return entry, False
    parked = entry.last_error_reason == PARKED_REASON
    held = state["runtime_until"]
    if parked and entry.id != unpark_id and entry.id not in state["parked_ids"]:
        return entry, False
    before_held = held.get(entry.id)
    if (before_held or 0) <= now:
        held.pop(entry.id, None)
    state_changed = False
    cached, cache_changed, _ = normalize_quota_cache(entry, state["quota_cache"].get(entry.id))
    if cache_changed:
        if cached:
            state["quota_cache"][entry.id] = cached
        else:
            state["quota_cache"].pop(entry.id, None)
        state_changed = True
    own_refresh_bench = matches_own_refresh_bench(entry, cached)
    native = None if own_refresh_bench else runtime_deadline(entry, sole)
    if not parked and not is_quota_pause(entry) and not own_refresh_bench:
        held.pop(entry.id, None)
    if entry.id in state["parked_ids"]:
        if parked and (timestamp(entry.last_error_reset_at) or 0) > now + 86400:
            return entry, state_changed or held.get(entry.id) != before_held
        if native and native > now:
            held[entry.id] = native
        return _paused(entry, PARKED_REASON, "Parked via Codex Multi-Account", now + PARK_DURATION_SECONDS, now), state_changed or held.get(entry.id) != before_held
    if parked:
        entry = _clear_pause(entry, now)
    quota = inspect_quota(cached, now, entry=entry)
    if is_quota_pause(entry) and (timestamp(entry.last_error_reset_at) or 0) > now and not cache_changed:
        if not cached or not (cached.get("fetched_at") or cached.get("invalidated_at") or quota["auth_failed"]):
            return entry, state_changed or held.get(entry.id) != before_held
    auth_pause = quota["auth_failed"] and borrowed_pool_root(CODEX_PROVIDER_ID) is None
    until = quota["exhausted_until"] or 0
    runtime = max(native or 0, held.get(entry.id, 0))
    if not auth_pause and runtime > now and runtime >= until:
        held.pop(entry.id, None)
        changed = state_changed or held.get(entry.id) != before_held
        if runtime == native:
            return entry, changed
        return _paused(entry, "runtime_cooldown", "Resuming prior cooldown", runtime, now), changed
    if auth_pause:
        if native and native > now:
            held[entry.id] = native
        if own_refresh_bench and cached.pop("auth_bench_at", None) is not None:
            state["quota_cache"][entry.id] = cached
            state_changed = True
        changed = state_changed or held.get(entry.id) != before_held
        if (
            is_quota_pause(entry)
            and entry.last_error_reason == PROACTIVE_QUOTA_REASON
            and entry.last_error_message == AUTH_PAUSE_MESSAGE
            and entry.failure_reason == AUTH_FAILURE_REASON
            and (timestamp(entry.last_error_reset_at) or 0) > now + 86400
        ):
            return entry, changed
        return _paused(
            entry, PROACTIVE_QUOTA_REASON, AUTH_PAUSE_MESSAGE, now + PARK_DURATION_SECONDS, now,
            failure_reason=AUTH_FAILURE_REASON,
        ), changed
    if until:
        if native and native > now:
            held[entry.id] = native
        changed = state_changed or held.get(entry.id) != before_held
        message = f"{PROACTIVE_QUOTA_MSG_PREFIX}{quota['exhausted_window']})"
        if (
            is_quota_pause(entry)
            and entry.last_error_reason == PROACTIVE_QUOTA_REASON
            and entry.last_error_message == message
            and entry.failure_reason is None
            and entry.last_error_reset_at == until
        ):
            return entry, changed
        return _paused(entry, PROACTIVE_QUOTA_REASON, message, until, now), changed
    held.pop(entry.id, None)
    changed = state_changed or held.get(entry.id) != before_held
    if is_quota_pause(entry):
        return _clear_pause(entry, now), changed
    return entry, changed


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
            raise PoolConflict("The Codex pool owner changed. Refresh and retry.")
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
                raise PoolConflict("The Codex account changed. Refresh and retry.")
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
        raise PoolSaveError("Could not save the Codex account changes.")
    return applied


def reconcile_pauses(state: dict, entries: list[PooledCredential] | None = None, *, unpark_id: str | None = None) -> bool:
    """Apply only plugin-owned pauses under locked_pool(), preserving every model restriction."""
    if entries is None:
        entries = load_pool(CODEX_PROVIDER_ID).entries()
    now = time.time()
    sole = sum(e.last_status != STATUS_DEAD for e in entries) <= 1
    updated = []
    state_changed = False
    for entry in entries:
        next_entry, mutated = _reconcile(entry, state, now, sole, unpark_id)
        updated.append(next_entry)
        state_changed |= mutated
    if updated == entries:
        return state_changed
    cleared = [e.id for old, e in zip(entries, updated, strict=True) if old != e and not e.last_status]
    return bool(save_pool_changes(entries, updated, clear_ids=cleared)) or state_changed
