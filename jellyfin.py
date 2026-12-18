"""jellyfin.py - Jellyfin API client helpers.

Contains the sort-order mapping used across the application and a thin
convenience wrapper around ``requests.get`` for fetching items from the
Jellyfin ``/Items`` endpoint.
"""

from __future__ import annotations

import base64
import logging
import mimetypes
from http import HTTPStatus
from pathlib import Path
from typing import TYPE_CHECKING, Any, NoReturn

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

import requests

import network

logger = logging.getLogger(__name__)

__all__ = [
    "RECURSIVE_TRUE",
    "add_to_collection",
    "create_collection",
    "delete_collection",
    "delete_virtual_folder",
    "fetch_all_jellyfin_items",
    "fetch_jellyfin_items",
    "find_collection_by_name",
    "get_libraries",
    "get_library_id",
    "get_user_recent_items",
    "get_users",
    "remove_from_collection",
    "set_collection_image",
    "set_subfolder_image",
    "set_virtual_folder_image",
]

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

_PAGE_LIMIT: int = 200

# Default Jellyfin item types used across the application.
DEFAULT_ITEM_TYPES = "Movie,Series"

#: A group's ``item_type`` setting mapped to the Jellyfin ``IncludeItemTypes``
#: value. Anything not listed here (including the empty string) means "both",
#: which is the historical behaviour.
ITEM_TYPE_FILTERS: dict[str, str] = {
    "movies": "Movie",
    "series": "Series",
}

# String boolean values expected by the Jellyfin query API.
RECURSIVE_TRUE = "true"

#: Safety cap on the number of pages a single item walk may request.
#: Both walkers below advance ``StartIndex`` and trust the server to honour
#: it. A reverse proxy that strips the parameter, or a Jellyfin build that
#: ignores it for a particular query, answers every request with the same
#: page and the walk never terminates — the sync run then hangs while
#: ``all_items`` grows without bound. The cap turns that hang into a
#: truncated result plus a warning, matching the list fetchers'
#: ``DEFAULT_LIST_MAX_PAGES`` behaviour.
_MAX_ITEM_PAGES: int = 1_000

# Default HTTP request timeout (seconds) used by all Jellyfin API helpers.
_DEFAULT_TIMEOUT: int = 30

# ---------------------------------------------------------------------------
# Sort-order mapping
# ---------------------------------------------------------------------------

# Maps internal ``sort_order`` keys to the Jellyfin API ``SortBy`` /
# ``SortOrder`` query parameter pairs.
#
# ``"*_list_order"`` sort values (``imdb_list_order``, ``trakt_list_order``,
# ``tmdb_list_order``, ``anilist_list_order``, ``mal_list_order``,
# ``letterboxd_list_order``, ``recommendations_list_order``) and ``""`` are
# handled separately by the sync logic and do **not** appear in this map.
SORT_MAP: dict[str, tuple[str, str]] = {
    "CommunityRating": ("CommunityRating", "Descending"),
    "ProductionYear": ("ProductionYear,SortName", "Descending,Ascending"),
    # Oldest first — the natural order for watching a franchise from the
    # start (e.g. a "Marvel Studios" group in release order).
    "ProductionYearAsc": ("ProductionYear,SortName", "Ascending,Ascending"),
    "SortName": ("SortName", "Ascending"),
    "DateCreated": ("DateCreated", "Descending"),
    "Random": ("Random", "Ascending"),
}


def _auth_headers(api_key: str) -> dict[str, str]:
    """Return Jellyfin authentication headers for *api_key*.

    Sends both the modern ``Authorization: MediaBrowser Token="..."`` header
    (required by Jellyfin 11+/12+) and the legacy ``X-Emby-Token`` header for
    backward compatibility with older Jellyfin servers.

    Args:
        api_key: Jellyfin API key.

    """
    return {
        "Authorization": f'MediaBrowser Token="{api_key}"',
        "X-Emby-Token": api_key,
    }


def _format_request_error(
    exc: requests.exceptions.RequestException,
    prefix: str,
) -> str:
    """Build a human-readable error message from *exc* with response details.

    Args:
        exc: The exception that was raised.
        prefix: Dot-separated path prefix for error messages.

    """
    msg = prefix
    if exc.response is not None:
        status = getattr(exc.response, "status_code", "?")
        text = getattr(exc.response, "text", "")
        msg += f" (Status {status}): {text}"
    else:
        msg += f": {exc!s}"
    return msg


def _raise_request_error(
    exc: requests.exceptions.RequestException,
    prefix: str,
) -> NoReturn:
    """Format *exc* into a ``RuntimeError`` with response details if available.

    Args:
        exc: The exception that was raised.
        prefix: Dot-separated path prefix for error messages.

    """
    raise RuntimeError(_format_request_error(exc, prefix)) from exc


