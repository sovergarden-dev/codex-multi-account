"""Phase 2: Toggleable per-account virtual `ProviderProfile` seats (`codex-<seat>`) backed by `credential_pool['openai-codex']`."""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path
import time
from dataclasses import dataclass
from typing import Any

import httpx
from agent.account_usage import AccountUsageSnapshot, fetch_account_usage
from agent.credential_pool import STATUS_DEAD, PooledCredential, load_pool, read_credential_pool
from hermes_constants import get_hermes_home
from providers import get_provider_profile, register_provider
from providers.base import ProviderProfile
from utils import read_json_or_empty

from . import CODEX_DEFAULT_BASE_URL, CODEX_PROVIDER_ID, SHARED_RUNTIME
from .jwt_meta import build_seat_env_var, codex_headers_for_token, extract_account_identity, resolve_display_label
from .availability import account_status, locked_pool, reserve_policy
from .service import (
    StateUnavailable,
    _ensure_seat_map,
    _pool_snapshot,
    load_plugin_state,
    read_plugin_settings,
    save_plugin_state,
)

logger = logging.getLogger(__name__)

POINTER_SOURCE = "manual:codex_pool_ref"
POINTER_PREFIX = "codex-pool-ref:"
CATALOG_TTL_SECONDS = 600.0
_SYNC_LOCK = SHARED_RUNTIME.sync_lock
_CATALOG_CACHE: dict[tuple[Path, str], tuple[float, list[str]]] = SHARED_RUNTIME.catalog_cache

_DEFAULT_BASE_MODELS: tuple[str, ...] = (
    "gpt-6-sol",
    "gpt-6-luna",
    "gpt-5.6-sol",
    "gpt-5.6-terra",
    "gpt-5.6-luna",
)
_FORWARD_COMPAT_RULES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("gpt-6-sol", ("gpt-5.6-sol",)),
    ("gpt-6-luna", ("gpt-5.6-luna",)),
)
_RETIRED_CODEX_MODELS = frozenset({
    "gpt-5.5",
    "gpt-5.4",
    "gpt-5.4-mini",
    "gpt-5.3-codex-spark",
    "gpt-5.3-codex",
    "gpt-5.2-codex",
    "gpt-5.1-codex",
    "gpt-5.1-codex-max",
    "gpt-5.1-codex-mini",
})
_CONTEXT_900K_FAMILIES = ("-sol", "-luna", "-terra", "-astra")
_CODEX_CLIENT_VERSIONS: tuple[str, ...] = ("99.0.0", "0.0.0")


def _finalize_model_list(model_ids: list[str]) -> list[str]:
    ordered = list(dict.fromkeys(m for m in model_ids if m))
    seen = set(ordered)
    for synthetic, templates in _FORWARD_COMPAT_RULES:
        if synthetic not in seen and any(t in seen for t in templates):
            ordered.append(synthetic)
            seen.add(synthetic)
    out: list[str] = []
    for mid in ordered:
        out.append(mid)
        variant = f"{mid}-900k"
        if any(mid.endswith(sfx) for sfx in _CONTEXT_900K_FAMILIES) and variant not in seen and variant not in out:
            out.append(variant)
    return out


def _ranked_visible_slugs(raw_models: Any) -> list[str]:
    if not isinstance(raw_models, list):
        return []
    ranked: list[tuple[int, str]] = []
    for item in raw_models:
        if not isinstance(item, dict):
            continue
        slug = str(item.get("slug") or "").strip()
        if not slug:
            continue
        vis = str(item.get("visibility") or "").strip().lower()
        if vis in {"hide", "hidden"}:
            continue
        prio = item.get("priority")
        rank = int(prio) if isinstance(prio, (int, float)) else 10_000
        ranked.append((rank, slug))
    ranked.sort()
    return list(dict.fromkeys(slug for _rank, slug in ranked))


def _read_local_codex_cache_slugs() -> list[str]:
    codex_home = os.getenv("CODEX_HOME", "").strip()
    if codex_home:
        cache_path = Path(codex_home).expanduser() / "models_cache.json"
    else:
        user_home = os.getenv("HOME") or os.getenv("USERPROFILE") or ""
        cache_path = (Path(user_home) / ".codex" / "models_cache.json") if user_home else None
    if cache_path is None or not cache_path.is_file():
        return []
    try:
        raw = json.loads(cache_path.read_text(encoding="utf-8-sig"))
    except Exception:
        return []
    slugs = _ranked_visible_slugs(raw.get("models") if isinstance(raw, dict) else [])
    return [
        m
        for m in slugs
        if "-astra" not in m.lower()
        and not m.lower().startswith("gpt-6.2")
        and m.lower().removesuffix("-900k") not in _RETIRED_CODEX_MODELS
    ]


