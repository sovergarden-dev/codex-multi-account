"""UTF-8 safe OpenAI JWT metadata extraction and deterministic seat slug helpers."""

from __future__ import annotations

import base64
from importlib.metadata import PackageNotFoundError, version as pkg_version
import json
import re
import time
import unicodedata
from dataclasses import dataclass
from typing import Any, Iterable
from urllib.parse import urlparse

_SLUG_CLEAN_RE = re.compile(r"[^a-z0-9]+")
_RESERVED_PROVIDER_NAMES = frozenset({
    "openai-codex",
    "openai",
    "codex",
    "codex-pool",
    "codex-multi-account",
    "custom",
    "auto",
    "moa",
    "nous",
    "openrouter",
    "anthropic",
})
GENERIC_AUTH_LABELS = frozenset({
    "device_code",
    "device-code",
    "loopback_pkce",
    "loopback-pkce",
    "json_import",
    "json-import",
    "oauth",
    "chatgpt",
    "codex",
    "manual:device_code",
    "manual:loopback_pkce",
    "manual:json_import",
})


@dataclass(frozen=True)
class AccountIdentity:
    email: str = ""
    chatgpt_account_id: str = ""
    subject: str = ""
    plan_type: str = ""
    residency: str = ""
    expires_at: float | None = None

    @property
    def principal_key(self) -> str:
        if self.chatgpt_account_id and self.subject:
            return f"{self.chatgpt_account_id}:{self.subject}"
        if self.subject:
            return self.subject
        if self.chatgpt_account_id and self.email:
            return f"{self.chatgpt_account_id}:{self.email.lower()}"
        return self.email.lower()

    @property
    def plan_display(self) -> str:
        cleaned = self.plan_type.strip().replace("_", " ").replace("-", " ")
        return cleaned.title() if cleaned else ""

    def is_expiring(self, skew_seconds: int = 120) -> bool:
        if self.expires_at is None:
            return False
        return self.expires_at <= (time.time() + max(0, int(skew_seconds)))


def normalize_nfc(text: Any) -> str:
    if not isinstance(text, str):
        return ""
    return unicodedata.normalize("NFC", text).strip()


def truncate_codepoints(text: str, max_chars: int) -> str:
    chars = list(normalize_nfc(text))
    if len(chars) <= max_chars:
        return "".join(chars)
    return "".join(chars[:max_chars]).rstrip()


def is_generic_auth_label(label: Any) -> bool:
    clean = normalize_nfc(label).lower()
    return not clean or clean in GENERIC_AUTH_LABELS


def resolve_display_label(
    raw_label: Any,
    override_label: Any,
    identity: AccountIdentity,
    fallback_index: int = 1,
) -> str:
    """Resolve human-friendly account label, replacing mechanism names like `device_code` with JWT email prefix."""
    explicit_override = truncate_codepoints(override_label, 40) if isinstance(override_label, str) else ""
    if explicit_override:
        return explicit_override
    clean_raw = truncate_codepoints(raw_label, 40) if isinstance(raw_label, str) else ""
    if clean_raw and not is_generic_auth_label(clean_raw):
        return clean_raw
    if identity.email:
        local_part = identity.email.split("@", 1)[0]
        email_stem = truncate_codepoints(local_part, 28)
        if email_stem and not is_generic_auth_label(email_stem):
            return email_stem
    if identity.chatgpt_account_id:
        return f"acct-{identity.chatgpt_account_id[:8]}"
    if clean_raw:
        return clean_raw
    return f"account-{max(1, int(fallback_index))}"


def decode_jwt_claims(token: Any) -> dict[str, Any]:
    """Decode non-secret JWT payload claims using UTF-8; malformed tokens return {}."""
    if not isinstance(token, str) or token.count(".") != 2:
        return {}
    payload_segment = token.split(".")[1].strip()
    if not payload_segment:
        return {}
    padded = payload_segment + "=" * (-len(payload_segment) % 4)
    try:
        raw_bytes = base64.urlsafe_b64decode(padded.encode("ascii"))
        parsed = json.loads(raw_bytes.decode("utf-8"))
    except Exception:
        return {}
    return parsed if isinstance(parsed, dict) else {}