def _parse_json(response: requests.Response) -> Any:
    """Safely parse *response* JSON, translating decode failures into RuntimeError.

    Args:
        response: The HTTP response object.

    """
    try:
        return response.json()
    except requests.exceptions.JSONDecodeError as exc:
        snippet = response.text[:200]
        msg = f"Invalid JSON response (status {response.status_code}): {snippet}"
        raise RuntimeError(msg) from exc


def _get_json(
    url: str,
    *,
    headers: dict[str, str] | None = None,
    params: dict[str, Any] | None = None,
    timeout: int = _DEFAULT_TIMEOUT,
) -> Any:
    """GET *url* and return the parsed JSON response.

    Args:
        url: The URL to request.
        headers: Optional HTTP headers to include.
        params: Optional query-string parameters.
        timeout: Request timeout in seconds (default ``_DEFAULT_TIMEOUT``).

    Raises:
        RuntimeError: If the request fails or the response body is not valid JSON.

    """
    kwargs: dict[str, Any] = {}
    if headers is not None:
        kwargs["headers"] = headers
    if params is not None:
        kwargs["params"] = params
    try:
        response = network.get(url, timeout=timeout, **kwargs)
        response.raise_for_status()
    except requests.exceptions.RequestException as exc:
        _raise_request_error(exc, f"Failed to GET {url}")
    return _parse_json(response)


def _get_json_object(
    url: str,
    *,
    headers: dict[str, str] | None = None,
    params: dict[str, Any] | None = None,
    timeout: int = _DEFAULT_TIMEOUT,
) -> dict[str, Any]:
    """GET *url* and return the parsed JSON body, which must be an object.

    Several endpoints read a field (``Items``) off the parsed body with
    ``.get()``.  A Jellyfin build, an error page served with status 200, or a
    proxy in front of the server can return valid JSON that is a list, a
    string, or ``null`` instead of an object.  Calling ``.get()`` on those
    raised ``AttributeError`` from deep inside a sync run, so the failure
    surfaced as an unhandled crash rather than a normal Jellyfin error.

    Args:
        url: The URL to request.
        headers: Optional HTTP headers to include.
        params: Optional query-string parameters.
        timeout: Request timeout in seconds (default ``_DEFAULT_TIMEOUT``).

    Raises:
        RuntimeError: If the request fails, the body is not valid JSON, or
            the body is valid JSON but not an object.

    """
    data = _get_json(url, headers=headers, params=params, timeout=timeout)
    if not isinstance(data, dict):
        msg = f"Expected a JSON object from {url}, got {type(data).__name__}"
        raise RuntimeError(msg)  # noqa: TRY004 - callers handle RuntimeError
    return data


def _get_json_list(
    url: str,
    *,
    headers: dict[str, str] | None = None,
    params: dict[str, Any] | None = None,
    timeout: int = _DEFAULT_TIMEOUT,
) -> list[dict[str, Any]]:
    """GET *url* and return the parsed JSON body as a list of objects.

    Endpoints such as ``/Library/VirtualFolders`` and ``/Users`` answer with a
    bare JSON array, and callers iterate it expecting objects.  A body of
    ``null``, a bare object, or a list holding non-object entries broke those
    loops with ``TypeError``/``AttributeError``; entries that are not objects
    are dropped instead.

    Args:
        url: The URL to request.
        headers: Optional HTTP headers to include.
        params: Optional query-string parameters.
        timeout: Request timeout in seconds (default ``_DEFAULT_TIMEOUT``).

    Raises:
        RuntimeError: If the request fails, the body is not valid JSON, or
            the body is not a JSON array.

    """
    data = _get_json(url, headers=headers, params=params, timeout=timeout)
    if not isinstance(data, list):
        msg = f"Expected a JSON array from {url}, got {type(data).__name__}"
        raise RuntimeError(msg)  # noqa: TRY004 - callers handle RuntimeError
    return [entry for entry in data if isinstance(entry, dict)]


def _coerce_items_list(body: dict[str, Any], url: str) -> list[dict[str, Any]]:
    """Return the ``Items`` array from *body*, dropping unusable entries.

    ``body.get("Items", [])`` returns the default only when the key is
    *absent*: Jellyfin sends ``"Items": null`` for an empty result set and a
    proxy can rewrite the array into a string or an object.  The ``None``
    then travelled to the caller, which had promised a ``list`` and failed on
    the first ``len()``, iteration, or ``item.get(...)`` — usually deep inside
    a sync run, so the whole group aborted instead of yielding no items.

    A missing key is still "no items" and yields ``[]``.  A key holding
    anything other than a list is reported as a ``RuntimeError`` in the same
    shape as the other container guards, because the server is answering in a
    way this caller cannot interpret.  Entries inside the list that are not
    objects are dropped, matching :func:`_get_json_list`.

    Args:
        body: The parsed JSON object returned by Jellyfin.
        url: The requested URL, used in the error message.

    Returns:
        The usable item dictionaries, in server order.

    Raises:
        RuntimeError: If ``Items`` is present but is not a list.

    """
    items = body.get("Items")
    if items is None:
        return []
    if not isinstance(items, list):
        msg = (
            f"Expected 'Items' to be a JSON array from {url}, "
            f"got {type(items).__name__}"
        )
        raise RuntimeError(msg)  # noqa: TRY004 - callers handle RuntimeError
    return [entry for entry in items if isinstance(entry, dict)]