def _read_hermes_cached_codex_models() -> list[str]:
    raw = read_json_or_empty(get_hermes_home() / "provider_models_cache.json")
    entry = raw.get(CODEX_PROVIDER_ID) if isinstance(raw, dict) else None
    raw_models = entry.get("models") if isinstance(entry, dict) else None
    if not isinstance(raw_models, list):
        return []
    out: list[str] = []
    for item in raw_models:
        slug = item.strip() if isinstance(item, str) else ""
        if not slug or slug.lower().removesuffix("-900k") in _RETIRED_CODEX_MODELS:
            continue
        out.append(slug)
    return list(dict.fromkeys(out))


def _curated_codex_tuple() -> tuple[str, ...]:
    return tuple(_finalize_model_list([*_read_local_codex_cache_slugs(), *_DEFAULT_BASE_MODELS]))


def model_catalog() -> tuple[list[str], str]:
    cached = _read_hermes_cached_codex_models()
    if cached:
        return cached, "hermes"
    home = get_hermes_home()
    now = time.time()
    for (owner, _), (stamp, models) in list(_CATALOG_CACHE.items()):
        if owner == home and now - stamp < CATALOG_TTL_SECONDS and models:
            return list(dict.fromkeys(models)), "seat"
    return list(_curated_codex_tuple()), "local"


def resolve_available_codex_models() -> list[str]:
    return model_catalog()[0]


def _fetch_live_codex_models_result(
    token: str,
    base_url: str,
    *,
    verified_only: bool = False,
) -> tuple[list[str] | None, str | None]:
    clean_base = (base_url or CODEX_DEFAULT_BASE_URL).rstrip("/")
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/json",
        **codex_headers_for_token(token, base_url=clean_base),
    }
    saw_empty = False
    last_error: str | None = None
    try:
        with httpx.Client(timeout=8.0) as client:
            for client_ver in _CODEX_CLIENT_VERSIONS:
                url = f"{clean_base}/models?client_version={client_ver}"
                resp = client.get(url, headers=headers)
                if resp.status_code in (401, 403):
                    return None, "catalog_auth"
                if resp.status_code == 429:
                    return None, "catalog_rate_limited"
                if resp.status_code != 200:
                    last_error = "catalog_unreachable"
                    continue
                try:
                    payload = resp.json() if resp.content else None
                except (ValueError, TypeError):
                    last_error = "catalog_unreachable"
                    continue
                if not isinstance(payload, dict) or not isinstance(payload.get("models"), list):
                    last_error = "catalog_unreachable"
                    continue
                slugs = _ranked_visible_slugs(payload["models"])
                if slugs:
                    return (slugs if verified_only else _finalize_model_list(slugs)), None
                saw_empty = True
    except (httpx.HTTPError, OSError, ValueError):
        return None, "catalog_unreachable"
    if saw_empty:
        return [], "catalog"
    return None, last_error or "catalog"


def _fetch_live_codex_models(token: str, base_url: str, *, verified_only: bool = False) -> list[str] | None:
    return _fetch_live_codex_models_result(token, base_url, verified_only=verified_only)[0]


def _seat_bindings() -> dict[str, dict[Path, dict[str, Any]]]:
    return vars(SHARED_RUNTIME).setdefault("seat_bindings", {})