def extract_account_identity(token: Any) -> AccountIdentity:
    claims = decode_jwt_claims(token)
    if not claims:
        return AccountIdentity()
    auth_block = claims.get("https://api.openai.com/auth")
    auth_dict = auth_block if isinstance(auth_block, dict) else {}
    profile_block = claims.get("https://api.openai.com/profile")
    profile_dict = profile_block if isinstance(profile_block, dict) else {}

    email = normalize_nfc(profile_dict.get("email") or claims.get("email") or "")
    account_id = normalize_nfc(auth_dict.get("chatgpt_account_id") or "")
    subject = normalize_nfc(auth_dict.get("chatgpt_user_id") or claims.get("sub") or "")
    plan_type = normalize_nfc(auth_dict.get("chatgpt_plan_type") or "")
    residency = normalize_nfc(
        auth_dict.get("chatgpt_data_residency") or auth_dict.get("chatgpt_compute_residency") or ""
    )
    raw_exp = claims.get("exp")
    expires_at = float(raw_exp) if isinstance(raw_exp, (int, float)) else None
    return AccountIdentity(
        email=email,
        chatgpt_account_id=account_id,
        subject=subject,
        plan_type=plan_type,
        residency=residency,
        expires_at=expires_at,
    )


def _hermes_codex_user_agent() -> str:
    try:
        from hermes_cli.version_info import hermes_user_agent

        ua = str(hermes_user_agent("HermesAgent") or "").strip()
        if ua and not ua.endswith("/unknown"):
            return ua
    except Exception:
        pass
    try:
        raw = pkg_version("hermes-agent")
        base = raw.split("+", 1)[0].strip() or "0.23.0"
    except PackageNotFoundError:
        base = "0.23.0"
    return f"HermesAgent/{base}"


def _is_official_codex_url(base_url: str) -> bool:
    try:
        parsed = urlparse(base_url)
        path = parsed.path.rstrip("/")
        return (
            parsed.scheme == "https"
            and parsed.hostname == "chatgpt.com"
            and parsed.port in (None, 443)
            and (path == "/backend-api/codex" or path.startswith("/backend-api/codex/"))
        )
    except ValueError:
        return False


def codex_headers_for_token(token: Any, *, base_url: str = "https://chatgpt.com/backend-api/codex") -> dict[str, str]:
    """Build User-Agent, originator, and JWT workspace headers required by the Codex backend."""
    if _is_official_codex_url(base_url):
        headers = {
            "User-Agent": _hermes_codex_user_agent(),
            "originator": "hermes-agent",
        }
    else:
        headers = {
            "User-Agent": "codex_cli_rs/0.0.0 (Hermes Agent)",
            "originator": "codex_cli_rs",
        }
    identity = extract_account_identity(token)
    if identity.chatgpt_account_id:
        headers["ChatGPT-Account-ID"] = identity.chatgpt_account_id
    if identity.residency:
        headers["x-openai-internal-codex-residency"] = identity.residency
    return headers


def suggest_account_label(identity: AccountIdentity, existing_labels: Iterable[str], explicit_label: str = "") -> str:
    taken = {truncate_codepoints(item, 40).casefold() for item in existing_labels if normalize_nfc(item) and not is_generic_auth_label(item)}
    preferred = truncate_codepoints(explicit_label, 40)
    if preferred and preferred.casefold() not in taken:
        return preferred

    base = preferred
    if not base and identity.email:
        local_part = identity.email.split("@", 1)[0]
        base = truncate_codepoints(local_part, 28)
    if not base and identity.chatgpt_account_id:
        base = f"acct-{identity.chatgpt_account_id[:8]}"
    if not base:
        base = "codex-account"

    if base.casefold() not in taken:
        return base
    suffix = 2
    while True:
        ending = f"-{suffix}"
        candidate = truncate_codepoints(base, 40 - len(ending)) + ending
        if candidate.casefold() not in taken:
            return candidate
        suffix += 1


def _ascii_slug_base(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", normalize_nfc(text))
    ascii_only = decomposed.encode("ascii", "ignore").decode("ascii").lower()
    cleaned = _SLUG_CLEAN_RE.sub("-", ascii_only).strip("-")
    return cleaned[:24].strip("-")


def build_seat_provider_id(label: str, entry_id: str, used_ids: set[str]) -> str:
    """Build a collision-free `codex-<seat>` provider slug for a pooled account."""
    stem = _ascii_slug_base(label) or _ascii_slug_base(entry_id[:8]) or "seat"
    candidate = f"codex-{stem}"
    if candidate in _RESERVED_PROVIDER_NAMES or candidate in used_ids:
        short_id = _ascii_slug_base(entry_id[:6]) or "2"
        candidate = f"codex-{stem}-{short_id}"
    counter = 2
    while candidate in _RESERVED_PROVIDER_NAMES or candidate in used_ids:
        candidate = f"codex-{stem}-{counter}"
        counter += 1
    used_ids.add(candidate)
    return candidate


def build_seat_env_var(provider_id: str) -> str:
    upper = re.sub(r"[^A-Z0-9]+", "_", provider_id.upper()).strip("_")
    return f"HERMES_{upper}_TOKEN"
