#!/usr/bin/env python3
"""Bootstrap a fresh Jellyfin server for real E2E testing.

Completes the startup wizard, creates an API key, registers the ``Movies`` and
``TV Shows`` libraries pointing at ``/media/movies`` and ``/media/tvshows``,
waits until Jellyfin has indexed all 10 titles with NFO metadata, and marks
``The Matrix`` and ``Inception`` as played so watch-state filters can be tested.

Usage:
    python3 e2e/bootstrap_jellyfin.py [--url http://localhost:8096] [--github-env]
"""

from __future__ import annotations

import argparse
import os
import sys
import time
from pathlib import Path

import requests

DEFAULT_USERNAME = "admin"
DEFAULT_PASSWORD = "TestPassword123!"
EXPECTED_ITEM_COUNT = 10


def _wait_for_jellyfin(base_url: str, timeout: int = 120) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            resp = requests.get(f"{base_url}/System/Info/Public", timeout=5)
            if resp.status_code == 200:
                return resp.json()
        except requests.RequestException:
            pass
        time.sleep(2)
    msg = f"Jellyfin at {base_url} did not become ready within {timeout}s"
    raise TimeoutError(msg)


def _complete_startup_wizard(base_url: str) -> None:
    requests.post(
        f"{base_url}/Startup/Configuration",
        json={
            "UICulture": "en-US",
            "MetadataCountryCode": "US",
            "PreferredMetadataLanguage": "en",
        },
        timeout=15,
    ).raise_for_status()

    requests.get(f"{base_url}/Startup/User", timeout=15).raise_for_status()
    requests.post(
        f"{base_url}/Startup/User",
        json={"Name": DEFAULT_USERNAME, "Password": DEFAULT_PASSWORD},
        timeout=15,
    ).raise_for_status()

    requests.post(
        f"{base_url}/Startup/RemoteAccess",
        json={"EnableRemoteAccess": True, "EnableAutomaticPortMapping": False},
        timeout=15,
    ).raise_for_status()

    requests.post(f"{base_url}/Startup/Complete", timeout=15).raise_for_status()


def _authenticate(base_url: str) -> tuple[str, str]:
    auth_header = (
        'MediaBrowser Client="E2EBootstrap", Device="CI", '
        'DeviceId="e2e-bootstrap-1", Version="1.0.0"'
    )
    resp = requests.post(
        f"{base_url}/Users/AuthenticateByName",
        headers={"Authorization": auth_header},
        json={"Username": DEFAULT_USERNAME, "Pw": DEFAULT_PASSWORD},
        timeout=15,
    )
    resp.raise_for_status()
    data = resp.json()
    return str(data["AccessToken"]), str(data["User"]["Id"])


def _ensure_api_key(base_url: str, access_token: str) -> str:
    headers = {"Authorization": f'MediaBrowser Token="{access_token}"'}
    app_name = "jellyfin-auto-groupings-e2e"
    existing = requests.get(f"{base_url}/Auth/Keys", headers=headers, timeout=15).json()
    for item in existing.get("Items", []):
        if item.get("AppName") == app_name and item.get("AccessToken"):
            return str(item["AccessToken"])

    requests.post(
        f"{base_url}/Auth/Keys",
        headers=headers,
        params={"app": app_name},
        timeout=15,
    ).raise_for_status()

    keys = requests.get(f"{base_url}/Auth/Keys", headers=headers, timeout=15).json()
    for item in reversed(keys.get("Items", [])):
        if item.get("AppName") == app_name and item.get("AccessToken"):
            return str(item["AccessToken"])
    msg = "Failed to retrieve created Jellyfin API key"
    raise RuntimeError(msg)


def _ensure_libraries(base_url: str, api_key: str, media_root: str) -> None:
    headers = {"Authorization": f'MediaBrowser Token="{api_key}"'}
    libs = requests.get(
        f"{base_url}/Library/VirtualFolders", headers=headers, timeout=15
    ).json()
    existing = {lib.get("Name") for lib in libs if isinstance(lib, dict)}

    for name, ctype, subdir in (
        ("Movies", "movies", "movies"),
        ("TV Shows", "tvshows", "tvshows"),
    ):
        if name in existing:
            continue
        requests.post(
            f"{base_url}/Library/VirtualFolders",
            headers=headers,
            params={
                "name": name,
                "collectionType": ctype,
                "paths": f"{media_root.rstrip('/')}/{subdir}",
                "refreshLibrary": "false",
            },
            json={
                "LibraryOptions": {
                    "EnablePhotos": False,
                    "EnableRealtimeMonitor": False,
                    "MetadataSavers": [],
                    "TypeOptions": [],
                },
            },
            timeout=60,
        ).raise_for_status()

    requests.post(
        f"{base_url}/Library/Refresh",
        headers=headers,
        timeout=15,
    ).raise_for_status()


