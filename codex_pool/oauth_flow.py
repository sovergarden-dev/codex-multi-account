"""Non-blocking Device Code and Browser PKCE OAuth flows appending directly to the Codex credential pool."""

from __future__ import annotations

import base64
import errno
import hashlib
import hmac
import json
import logging
import os
import secrets
import threading
import time
import uuid
from contextvars import copy_context
from pathlib import Path
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Any, Callable
from urllib.parse import parse_qs, urlencode, urlsplit

import httpx
from hermes_constants import get_hermes_home
from agent.credential_pool import (
    AUTH_TYPE_OAUTH,
    STATUS_DEAD,
    STATUS_EXHAUSTED,
    STATUS_OK,
    PooledCredential,
    load_pool,
)

from . import CODEX_DEFAULT_BASE_URL, CODEX_PROVIDER_ID, SHARED_RUNTIME
from .availability import locked_pool, save_pool_changes
from .jwt_meta import (
    extract_account_identity,
    normalize_nfc,
    resolve_display_label,
    suggest_account_label,
    truncate_codepoints,
)
from .service import is_entry_parked, load_plugin_state

logger = logging.getLogger(__name__)

OPENAI_AUTH_ISSUER = "https://auth.openai.com"
CODEX_OAUTH_CLIENT_ID = "app_EMoamEEZ73f0CkXaXp7hrann"
CODEX_OAUTH_TOKEN_URL = f"{OPENAI_AUTH_ISSUER}/oauth/token"
CODEX_OAUTH_AUTHORIZE_URL = f"{OPENAI_AUTH_ISSUER}/oauth/authorize"
CODEX_DEVICE_USERCODE_URL = f"{OPENAI_AUTH_ISSUER}/api/accounts/deviceauth/usercode"
CODEX_DEVICE_POLL_URL = f"{OPENAI_AUTH_ISSUER}/api/accounts/deviceauth/token"
CODEX_DEVICE_VERIFY_URL = f"{OPENAI_AUTH_ISSUER}/codex/device"
CODEX_BROWSER_SCOPE = "openid profile email offline_access"
CODEX_LOOPBACK_HOST = "127.0.0.1"
CODEX_LOOPBACK_PORT = 1455
CODEX_LOOPBACK_PATH = "/auth/callback"
SESSION_TTL_SECONDS = 900.0
BROWSER_TIMEOUT_SECONDS = 300.0


def _utc_now_iso() -> str:
    return datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _pkce_pair() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(48)
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    challenge = base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")
    return verifier, challenge


@dataclass
class OAuthLoginSession:
    session_id: str
    flow: str
    requested_flow: str
    label: str = ""
    target_entry_id: str = ""
    status: str = "pending"
    outcome: str = ""
    message: str = ""
    error: str = ""
    user_code: str = ""
    verification_url: str = ""
    authorize_url: str = field(default="", repr=False)
    callback_error: dict[str, Any] | None = None
    browser_state: str = field(default="", repr=False)
    callback_code: str = field(default="", repr=False)
    callback_ready: threading.Event = field(default_factory=threading.Event, repr=False)
    account_id: str = ""
    account_label: str = ""
    account_email: str = ""
    account_plan: str = ""
    created_at: float = field(default_factory=time.time)
    updated_at: float = field(default_factory=time.time)
    expires_at: float = field(default_factory=lambda: time.time() + SESSION_TTL_SECONDS)
    cancel_event: threading.Event = field(default_factory=threading.Event, repr=False)
    done_event: threading.Event = field(default_factory=threading.Event, repr=False)
    loopback_server: HTTPServer | None = field(default=None, repr=False)
    home: Path = field(default_factory=get_hermes_home, repr=False)
    commit_lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def to_public_dict(self) -> dict[str, Any]:
        """Return the sign-in details to the initiating profile."""
        return {
            "session_id": self.session_id,
            "flow": self.flow,
            "requested_flow": self.requested_flow,
            "label": self.label,
            "target_entry_id": self.target_entry_id or None,
            "status": self.status,
            "outcome": self.outcome or None,
            "message": self.message,
            "error": self.error or None,
            "user_code": self.user_code or None,
            "verification_url": self.verification_url or None,
            "authorize_url": (self.authorize_url or None) if self.status == "pending" else None,
            "manual_callback": self.flow == "browser" and self.status == "pending" and not self.callback_ready.is_set(),
            "port_busy_fallback": False,
            "callback_error": self.callback_error,
            "account": {
                "id": self.account_id,
                "label": self.account_label,
                "email": self.account_email,
                "plan": self.account_plan,
            } if self.account_id else None,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "expires_in": max(0, int(self.expires_at - time.time())),
        }


