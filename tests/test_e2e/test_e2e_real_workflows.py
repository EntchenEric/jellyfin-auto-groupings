"""Deep real-Jellyfin E2E tests verifying every critical workflow end-to-end.

Unlike unit tests with mocks, these tests assert directly against the live
Jellyfin server that:
- Modern Jellyfin auth works (``Authorization: MediaBrowser Token=...``).
- Tags metadata is populated from ``/Items/Filters``.
- Previews work across genres, actors, studios, tags, years, complex queries,
  watch_state (``watched``/``unwatched``), and item_type (``movies``/``series``).
- Auto-created virtual libraries are actually indexed by Jellyfin with real
  playable movie/series items and uploaded Primary cover images.
- Collections (BoxSets) are created with expected items and Primary covers.
- A second sync after Jellyfin indexes the virtual libraries produces zero
  duplicate symlinks / feedback loops.
- The package CLI works against the live Jellyfin server.
"""

from __future__ import annotations

import subprocess
import sys
import time

import pytest
import requests

from .conftest import (
    CSRF_HEADERS,
    api_get,
    api_post,
    wait_sync_rate_limit,
)

pytestmark = pytest.mark.e2e

# Minimal valid 1x1 PNG image (base64)
_TINY_PNG_B64 = (
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQ"
    "DwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)


def _jf_headers(session: dict) -> dict[str, str]:
    return {
        "Authorization": f'MediaBrowser Token="{session["api_key"]}"',
        "X-Emby-Token": session["api_key"],
    }


def _save_config(session: dict, cfg: dict) -> None:
    cfg["api_key"] = session["api_key"]
    resp = requests.post(
        f"{session['app_url']}/api/config",
        json=cfg,
        headers=CSRF_HEADERS,
        timeout=15,
    )
    assert resp.status_code == 200, f"POST /api/config failed: {resp.text}"


@pytest.mark.e2e
class TestE2ERealWorkflows:
    """Verify full real-Jellyfin behaviour end-to-end."""

    @pytest.fixture(autouse=True)
    def restore_clean_state(self, e2e_session):
        """Reset groups and remove any test libraries/collections after each test."""
        yield
        jf_url = e2e_session["jellyfin_url"]
        hdrs = _jf_headers(e2e_session)
        for lib_name in (
            "E2E Action Movies",
            "E2E Watched Action",
            "E2E Unwatched Action",
        ):
            requests.delete(
                f"{jf_url}/Library/VirtualFolders",
                params={"name": lib_name},
                headers=hdrs,
                timeout=10,
            )
        cols = (
            requests.get(
                f"{jf_url}/Items",
                headers=hdrs,
                params={"IncludeItemTypes": "BoxSet", "Recursive": "true"},
                timeout=10,
            )
            .json()
            .get("Items", [])
        )
        for col in cols:
            if col.get("Name") == "E2E SciFi Collection":
                requests.delete(
                    f"{jf_url}/Items/{col['Id']}",
                    headers=hdrs,
                    timeout=10,
                )
        cfg = api_get(e2e_session, "/api/config")
        cfg["groups"] = []
        cfg["auto_create_libraries"] = False
        cfg["auto_set_library_covers"] = False
        _save_config(e2e_session, cfg)

    def test_metadata_returns_real_tags_genres_actors_studios(
        self, e2e_session
    ) -> None:
        """Metadata endpoint must populate tags via /Items/Filters as well as genres/actors/studios."""
        res = api_get(e2e_session, "/api/jellyfin/metadata")
        assert res["status"] == "success"
        meta = res["metadata"]
        assert "Action" in meta["genre"]
        assert "Drama" in meta["genre"]
        assert len(meta["actor"]) >= 1
        assert len(meta["studio"]) >= 1
        assert "classic" in meta["tag"]
        assert "anime" in meta["tag"]

    @pytest.mark.parametrize(
        ("payload", "expected_count"),
        [
            ({"type": "genre", "value": "Action"}, 5),
            ({"type": "actor", "value": "Keanu Reeves"}, 2),
            ({"type": "studio", "value": "Warner Bros."}, 4),
            ({"type": "tag", "value": "classic"}, 4),
            ({"type": "year", "value": "2014"}, 3),
            ({"type": "year", "value": ">=2010"}, 6),
            ({"type": "genre", "value": "Sci-Fi AND NOT Thriller"}, 4),
            ({"type": "genre", "value": "Action", "watch_state": "watched"}, 2),
            ({"type": "genre", "value": "Action", "watch_state": "unwatched"}, 3),
            (
                {
                    "type": "genre",
                    "value": "Sci-Fi AND Action",
                    "watch_state": "watched",
                },
                2,
            ),
            (
                {
                    "type": "genre",
                    "value": "Sci-Fi AND Action",
                    "watch_state": "unwatched",
                },
                1,
            ),
            ({"type": "genre", "value": "Action", "item_type": "movies"}, 3),
            ({"type": "genre", "value": "Action", "item_type": "series"}, 2),
        ],
    )
    def test_previews_match_exact_real_jellyfin_counts(
        self, e2e_session, payload: dict, expected_count: int
    ) -> None:
        """Every metadata, complex, watch_state, and item_type preview must match real Jellyfin."""
        res = api_post(e2e_session, "/api/grouping/preview", payload)
        assert res["status"] == "success", res
        assert res["count"] == expected_count, (
            f"Payload {payload}: expected {expected_count}, got {res}"
        )

    def test_full_sync_virtual_library_collection_covers_and_no_feedback_loop(
        self, e2e_session
    ) -> None:
        """Full sync creates virtual libraries, collections, covers, and avoids feedback loops."""
        jf_url = e2e_session["jellyfin_url"]
        hdrs = _jf_headers(e2e_session)

        # Upload PNG covers (verifies non-JPG cover discovery + base64 Jellyfin upload)
        for group_name in ("E2E Action Movies", "E2E SciFi Collection"):
            up = api_post(
                e2e_session,
                "/api/upload_cover",
                {
                    "group_name": group_name,
                    "image": f"data:image/png;base64,{_TINY_PNG_B64}",
                },
            )
            assert up["status"] == "success", up

        cfg = api_get(e2e_session, "/api/config")
        cfg["target_path_in_jellyfin"] = cfg["target_path"]
        cfg["auto_create_libraries"] = True
        cfg["auto_set_library_covers"] = True
        cfg["groups"] = [
            {
                "name": "E2E Action Movies",
                "source_category": "jellyfin",
                "source_type": "genre",
                "source_value": "Action",
                "sort_order": "CommunityRating",
                "item_type": "movies",
            },
            {
                "name": "E2E SciFi Collection",
                "source_category": "jellyfin",
                "source_type": "genre",
                "source_value": "Sci-Fi",
                "create_as_collection": True,
            },
            {
                "name": "E2E Watched Action",
                "source_category": "jellyfin",
                "source_type": "genre",
                "source_value": "Action",
                "watch_state": "watched",
            },
            {
                "name": "E2E Unwatched Action",
                "source_category": "jellyfin",
                "source_type": "genre",
                "source_value": "Action",
                "watch_state": "unwatched",
            },
        ]
        _save_config(e2e_session, cfg)

        # Sync #1
        wait_sync_rate_limit()
        sync1 = api_post(e2e_session, "/api/sync", timeout=60)
        assert sync1["status"] == "success", sync1
        by_group1 = {r["group"]: r for r in sync1["results"]}
        assert by_group1["E2E Action Movies"]["links"] == 3
        assert "library_error" not in by_group1["E2E Action Movies"]
        assert by_group1["E2E SciFi Collection"]["links"] == 5
        assert by_group1["E2E Watched Action"]["links"] == 2
        assert by_group1["E2E Unwatched Action"]["links"] == 3

        # Verify Jellyfin created the virtual library AND actually indexed all 3 movies
        libs = requests.get(
            f"{jf_url}/Library/VirtualFolders", headers=hdrs, timeout=15
        ).json()
        action_lib = next(
            (lib for lib in libs if lib.get("Name") == "E2E Action Movies"), None
        )
        assert action_lib is not None, "Virtual library was not created in Jellyfin"
        lib_id = action_lib["ItemId"]

        lib_items: list[dict] = []
        for _ in range(30):
            lib_items = (
                requests.get(
                    f"{jf_url}/Items",
                    headers=hdrs,
                    params={
                        "ParentId": lib_id,
                        "Recursive": "true",
                        "IncludeItemTypes": "Movie,Series",
                    },
                    timeout=15,
                )
                .json()
                .get("Items", [])
            )
            if len(lib_items) >= 3:
                break
            time.sleep(1)
        assert len(lib_items) == 3, (
            f"Jellyfin indexed {len(lib_items)} movies in virtual library (expected 3): "
            f"{[i.get('Name') for i in lib_items]}"
        )

        # Verify Primary cover image was uploaded to the virtual library in Jellyfin
        lib_info = requests.get(
            f"{jf_url}/Items", headers=hdrs, params={"Ids": lib_id}, timeout=15
        ).json()["Items"][0]
        assert lib_info.get("ImageTags", {}).get("Primary"), (
            f"Primary cover not set on virtual library: {lib_info.get('ImageTags')}"
        )

        # Verify Collection + items + Primary cover in Jellyfin
        cols = (
            requests.get(
                f"{jf_url}/Items",
                headers=hdrs,
                params={"IncludeItemTypes": "BoxSet", "Recursive": "true"},
                timeout=15,
            )
            .json()
            .get("Items", [])
        )
        scifi_col = next(
            (c for c in cols if c.get("Name") == "E2E SciFi Collection"), None
        )
        assert scifi_col is not None, "Collection was not created in Jellyfin"
        users = requests.get(f"{jf_url}/Users", headers=hdrs, timeout=15).json()
        admin_uid = users[0]["Id"]
        col_items: list[dict] = []
        for _ in range(20):
            col_items = (
                requests.get(
                    f"{jf_url}/Users/{admin_uid}/Items",
                    headers=hdrs,
                    params={
                        "ParentId": scifi_col["Id"],
                        "IncludeItemTypes": "Movie,Series",
                    },
                    timeout=15,
                )
                .json()
                .get("Items", [])
            )
            if len(col_items) >= 5:
                break
            time.sleep(1)
        assert len(col_items) == 5, (
            f"Expected 5 items in collection, got {[i.get('Name') for i in col_items]}"
        )
        col_images = requests.get(
            f"{jf_url}/Items/{scifi_col['Id']}/Images",
            headers=hdrs,
            timeout=15,
        ).json()
        assert any(img.get("ImageType") == "Primary" for img in col_images), (
            f"Primary cover not set on collection: {col_images}"
        )

        # Sync #2 AFTER Jellyfin indexed the virtual libraries -> ZERO feedback loop!
        wait_sync_rate_limit()
        sync2 = api_post(e2e_session, "/api/sync", timeout=60)
        assert sync2["status"] == "success", sync2
        by_group2 = {r["group"]: r for r in sync2["results"]}
        assert by_group2["E2E Action Movies"]["links"] == 3
        assert by_group2["E2E SciFi Collection"]["links"] == 5
        assert by_group2["E2E Watched Action"]["links"] == 2
        assert by_group2["E2E Unwatched Action"]["links"] == 3

    def test_cli_dry_run_against_real_jellyfin(self, e2e_session) -> None:
        """The package CLI must authenticate and run cleanly against real Jellyfin."""
        proc = subprocess.run(
            [
                sys.executable,
                "-m",
                "jellyfin_auto_groupings.cli",
                "--url",
                e2e_session["jellyfin_url"],
                "--api-key",
                e2e_session["api_key"],
                "--dry-run",
            ],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        assert proc.returncode == 0, (
            f"CLI failed (rc={proc.returncode}):\nstdout={proc.stdout}\nstderr={proc.stderr}"
        )
        assert "Dry run:" in proc.stdout
