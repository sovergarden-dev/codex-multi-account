"""Core pool, OAuth, quota, and virtual-provider modules for codex-multi-account."""

from __future__ import annotations

import sys
import threading
from types import SimpleNamespace

PLUGIN_ID = "codex-multi-account"
PLUGIN_VERSION = "1.6.1"
CODEX_PROVIDER_ID = "openai-codex"
CODEX_DEFAULT_BASE_URL = "https://chatgpt.com/backend-api/codex"

SHARED_RUNTIME = sys.modules.setdefault(
    "_codex_multi_account_shared",
    SimpleNamespace(
        state_lock=threading.RLock(),
        sync_lock=threading.RLock(),
        catalog_cache={},
        oauth_manager=None,
    ),
)

vars(SHARED_RUNTIME).setdefault("refreshing", set())
vars(SHARED_RUNTIME).setdefault("workers", set())
vars(SHARED_RUNTIME).setdefault("pending_limits", {})
vars(SHARED_RUNTIME).setdefault("pending_refreshes", {})
vars(SHARED_RUNTIME).setdefault("refresh_owner", None)
vars(SHARED_RUNTIME).setdefault("active_seats", {})
vars(SHARED_RUNTIME).setdefault("ping_workers", {})