@locked_pool()
def commit_oauth_tokens(
    *,
    access_token: str,
    refresh_token: str,
    source_flow: str,
    explicit_label: str = "",
    target_entry_id: str = "",
) -> dict[str, Any]:
    """Persist fresh Codex OAuth tokens into `credential_pool['openai-codex']` without touching singleton state."""
    clean_access = access_token.strip() if isinstance(access_token, str) else ""
    clean_refresh = refresh_token.strip() if isinstance(refresh_token, str) else ""
    if not clean_access:
        return {"ok": False, "error": "OpenAI token response did not include an access_token."}
    if not clean_refresh:
        return {"ok": False, "error": "OpenAI token response did not include a refresh_token."}

    identity = extract_account_identity(clean_access)
    pool = load_pool(CODEX_PROVIDER_ID)
    entries = pool.entries()
    state = load_plugin_state()
    overrides = state.get("label_overrides") or {}
    existing_labels = [
        resolve_display_label(e.label, overrides.get(e.id), extract_account_identity(e.access_token), idx)
        for idx, e in enumerate(entries, start=1)
    ]
    now_iso = _utc_now_iso()

    if target_entry_id:
        target = next((e for e in entries if e.id == target_entry_id), None)
        if target is None:
            return {"ok": False, "error": f"Account '{target_entry_id}' was not found in the Codex pool."}
        if target.source == "device_code":
            return {
                "ok": False,
                "error": "The primary 'device_code' slot is managed by Settings > Providers > Accounts. Re-authenticate there, or add this login as a separate pool account.",
            }
        previous = extract_account_identity(target.access_token)
        if not previous.chatgpt_account_id or not previous.subject or previous.principal_key != identity.principal_key:
            return {"ok": False, "error": "Sign in to the same account and workspace, or add the new account separately."}
        if is_entry_parked(target):
            return {"ok": False, "error": "Unpark this account before reconnecting."}
        matching = target
    else:
        matching = next(
            (e for e in entries if identity.principal_key and extract_account_identity(e.access_token).principal_key == identity.principal_key),
            None,
        )
    if matching is not None:
        display_label = resolve_display_label(matching.label, overrides.get(matching.id), identity, fallback_index=1)
        may_reconnect = (
            matching.source.startswith("manual:") and matching.last_status in {STATUS_DEAD, STATUS_EXHAUSTED}
            and not is_entry_parked(matching, set(state["parked_ids"]))
        )
        if not target_entry_id and not may_reconnect:
            return {
                "ok": True,
                "data": {
                    "outcome": "already_exists", "id": matching.id, "label": display_label,
                    "email": identity.email, "plan": identity.plan_display,
                    "message": f"Account {identity.email or display_label} is already in the pool as '{display_label}'.",
                },
            }
        updated = replace(
            matching, label=truncate_codepoints(explicit_label, 40) or display_label,
            access_token=clean_access, refresh_token=clean_refresh, last_refresh=now_iso,
            last_status=STATUS_OK, last_status_at=None, last_error_code=None, last_error_reason=None,
            last_error_message=None, last_error_reset_at=None, model_cooldowns=None, model_cooldown_kinds=None,
            status_cleared_at=time.time(), extra={k: v for k, v in matching.extra.items() if k != "failure_reason"},
        )
        if matching.id not in save_pool_changes(entries, [updated], clear_ids=[matching.id]):
            return {"ok": False, "error": "The account was removed during sign-in."}
        return {
            "ok": True,
            "data": {
                "outcome": "reauthenticated", "id": updated.id, "label": updated.label,
                "email": identity.email, "plan": identity.plan_display,
                "message": f"Re-authenticated '{updated.label}'.",
            },
        }

    chosen_label = suggest_account_label(identity, existing_labels, explicit_label=explicit_label)
    source_tag = {
        "browser": "loopback_pkce",
        "json_import": "json_import",
    }.get(source_flow, "device_code")
    new_entry = PooledCredential(
        provider=CODEX_PROVIDER_ID,
        id=uuid.uuid4().hex[:8],
        label=chosen_label,
        auth_type=AUTH_TYPE_OAUTH,
        priority=len(entries),
        source=f"manual:{source_tag}",
        access_token=clean_access,
        refresh_token=clean_refresh,
        last_status=STATUS_OK,
        base_url=CODEX_DEFAULT_BASE_URL,
        last_refresh=now_iso,
    )
    saved = pool.add_entry(new_entry)
    return {
        "ok": True,
        "data": {
            "outcome": "added",
            "id": saved.id,
            "label": saved.label,
            "email": identity.email,
            "plan": identity.plan_display,
            "message": f"Added ChatGPT account '{saved.label}' to the Codex pool.",
        },
    }


