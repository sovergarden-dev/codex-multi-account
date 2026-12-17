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
PROACTIVE_RESERVE_MESSAGE = "Reserve floor reached"
RESERVE_APPROACH_BUFFER_PCT = 15
RESERVE_APPROACH_TTL_SECONDS = 60
ACTIVE_RESERVE_TTL_SECONDS = 60
ACTIVE_RESERVE_APPROACH_TTL_SECONDS = 30
UNBOUNDED_EXHAUSTION_MAX_AGE_S = 3600
FAILED_FETCH_RETRY_COOLDOWN_S = 60
QUOTA_AUTH_ERROR = "Quota check returned HTTP 401. Sign in again."
QUOTA_AUTH_RECHECK_S = 30 * 60
AUTH_FAILURE_REASON = "auth"
AUTH_PAUSE_MESSAGE = "HTTP 401. Sign in again."
_AUTH_CACHE_KEYS = ("auth_failed_at", "auth_token_fp", "auth_refresh_fp", "auth_bench_at")
_POOL_STATUS_EXTRA_FIELDS = ("failure_reason", "cooldown_kind", "transient_strikes", "transient_at")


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


def reserve_policy(settings: dict[str, Any] | None) -> dict[str, int | None]:
    """Return active integer 1-99 remaining-percentage reserve floors keyed by 'session' and 'weekly'."""
    cfg = settings if isinstance(settings, dict) else {}
    policy: dict[str, int | None] = {"session": None, "weekly": None}
    for window, enabled_key, pct_key in (
        ("session", "reserve_5h_enabled", "reserve_5h_pct"),
        ("weekly", "reserve_7d_enabled", "reserve_7d_pct"),
    ):
        if cfg.get(enabled_key) is True:
            pct = cfg.get(pct_key)
            if type(pct) is int and 1 <= pct <= 99:
                policy[window] = pct
    return policy


def inspect_quota(
    cached: dict | None,
    now: float,
    ttl_seconds: int = 300,
    *,
    entry: PooledCredential | None = None,
    reserve: dict[str, int | None] | None = None,
    active_traffic: bool = False,
) -> dict:
    data, _, _ = normalize_quota_cache(entry, cached)
    fetched = timestamp(data.get("fetched_at")) or 0
    attempted = timestamp(data.get("last_attempt_at")) or 0
    due = fetched + ttl_seconds if fetched <= now else 0
    exhausted = []
    reserved = []
    result = {}
    known = False
    approaching_reserve = False
    active_reserve = reserve if isinstance(reserve, dict) else {}
    for name, label in (("session", "5h"), ("weekly", "7d")):
        used = data.get(f"{name}_used_pct")
        reset = timestamp(data.get(f"{name}_reset_at"))
        full = valid_percent(used) and used >= 100
        floor = active_reserve.get(name)
        hit_reserve = (
            type(floor) is int
            and 1 <= floor <= 99
            and valid_percent(used)
            and not full
            and data.get(f"{name}_applicable") is not False
            and float(used) >= (100 - floor)
        )
        deadline = reset
        if (full or hit_reserve) and not deadline:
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
        elif hit_reserve:
            reserved.append((deadline, label, reset, floor))
        elif (
            type(floor) is int
            and 1 <= floor <= 99
            and data.get(f"{name}_applicable") is not False
            and float(used) >= (100 - floor - RESERVE_APPROACH_BUFFER_PCT)
        ):
            approaching_reserve = True
    until, window, reset = max(exhausted, default=(None, None, None))
    res_until, res_window, res_reset, res_floor = max(reserved, default=(None, None, None, None))
    if not exhausted and not reserved and fetched <= now:
        if active_traffic:
            has_reserve = any(type(v) is int and 1 <= v <= 99 for v in active_reserve.values())
            if approaching_reserve:
                due = min(due, fetched + min(ttl_seconds, ACTIVE_RESERVE_APPROACH_TTL_SECONDS))
            elif has_reserve:
                due = min(due, fetched + min(ttl_seconds, ACTIVE_RESERVE_TTL_SECONDS))
        elif approaching_reserve:
            due = min(due, fetched + min(ttl_seconds, RESERVE_APPROACH_TTL_SECONDS))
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
        "quota_reserved": bool(reserved),
        "reserved_window": res_window,
        "reserved_until": res_until,
        "reserved_remaining": math.ceil(res_until - now) if res_reset else None,
        "reserved_floor_pct": res_floor,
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


