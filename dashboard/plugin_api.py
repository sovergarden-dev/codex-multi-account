"""FastAPI REST endpoints for the Codex Multi-Account Desktop UI (`/api/plugins/codex-multi-account/*`)."""

from __future__ import annotations

import importlib
import importlib.util
import logging
import sys
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

_PLUGIN_ROOT = Path(__file__).resolve().parent.parent
_POOL_DIR = _PLUGIN_ROOT / "codex_pool"
_POOL_INIT = (_POOL_DIR / "__init__.py").resolve()


def _resolve_codex_pool_package() -> str:
    for mod_name, mod_obj in list(sys.modules.items()):
        mod_file = getattr(mod_obj, "__file__", None)
        if not mod_file:
            continue
        try:
            if Path(mod_file).resolve() == _POOL_INIT:
                return mod_name
        except OSError:
            continue
    pkg_name = "_codex_multi_account_pool"
    spec = importlib.util.spec_from_file_location(
        pkg_name,
        _POOL_INIT,
        submodule_search_locations=[str(_POOL_DIR)],
    )
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Could not create module spec for {_POOL_INIT}")
    pkg = importlib.util.module_from_spec(spec)
    sys.modules[pkg_name] = pkg
    spec.loader.exec_module(pkg)
    return pkg_name


_PKG = _resolve_codex_pool_package()
OAUTH_MANAGER = importlib.import_module(f"{_PKG}.oauth_flow").OAUTH_MANAGER
_service = importlib.import_module(f"{_PKG}.service")
_ping = importlib.import_module(f"{_PKG}.auto_ping")
AccountId = _service.AccountId
activate_chat_model = _service.activate_chat_model
balance_least_used = _service.balance_least_used
complete_oauth_login = _service.complete_oauth_login
get_pool_overview = _service.get_pool_overview
import_accounts_from_json = _service.import_accounts_from_json
park_account = _service.park_account
promote_account = _service.promote_account
redeem_account_reset = _service.redeem_account_reset
refresh_quotas = _service.refresh_quotas
remove_account = _service.remove_account
rename_account = _service.rename_account
reset_account_cooldown = _service.reset_account_cooldown
set_pool_strategy = _service.set_pool_strategy
unpark_account = _service.unpark_account
update_plugin_settings = _service.update_plugin_settings
sync_virtual_providers = importlib.import_module(f"{_PKG}.virtual_providers").sync_virtual_providers

logger = logging.getLogger(__name__)
router = APIRouter()

try:
    sync_virtual_providers()
except Exception:
    logger.debug("Initial virtual provider sync skipped on router import", exc_info=True)


class PingSchedule(BaseModel, extra="forbid"):
    start: str
    timezone: str
    count: int = Field(ge=1, le=4, strict=True)
    catch_up: bool = Field(default=False, strict=True)


class PreviewBody(BaseModel, extra="forbid"):
    entry_id: str
    schedule: PingSchedule


class PauseBody(BaseModel, extra="forbid"):
    paused: bool = Field(strict=True)


class PingBody(BaseModel, extra="forbid"):
    mode: Literal["off", "reset", "schedule"]
    schedule: PingSchedule | None = None
    model: str = Field(default="", max_length=128)
    expected_model: str | None = Field(default=None, max_length=128)
    expected_revision: str = Field(default="", max_length=128)
    consent: bool | None = Field(default=None, strict=True)


class RefreshQuotaBody(BaseModel):
    entry_id: str | None = None
    force: bool = True


class StartOAuthBody(BaseModel):
    flow: str = Field(default="device_code")
    label: str = Field(default="")
    target_entry_id: str | None = None


class ImportJsonBody(BaseModel):
    payload: Any
    label: str = Field(default="")
    target_entry_id: str | None = None


class MovePriorityBody(BaseModel):
    priority: int = Field(default=0, ge=0)
    origin: Literal["arrow", "promote"] | None = None


class RenameLabelBody(BaseModel):
    label: str = Field(..., min_length=1, max_length=64)


class RedeemResetBody(BaseModel):
    force: bool = False


class ResetBody(BaseModel):
    model: str | None = Field(default=None, min_length=1)


class StrategyBody(BaseModel):
    strategy: str


class SettingsBody(BaseModel):
    expose_account_providers: bool | None = None
    auto_promote_least_used: bool | None = None
    auto_redeem_reset: bool | None = None
    quota_refresh_minutes: int | None = None
    ui_language: str | None = None


class ActivateModelBody(BaseModel):
    provider: str = Field(default="openai-codex")
    model: str = Field(default="")


def _unwrap_or_400(result: dict[str, Any]) -> dict[str, Any]:
    if not result.get("ok"):
        raise HTTPException(status_code=400, detail=str(result.get("error") or "Operation failed"))
    return result.get("data") or {}


@router.get("/state")
def api_get_state(refresh_quota: bool = False) -> dict[str, Any]:
    sync_virtual_providers()
    return get_pool_overview(refresh_quota=refresh_quota, force_quota=False)


@router.post("/refresh-quota")
def api_refresh_quota(body: RefreshQuotaBody) -> dict[str, Any]:
    result = _unwrap_or_400(refresh_quotas(entry_id=body.entry_id, force=body.force))
    state = get_pool_overview(refresh_quota=False)
    state["refresh_result"] = result
    return state