def _request_or_raise(
    method: str,
    url: str,
    *,
    headers: dict[str, str] | None = None,
    params: dict[str, Any] | None = None,
    data: Any = None,
    json: Any = None,
    timeout: int = _DEFAULT_TIMEOUT,
    error_prefix: str = "",
) -> requests.Response:
    """Send a *method* request to *url*, translating errors into ``RuntimeError``.

    Args:
        method: HTTP method (``"POST"``, ``"PUT"``, ``"PATCH"``,
                ``"DELETE"``).
        url: The URL to request.
        headers: Optional HTTP headers to include.
        params: Optional query-string parameters.
        data: Optional raw request body.
        json: Optional JSON-serialisable request body.
        timeout: Request timeout in seconds (default ``_DEFAULT_TIMEOUT``).
        error_prefix: Prefix for error messages on failure.

    Raises:
        RuntimeError: On any ``RequestException``.

    """
    kwargs: dict[str, Any] = {}
    if headers is not None:
        kwargs["headers"] = headers
    if params is not None:
        kwargs["params"] = params
    if data is not None:
        kwargs["data"] = data
    if json is not None:
        kwargs["json"] = json

    valid_methods: dict[str, Callable[..., requests.Response]] = {
        "POST": network.post,
        "PUT": network.put,
        "PATCH": network.patch,
        "DELETE": network.delete,
    }

    http_func = valid_methods.get(method)
    if http_func is None:
        msg = f"Unsupported HTTP method: {method}"
        raise ValueError(msg)

    try:
        response = http_func(url, timeout=timeout, **kwargs)
        response.raise_for_status()
    except requests.exceptions.RequestException as exc:
        _raise_request_error(exc, error_prefix)
    else:
        return response


def _post_or_raise(
    url: str,
    *,
    headers: dict[str, str] | None = None,
    params: dict[str, Any] | None = None,
    data: Any = None,
    json: Any = None,
    timeout: int = _DEFAULT_TIMEOUT,
    error_prefix: str = "",
) -> requests.Response:
    """POST to *url*, translating errors into ``RuntimeError``.

    Args:
        url: The URL to request.
        headers: Optional HTTP headers to include.
        params: Optional query-string parameters.
        data: Optional request body (string or bytes).
        json: Optional JSON-serialisable request body.
        timeout: Request timeout in seconds (default ``_DEFAULT_TIMEOUT``).
        error_prefix: Prefix added to the raised error message.

    """
    return _request_or_raise(
        "POST",
        url,
        headers=headers,
        params=params,
        data=data,
        json=json,
        timeout=timeout,
        error_prefix=error_prefix,
    )


def _post_json(
    url: str,
    *,
    headers: dict[str, str] | None = None,
    params: dict[str, Any] | None = None,
    data: Any = None,
    json: Any = None,
    timeout: int = _DEFAULT_TIMEOUT,
    error_prefix: str = "",
) -> Any:
    """POST to *url* and return parsed JSON, translating errors into RuntimeError.

    Args:
        url: The URL to request.
        headers: Optional HTTP headers to include.
        params: Optional query-string parameters.
        data: Optional request body (string or bytes).
        json: Optional JSON-serialisable request body.
        timeout: Request timeout in seconds (default ``_DEFAULT_TIMEOUT``).
        error_prefix: Prefix added to the raised error message.

    """
    return _parse_json(
        _post_or_raise(
            url,
            headers=headers,
            params=params,
            data=data,
            json=json,
            timeout=timeout,
            error_prefix=error_prefix,
        ),
    )


def _delete_or_raise(
    url: str,
    *,
    headers: dict[str, str] | None = None,
    params: dict[str, Any] | None = None,
    timeout: int = _DEFAULT_TIMEOUT,
    error_prefix: str = "",
) -> requests.Response:
    """DELETE *url*, translating errors into ``RuntimeError``.

    Args:
        url: The URL to request.
        headers: Optional HTTP headers to include.
        params: Optional query-string parameters.
        timeout: Request timeout in seconds (default ``_DEFAULT_TIMEOUT``).
        error_prefix: Prefix added to the raised error message.

    """
    return _request_or_raise(
        "DELETE",
        url,
        headers=headers,
        params=params,
        timeout=timeout,
        error_prefix=error_prefix,
    )


# ---------------------------------------------------------------------------
# Public helpers
# ---------------------------------------------------------------------------