def is_reserve_pause(entry: PooledCredential) -> bool:
    return (
        is_quota_pause(entry)
        and entry.last_error_reason == PROACTIVE_QUOTA_REASON
        and entry.last_error_message == PROACTIVE_RESERVE_MESSAGE
        and entry.failure_reason is None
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


def _select_pause_target(
    quota: dict[str, Any],
    now: float,
    runtime_until: float | None,
    *,
    runtime_probe_clearable: bool,
) -> tuple[str, float | None, bool]:
    exhausted_until = quota["exhausted_until"] or 0
    reserved_until = quota["reserved_until"] or 0
    use_reserve = bool(reserved_until and reserved_until > exhausted_until)
    pause_until = reserved_until if use_reserve else exhausted_until
    if runtime_until and runtime_until > now and runtime_until >= pause_until and not (use_reserve and runtime_probe_clearable):
        return "runtime", runtime_until, False
    if use_reserve:
        return "quota_reserved", reserved_until, True
    if quota["quota_exhausted"]:
        return "quota_exhausted", exhausted_until, False
    return "none", None, False


def account_status(
    entry: PooledCredential,
    parked_ids: set[str],
    now: float,
    *,
    cached_q=None,
    sole_credential=False,
    reserve: dict[str, int | None] | None = None,
    preserve_existing_reserve: bool = False,
):
    if entry.last_error_reason == PARKED_REASON or entry.id in parked_ids:
        return "parked", None, None
    if entry.last_status == STATUS_DEAD:
        return "dead", None, None
    cached, cache_changed, _ = normalize_quota_cache(entry, cached_q)
    quota = inspect_quota(cached, now, entry=entry, reserve=reserve)
    if quota["auth_failed"]:
        return "dead", None, "quota_401"
    until = None if matches_own_refresh_bench(entry, cached) else runtime_deadline(entry, sole_credential)
    runtime_probe_clearable = _is_hermes_probe_clearable(
        entry.last_error_code, entry.last_error_reason, entry.last_error_message, entry.extra.get("failure_reason"),
    )
    target, _target_until, _ = _select_pause_target(
        quota, now, until, runtime_probe_clearable=runtime_probe_clearable,
    )
    if target == "runtime":
        return "exhausted", math.ceil(until - now), "runtime_cooldown"
    if target == "quota_reserved":
        return "quota_reserved", quota["reserved_remaining"], quota["reserved_window"]
    if target == "quota_exhausted":
        return "quota_exhausted", quota["exhausted_remaining"], quota["exhausted_window"]
    entry_reset = timestamp(entry.last_error_reset_at) or 0
    if is_quota_pause(entry) and entry_reset > now and not cache_changed and (
        not cached.get("fetched_at") or (preserve_existing_reserve and is_reserve_pause(entry))
    ):
        if is_auth_pause(entry):
            return "dead", None, "quota_401"
        if is_reserve_pause(entry):
            return "quota_reserved", math.ceil(entry_reset - now), None
        return "quota_exhausted", math.ceil(entry_reset - now), None
    return "ok", None, None


def _entry_principal(entry: PooledCredential) -> str:
    return extract_account_identity(entry.access_token).principal_key


def _is_hermes_probe_clearable(code: Any, reason: Any, message: Any, failure_reason: Any) -> bool:
    """Mirror Hermes `auth_codex._is_codex_rate_limit_shaped` so reserve masks any probe-clearable marker."""
    if failure_reason in ("auth", "auth_permanent"):
        return False
    if code == 429:
        return True
    normalized_reason = str(reason or "").lower()
    if any(token in normalized_reason for token in ("rate_limit", "usage_limit", "quota")):
        return True
    normalized_message = str(message or "").lower()
    return any(token in normalized_message for token in ("rate limit", "usage limit", "quota"))


def _is_rate_limit_shaped(code: Any, reason: Any, message: Any, failure_reason: Any) -> bool:
    if code in (401, 402, 403):
        return False
    if failure_reason in ("auth", "auth_permanent", FAILURE_REASON_BILLING, FAILURE_REASON_BILLING_UNVERIFIED):
        return False
    return _is_hermes_probe_clearable(code, reason, message, failure_reason)


def classify_runtime_cooldown(entry: PooledCredential, now: float, *, sole: bool = False) -> tuple[float, str] | None:
    if entry.last_error_reason == PARKED_REASON or is_quota_pause(entry) or entry.last_status != STATUS_EXHAUSTED:
        return None
    until = runtime_deadline(entry, sole)
    if until is None or until <= now:
        return None
    if (
        entry.last_error_code == 503
        and entry.last_error_reason == "runtime_cooldown"
        and entry.last_error_message == "Resuming prior cooldown"
        and entry.failure_reason is None
    ):
        return until, "legacy_runtime"
    if entry.last_error_code == 402 or entry.failure_reason in (FAILURE_REASON_BILLING, FAILURE_REASON_BILLING_UNVERIFIED):
        return until, "billing"
    if entry.last_error_code in (401, 403) or entry.failure_reason in ("auth", "auth_permanent"):
        return until, "auth"
    if _is_rate_limit_shaped(entry.last_error_code, entry.last_error_reason, entry.last_error_message, entry.failure_reason):
        return until, "rate_limit"
    return until, "runtime"


def _capture_runtime_meta(entry: PooledCredential, until: float) -> dict[str, Any]:
    """Snapshot native cooldown metadata needed to preserve Hermes classification and backoff across pauses."""
    meta: dict[str, Any] = {
        "until": until,
        "code": entry.last_error_code,
        "reason": entry.last_error_reason,
        "message": entry.last_error_message,
    }
    if principal := _entry_principal(entry):
        meta["principal"] = principal
    if cleared_at := timestamp(entry.status_cleared_at):
        meta["cleared_at"] = cleared_at
    for key in _POOL_STATUS_EXTRA_FIELDS:
        value = entry.extra.get(key)
        if value is None:
            continue
        if key == "transient_at":
            value = timestamp(value)
            if value is None:
                continue
        meta[key] = value
    return meta


def _hold_runtime(state: dict[str, Any], entry: PooledCredential, until: float) -> bool:
    """Record a native cooldown deadline and provenance metadata before placing a plugin pause."""
    held = state.setdefault("runtime_until", {})
    meta_map = state.setdefault("runtime_meta", {})
    meta = _capture_runtime_meta(entry, until)
    changed = held.get(entry.id) != until or meta_map.get(entry.id) != meta
    held[entry.id] = until
    meta_map[entry.id] = meta
    return changed


def _drop_runtime(state: dict[str, Any], entry_id: str) -> bool:
    """Clear held runtime deadline and provenance metadata for entry_id."""
    removed_until = state.get("runtime_until", {}).pop(entry_id, None) is not None
    removed_meta = state.get("runtime_meta", {}).pop(entry_id, None) is not None
    return removed_until or removed_meta


def _valid_meta_for(entry: PooledCredential, state: dict[str, Any], until: float) -> dict[str, Any] | None:
    meta = (state.get("runtime_meta") or {}).get(entry.id)
    if not isinstance(meta, dict):
        return None
    meta_until = timestamp(meta.get("until"))
    if meta_until is None or abs(meta_until - until) > 1e-6:
        return None
    meta_principal = meta.get("principal") if isinstance(meta.get("principal"), str) else ""
    entry_principal = _entry_principal(entry)
    if meta_principal and entry_principal and meta_principal != entry_principal:
        return None
    return meta


def _restore_runtime(entry: PooledCredential, until: float, meta: dict[str, Any] | None, now: float) -> PooledCredential:
    """Restore a native cooldown with saved provenance, falling back conservatively when metadata is absent."""
    if meta is None:
        return _paused(entry, "runtime_cooldown", "Resuming prior cooldown", until, now)
    extra = {k: v for k, v in entry.extra.items() if k not in _POOL_STATUS_EXTRA_FIELDS}
    for key in _POOL_STATUS_EXTRA_FIELDS:
        if meta.get(key) is not None:
            extra[key] = meta[key]
    return replace(
        entry,
        last_status=STATUS_EXHAUSTED,
        last_status_at=max(now, max(entry.status_cleared_at or 0, entry.last_status_at or 0) + 0.001),
        last_error_code=meta.get("code"),
        last_error_reason=meta.get("reason"),
        last_error_message=meta.get("message"),
        last_error_reset_at=until,
        extra=extra,
    )


def clear_held_quota_runtime(state: dict[str, Any], entry_id: str) -> bool:
    """Drop held runtime cooldown only when saved provenance proves it is quota or rate-limit shaped."""
    meta = (state.get("runtime_meta") or {}).get(entry_id)
    if not isinstance(meta, dict):
        return False
    if not _is_rate_limit_shaped(meta.get("code"), meta.get("reason"), meta.get("message"), meta.get("failure_reason")):
        return False
    return _drop_runtime(state, entry_id)


def _clear_pause(entry: PooledCredential, now: float) -> PooledCredential:
    return replace(
        entry, last_status=None, last_status_at=None, last_error_code=None, last_error_reason=None,
        last_error_message=None, last_error_reset_at=None, status_cleared_at=max(now, (entry.last_status_at or 0) + 0.001),
        extra={k: v for k, v in entry.extra.items() if k not in _POOL_STATUS_EXTRA_FIELDS},
    )


def clear_runtime_pause(entry: PooledCredential, now: float) -> PooledCredential:
    return _clear_pause(entry, now)


def _paused(entry: PooledCredential, reason: str, message: str, until: float, now: float, *, failure_reason: str | None = None):
    extra = {k: v for k, v in entry.extra.items() if k not in _POOL_STATUS_EXTRA_FIELDS}
    if failure_reason:
        extra["failure_reason"] = failure_reason
    return replace(
        entry, last_status=STATUS_EXHAUSTED,
        last_status_at=max(now, max(entry.status_cleared_at or 0, entry.last_status_at or 0) + 0.001),
        last_error_code=503, last_error_reason=reason, last_error_message=message, last_error_reset_at=until,
        extra=extra,
    )


def _reconcile(
    entry,
    state,
    now,
    sole,
    unpark_id,
    *,
    reserve: dict[str, int | None] | None = None,
    preserve_existing_reserve: bool = False,
) -> tuple[PooledCredential, bool, str | None, bool]:
    parked = entry.last_error_reason == PARKED_REASON
    held = state.setdefault("runtime_until", {})
    meta_map = state.setdefault("runtime_meta", {})
    if entry.last_status == STATUS_DEAD:
        return entry, _drop_runtime(state, entry.id), None, False
    if parked and entry.id != unpark_id and entry.id not in state["parked_ids"]:
        return entry, False, None, False
    before_held = held.get(entry.id)
    before_meta = dict(meta_map[entry.id]) if isinstance(meta_map.get(entry.id), dict) else meta_map.get(entry.id)
    entry_principal = _entry_principal(entry)
    existing_meta = meta_map.get(entry.id)
    if isinstance(existing_meta, dict):
        meta_principal = existing_meta.get("principal") if isinstance(existing_meta.get("principal"), str) else ""
        if meta_principal and entry_principal and meta_principal != entry_principal:
            # Identity changed on this slot; purge held cooldown and metadata from the previous owner.
            held.pop(entry.id, None)
            meta_map.pop(entry.id, None)
    if (held.get(entry.id) or 0) <= now:
        held.pop(entry.id, None)
        meta_map.pop(entry.id, None)
    elif entry.id in meta_map and _valid_meta_for(entry, state, held[entry.id]) is None:
        meta_map.pop(entry.id, None)
    state_changed = False
    cached, cache_changed, auth_replaced = normalize_quota_cache(entry, state["quota_cache"].get(entry.id))
    if cache_changed:
        if cached:
            state["quota_cache"][entry.id] = cached
        else:
            state["quota_cache"].pop(entry.id, None)
        state_changed = True
    if auth_replaced:
        current_meta = meta_map.get(entry.id)
        if isinstance(current_meta, dict) and (current_meta.get("code") == 401 or current_meta.get("failure_reason") in ("auth", "auth_permanent")):
            _drop_runtime(state, entry.id)
    own_refresh_bench = matches_own_refresh_bench(entry, cached)
    native = None if own_refresh_bench else runtime_deadline(entry, sole)
    if not parked and not is_quota_pause(entry) and not own_refresh_bench:
        current_meta = meta_map.get(entry.id)
        prev_cleared_at = (timestamp(current_meta.get("cleared_at")) or 0.0) if isinstance(current_meta, dict) else 0.0
        entry_cleared_at = timestamp(entry.status_cleared_at) or 0.0
        externally_cleared = (
            native is None
            and entry.last_status is None
            and entry_cleared_at > prev_cleared_at
        )
        if native is not None or externally_cleared:
            _drop_runtime(state, entry.id)

    def _runtime_changed() -> bool:
        return state_changed or held.get(entry.id) != before_held or meta_map.get(entry.id) != before_meta

    if entry.id in state["parked_ids"]:
        if parked and (timestamp(entry.last_error_reset_at) or 0) > now + 86400:
            return entry, _runtime_changed(), None, False
        captured = bool(native and native > now and _hold_runtime(state, entry, native))
        return _paused(entry, PARKED_REASON, "Parked via Codex Multi-Account", now + PARK_DURATION_SECONDS, now), _runtime_changed(), None, captured
    if parked:
        entry = _clear_pause(entry, now)
    quota = inspect_quota(cached, now, entry=entry, reserve=reserve)
    active_reserve = bool(reserve and any(type(v) is int and 1 <= v <= 99 for v in reserve.values()))
    if is_quota_pause(entry) and (timestamp(entry.last_error_reset_at) or 0) > now and not cache_changed:
        if preserve_existing_reserve and is_reserve_pause(entry) and not quota["auth_failed"] and not quota["quota_exhausted"]:
            return entry, _runtime_changed(), None, False
        if (not is_reserve_pause(entry) or active_reserve) and (
            not cached or not (cached.get("fetched_at") or cached.get("invalidated_at") or quota["auth_failed"])
        ):
            return entry, _runtime_changed(), None, False
    auth_pause = quota["auth_failed"] and borrowed_pool_root(CODEX_PROVIDER_ID) is None
    runtime = max(native or 0, held.get(entry.id, 0))
    if runtime > now and runtime == native:
        runtime_probe_clearable = _is_hermes_probe_clearable(
            entry.last_error_code, entry.last_error_reason, entry.last_error_message, entry.extra.get("failure_reason"),
        )
    elif runtime > now:
        held_meta = _valid_meta_for(entry, state, runtime)
        runtime_probe_clearable = bool(
            held_meta and _is_hermes_probe_clearable(
                held_meta.get("code"), held_meta.get("reason"), held_meta.get("message"), held_meta.get("failure_reason"),
            )
        )
    else:
        runtime_probe_clearable = False
    target, pause_until, use_reserve = _select_pause_target(
        quota, now, runtime, runtime_probe_clearable=runtime_probe_clearable,
    )
    if not auth_pause and target == "runtime":
        if runtime == native:
            _drop_runtime(state, entry.id)
            return entry, _runtime_changed(), None, False
        restored = _restore_runtime(entry, runtime, _valid_meta_for(entry, state, runtime), now)
        # Defer dropping the snapshot until save_pool_changes persists the restored entry into Hermes.
        return restored, _runtime_changed(), entry.id, False
    if auth_pause:
        captured = bool(native and native > now and _hold_runtime(state, entry, native))
        if own_refresh_bench and cached.pop("auth_bench_at", None) is not None:
            state["quota_cache"][entry.id] = cached
            state_changed = True
        changed = _runtime_changed()
        if (
            is_quota_pause(entry)
            and entry.last_error_reason == PROACTIVE_QUOTA_REASON
            and entry.last_error_message == AUTH_PAUSE_MESSAGE
            and entry.failure_reason == AUTH_FAILURE_REASON
            and (timestamp(entry.last_error_reset_at) or 0) > now + 86400
        ):
            return entry, changed, None, captured
        return _paused(
            entry, PROACTIVE_QUOTA_REASON, AUTH_PAUSE_MESSAGE, now + PARK_DURATION_SECONDS, now,
            failure_reason=AUTH_FAILURE_REASON,
        ), changed, None, captured
    if pause_until:
        captured = bool(native and native > now and _hold_runtime(state, entry, native))
        changed = _runtime_changed()
        # Keep the disk marker alive through any masked native cooldown so Hermes never expires and picks early.
        marker_until = max(pause_until, runtime) if runtime > now else pause_until
        message = PROACTIVE_RESERVE_MESSAGE if use_reserve else f"{PROACTIVE_QUOTA_MSG_PREFIX}{quota['exhausted_window']})"
        if (
            is_quota_pause(entry)
            and entry.last_error_reason == PROACTIVE_QUOTA_REASON
            and entry.last_error_message == message
            and entry.failure_reason is None
            and entry.last_error_reset_at == marker_until
        ):
            return entry, changed, None, captured
        return _paused(entry, PROACTIVE_QUOTA_REASON, message, marker_until, now), changed, None, captured
    _drop_runtime(state, entry.id)
    changed = _runtime_changed()
    if is_quota_pause(entry):
        return _clear_pause(entry, now), changed, None, False
    return entry, changed, None, False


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


def reconcile_pauses(
    state: dict,
    entries: list[PooledCredential] | None = None,
    *,
    unpark_id: str | None = None,
    persist_state: Any = None,
    reserve: dict[str, int | None] | None = None,
    preserve_existing_reserve: bool = False,
) -> bool:
    """Apply only plugin-owned pauses under locked_pool(), preserving every model restriction."""
    if entries is None:
        entries = load_pool(CODEX_PROVIDER_ID).entries()
    now = time.time()
    sole = sum(e.last_status != STATUS_DEAD for e in entries) <= 1
    updated = []
    state_changed = False
    pre_write_captured = False
    deferred_drops: list[str] = []
    for entry in entries:
        next_entry, mutated, drop_id, captured = _reconcile(
            entry, state, now, sole, unpark_id, reserve=reserve, preserve_existing_reserve=preserve_existing_reserve,
        )
        updated.append(next_entry)
        state_changed |= mutated
        if drop_id:
            deferred_drops.append(drop_id)
        if captured and next_entry != entry:
            pre_write_captured = True
    if updated == entries:
        for drop_id in deferred_drops:
            state_changed |= _drop_runtime(state, drop_id)
        return state_changed
    if pre_write_captured and callable(persist_state):
        # Persist newly captured native metadata before save_pool_changes replaces the Hermes entry row.
        persist_state(state)
    cleared = [e.id for old, e in zip(entries, updated, strict=True) if old != e and not e.last_status]
    modified_ids = {old.id for old, new in zip(entries, updated, strict=True) if old != new}
    applied = save_pool_changes(entries, updated, clear_ids=cleared)
    for drop_id in deferred_drops:
        if drop_id not in modified_ids or drop_id in applied:
            state_changed |= _drop_runtime(state, drop_id)
    return bool(applied) or state_changed