def _wait_for_scan_and_mark_watched(
    base_url: str,
    api_key: str,
    user_id: str,
    timeout: int = 90,
) -> list[dict]:
    headers = {"Authorization": f'MediaBrowser Token="{api_key}"'}
    deadline = time.monotonic() + timeout
    items: list[dict] = []
    while time.monotonic() < deadline:
        resp = requests.get(
            f"{base_url}/Items",
            headers=headers,
            params={
                "IncludeItemTypes": "Movie,Series",
                "Recursive": "true",
                "CollapseBoxSetItems": "false",
                "Fields": "Path,ProviderIds,Genres,Studios,Tags,ProductionYear,People",
            },
            timeout=15,
        )
        if resp.status_code == 200:
            items = resp.json().get("Items", [])
            if len(items) >= EXPECTED_ITEM_COUNT and all(
                it.get("Genres") for it in items
            ):
                break
        time.sleep(2)

    if len(items) < EXPECTED_ITEM_COUNT or not all(it.get("Genres") for it in items):
        msg = (
            f"Jellyfin did not finish indexing {EXPECTED_ITEM_COUNT} items with "
            f"metadata within {timeout}s (got {len(items)})"
        )
        raise TimeoutError(msg)

    # Also wait for Jellyfin's GenresPostScanTask & StudiosPostScanTask to finish
    post_scan_deadline = time.monotonic() + 45
    while time.monotonic() < post_scan_deadline:
        g_resp = requests.get(
            f"{base_url}/Genres",
            headers=headers,
            params={"StartIndex": 0, "Limit": 50},
            timeout=15,
        )
        s_resp = requests.get(
            f"{base_url}/Studios",
            headers=headers,
            params={"StartIndex": 0, "Limit": 50},
            timeout=15,
        )
        if g_resp.status_code == 200 and s_resp.status_code == 200:
            genre_names = [g.get("Name") for g in g_resp.json().get("Items", [])]
            studio_names = [s.get("Name") for s in s_resp.json().get("Items", [])]
            if "Action" in genre_names and studio_names:
                break
        time.sleep(1)

    for item in items:
        if item.get("Name") in ("The Matrix", "Inception"):
            requests.post(
                f"{base_url}/Users/{user_id}/PlayedItems/{item['Id']}",
                headers=headers,
                timeout=15,
            ).raise_for_status()

    return items


def main() -> int:
    """Bootstrap Jellyfin and print/export the generated API key."""
    parser = argparse.ArgumentParser(description="Bootstrap Jellyfin for E2E tests.")
    parser.add_argument("--url", default="http://localhost:8096")
    parser.add_argument("--media-root", default="/media")
    parser.add_argument(
        "--github-env",
        action="store_true",
        help="Write JELLYFIN_API_KEY and E2E_USER_ID to $GITHUB_ENV.",
    )
    args = parser.parse_args()

    base_url = args.url.rstrip("/")
    info = _wait_for_jellyfin(base_url)
    print(f"Jellyfin {info.get('Version', '?')} reachable at {base_url}")

    if not info.get("StartupWizardCompleted"):
        print("Completing Jellyfin startup wizard...")
        _complete_startup_wizard(base_url)

    access_token, user_id = _authenticate(base_url)
    api_key = _ensure_api_key(base_url, access_token)
    _ensure_libraries(base_url, api_key, args.media_root)
    items = _wait_for_scan_and_mark_watched(base_url, api_key, user_id)
    print(f"Indexed {len(items)} items with full metadata; marked 2 movies as watched.")

    if args.github_env:
        gh_env = os.environ.get("GITHUB_ENV")
        if gh_env:
            with Path(gh_env).open("a", encoding="utf-8") as fh:
                fh.write(f"JELLYFIN_API_KEY={api_key}\n")
                fh.write(f"E2E_USER_ID={user_id}\n")
    print(f"JELLYFIN_API_KEY={api_key}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