@dataclass(init=False)
class CodexSeatProfile(ProviderProfile):
    """Virtual provider pinned to one `PooledCredential` in `credential_pool['openai-codex']`."""

    def __init__(
        self,
        *args: Any,
        entry_id: str = "",
        seat_enabled: bool = True,
        profile_home: Path | None = None,
        principal: str = "",
        bindings: dict[Any, dict[str, Any]] | None = None,
        **kwargs: Any,
    ) -> None:
        target_home = get_hermes_home() if profile_home is None else profile_home
        object.__setattr__(self, "_fallback_home", target_home)
        object.__setattr__(self, "_init_home", target_home)
        object.__setattr__(
            self,
            "_bindings",
            {
                target_home: {
                    "entry_id": entry_id,
                    "principal": principal,
                    "display_name": "",
                    "description": "",
                    "static_models": (),
                    "fallback_models": (),
                    "seat_enabled": bool(seat_enabled),
                    "hidden": False,
                    "profile_home": target_home,
                }
            },
        )
        try:
            super().__init__(*args, **kwargs)
        finally:
            object.__setattr__(self, "_init_home", None)
        if bindings is not None:
            copied = {home: dict(data) for home, data in bindings.items()}
            object.__setattr__(self, "_bindings", copied)
            if profile_home is None and target_home not in copied and copied:
                object.__setattr__(self, "_fallback_home", next(iter(copied)))
        if self.picker_catalog is None:
            self.picker_catalog = self._catalog_for_picker

    @property
    def bindings(self) -> dict[Any, dict[str, Any]]:
        return self._bindings

    def _current_binding(self) -> dict[str, Any] | None:
        return self._bindings.get(get_hermes_home())

    def _writable_binding(self) -> dict[str, Any]:
        home = getattr(self, "_init_home", None) or get_hermes_home()
        binding = self._bindings.get(home)
        if binding is None:
            binding = {
                "entry_id": "",
                "principal": "",
                "display_name": "",
                "description": "",
                "static_models": (),
                "fallback_models": (),
                "seat_enabled": False,
                "hidden": True,
                "profile_home": home,
            }
            self._bindings[home] = binding
        return binding

    @property
    def entry_id(self) -> str:
        binding = self._current_binding()
        return str(binding.get("entry_id") or "") if binding is not None else ""

    @entry_id.setter
    def entry_id(self, value: str) -> None:
        self._writable_binding()["entry_id"] = str(value or "")

    @property
    def principal(self) -> str:
        binding = self._current_binding()
        return str(binding.get("principal") or "") if binding is not None else ""

    @principal.setter
    def principal(self, value: str) -> None:
        self._writable_binding()["principal"] = str(value or "")

    @property
    def display_name(self) -> str:
        binding = self._current_binding()
        return str(binding.get("display_name") or "") if binding is not None else ""

    @display_name.setter
    def display_name(self, value: str) -> None:
        self._writable_binding()["display_name"] = str(value or "")

    @property
    def description(self) -> str:
        binding = self._current_binding()
        return str(binding.get("description") or "") if binding is not None else ""

    @description.setter
    def description(self, value: str) -> None:
        self._writable_binding()["description"] = str(value or "")

    @property
    def static_models(self) -> tuple:
        binding = self._current_binding()
        return tuple(binding.get("static_models") or ()) if binding is not None else ()

    @static_models.setter
    def static_models(self, value: Any) -> None:
        self._writable_binding()["static_models"] = tuple(value or ())

    @property
    def fallback_models(self) -> tuple:
        binding = self._current_binding()
        return tuple(binding.get("fallback_models") or ()) if binding is not None else ()

    @fallback_models.setter
    def fallback_models(self, value: Any) -> None:
        self._writable_binding()["fallback_models"] = tuple(value or ())

    @property
    def seat_enabled(self) -> bool:
        binding = self._current_binding()
        return bool(binding.get("seat_enabled", False)) if binding is not None else False

    @seat_enabled.setter
    def seat_enabled(self, value: bool) -> None:
        self._writable_binding()["seat_enabled"] = bool(value)

    @property
    def hidden(self) -> bool:
        binding = self._current_binding()
        return bool(binding.get("hidden", True)) if binding is not None else True

    @hidden.setter
    def hidden(self, value: bool) -> None:
        self._writable_binding()["hidden"] = bool(value)

    @property
    def profile_home(self) -> Path:
        binding = self._current_binding()
        if binding is not None:
            return binding.get("profile_home", get_hermes_home())
        if len(self._bindings) == 1:
            only = next(iter(self._bindings.values()))
            return only.get("profile_home", self._fallback_home)
        return self._fallback_home

    @profile_home.setter
    def profile_home(self, value: Path) -> None:
        self._writable_binding()["profile_home"] = value

    def _resolve_live_entry(self, *, force_refresh: bool = False) -> PooledCredential | None:
        if not self.listed() or not self.entry_id:
            return None
        pool = load_pool(CODEX_PROVIDER_ID)
        entry = next((e for e in pool.entries() if e.id == self.entry_id), None)
        if entry is None or extract_account_identity(entry.access_token).principal_key != self.principal:
            return None
        state = load_plugin_state()
        if state["seat_slugs"].get(entry.id) != self.name:
            return None
        status, _, _ = account_status(
            entry, set(state["parked_ids"]), time.time(), cached_q=state["quota_cache"].get(entry.id),
            sole_credential=sum(e.last_status != STATUS_DEAD for e in pool.entries()) <= 1,
            reserve=reserve_policy(read_plugin_settings()),
        )
        if status != "ok":
            return None
        token = (entry.runtime_api_key or entry.access_token or "").strip()
        if not token:
            return None
        if force_refresh or extract_account_identity(token).is_expiring(120):
            refreshed = pool.try_refresh_matching(credential_id=self.entry_id)
            if refreshed is not None:
                return refreshed
        return entry

    def listed(self) -> bool:
        binding = self._current_binding()
        if binding is None:
            return False
        home = get_hermes_home()
        return bool(binding.get("seat_enabled", True)) and not bool(binding.get("hidden", False)) and binding.get("profile_home", home) == home

    def api_mode_for_model(self, model: str, *, api_key: str | None = None) -> str | None:
        del model, api_key
        return "codex_responses"

    def get_model_context_length(self, model: str) -> int | None:
        low = str(model or "").strip().lower()
        if low.endswith("-900k"):
            return 872_000
        bare = low.split("/", 1)[-1].split(":", 1)[-1]
        if bare in {"gpt-6.1-sol", "gpt-6.1-terra", "gpt-6.2-sol"} or bare.startswith(("gpt-6.1-sol-", "gpt-6.1-terra-", "gpt-6.2-sol-")):
            return 500_000
        return 272_000

    def seed_pool_credentials(
        self,
        *,
        suppressed_sources: frozenset[str],
        explicitly_configured: bool,
    ) -> list[dict] | None:
        del suppressed_sources, explicitly_configured
        return []

    def resolve_api_key_secret(self) -> tuple[str, str] | None:
        live = self._resolve_live_entry(force_refresh=False)
        if live is None:
            return None
        token = (live.runtime_api_key or live.access_token or "").strip()
        if not token:
            return None
        return token, f"{CODEX_PROVIDER_ID}:{self.entry_id}"

    def prepare_pool_entry(self, entry: Any, api_key: str) -> str:
        del entry
        resolved = self.resolve_api_key_secret()
        return resolved[0] if resolved is not None else ""

    def runtime_base_url(self, *, api_key: str, default: str, env_url: str) -> str | None:
        del api_key
        live = self._resolve_live_entry(force_refresh=False)
        if live is not None and live.runtime_base_url:
            return live.runtime_base_url.rstrip("/")
        return (env_url or default or CODEX_DEFAULT_BASE_URL).rstrip("/")

    def refresh_runtime_credentials(self, *, reason: str) -> tuple[str, str | None] | None:
        del reason
        live = self._resolve_live_entry(force_refresh=True)
        if live is None:
            return None
        token = (live.runtime_api_key or live.access_token or "").strip()
        if not token:
            return None
        return token, (live.runtime_base_url or live.base_url or CODEX_DEFAULT_BASE_URL).rstrip("/")

    def client_headers(
        self,
        *,
        base_url: str,
        api_key: str = "",
        has_images: bool = False,
    ) -> dict[str, str] | None:
        del has_images
        token = api_key
        if not token or token.startswith(POINTER_PREFIX):
            resolved = self.resolve_api_key_secret()
            token = resolved[0] if resolved else ""
        if not token:
            return None
        effective_base = (base_url or self.base_url or CODEX_DEFAULT_BASE_URL).strip()
        return codex_headers_for_token(token, base_url=effective_base)

    def fetch_models(
        self,
        *,
        api_key: str | None = None,
        base_url: str | None = None,
        timeout: float = 8.0,
    ) -> list[str] | None:
        del timeout
        return self._catalog_for_picker(force_refresh=False, explicit_token=api_key, explicit_base=base_url)

    def _catalog_for_picker(
        self,
        force_refresh: bool = False,
        *,
        explicit_token: str | None = None,
        explicit_base: str | None = None,
    ) -> list[str]:
        now = time.time()
        if not self.listed():
            return []
        cache_key = (get_hermes_home(), self.entry_id)
        cached = _CATALOG_CACHE.get(cache_key)
        if not force_refresh and cached is not None and (now - cached[0]) < CATALOG_TTL_SECONDS:
            return list(cached[1])
        token = (explicit_token or "").strip()
        if not token or token.startswith(POINTER_PREFIX):
            resolved = self.resolve_api_key_secret()
            token = resolved[0] if resolved else ""
        if token:
            live = _fetch_live_codex_models(token, explicit_base or self.base_url or CODEX_DEFAULT_BASE_URL)
            if live:
                _CATALOG_CACHE[cache_key] = (now, live)
                return list(live)
        hermes_cached = _read_hermes_cached_codex_models()
        return hermes_cached if hermes_cached else list(_curated_codex_tuple())

    def invalidate_catalog_cache(self) -> None:
        _CATALOG_CACHE.pop((get_hermes_home(), self.entry_id), None)

    def fetch_account_usage(
        self,
        *,
        base_url: str | None = None,
        api_key: str | None = None,
    ) -> AccountUsageSnapshot | None:
        resolved = self.resolve_api_key_secret()
        if not resolved:
            return None
        token = resolved[0]
        if api_key and not api_key.startswith(POINTER_PREFIX) and api_key != token:
            return None
        identity = extract_account_identity(token)
        identity_id = f"codex:{identity.principal_key}" if identity.principal_key else None
        return fetch_account_usage(
            CODEX_PROVIDER_ID,
            base_url=base_url or self.base_url or CODEX_DEFAULT_BASE_URL,
            api_key=token,
            read_only=True,
            identity_id=identity_id,
        )

    def missing_credentials_hint(self) -> str | None:
        return "Open Settings > Plugins > Codex Multi-Account (or `/codex-pool status`) to unpark, redeem reset, or re-authenticate this ChatGPT seat."


