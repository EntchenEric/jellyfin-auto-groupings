"""Thin wrapper around the Jellyfin REST API used by the library."""

from typing import Any

import requests

from jellyfin_auto_groupings.client import _items_from_body


class JellyfinAPI:
    """Wrapper client for Jellyfin REST API."""

    def __init__(self, server_url: str, api_key: str, timeout: int = 30) -> None:
        """Configure the wrapper with a server URL, key, and timeout."""
        self.server_url = server_url.rstrip("/")
        self.api_key = api_key
        self.timeout = timeout

    def _get_headers(self) -> dict[str, str]:
        """Return the auth headers for Jellyfin requests."""
        return {
            "Authorization": f'MediaBrowser Token="{self.api_key}"',
            "X-Emby-Token": self.api_key,
            "Content-Type": "application/json",
        }

    def get_collections(self) -> list[dict[str, Any]]:
        """Fetch all boxset/collection items from Jellyfin."""
        url = f"{self.server_url}/Items"
        params = {
            "IncludeItemTypes": "BoxSet",
            "Recursive": "true",
        }
        res = requests.get(
            url, headers=self._get_headers(), params=params, timeout=self.timeout
        )
        res.raise_for_status()
        data = res.json()
        return _items_from_body(data)

    def get_collection_items(self, collection_id: str) -> list[dict[str, Any]]:
        """Fetch items belonging to a given collection."""
        url = f"{self.server_url}/Items"
        params = {
            "ParentId": collection_id,
            "Recursive": "true",
        }
        res = requests.get(
            url, headers=self._get_headers(), params=params, timeout=self.timeout
        )
        res.raise_for_status()
        data = res.json()
        return _items_from_body(data)