def _request_device_code(
    http_client: httpx.Client,
    backoff_event: threading.Event | None = None,
) -> dict[str, Any]:
    waiter = backoff_event or threading.Event()
    for attempt in range(1, 4):
        resp = http_client.post(
            CODEX_DEVICE_USERCODE_URL,
            json={"client_id": CODEX_OAUTH_CLIENT_ID},
            headers={"Content-Type": "application/json", "Accept": "application/json"},
        )
        if resp.status_code != 429:
            break
        if attempt < 3 and waiter.wait(timeout=2 ** attempt):
            return {"ok": False, "error": "Sign-in cancelled."}
    if resp.status_code == 429:
        return {"ok": False, "error": "OpenAI temporarily rate-limited login requests (HTTP 429). Wait a minute and try again."}
    if resp.status_code != 200:
        return {"ok": False, "error": f"OpenAI device-code request failed with HTTP {resp.status_code}."}
    data = resp.json() if resp.content else {}
    user_code = str(data.get("user_code") or "").strip()
    device_auth_id = str(data.get("device_auth_id") or "").strip()
    if not user_code or not device_auth_id:
        return {"ok": False, "error": "OpenAI device-code response missed user_code or device_auth_id."}
    try:
        interval = max(3, int(data.get("interval", 5)))
    except (TypeError, ValueError):
        interval = 5
    return {
        "ok": True,
        "data": {
            "user_code": user_code,
            "device_auth_id": device_auth_id,
            "interval": interval,
        },
    }


def _exchange_code_for_tokens(
    http_client: httpx.Client,
    *,
    code: str,
    redirect_uri: str,
    code_verifier: str,
) -> dict[str, Any]:
    resp = http_client.post(
        CODEX_OAUTH_TOKEN_URL,
        data={
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": redirect_uri,
            "client_id": CODEX_OAUTH_CLIENT_ID,
            "code_verifier": code_verifier,
        },
        headers={"Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json"},
    )
    if resp.status_code == 429:
        return {"ok": False, "error": "OpenAI rate-limited token exchange (HTTP 429). Wait a minute and retry."}
    if resp.status_code != 200:
        return {"ok": False, "error": f"Token exchange failed with HTTP {resp.status_code}."}
    payload = resp.json() if resp.content else {}
    access_token = str(payload.get("access_token") or "").strip()
    refresh_token = str(payload.get("refresh_token") or "").strip()
    if not access_token:
        return {"ok": False, "error": "Token exchange succeeded without returning an access_token."}
    return {"ok": True, "data": {"access_token": access_token, "refresh_token": refresh_token}}


class _CallbackServer(HTTPServer):
    # Windows can report a listener collision as access denied when SO_REUSEADDR is enabled.
    allow_reuse_address = os.name != "nt"
    allow_reuse_port = False


def _bind_loopback_server(accept: Callable[[str], str]) -> HTTPServer:
    class _CallbackHandler(BaseHTTPRequestHandler):
        # A speculative browser connection must not block a callback pasted from another machine.
        timeout = 1.0

        def log_message(self, format: str, *args: Any) -> None:
            return

        def do_GET(self) -> None:
            if self.path.partition("?")[0] != CODEX_LOOPBACK_PATH:
                self.send_response(404)
                self.end_headers()
                return
            outcome = accept(f"http://{self.headers.get('Host', '')}{self.path}")
            ok = outcome == "accepted"
            title = "Sign-in received" if ok else "Sign-in not completed"
            detail = "Return to Hermes to check the result." if ok else "Check the sign-in window in Hermes."
            body = (
                "<!doctype html><html><head><meta charset='utf-8'>"
                f"<title>{title}</title>"
                "<style>body{font-family:system-ui,sans-serif;background:#111;color:#eee;display:grid;place-items:center;height:100vh;margin:0}"
                ".card{max-width:420px;padding:28px;border:1px solid #333;border-radius:12px;text-align:center}h1{font-size:18px;margin:0 0 8px}p{color:#aaa;margin:0;font-size:14px}</style>"
                f"</head><body><div class='card'><h1>{title}</h1><p>{detail}</p></div></body></html>"
            ).encode("utf-8")
            self.send_response(200 if ok else 400)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Referrer-Policy", "no-referrer")
            self.end_headers()
            try:
                self.wfile.write(body)
            except OSError:
                pass

    server = _CallbackServer((CODEX_LOOPBACK_HOST, CODEX_LOOPBACK_PORT), _CallbackHandler)
    server.timeout = 0.5
    return server