def _clear_pointer_rows(seat_provider_id: str) -> None:
    try:
        seat_pool = load_pool(seat_provider_id)
        entries = seat_pool.entries()
        for idx in range(len(entries), 0, -1):
            if entries[idx - 1].source == POINTER_SOURCE:
                seat_pool.remove_index(idx)
    except Exception:
        logger.debug("Failed to clear pointer row for %s", seat_provider_id, exc_info=True)


def _disable_seat_profile(seat_provider_id: str) -> None:
    home = get_hermes_home()
    per_home = _seat_bindings().get(seat_provider_id)
    if isinstance(per_home, dict) and home in per_home:
        per_home[home]["seat_enabled"] = False
        per_home[home]["hidden"] = True
    try:
        existing = get_provider_profile(seat_provider_id)
    except Exception:
        existing = None
    if isinstance(existing, CodexSeatProfile) and home in existing.bindings and (existing.seat_enabled or not existing.hidden):
        existing.invalidate_catalog_cache()
        existing.seat_enabled = False
        existing.hidden = True
        register_provider(existing)


def dashboard_overview() -> dict:
    with _SYNC_LOCK:
        with locked_pool():
            snapshot = _pool_snapshot()
        settings = snapshot.overview["settings"]
        _sync_seats(snapshot.entries, snapshot.state, settings["expose_account_providers"], snapshot.models, reserve=reserve_policy(settings))
        return snapshot.overview