@router.post("/oauth/start")
def api_start_oauth(body: StartOAuthBody) -> dict[str, Any]:
    res = OAUTH_MANAGER.start_session(
        flow=body.flow,
        label=body.label,
        target_entry_id=body.target_entry_id or "",
        on_complete=complete_oauth_login,
    )
    if (res.get("data") or {}).get("callback_error"):
        return res["data"]
    return _unwrap_or_400(res)


@router.get("/oauth/{session_id}")
def api_get_oauth_session(session_id: str) -> dict[str, Any]:
    snap = OAUTH_MANAGER.get_session(session_id)
    if snap is None:
        raise HTTPException(status_code=404, detail="OAuth session not found or expired.")
    return snap


@router.delete("/oauth/{session_id}")
def api_cancel_oauth_session(session_id: str) -> dict[str, Any]:
    cancelled = OAUTH_MANAGER.cancel_session(session_id)
    session = OAUTH_MANAGER.get_session(session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="OAuth session not found or expired.")
    return {"cancelled": cancelled or session["status"] == "cancelled", "status": session["status"]}


@router.post("/accounts/import-json")
def api_import_json(body: ImportJsonBody) -> dict[str, Any]:
    import_info = _unwrap_or_400(
        import_accounts_from_json(
            body.payload,
            label=body.label,
            target_entry_id=body.target_entry_id or "",
        )
    )
    state = get_pool_overview(refresh_quota=False)
    state["import_result"] = import_info
    return state


@router.post("/accounts/{entry_id}/promote")
def api_promote_account(entry_id: str, body: MovePriorityBody | None = None) -> dict[str, Any]:
    target_prio = body.priority if body is not None else 0
    _unwrap_or_400(promote_account(AccountId(entry_id), target_prio, origin=body.origin if body else None))
    return get_pool_overview(refresh_quota=False)


@router.post("/ping-preview")
def api_ping_preview(body: PreviewBody) -> dict[str, Any]:
    return _unwrap_or_400(_ping.preview(body.entry_id, body.schedule.model_dump()))


@router.post("/ping-pause")
def api_ping_pause(body: PauseBody) -> dict[str, Any]:
    _unwrap_or_400(_ping.pause(body.paused))
    return get_pool_overview()


@router.get("/accounts/{entry_id}/ping-models")
def api_ping_models(entry_id: str) -> dict[str, Any]:
    return _unwrap_or_400(_ping.catalog(entry_id))


@router.post("/accounts/{entry_id}/auto-ping")
def api_configure_ping(entry_id: str, body: PingBody) -> dict[str, Any]:
    result = _ping.configure(entry_id, **body.model_dump())
    if result.get("error") == "ping_changed":
        raise HTTPException(status_code=409, detail="ping_changed")
    _unwrap_or_400(result)
    return get_pool_overview()


@router.post("/accounts/{entry_id}/park")
def api_park_account(entry_id: str) -> dict[str, Any]:
    _unwrap_or_400(park_account(AccountId(entry_id)))
    return get_pool_overview(refresh_quota=False)


@router.post("/accounts/{entry_id}/unpark")
def api_unpark_account(entry_id: str) -> dict[str, Any]:
    _unwrap_or_400(unpark_account(AccountId(entry_id)))
    return get_pool_overview(refresh_quota=False)


@router.post("/accounts/{entry_id}/reset")
def api_reset_account(entry_id: str, body: ResetBody | None = None) -> dict[str, Any]:
    _unwrap_or_400(reset_account_cooldown(AccountId(entry_id), model=body.model if body else None))
    return get_pool_overview(refresh_quota=False)


@router.post("/accounts/{entry_id}/redeem-reset")
def api_redeem_account_reset(entry_id: str, body: RedeemResetBody | None = None) -> dict[str, Any]:
    force = bool(body.force) if body is not None else False
    redeem_info = _unwrap_or_400(redeem_account_reset(AccountId(entry_id), force=force))
    state = get_pool_overview(refresh_quota=False)
    state["redeem_result"] = redeem_info
    return state


@router.post("/accounts/{entry_id}/label")
def api_rename_account(entry_id: str, body: RenameLabelBody) -> dict[str, Any]:
    _unwrap_or_400(rename_account(AccountId(entry_id), body.label))
    return get_pool_overview(refresh_quota=False)


@router.delete("/accounts/{entry_id}")
def api_remove_account(entry_id: str) -> dict[str, Any]:
    _unwrap_or_400(remove_account(AccountId(entry_id)))
    return get_pool_overview(refresh_quota=False)


@router.post("/strategy")
def api_set_strategy(body: StrategyBody) -> dict[str, Any]:
    _unwrap_or_400(set_pool_strategy(body.strategy))
    return get_pool_overview(refresh_quota=False)


@router.post("/balance")
def api_balance_pool() -> dict[str, Any]:
    balance_info = _unwrap_or_400(balance_least_used(refresh_if_stale=True))
    state = get_pool_overview(refresh_quota=False)
    state["balance_result"] = balance_info
    return state


@router.post("/settings")
def api_update_settings(body: SettingsBody) -> dict[str, Any]:
    updates = {k: v for k, v in body.model_dump().items() if v is not None}
    _unwrap_or_400(update_plugin_settings(updates))
    return get_pool_overview(refresh_quota=False)


@router.post("/activate-model")
def api_activate_model(body: ActivateModelBody | None = None) -> dict[str, Any]:
    target_provider = body.provider if body is not None else "openai-codex"
    target_model = body.model if body is not None else ""
    active_info = _unwrap_or_400(activate_chat_model(provider=target_provider, model=target_model))
    state = get_pool_overview(refresh_quota=False)
    state["activate_result"] = active_info
    return state