def _callback_failure(exc: OSError) -> tuple[dict[str, Any], str]:
    code = getattr(exc, "winerror", None) or exc.errno
    if code in (errno.EADDRINUSE, 10048):
        reason = "address_in_use"
        explanation = f"Port {CODEX_LOOPBACK_PORT} is already in use. Close the other sign-in window and retry."
    elif code in (errno.EACCES, errno.EPERM, 10013):
        reason = "access_denied"
        explanation = f"The operating system denied access to port {CODEX_LOOPBACK_PORT}. Check local port reservations."
    else:
        reason = "unavailable"
        explanation = f"The browser callback on port {CODEX_LOOPBACK_PORT} is unavailable. Retry browser sign-in."
    details = {"reason": reason, "code": code, "port": CODEX_LOOPBACK_PORT}
    return details, f"{explanation} (OS error {code})" if code is not None else explanation


class OAuthSessionManager:
    """Thread-safe coordinator for active Device Code and Browser PKCE sign-in sessions."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._sessions: dict[tuple[Path, str], OAuthLoginSession] = {}
        self._start_lock = threading.Lock()

    def _prune_unlocked(self) -> None:
        now = time.time()
        expired_ids = [
            sid
            for sid, sess in self._sessions.items()
            if sess.status != "pending" and (now - sess.updated_at) > SESSION_TTL_SECONDS
        ]
        for sid in expired_ids:
            self._sessions.pop(sid, None)

    def get_session(self, session_id: str) -> dict[str, Any] | None:
        with self._lock:
            self._prune_unlocked()
            sess = self._sessions.get((get_hermes_home(), session_id))
            return sess.to_public_dict() if sess is not None else None

    def wait_for_session(self, session_id: str, timeout: float = 1.0) -> dict[str, Any] | None:
        with self._lock:
            sess = self._sessions.get((get_hermes_home(), session_id))
        if sess is None:
            return None
        sess.done_event.wait(timeout=max(0.05, float(timeout)))
        return self.get_session(session_id)

    def active_sessions(self) -> list[dict[str, Any]]:
        with self._lock:
            self._prune_unlocked()
            home = get_hermes_home()
            return [s.to_public_dict() for s in self._sessions.values() if s.home == home and s.status == "pending"]

    def submit_browser_callback(self, session_id: str, callback_url: str) -> str:
        """Let the listener and a manual submission compete for the same pending PKCE exchange."""
        with self._lock:
            session = self._sessions.get((get_hermes_home(), session_id))
            if session is None or session.flow != "browser":
                return "session_missing"
            if (session.status != "pending" or session.cancel_event.is_set() or session.callback_ready.is_set()
                    or time.time() >= session.expires_at or not session.browser_state):
                return "session_closed"
            url = callback_url.strip()
            if len(url) > 8192 or not url.isascii() or "#" in url or any(ord(ch) <= 32 or ord(ch) == 127 for ch in url):
                return "invalid_callback"
            hosts = (
                f"localhost:{CODEX_LOOPBACK_PORT}",
                f"{CODEX_LOOPBACK_HOST}:{CODEX_LOOPBACK_PORT}",
                f"[::1]:{CODEX_LOOPBACK_PORT}",
            )
            if any(url.lower().startswith(f"{host}/") for host in hosts):
                url = f"http://{url}"
            try:
                parsed = urlsplit(url)
                params = parse_qs(parsed.query, keep_blank_values=True, errors="strict", max_num_fields=32)
            except ValueError:
                return "invalid_callback"
            if parsed.scheme != "http" or parsed.netloc.lower() not in hosts or parsed.path != CODEX_LOOPBACK_PATH:
                return "invalid_callback"
            states = params.get("state", [])
            if len(states) != 1 or not states[0].isascii() or not hmac.compare_digest(states[0], session.browser_state):
                return "callback_mismatch"
            codes = params.get("code", [])
            if "error" in params:
                if codes or len(params["error"]) != 1 or not params["error"][0]:
                    return "invalid_callback"
                outcome = "declined"
            else:
                if len(codes) != 1 or not codes[0].isascii() or not codes[0].isprintable() or " " in codes[0] or not codes[0]:
                    return "invalid_callback"
                session.callback_code = codes[0]
                outcome = "accepted"
            session.authorize_url = ""
            session.browser_state = ""
            session.callback_ready.set()
            return outcome

    def cancel_session(self, session_id: str) -> bool:
        with self._lock:
            sess = self._sessions.get((get_hermes_home(), session_id))
        if sess is None:
            return False
        with sess.commit_lock, self._lock:
            if sess.status != "pending":
                return False
            sess.cancel_event.set()
            sess.status = "cancelled"
            sess.authorize_url = sess.browser_state = sess.callback_code = ""
            sess.message = "Sign-in cancelled."
            sess.updated_at = time.time()
            sess.done_event.set()
            server = sess.loopback_server
            sess.loopback_server = None
        if server is not None:
            try:
                server.server_close()
            except Exception:
                pass
        return True

    def cancel_all(self) -> None:
        with self._lock:
            home = get_hermes_home()
            ids = [sid for owner, sid in self._sessions if owner == home]
        for sid in ids:
            self.cancel_session(sid)

    def start_session(
        self,
        *,
        flow: str = "device_code",
        label: str = "",
        target_entry_id: str = "",
        on_complete: Callable[[dict[str, Any]], None] | None = None,
    ) -> dict[str, Any]:
        requested_flow = flow.strip().lower() if isinstance(flow, str) else "device_code"
        if requested_flow not in {"device_code", "browser"}:
            requested_flow = "device_code"

        clean_label = truncate_codepoints(normalize_nfc(label), 40)
        clean_target = str(target_entry_id or "").strip()

        with self._start_lock:
            self.cancel_all()
            session = OAuthLoginSession(
                session_id=uuid.uuid4().hex, flow=requested_flow, requested_flow=requested_flow,
                label=clean_label, target_entry_id=clean_target,
            )
            with self._lock:
                self._prune_unlocked()
                self._sessions[(session.home, session.session_id)] = session
            if requested_flow == "browser":
                try:
                    server = _bind_loopback_server(lambda url: self.submit_browser_callback(session.session_id, url))
                except OSError as exc:
                    details, message = _callback_failure(exc)
                    with self._lock:
                        if session.cancel_event.is_set():
                            return {"ok": False, "error": "Sign-in cancelled."}
                        session.callback_error = details
                        self._mark_error(session, message)
                        return {"ok": False, "error": message, "data": session.to_public_dict()}
                return self._launch_browser_session(session, server, on_complete)
        return self._launch_device_session(session, on_complete)

    def _launch_worker(self, session, name, target, *args):
        with self._lock:
            if session.cancel_event.is_set():
                if session.loopback_server is not None:
                    session.loopback_server.server_close()
                    session.loopback_server = None
                return {"ok": False, "error": "Sign-in cancelled."}
            worker = threading.Thread(
                target=copy_context().run, args=(target, session, *args),
                name=f"codex-pool-{name}-{session.session_id}", daemon=True,
            )
            try:
                worker.start()
            except RuntimeError:
                if session.loopback_server is not None:
                    session.loopback_server.server_close()
                    session.loopback_server = None
                self._mark_error(session, "Could not start sign-in.")
                return {"ok": False, "error": session.error}
            return {"ok": True, "data": session.to_public_dict()}

    def _launch_device_session(self, session, on_complete):
        try:
            with httpx.Client(timeout=15.0) as client:
                code_res = _request_device_code(client)
        except Exception:
            code_res = {"ok": False, "error": "Could not reach OpenAI authentication service."}
        if not code_res["ok"]:
            self._mark_error(session, code_res["error"])
            return code_res

        device_info = code_res["data"]
        with self._lock:
            session.message = "Enter the verification code on OpenAI's device page to connect your ChatGPT account."
            session.user_code = device_info["user_code"]
            session.verification_url = CODEX_DEVICE_VERIFY_URL
            session.expires_at = time.time() + SESSION_TTL_SECONDS
        return self._launch_worker(
            session, "device", self._poll_device_worker, device_info["device_auth_id"], device_info["interval"], on_complete,
        )

    def _launch_browser_session(self, session, server, on_complete):
        verifier, challenge = _pkce_pair()
        oauth_state = secrets.token_urlsafe(32)
        redirect_uri = f"http://localhost:{CODEX_LOOPBACK_PORT}{CODEX_LOOPBACK_PATH}"
        authorize_url = f"{CODEX_OAUTH_AUTHORIZE_URL}?" + urlencode({
            "response_type": "code",
            "client_id": CODEX_OAUTH_CLIENT_ID,
            "redirect_uri": redirect_uri,
            "scope": CODEX_BROWSER_SCOPE,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "id_token_add_organizations": "true",
            "state": oauth_state,
        })
        with self._lock:
            session.message = "Complete sign-in in your browser (tip: open the link in an Incognito window for a second account)."
            session.authorize_url = authorize_url
            session.browser_state = oauth_state
            session.loopback_server = server
            session.expires_at = time.time() + BROWSER_TIMEOUT_SECONDS
        return self._launch_worker(
            session, "pkce", self._serve_browser_worker, server, redirect_uri, verifier, on_complete,
        )

    def _finalize_tokens(
        self,
        session: OAuthLoginSession,
        access_token: str,
        refresh_token: str,
        on_complete: Callable[[dict[str, Any]], None] | None,
    ) -> None:
        with session.commit_lock:
            if session.status != "pending" or session.cancel_event.is_set():
                return
            browser_accepted = session.flow == "browser" and session.callback_ready.is_set()
            if session.home != get_hermes_home() or (not browser_accepted and time.time() >= session.expires_at):
                self._mark_error(session, "Sign-in expired or the active profile changed.")
                return
            committed = commit_oauth_tokens(
                access_token=access_token, refresh_token=refresh_token, source_flow=session.flow,
                explicit_label=session.label, target_entry_id=session.target_entry_id,
            )
            if not committed["ok"]:
                self._mark_error(session, committed["error"])
                return
            info = committed["data"]
            with self._lock:
                session.updated_at = time.time()
                session.outcome = info["outcome"]
                session.status = "already_exists" if info["outcome"] == "already_exists" else "approved"
                session.account_id = info["id"]
                session.account_label = info["label"]
                session.account_email = info.get("email") or ""
                session.account_plan = info.get("plan") or ""
                session.message = info["message"]
                session.user_code = ""
                session.authorize_url = ""
                session.done_event.set()
        if on_complete is not None:
            try:
                on_complete(info)
            except Exception:
                logger.debug("OAuth on_complete callback failed", exc_info=True)

    def _poll_device_worker(
        self,
        session: OAuthLoginSession,
        device_auth_id: str,
        interval: int,
        on_complete: Callable[[dict[str, Any]], None] | None,
    ) -> None:
        blips = 0
        try:
            with httpx.Client(timeout=15.0) as client:
                while not session.cancel_event.is_set() and time.time() < session.expires_at:
                    if session.cancel_event.wait(timeout=max(2, interval)):
                        return
                    try:
                        poll_resp = client.post(
                            CODEX_DEVICE_POLL_URL,
                            json={"device_auth_id": device_auth_id, "user_code": session.user_code},
                            headers={"Content-Type": "application/json", "Accept": "application/json"},
                        )
                    except Exception as exc:
                        blips += 1
                        if blips >= 6:
                            self._mark_error(session, f"Network error while waiting for OpenAI verification: {exc}")
                            return
                        continue
                    blips = 0
                    if poll_resp.status_code in {403, 404}:
                        continue
                    if poll_resp.status_code != 200:
                        self._mark_error(session, f"Device verification failed with HTTP {poll_resp.status_code}.")
                        return
                    code_data = poll_resp.json() if poll_resp.content else {}
                    auth_code = str(code_data.get("authorization_code") or "").strip()
                    verifier = str(code_data.get("code_verifier") or "").strip()
                    if not auth_code or not verifier:
                        self._mark_error(session, "OpenAI device verification returned an incomplete authorization payload.")
                        return
                    exchanged = _exchange_code_for_tokens(
                        client,
                        code=auth_code,
                        redirect_uri=f"{OPENAI_AUTH_ISSUER}/deviceauth/callback",
                        code_verifier=verifier,
                    )
                    if not exchanged["ok"]:
                        self._mark_error(session, exchanged["error"])
                        return
                    self._finalize_tokens(
                        session,
                        exchanged["data"]["access_token"],
                        exchanged["data"]["refresh_token"],
                        on_complete,
                    )
                    return

            with self._lock:
                if session.status == "pending":
                    session.status = "expired"
                    session.message = "Device verification code expired after 15 minutes."
                    session.updated_at = time.time()
                    session.done_event.set()
        except Exception as exc:
            self._mark_error(session, f"Unexpected sign-in error: {exc}")

    def _serve_browser_worker(
        self,
        session: OAuthLoginSession,
        server: HTTPServer,
        redirect_uri: str,
        code_verifier: str,
        on_complete: Callable[[dict[str, Any]], None] | None,
    ) -> None:
        server_closed = False

        def close_server() -> None:
            nonlocal server_closed
            if server_closed:
                return
            server_closed = True
            with self._lock:
                if session.loopback_server is server:
                    session.loopback_server = None
            try:
                server.server_close()
            except Exception:
                pass

        try:
            try:
                while not session.cancel_event.is_set() and not session.callback_ready.is_set() and time.time() < session.expires_at:
                    server.handle_request()
            finally:
                close_server()
            with self._lock:
                if session.cancel_event.is_set():
                    return
                if not session.callback_ready.is_set():
                    session.status = "expired"
                    session.message = "Browser sign-in timed out after 5 minutes."
                    session.updated_at = time.time()
                    session.done_event.set()
                    return
                code, session.callback_code = session.callback_code, ""
            if not code:
                self._mark_error(session, "OpenAI authorization was declined.")
                return
            with httpx.Client(timeout=15.0) as client:
                exchanged = _exchange_code_for_tokens(
                    client,
                    code=code,
                    redirect_uri=redirect_uri,
                    code_verifier=code_verifier,
                )
            if not exchanged["ok"]:
                self._mark_error(session, exchanged["error"])
                return
            self._finalize_tokens(
                session,
                exchanged["data"]["access_token"],
                exchanged["data"]["refresh_token"],
                on_complete,
            )
        except OSError as exc:
            if session.cancel_event.is_set():
                return
            logger.warning("Browser sign-in failed (%s)", type(exc).__name__)
            self._mark_error(session, "Browser sign-in failed. Start a new sign-in and try again.")
        except Exception as exc:
            logger.warning("Browser sign-in failed (%s)", type(exc).__name__)
            self._mark_error(session, "Browser sign-in failed. Start a new sign-in and try again.")
        finally:
            with self._lock:
                session.authorize_url = session.browser_state = session.callback_code = ""
            close_server()

    def _mark_error(self, session: OAuthLoginSession, error_msg: str) -> None:
        with self._lock:
            if session.cancel_event.is_set():
                return
            session.status = "error"
            session.error = error_msg
            session.message = error_msg
            session.updated_at = time.time()
            session.done_event.set()


_CODEX_IMPORT_PROVIDER_ALIASES = frozenset({"", "codex", "openai-codex", "openai_codex", "chatgpt"})
_JSON_CONTAINER_KEYS = ("accounts", "providerConnections", "connections", "credentials", "entries", "items")


def _is_encrypted_vault_object(obj: Any) -> bool:
    return isinstance(obj, dict) and "ciphertext" in obj and not any(
        k in obj for k in ("access_token", "accessToken", "tokens", "data")
    )


def _extract_single_token_record(
    item: Any,
    *,
    default_label: str = "",
) -> tuple[dict[str, str] | None, str | None, bool]:
    if isinstance(item, str):
        try:
            item = json.loads(item)
        except json.JSONDecodeError:
            return None, "Expected a JSON object containing OAuth tokens.", False
    if not isinstance(item, dict):
        return None, "Expected a JSON object containing OAuth tokens.", False

    prov = str(item.get("provider") or item.get("provider_id") or "").strip().lower()
    if prov and prov not in _CODEX_IMPORT_PROVIDER_ALIASES:
        return None, None, True

    if _is_encrypted_vault_object(item):
        return (
            None,
            "Encrypted vault JSON (ciphertext) cannot be imported directly; export plaintext OAuth JSON instead.",
            False,
        )

    nested_tokens = item.get("tokens") if isinstance(item.get("tokens"), dict) else None
    nested_data = item.get("data")
    if isinstance(nested_data, str):
        try:
            nested_data = json.loads(nested_data)
        except json.JSONDecodeError:
            nested_data = None
    src = nested_tokens or (nested_data if isinstance(nested_data, dict) else None) or item

    access_token = src.get("access_token", src.get("accessToken"))
    refresh_token = src.get("refresh_token", src.get("refreshToken"))
    if not all(isinstance(value, str) and value.strip() for value in (access_token, refresh_token)):
        return None, "JSON entry is missing a non-empty access_token and refresh_token.", False

    item_email = str(item.get("email") or src.get("email") or "").strip()
    raw_label = str(
        item.get("label")
        or item.get("name")
        or src.get("label")
        or src.get("name")
        or default_label
        or ""
    ).strip()
    if raw_label and item_email and raw_label.lower() == item_email.lower():
        raw_label = ""
    return {
        "access_token": access_token,
        "refresh_token": refresh_token,
        "label": truncate_codepoints(normalize_nfc(raw_label), 40),
    }, None, False


def _iter_json_records(node: Any, depth: int = 0) -> list[Any]:
    if depth > 2:
        return []
    if isinstance(node, list):
        flat: list[Any] = []
        for elem in node:
            if isinstance(elem, (list, dict)) and _has_container_list(elem):
                flat.extend(_iter_json_records(elem, depth + 1))
            else:
                flat.append(elem)
        return flat
    if isinstance(node, dict):
        for key in _JSON_CONTAINER_KEYS:
            val = node.get(key)
            if isinstance(val, list):
                return _iter_json_records(val, depth + 1)
        if isinstance(node.get("tokens"), list):
            return _iter_json_records(node["tokens"], depth + 1)
        return [node]
    return [node]


def _has_container_list(node: Any) -> bool:
    if isinstance(node, list):
        return True
    if not isinstance(node, dict):
        return False
    return any(isinstance(node.get(k), list) for k in (*_JSON_CONTAINER_KEYS, "tokens"))


def extract_tokens_from_json_payload(
    raw_payload: Any,
    *,
    default_label: str = "",
) -> tuple[list[dict[str, str]], list[str], int]:
    """Parse Codex CLI, 9Router, or multi-account JSON payloads into normalized token records without exposing secrets."""
    parsed = raw_payload
    if isinstance(raw_payload, str):
        text = raw_payload.strip()
        if not text:
            return [], ["JSON payload is empty."], 0
        try:
            parsed = json.loads(text)
        except json.JSONDecodeError:
            return [], ["Invalid JSON syntax."], 0

    candidates = _iter_json_records(parsed)
    records: list[dict[str, str]] = []
    errors: list[str] = []
    skipped = 0
    for item in candidates:
        rec, err, was_skipped = _extract_single_token_record(item, default_label=default_label)
        if was_skipped:
            skipped += 1
        elif err:
            errors.append(err)
        elif rec is not None:
            records.append(rec)
    return records, errors, skipped


def import_oauth_json_payload(
    raw_payload: Any,
    *,
    default_label: str = "",
    target_entry_id: str = "",
) -> dict[str, Any]:
    """Validate and commit 1 or many OAuth accounts from parsed JSON or a JSON string."""
    clean_default = truncate_codepoints(normalize_nfc(default_label), 40)
    clean_target = str(target_entry_id or "").strip()
    records, parse_errors, skipped = extract_tokens_from_json_payload(raw_payload, default_label=clean_default)
    if not records:
        first_err = parse_errors[0] if parse_errors else "No ChatGPT/Codex OAuth accounts (access_token + refresh_token) found in JSON."
        return {"ok": False, "error": first_err}
    if clean_target and (len(records) != 1 or parse_errors or skipped):
        return {"ok": False, "error": "Re-authenticating a specific account requires a JSON payload with exactly 1 account."}

    counts = {"added": 0, "reauthenticated": 0, "already_exists": 0, "failed": len(parse_errors), "skipped": skipped}
    results: list[dict[str, Any]] = [{"outcome": "error", "error": err} for err in parse_errors]
    committed_ids: list[str] = []

    for rec in records:
        explicit_label = clean_default if (len(records) == 1 and clean_default) else rec["label"]
        committed = commit_oauth_tokens(
            access_token=rec["access_token"],
            refresh_token=rec["refresh_token"],
            source_flow="json_import",
            explicit_label=explicit_label,
            target_entry_id=clean_target,
        )
        if not committed.get("ok"):
            if clean_target:
                return committed
            counts["failed"] += 1
            results.append({"outcome": "error", "error": str(committed.get("error") or "Import failed.")})
            continue
        info = committed["data"]
        outcome = str(info.get("outcome") or "added")
        if outcome in counts:
            counts[outcome] += 1
        if outcome in {"added", "reauthenticated"} and info.get("id"):
            committed_ids.append(str(info["id"]))
        results.append({
            "outcome": outcome,
            "id": info.get("id"),
            "label": info.get("label"),
            "email": info.get("email") or "",
            "plan": info.get("plan") or "",
            "message": info.get("message") or "",
        })

    parts = []
    if counts["added"]:
        parts.append(f"added {counts['added']}")
    if counts["reauthenticated"]:
        parts.append(f"re-authenticated {counts['reauthenticated']}")
    if counts["already_exists"]:
        parts.append(f"{counts['already_exists']} already in pool")
    if counts["failed"]:
        parts.append(f"{counts['failed']} failed")
    summary_msg = f"JSON import complete: {', '.join(parts) or 'no changes'}."
    return {
        "ok": True,
        "data": {
            **counts,
            "total": len(records) + len(parse_errors),
            "committed_ids": committed_ids,
            "message": summary_msg,
            "results": results,
        },
    }


if SHARED_RUNTIME.oauth_manager is None:
    SHARED_RUNTIME.oauth_manager = OAuthSessionManager()
OAUTH_MANAGER: OAuthSessionManager = SHARED_RUNTIME.oauth_manager