def sync_virtual_providers() -> list[str]:
    """Synchronize registered `codex-<seat>` virtual providers with the active pool, quota state, and toggle setting."""
    with _SYNC_LOCK:
        try:
            settings = read_plugin_settings()
            expose_enabled = bool(settings.get("expose_account_providers", True))
            with locked_pool():
                pool = load_pool(CODEX_PROVIDER_ID)
                entries = pool.entries()
                state = load_plugin_state()
                _, changed = _ensure_seat_map(entries, state)
                if changed:
                    save_plugin_state(state)
        except StateUnavailable:
            raise
        except Exception:
            logger.debug("Virtual provider sync skipped during bootstrap", exc_info=True)
            return []

        return _sync_seats(entries, state, expose_enabled, resolve_available_codex_models(), reserve=reserve_policy(settings))


def _sync_seats(entries, state, expose_enabled, models, *, reserve=None):
    seat_slugs = state["seat_slugs"]
    parked_ids = set(state.get("parked_ids") or [])
    overrides = state.get("label_overrides") or {}
    quota_cache = state.get("quota_cache") or {}
    home = get_hermes_home()
    seat_bindings = _seat_bindings()
    known_seats = set(SHARED_RUNTIME.active_seats.get(home, set(state["registered_seat_ids"]) | set(state["retired_seat_ids"])))
    for seat_id, bindings in seat_bindings.items():
        if home in bindings:
            known_seats.add(seat_id)
    now = time.time()

    rows = read_credential_pool()
    for seat_id in known_seats | set(state["registered_seat_ids"]) | set(state["retired_seat_ids"]):
        if any(isinstance(row, dict) and row.get("source") == POINTER_SOURCE for row in rows.get(seat_id) or []):
            _clear_pointer_rows(seat_id)

    if not expose_enabled or not entries:
        for seat_id in known_seats:
            _disable_seat_profile(seat_id)
        SHARED_RUNTIME.active_seats[home] = set()
        return []

    curated_models = tuple(models)
    sole_cred = sum(e.last_status != STATUS_DEAD for e in entries) <= 1
    active_seats: list[str] = []
    for idx, entry in enumerate(entries):
        seat_id = seat_slugs.get(entry.id)
        if not seat_id:
            continue
        cached_q = quota_cache.get(entry.id) if isinstance(quota_cache.get(entry.id), dict) else None
        eff_status, _rem, _detail = account_status(
            entry,
            parked_ids,
            now,
            cached_q=cached_q,
            sole_credential=sole_cred,
            reserve=reserve,
        )
        if eff_status != "ok":
            continue

        identity = extract_account_identity(entry.access_token)
        display_label = resolve_display_label(
            entry.label,
            overrides.get(entry.id),
            identity,
            fallback_index=idx + 1,
        )
        plan_suffix = f" ({identity.plan_display})" if identity.plan_display else ""
        email_note = f" - {identity.email}" if identity.email else ""

        name = f"Codex · {display_label}{plan_suffix}"
        description = f"Pinned ChatGPT Codex seat '{display_label}'{email_note}"
        per_home = seat_bindings.setdefault(seat_id, {})
        existing = get_provider_profile(seat_id)
        if isinstance(existing, CodexSeatProfile):
            for other_home, other_data in existing.bindings.items():
                if other_home != home and other_home not in per_home:
                    per_home[other_home] = dict(other_data)
        per_home[home] = {
            "entry_id": entry.id,
            "principal": identity.principal_key,
            "display_name": name,
            "description": description,
            "static_models": curated_models,
            "fallback_models": curated_models,
            "seat_enabled": True,
            "hidden": False,
            "profile_home": home,
        }
        if isinstance(existing, CodexSeatProfile):
            if (
                existing.listed() and existing.entry_id == entry.id and existing.principal == identity.principal_key
                and existing.display_name == name and existing.description == description
                and existing.static_models == curated_models and existing.fallback_models == curated_models
            ):
                active_seats.append(seat_id)
                continue
            if home in existing.bindings:
                existing.seat_enabled = False
                existing.invalidate_catalog_cache()
        profile = CodexSeatProfile(
            name=seat_id,
            api_mode="codex_responses",
            display_name=name,
            description=description,
            principal=identity.principal_key,
            hidden=False,
            env_vars=(build_seat_env_var(seat_id),),
            base_url="",
            auth_type="api_key",
            supports_streaming=True,
            supports_health_check=False,
            supports_model_listing=True,
            supports_vision=True,
            supports_vision_tool_messages=True,
            fallback_models=curated_models,
            default_aux_model="gpt-6-luna",
            hostnames=(),
            ambient_credentials=True,
            static_models=curated_models,
            picker_after=CODEX_PROVIDER_ID,
            registry_after=CODEX_PROVIDER_ID,
            entry_id=entry.id,
            seat_enabled=True,
            profile_home=home,
            bindings=per_home,
        )
        profile.picker_catalog = profile._catalog_for_picker
        register_provider(profile)
        active_seats.append(seat_id)

    for stale_seat in known_seats - set(active_seats):
        _disable_seat_profile(stale_seat)
    SHARED_RUNTIME.active_seats[home] = set(active_seats)
    return active_seats


def deactivate_virtual_providers_in_memory() -> None:
    """Unload hook: hide in-memory seat profiles without wiping persisted settings."""
    with _SYNC_LOCK:
        home = get_hermes_home()
        seat_bindings = _seat_bindings()
        known_seats = set(SHARED_RUNTIME.active_seats.pop(home, set()))
        try:
            state = load_plugin_state()
            known_seats.update(state["registered_seat_ids"])
        except Exception:
            pass
        for seat_id, bindings in seat_bindings.items():
            if home in bindings:
                known_seats.add(seat_id)
        for seat_id in known_seats:
            per_home = seat_bindings.get(seat_id)
            if isinstance(per_home, dict) and home in per_home:
                per_home[home]["seat_enabled"] = False
                per_home[home]["hidden"] = True
            try:
                existing = get_provider_profile(seat_id)
                if isinstance(existing, CodexSeatProfile) and home in existing.bindings:
                    existing.invalidate_catalog_cache()
                    existing.seat_enabled = False
                    existing.hidden = True
            except Exception:
                pass