def _page_signature(page: list[dict[str, Any]]) -> tuple[str, ...] | None:
    """Return a comparable identity for *page*, or ``None`` when it has none.

    A paginated walk assumes each request returns new items. When the server
    ignores ``StartIndex`` it returns the same items again, so the walk sees
    an unchanged signature and can stop instead of looping forever.

    Items without an ``Id`` cannot identify a page, so they are skipped; a
    page with no usable ID at all yields ``None`` and never trips the guard.
    That keeps an ID-less fixture from being mistaken for a repeated page.

    Args:
        page: One page of items as returned by the Jellyfin ``/Items``.

    Returns:
        A tuple of item IDs, or ``None`` if no item carries an ``Id``.

    """
    ids = tuple(
        str(item["Id"]) for item in page if isinstance(item, dict) and item.get("Id")
    )
    return ids or None


def _total_record_count(body: dict[str, Any]) -> int | None:
    """Return ``TotalRecordCount`` from *body* as an ``int``, or ``None``.

    The walk compares the running ``StartIndex`` against this value to decide
    whether the result set is exhausted. Jellyfin sends a number, but a proxy
    or a differently-versioned server can send it as a string
    (``"TotalRecordCount": "250"``) or replace it with an object. Comparing
    ``int >= str`` raises ``TypeError`` *after* the page was already yielded,
    so the caller collected part of the result and then died mid-walk instead
    of receiving a short but usable list.

    A numeric string is still a usable hint, so it is converted. Anything
    else — an object, a list, ``null``, or a bool — is treated as "unknown"
    and reported as ``None``, which leaves the short-page rule and the page
    cap in charge of ending the walk. This mirrors how the TMDb list walker
    treats a malformed ``total_pages``.

    Args:
        body: The parsed JSON object returned by Jellyfin.

    Returns:
        The total as an ``int``, or ``None`` when it is missing/unusable.

    """
    raw = body.get("TotalRecordCount")
    if isinstance(raw, bool):
        # ``bool`` is an ``int`` subclass; ``True`` is not a meaningful count.
        return None
    if isinstance(raw, int):
        return raw
    if isinstance(raw, str):
        try:
            return int(raw.strip())
        except ValueError:
            logger.warning(
                "Ignoring non-numeric TotalRecordCount %r — falling back to "
                "page-length pagination",
                raw,
            )
            return None
    if raw is not None:
        logger.warning(
            "Ignoring malformed TotalRecordCount (expected number, got %s) — "
            "falling back to page-length pagination",
            type(raw).__name__,
        )
    return None


def fetch_jellyfin_items(
    base_url: str,
    api_key: str,
    extra_params: dict[str, str] | None = None,
    *,
    timeout: int = _DEFAULT_TIMEOUT,
) -> list[dict[str, Any]]:
    """Fetch the ``Items`` list from the Jellyfin ``/Items`` endpoint.

    Builds query parameters, performs a GET request, and returns the parsed
    ``Items`` list from the JSON response.

    Args:
        base_url: Jellyfin server base URL (no trailing slash), e.g.
            ``"http://localhost:8096"``.
        api_key: Jellyfin API key.
        extra_params: Additional query-string parameters to merge into the
            request (e.g. ``{"IncludeItemTypes": "Movie,Series"}``).
        timeout: HTTP request timeout in seconds.

    Returns:
        The ``Items`` list from the Jellyfin response, or an empty list if
        the response contained no ``Items`` key.

    Raises:
        RuntimeError: If the request fails or the response is not valid JSON.

    """
    headers = _auth_headers(api_key)
    params: dict[str, str] = {}
    if extra_params:
        params.update(extra_params)

    url = f"{base_url}/Items"
    return _coerce_items_list(
        _get_json_object(
            url,
            headers=headers,
            params=params,
            timeout=timeout,
        ),
        url,
    )


def fetch_all_jellyfin_items(
    base_url: str,
    api_key: str,
    extra_params: dict[str, str] | None = None,
    *,
    limit: int = _PAGE_LIMIT,
    timeout: int = _DEFAULT_TIMEOUT,
    _fetch_page: Callable[..., list[dict[str, Any]]] | None = None,
) -> list[dict[str, Any]]:
    """Fetch all items from the Jellyfin ``/Items`` endpoint, handling pagination.

    Args:
        base_url: Jellyfin server base URL.
        api_key: Jellyfin API key.
        extra_params: Additional query-string parameters for every request.
        limit: Number of items to request per page.
        timeout: HTTP request timeout in seconds.
        _fetch_page: Optional callable used to fetch a single page. Defaults to
            :func:`fetch_jellyfin_items`.

    Returns:
        Concatenated list of all ``Items`` across all pages.

    """
    fetch_page = _fetch_page or fetch_jellyfin_items
    all_items: list[dict[str, Any]] = []
    start_index = 0
    pages_fetched = 0
    previous_signature: tuple[str, ...] | None = None

    while True:
        params: dict[str, str] = {
            "StartIndex": str(start_index),
            "Limit": str(limit),
        }
        if extra_params:
            params.update(extra_params)
        page = fetch_page(base_url, api_key, params, timeout=timeout)

        signature = _page_signature(page)
        if signature is not None and signature == previous_signature:
            # The server returned the page we just asked for. Advancing
            # ``start_index`` again would repeat this forever, so stop and
            # report the truncation instead of hanging the sync run.
            logger.warning(
                "Jellyfin returned the same page again at StartIndex %d — "
                "stopping the item walk, which may be incomplete",
                start_index,
            )
            break
        previous_signature = signature

        all_items.extend(page)
        pages_fetched += 1

        if len(page) < limit:
            break
        if pages_fetched >= _MAX_ITEM_PAGES:
            logger.warning(
                "Stopping after %d pages (the safety limit) — the Jellyfin "
                "item walk requested more entries than were fetched",
                _MAX_ITEM_PAGES,
            )
            break
        start_index += limit

    return all_items


