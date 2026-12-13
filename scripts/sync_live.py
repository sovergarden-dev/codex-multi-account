"""Sync runtime files from this repository into a local Hermes installation and verify SHA-256 parity."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
PLUGIN_ID = "codex-multi-account"

RUNTIME_REL_PATHS: tuple[str, ...] = (
    "plugin.yaml",
    "__init__.py",
    "README.md",
    "CHANGELOG.md",
    "LICENSE",
    "codex_pool/__init__.py",
    "codex_pool/availability.py",
    "codex_pool/commands.py",
    "codex_pool/jwt_meta.py",
    "codex_pool/oauth_flow.py",
    "codex_pool/service.py",
    "codex_pool/virtual_providers.py",
    "dashboard/manifest.json",
    "dashboard/plugin_api.py",
    "desktop/plugin.js",
)


def _default_hermes_home() -> Path:
    env_home = os.environ.get("HERMES_HOME", "").strip()
    if env_home:
        return Path(env_home).expanduser()
    if os.name == "nt":
        local_app = os.environ.get("LOCALAPPDATA", "").strip()
        if local_app:
            return Path(local_app) / "hermes"
    return Path.home() / ".hermes"


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def sync_to_hermes(hermes_home: Path) -> dict[str, object]:
    agent_target = hermes_home / "plugins" / PLUGIN_ID
    desktop_target = hermes_home / "desktop-plugins" / PLUGIN_ID
    agent_target.mkdir(parents=True, exist_ok=True)
    desktop_target.mkdir(parents=True, exist_ok=True)

    synced: list[str] = []
    mismatches: list[str] = []
    for rel in RUNTIME_REL_PATHS:
        src = REPO_ROOT / rel
        dst = agent_target / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
        if _sha256(src) != _sha256(dst):
            mismatches.append(rel)
        synced.append(rel)

    desktop_src = REPO_ROOT / "desktop" / "plugin.js"
    desktop_dst = desktop_target / "plugin.js"
    shutil.copy2(desktop_src, desktop_dst)
    if _sha256(desktop_src) != _sha256(desktop_dst):
        mismatches.append("desktop-plugins/plugin.js")

    marker_path = desktop_target / ".hermes-package.json"
    if not marker_path.is_file():
        marker_path.write_text(
            json.dumps({"package": PLUGIN_ID}, indent=2) + "\n",
            encoding="utf-8",
        )

    return {
        "hermes_home": str(hermes_home),
        "agent_target": str(agent_target),
        "desktop_target": str(desktop_target),
        "files_synced": len(synced),
        "mismatches": mismatches,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Sync codex-multi-account to local Hermes installation.")
    parser.add_argument("--hermes-home", default="", help="Override HERMES_HOME target directory")
    args = parser.parse_args()
    home = Path(args.hermes_home).expanduser() if args.hermes_home else _default_hermes_home()
    report = sync_to_hermes(home)
    print(json.dumps(report, indent=2))
    return 1 if report["mismatches"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