def _paginate_jellyfin(
    base_url: str,
    api_key: str,
    endpoint: str,
    params: dict[str, Any] | None = None,
    *,
    limit: int = _PAGE_LIMIT,
    timeout: int = _DEFAULT_TIMEOUT,
) -> Iterator[list[dict[str, Any]]]:
    """Yield pages of items from a Jellyfin endpoint.

    Handles ``StartIndex`` / ``Limit`` pagination automatically.

    Args:
        base_url: Jellyfin server base URL.
        api_key: Jellyfin API key.
        endpoint: API endpoint path (e.g. ``"Items"``, ``"Genres"``).
        params: Additional query-string parameters for every request.
        limit: Number of items to request per page.
        timeout: HTTP request timeout in seconds.

    Yields:
        Lists of item dictionaries, one per page.

    """
    start_index = 0
    pages_fetched = 0
    previous_signature: tuple[str, ...] | None = None
    headers = _auth_headers(api_key)

    while True:
        page_params: dict[str, Any] = {
            "StartIndex": start_index,
            "Limit": limit,
        }
        if params:
            page_params.update(params)

        data = _get_json_object(
            f"{base_url}/{endpoint}",
            headers=headers,
            params=page_params,
            timeout=timeout,
        )
        raw_items = data.get("Items")
        if raw_items is None:
            # ``"Items": null`` is how Jellyfin reports an empty result set.
            # Treating it as a malformed body logged a spurious warning on
            # every empty page of an otherwise healthy walk. It also marks the
            # end of the walk, so there is nothing to yield.
            break
        elif not isinstance(raw_items, list):
            # A malformed body used to reach the caller as a non-list and
            # fail later with an unrelated error; treat it as the end of the
            # walk instead of yielding something unusable.
            logger.warning(
                "Stopping %s walk: 'Items' is not a list (got %s)",
                endpoint,
                type(raw_items).__name__,
            )
            break
        else:
            # Non-object entries (``null`` placeholders from a partial
            # response) cannot identify an item and crashed callers such as
            # ``_filter_by_item_type`` with ``AttributeError`` on ``.get``.
            page_items = [entry for entry in raw_items if isinstance(entry, dict)]

        # ``StartIndex`` counts the entries the *server* returned, so
        # pagination must advance by the raw length. Advancing by the filtered
        # length would re-request the discarded entries on the next page, and
        # a page whose entries were all discarded would look empty and end the
        # walk while valid items remained on later pages.
        raw_count = len(raw_items)

        signature = _page_signature(page_items)
        if signature is not None and signature == previous_signature:
            # ``StartIndex`` is being ignored (stripped by a proxy, or not
            # honoured for this query), so this page is the previous one.
            logger.warning(
                "%s returned the same page again at StartIndex %d — "
                "stopping the walk, which may be incomplete",
                endpoint,
                start_index,
            )
            break
        previous_signature = signature

        yield page_items

        total = _total_record_count(data)
        start_index += raw_count
        pages_fetched += 1
        if not raw_count:
            break
        if total is not None and total > 0 and start_index >= total:
            break
        if pages_fetched >= _MAX_ITEM_PAGES:
            logger.warning(
                "Stopping %s walk after %d pages (the safety limit) — the "
                "result may be incomplete",
                endpoint,
                _MAX_ITEM_PAGES,
            )
            break


def get_libraries(base_url: str, api_key: str, timeout: int = 30) -> list[str]:
    """Fetch the list of virtual folder (library) names from Jellyfin.

    Args:
        base_url: Jellyfin server base URL.
        api_key: Jellyfin API key.
        timeout: HTTP request timeout.

    Returns:
        A list of library names.

    """
    return [
        name
        for folder in _get_json_list(
            f"{base_url}/Library/VirtualFolders",
            headers=_auth_headers(api_key),
            timeout=timeout,
        )
        if (name := folder.get("Name"))
    ]


def get_users(base_url: str, api_key: str, timeout: int = 30) -> list[dict[str, Any]]:
    """Fetch the list of users from Jellyfin.

    Args:
        base_url: Jellyfin server base URL.
        api_key: Jellyfin API key.
        timeout: HTTP request timeout.

    Returns:
        A list of user dictionaries.

    """
    return _get_json_list(
        f"{base_url}/Users",
        headers=_auth_headers(api_key),
        timeout=timeout,
    )


def get_user_recent_items(
    base_url: str,
    api_key: str,
    user_id: str,
    limit: int = 20,
    timeout: int = _DEFAULT_TIMEOUT,
) -> list[dict[str, Any]]:
    """Fetch a user's recently played movies and shows.

    Args:
        base_url: Jellyfin server base URL.
        api_key: Jellyfin API key.
        user_id: ID of the user.
        limit: Number of items to fetch.
        timeout: HTTP request timeout.

    Returns:
        A list of item dictionaries.

    """
    params = {
        "Filters": "IsPlayed",
        "SortBy": "DatePlayed",
        "SortOrder": "Descending",
        "IncludeItemTypes": DEFAULT_ITEM_TYPES,
        "Recursive": RECURSIVE_TRUE,
        "Limit": str(limit),
        "Fields": "ProviderIds",
    }
    url = f"{base_url}/Users/{user_id}/Items"
    return _coerce_items_list(
        _get_json_object(
            url,
            headers=_auth_headers(api_key),
            params=params,
            timeout=timeout,
        ),
        url,
    )


def add_virtual_folder(
    base_url: str,
    api_key: str,
    name: str,
    paths: list[str],
    collection_type: str = "movies",
    refresh_library: bool = True,
    timeout: int = _DEFAULT_TIMEOUT,
) -> None:
    """Create a new virtual folder (library) in Jellyfin.

    Args:
        base_url: Jellyfin server base URL.
        api_key: Jellyfin API key.
        name: Name of the new library.
        paths: List of absolute paths to include in the library.
        collection_type: Type of media (e.g., "movies", "tvshows", "music", "mixed").
        refresh_library: Whether to trigger a library scan after creation.
        timeout: HTTP request timeout.

    """
    # Strategy: create with query string first (common for simple cases)
    # If it already exists, we skip creation.

    headers = _auth_headers(api_key)

    # Step 1: Create the virtual folder shell
    # We omit 'paths' here to avoid the 400 error.
    create_params = {
        "name": name,
        "refreshLibrary": "false",
    }
    if collection_type != "mixed":
        create_params["collectionType"] = collection_type

    try:
        # data="" ensures non-JSON POST works for creation if needed
        create_resp = network.post(
            f"{base_url}/Library/VirtualFolders",
            params=create_params,
            headers=headers,
            data="",
            timeout=timeout,
        )
        if create_resp.status_code != HTTPStatus.CONFLICT:
            create_resp.raise_for_status()
    except requests.exceptions.RequestException as exc:
        _raise_request_error(exc, f"Failed to create virtual folder {name!r}")

    # Step 2: Add each path using strictly a JSON body as recommended
    for path in paths:
        _post_or_raise(
            f"{base_url}/Library/VirtualFolders/Paths",
            headers=headers,
            json={"Name": name, "Path": path},
            timeout=timeout,
            error_prefix=f"Failed to add path {path!r} to library {name!r}",
        )

    # Step 3: Trigger a library refresh if requested
    if refresh_library:
        _post_or_raise(
            f"{base_url}/Library/Refresh",
            headers=headers,
            timeout=timeout,
            error_prefix=f"Failed to trigger library refresh for {name!r}",
        )


def delete_virtual_folder(
    base_url: str,
    api_key: str,
    name: str,
    timeout: int = 30,
) -> None:
    """Delete a virtual folder (library) from Jellyfin.

    Args:
        base_url: Jellyfin server base URL.
        api_key: Jellyfin API key.
        name: Name of the library to delete.
        timeout: HTTP request timeout.

    """
    params = {"name": name}
    headers = _auth_headers(api_key)
    try:
        response = network.delete(
            f"{base_url}/Library/VirtualFolders",
            params=params,
            headers=headers,
            timeout=timeout,
        )
        if not response.ok:
            logger.warning(
                "Delete Virtual Folder Failed (%s): %s",
                response.status_code,
                response.text,
            )
        response.raise_for_status()
    except requests.exceptions.RequestException as exc:
        _raise_request_error(exc, f"Failed to delete virtual folder {name!r}")


def get_library_id(
    base_url: str,
    api_key: str,
    name: str,
    timeout: int = 30,
) -> str | None:
    """Get the ItemId of a virtual folder (library) from Jellyfin by name.

    Args:
        base_url: Jellyfin server base URL.
        api_key: Jellyfin API key.
        name: Name of the library.
        timeout: HTTP request timeout.

    Returns:
        The string ItemId of the library if found, else None.

    """
    for folder in _get_json_list(
        f"{base_url}/Library/VirtualFolders",
        headers=_auth_headers(api_key),
        timeout=timeout,
    ):
        if folder.get("Name") == name:
            item_id = folder.get("ItemId")
            if item_id is not None:
                return str(item_id)

    return None


def _upload_image(
    base_url: str,
    api_key: str,
    item_id: str,
    image_path: str,
    timeout: int = _DEFAULT_TIMEOUT,
) -> None:
    """Upload *image_path* to Jellyfin as the primary image for *item_id*.

    Args:
        base_url: Jellyfin server base URL.
        api_key: Jellyfin API key.
        item_id: Jellyfin item / library / collection ID.
        image_path: Absolute path to the local image file to upload.
        timeout: HTTP request timeout.

    """
    with Path(image_path).open("rb") as f:
        image_bytes = f.read()
    mime_type, _ = mimetypes.guess_type(image_path)
    headers = _auth_headers(api_key)
    headers["Content-Type"] = mime_type or "application/octet-stream"
    url = f"{base_url}/Items/{item_id}/Images/Primary"
    # Jellyfin's POST /Items/{id}/Images/{type} endpoint expects the image
    # payload to be base64-encoded in the request body (raw bytes return 500).
    encoded_image = base64.b64encode(image_bytes)
    try:
        response = network.post(
            url, data=encoded_image, headers=headers, timeout=timeout
        )
        response.raise_for_status()
    except requests.exceptions.RequestException as exc:
        _raise_request_error(exc, f"Failed to upload image for item {item_id!r}")


def set_virtual_folder_image(
    base_url: str,
    api_key: str,
    name: str,
    image_path: str,
    timeout: int = _DEFAULT_TIMEOUT,
) -> None:
    """Set the primary image for a virtual folder (library) in Jellyfin.

    Args:
        base_url: Jellyfin server base URL.
        api_key: Jellyfin API key.
        name: Name of the library to update.
        image_path: Absolute path to the local image file to upload.
        timeout: HTTP request timeout.

    """
    try:
        library_id = get_library_id(base_url, api_key, name, timeout=timeout)
        if not library_id:
            logger.info("Cannot set image: Library %r not found or ID unknown.", name)
            return
        _upload_image(base_url, api_key, library_id, image_path, timeout=timeout)
    except RuntimeError as exc:
        logger.info(str(exc))
    except OSError:
        logger.exception("Cannot set image: Failed to read image file %r", image_path)
    else:
        logger.info("Successfully updated cover image for library %r", name)


def set_subfolder_image(
    base_url: str,
    api_key: str,
    library_name: str,
    folder_path: str,
    image_path: str,
    timeout: int = _DEFAULT_TIMEOUT,
) -> None:
    """Set the primary image for a nested subfolder inside a Jellyfin library.

    Looks up the parent library by *library_name*, finds the ``Folder`` item
    whose ``Path`` matches *folder_path*, and uploads *image_path* as its
    ``Primary`` image.

    Args:
        base_url: Jellyfin server base URL.
        api_key: Jellyfin API key.
        library_name: Top-level Jellyfin library name (e.g. ``"Filme"``).
        folder_path: Jellyfin-side path of the subfolder (e.g. ``"/groupings/Filme/Action"``).
        image_path: Absolute path to the local image file to upload.
        timeout: HTTP request timeout.

    """
    try:
        library_id = get_library_id(base_url, api_key, library_name, timeout=timeout)
        if not library_id:
            logger.info(
                "Cannot set subfolder image: parent library %r not found.",
                library_name,
            )
            return
        norm_target = folder_path.rstrip("/")
        folder_id: str | None = None
        for page in _paginate_jellyfin(
            base_url,
            api_key,
            "Items",
            {
                "ParentId": library_id,
                "Recursive": RECURSIVE_TRUE,
                "IncludeItemTypes": "Folder",
                "Fields": "Path",
            },
            limit=_PAGE_LIMIT,
            timeout=timeout,
        ):
            for item in page:
                item_path = item.get("Path")
                if (
                    isinstance(item_path, str)
                    and item_path.rstrip("/") == norm_target
                    and item.get("Id")
                ):
                    folder_id = str(item["Id"])
                    break
            if folder_id:
                break
        if not folder_id:
            logger.info(
                "Cannot set subfolder image: folder %r not yet indexed in library %r",
                folder_path,
                library_name,
            )
            return
        _upload_image(base_url, api_key, folder_id, image_path, timeout=timeout)
    except RuntimeError as exc:
        logger.info(str(exc))
    except OSError:
        logger.exception(
            "Cannot set subfolder image: Failed to read image file %r", image_path
        )
    else:
        logger.info(
            "Successfully updated cover image for subfolder %r in library %r",
            folder_path,
            library_name,
        )


# ---------------------------------------------------------------------------
# Collection (Boxset) helpers
# ---------------------------------------------------------------------------


def create_collection(
    base_url: str,
    api_key: str,
    name: str,
    item_ids: list[str],
    timeout: int = _DEFAULT_TIMEOUT,
) -> str:
    """Create a new Jellyfin Collection (Boxset) with the given items.

    Args:
        base_url: Jellyfin server base URL.
        api_key: Jellyfin API key.
        name: Display name for the collection.
        item_ids: List of Jellyfin item IDs to include in the collection.
        timeout: HTTP request timeout.

    Returns:
        The ``Id`` of the newly created collection.

    Raises:
        RuntimeError: If the API call fails.

    """
    params: dict[str, str] = {"Name": name, "Ids": ",".join(item_ids)}
    data = _post_json(
        f"{base_url}/Collections",
        headers=_auth_headers(api_key),
        params=params,
        timeout=timeout,
        error_prefix=f"Failed to create collection {name!r}",
    )
    collection_id: str | None = data.get("Id")
    if not collection_id:
        msg = f"Collection created but no Id returned for {name!r}"
        raise RuntimeError(msg)
    return collection_id


def find_collection_by_name(
    base_url: str,
    api_key: str,
    name: str,
    timeout: int = _DEFAULT_TIMEOUT,
) -> str | None:
    """Find an existing Jellyfin Collection (Boxset) by name.

    Args:
        base_url: Jellyfin server base URL.
        api_key: Jellyfin API key.
        name: Exact name of the collection to find.
        timeout: HTTP request timeout.

    Returns:
        The collection ``Id`` if found, ``None`` otherwise.

    """
    params: dict[str, Any] = {
        "IncludeItemTypes": "BoxSet",
        "Recursive": RECURSIVE_TRUE,
        "SearchTerm": name,
    }
    for page in _paginate_jellyfin(
        base_url,
        api_key,
        "Items",
        params,
        limit=_PAGE_LIMIT,
        timeout=timeout,
    ):
        for item in page:
            if item.get("Name") == name:
                item_id: str | None = item.get("Id")
                if item_id:
                    return item_id
    return None


def add_to_collection(
    base_url: str,
    api_key: str,
    collection_id: str,
    item_ids: list[str],
    timeout: int = _DEFAULT_TIMEOUT,
) -> None:
    """Add items to an existing Jellyfin Collection.

    Args:
        base_url: Jellyfin server base URL.
        api_key: Jellyfin API key.
        collection_id: ID of the target collection.
        item_ids: List of item IDs to add.
        timeout: HTTP request timeout.

    Raises:
        RuntimeError: If the API call fails.

    """
    if not item_ids:
        return

    params: dict[str, str] = {"Ids": ",".join(item_ids)}
    _post_or_raise(
        f"{base_url}/Collections/{collection_id}/Items",
        headers=_auth_headers(api_key),
        params=params,
        timeout=timeout,
        error_prefix=f"Failed to add items to collection {collection_id!r}",
    )


def remove_from_collection(
    base_url: str,
    api_key: str,
    collection_id: str,
    item_ids: list[str],
    timeout: int = _DEFAULT_TIMEOUT,
) -> None:
    """Remove items from a Jellyfin Collection.

    Args:
        base_url: Jellyfin server base URL.
        api_key: Jellyfin API key.
        collection_id: ID of the collection.
        item_ids: List of item IDs to remove.
        timeout: HTTP request timeout.

    Raises:
        RuntimeError: If the API call fails.

    """
    if not item_ids:
        return

    params: dict[str, str] = {"Ids": ",".join(item_ids)}
    _delete_or_raise(
        f"{base_url}/Collections/{collection_id}/Items",
        headers=_auth_headers(api_key),
        params=params,
        timeout=timeout,
        error_prefix=f"Failed to remove items from collection {collection_id!r}",
    )


def delete_collection(
    base_url: str,
    api_key: str,
    collection_id: str,
    timeout: int = _DEFAULT_TIMEOUT,
) -> None:
    """Delete a Jellyfin Collection (Boxset) by ID.

    Args:
        base_url: Jellyfin server base URL.
        api_key: Jellyfin API key.
        collection_id: ID of the collection to delete.
        timeout: HTTP request timeout.

    Raises:
        RuntimeError: If the API call fails.

    """
    _delete_or_raise(
        f"{base_url}/Items/{collection_id}",
        headers=_auth_headers(api_key),
        timeout=timeout,
        error_prefix=f"Failed to delete collection {collection_id!r}",
    )


def set_collection_image(
    base_url: str,
    api_key: str,
    collection_id: str,
    image_path: str,
    timeout: int = _DEFAULT_TIMEOUT,
) -> None:
    """Set the primary image for a Jellyfin Collection.

    Args:
        base_url: Jellyfin server base URL.
        api_key: Jellyfin API key.
        collection_id: ID of the collection.
        image_path: Absolute path to the local image file to upload.
        timeout: HTTP request timeout.

    """
    try:
        _upload_image(base_url, api_key, collection_id, image_path, timeout=timeout)
    except RuntimeError as exc:
        logger.info(str(exc))
    except OSError:
        logger.exception("Cannot set collection image: Failed to read %r", image_path)
    else:
        logger.info("Successfully updated cover image for collection %r", collection_id)
