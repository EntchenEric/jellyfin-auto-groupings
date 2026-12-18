"""Regression tests for real-Jellyfin compatibility fixes."""

from __future__ import annotations

import base64
from pathlib import Path
from unittest.mock import MagicMock, patch

import jellyfin
import routes
import sync


def test_auth_headers_include_mediabrowser_token_and_legacy_header():
    headers = jellyfin._auth_headers("secret-key")
    assert headers["Authorization"] == 'MediaBrowser Token="secret-key"'
    assert headers["X-Emby-Token"] == "secret-key"


def test_upload_image_sends_base64_encoded_payload(tmp_path):
    raw = b"\x89PNG\r\n\x1a\nfake-png-payload"
    img = tmp_path / "cover.png"
    img.write_bytes(raw)
    resp = MagicMock()
    resp.raise_for_status.return_value = None

    with patch.object(jellyfin.network, "post", return_value=resp) as mock_post:
        jellyfin._upload_image("http://jf", "api-key", "item-1", str(img))

    kwargs = mock_post.call_args.kwargs
    assert kwargs["data"] == base64.b64encode(raw)
    assert kwargs["headers"]["Content-Type"] == "image/png"
    assert kwargs["headers"]["Authorization"] == 'MediaBrowser Token="api-key"'


def test_fetch_jellyfin_endpoint_tags_uses_items_filters():
    with (
        patch.object(
            routes,
            "_paginate_jellyfin",
            side_effect=RuntimeError("Failed to GET http://jf/Tags (Status 404):"),
        ),
        patch.object(
            routes,
            "_get_json_object",
            return_value={"Tags": ["classic", "anime", ""]},
        ) as mock_get,
    ):
        result = routes._fetch_jellyfin_endpoint("http://jf", "key", "Tags")

    assert result == [{"Name": "classic"}, {"Name": "anime"}]
    assert mock_get.call_args.args[0] == "http://jf/Items/Filters"


def test_get_cover_path_finds_png_webp_gif_and_jpg(tmp_path):
    covers = tmp_path / ".covers"
    covers.mkdir()
    save_path = sync.get_cover_path(
        "My Group", str(tmp_path), check_exists=False, ext="png"
    )
    assert save_path is not None
    assert save_path.endswith(".png")
    Path(save_path).write_bytes(b"png-bytes")

    found = sync.get_cover_path("My Group", str(tmp_path), check_exists=True)
    assert found == save_path


def test_metadata_group_watch_state_passes_userid_and_collapse_false():
    sync.clear_library_cache()
    users = [{"Id": "admin-1", "Policy": {"IsAdministrator": True}}]
    with (
        patch.object(sync, "get_users", return_value=users),
        patch.object(sync, "fetch_jellyfin_items", return_value=[]) as mock_fetch,
    ):
        items, err, code = sync._fetch_items_for_metadata_group(
            "Watched Action",
            "genre",
            "Action",
            "",
            "http://jf",
            "key",
            watch_state="watched",
        )

    assert (items, err, code) == ([], None, 200)
    params = mock_fetch.call_args.args[2]
    assert params["Filters"] == "IsPlayed"
    assert params["UserId"] == "admin-1"
    assert params["CollapseBoxSetItems"] == "false"


def test_full_library_fetch_passes_collapse_false_and_optional_userid():
    sync.clear_library_cache()
    with patch.object(sync, "fetch_all_jellyfin_items", return_value=[]) as mock_fetch:
        sync._fetch_full_library("http://jf", "key", "G", user_id="u-42")

    params = mock_fetch.call_args.args[2]
    assert params["CollapseBoxSetItems"] == "false"
    assert params["UserId"] == "u-42"


def test_create_group_symlinks_targets_jellyfin_path_and_cleanup_respects_translation(
    tmp_path,
):
    host_media = tmp_path / "host_media" / "movies"
    host_media.mkdir(parents=True)
    movie_file = host_media / "The Matrix (1999).mkv"
    movie_file.write_bytes(b"video")

    target_base = tmp_path / "groupings"
    group_dir = target_base / "Action"
    group_dir.mkdir(parents=True)

    items = [
        {
            "Id": "1",
            "Name": "The Matrix",
            "Path": "/data/media/movies/The Matrix (1999).mkv",
        },
    ]

    links_created, _ = sync._create_group_symlinks(
        items,
        str(group_dir),
        "Action",
        jellyfin_root="/data/media",
        host_root=str(tmp_path / "host_media"),
        sort_order="",
        dry_run=False,
    )
    assert links_created == 1

    created = group_dir / "The Matrix (1999).mkv"
    assert created.is_symlink()
    assert str(created.readlink()) == "/data/media/movies/The Matrix (1999).mkv"

    # Add a genuinely broken symlink pointing to a missing file
    broken = group_dir / "Missing (2099).mkv"
    broken.symlink_to("/data/media/movies/Missing (2099).mkv")

    deleted = sync.run_cleanup_broken_symlinks(
        {
            "target_path": str(target_base),
            "media_path_in_jellyfin": "/data/media",
            "media_path_on_host": str(tmp_path / "host_media"),
        },
    )
    assert deleted == 1
    assert not broken.is_symlink()
    assert created.is_symlink()


def test_filter_out_virtual_library_items_prevents_feedback_loop():
    items = [
        {"Id": "1", "Path": "/data/media/movies/Matrix.mkv"},
        {"Id": "2", "Path": "/groupings/Action/Matrix.mkv"},
        {"Id": "3", "Path": "/host/groupings/Action/Matrix.mkv"},
    ]
    filtered = sync._filter_out_virtual_library_items(
        items,
        target_base="/host/groupings",
        target_path_in_jellyfin="/groupings",
    )
    assert [i["Id"] for i in filtered] == ["1"]


def test_lookup_provider_id_handles_case_and_aliases():
    assert sync._lookup_provider_id({"anilist": "199"}, "AniList") == "199"
    assert sync._lookup_provider_id({"mal": "16498"}, "MyAnimeList") == "16498"
    assert sync._lookup_provider_id({"MyAnimeList": "16498"}, "mal") == "16498"
    assert sync._lookup_provider_id({"imdb": "tt0133093"}, "Imdb") == "tt0133093"


def test_set_subfolder_image_uploads_to_matching_folder_id(tmp_path):
    cover = tmp_path / "cover.png"
    cover.write_bytes(b"\x89PNG\r\n\x1a\nfake")

    with (
        patch.object(jellyfin, "get_library_id", return_value="lib-filme"),
        patch.object(
            jellyfin,
            "_paginate_jellyfin",
            return_value=iter(
                [
                    [
                        {"Id": "folder-action", "Path": "/groupings/Filme/Action"},
                        {"Id": "folder-other", "Path": "/groupings/Filme/Drama"},
                    ]
                ]
            ),
        ),
        patch.object(jellyfin, "_upload_image") as mock_upload,
    ):
        jellyfin.set_subfolder_image(
            "http://jf",
            "api-key",
            "Filme",
            "/groupings/Filme/Action",
            str(cover),
        )

    mock_upload.assert_called_once_with(
        "http://jf", "api-key", "folder-action", str(cover), timeout=30
    )


def test_auto_set_library_cover_calls_set_subfolder_image_for_nested_group(tmp_path):
    cover = tmp_path / "cover.jpg"
    cover.write_bytes(b"\xff\xd8\xffdummy")

    with patch.object(sync, "set_subfolder_image") as mock_sub:
        sync._auto_set_library_cover(
            "Filme/Action",
            str(cover),
            "http://jf",
            "api-key",
            False,
            True,
            group_dir="/host/Filme/Action",
            target_path_in_jellyfin="/groupings",
        )

    mock_sub.assert_called_once_with(
        "http://jf",
        "api-key",
        "Filme",
        "/groupings/Filme/Action",
        str(cover),
    )


def test_collect_ancestor_categories_three_levels():
    groups = [
        {"name": "Genres/Filme/Action"},
        {"name": "Genres/Filme/Sci-Fi"},
        {"name": "TopLevel"},
        {"name": "CollectionParent/Child", "create_as_collection": True},
    ]
    assert sync._collect_ancestor_categories(groups) == [
        "Genres",
        "Genres/Filme",
    ]


def test_sync_ancestor_category_covers_copies_files_and_calls_jellyfin_api(tmp_path):
    target_base = tmp_path / "groupings"
    (target_base / "Genres" / "Filme" / "Action").mkdir(parents=True)
    covers_dir = target_base / ".covers"
    covers_dir.mkdir(parents=True)

    root_hash = sync.hashlib.md5(b"Genres", usedforsecurity=False).hexdigest()
    mid_hash = sync.hashlib.md5(b"Genres/Filme", usedforsecurity=False).hexdigest()
    root_cover = covers_dir / f"{root_hash}.jpg"
    mid_cover = covers_dir / f"{mid_hash}.png"
    root_cover.write_bytes(b"\xff\xd8\xffroot")
    mid_cover.write_bytes(b"\x89PNG\r\n\x1a\nmid")

    groups = [{"name": "Genres/Filme/Action"}]

    with (
        patch.object(sync, "set_virtual_folder_image") as mock_vf,
        patch.object(sync, "set_subfolder_image") as mock_sub,
    ):
        sync._sync_ancestor_category_covers(
            groups,
            str(target_base),
            "/jf/groupings",
            "http://jf",
            "api-key",
            dry_run=False,
            auto_set_library_covers=True,
        )

    assert (target_base / "Genres" / "poster.jpg").read_bytes() == b"\xff\xd8\xffroot"
    assert (target_base / "Genres" / "folder.jpg").read_bytes() == b"\xff\xd8\xffroot"
    assert (target_base / "Genres" / "Filme" / "poster.png").read_bytes() == (
        b"\x89PNG\r\n\x1a\nmid"
    )
    assert (target_base / "Genres" / "Filme" / "folder.png").read_bytes() == (
        b"\x89PNG\r\n\x1a\nmid"
    )

    mock_vf.assert_called_once_with("http://jf", "api-key", "Genres", str(root_cover))
    mock_sub.assert_called_once_with(
        "http://jf",
        "api-key",
        "Genres",
        "/jf/groupings/Genres/Filme",
        str(mid_cover),
    )


def test_config_validation_accepts_and_validates_category_covers():
    import routes

    valid_cfg = {
        "category_covers": {
            "Genres": {"cover_text": "Genres", "cover_theme": "modern-dark"},
            "Genres/Filme": {"cover_text": "Filme", "cover_theme": "cyberpunk"},
        },
    }
    assert routes._validate_config_types(valid_cfg) == []

    invalid_cfg = {"category_covers": ["not", "an", "object"]}
    errors = routes._validate_config_types(invalid_cfg)
    assert any("category_covers" in e for e in errors)


def test_create_group_symlinks_promotes_dedicated_movie_folder_with_artwork(tmp_path):
    host_root = tmp_path / "host_movies"
    aquaman_dir = host_root / "Aquaman (2018)"
    aquaman_dir.mkdir(parents=True)
    (aquaman_dir / "Aquaman.2018.German.2160p.mkv").write_bytes(b"video")
    (aquaman_dir / "folder.jpg").write_bytes(b"\xff\xd8\xffposter")
    (aquaman_dir / "backdrop.jpg").write_bytes(b"\xff\xd8\xffbackdrop")

    # Multi-version movie in one dedicated folder should produce 1 folder symlink
    antman_dir = host_root / "Ant-Man (2015)"
    antman_dir.mkdir(parents=True)
    (antman_dir / "Ant.Man.2015.1080p.mkv").write_bytes(b"v1")
    (antman_dir / "Ant-Man.2015.2160p.mkv").write_bytes(b"v2")
    (antman_dir / "folder.jpg").write_bytes(b"\xff\xd8\xffposter")

    group_dir = tmp_path / "groupings" / "Action"
    group_dir.mkdir(parents=True)

    items = [
        {
            "Id": "1",
            "Name": "Aquaman",
            "Type": "Movie",
            "Path": "/data/movies/Aquaman (2018)/Aquaman.2018.German.2160p.mkv",
        },
        {
            "Id": "2a",
            "Name": "Ant-Man",
            "Type": "Movie",
            "Path": "/data/movies/Ant-Man (2015)/Ant.Man.2015.1080p.mkv",
        },
        {
            "Id": "2b",
            "Name": "Ant-Man",
            "Type": "Movie",
            "Path": "/data/movies/Ant-Man (2015)/Ant-Man.2015.2160p.mkv",
        },
    ]

    links_created, _ = sync._create_group_symlinks(
        items,
        str(group_dir),
        "Action",
        jellyfin_root="/data/movies",
        host_root=str(host_root),
        sort_order="",
        dry_run=False,
    )

    assert links_created == 2
    assert (group_dir / "Aquaman (2018)").is_symlink()
    assert str((group_dir / "Aquaman (2018)").readlink()) == (
        "/data/movies/Aquaman (2018)"
    )
    assert (group_dir / "Ant-Man (2015)").is_symlink()
    assert str((group_dir / "Ant-Man (2015)").readlink()) == (
        "/data/movies/Ant-Man (2015)"
    )


def test_create_group_symlinks_keeps_file_symlink_for_flat_movie_directory(tmp_path):
    flat_dir = tmp_path / "flat_movies"
    flat_dir.mkdir(parents=True)
    for name in ("MovieA.mkv", "MovieB.mkv", "MovieC.mkv"):
        (flat_dir / name).write_bytes(b"video")

    group_dir = tmp_path / "groupings" / "Flat"
    group_dir.mkdir(parents=True)

    items = [
        {
            "Id": "1",
            "Name": "MovieA",
            "Type": "Movie",
            "Path": str(flat_dir / "MovieA.mkv"),
        },
    ]

    links_created, _ = sync._create_group_symlinks(
        items,
        str(group_dir),
        "Flat",
        jellyfin_root="",
        host_root="",
        sort_order="",
        dry_run=False,
    )

    assert links_created == 1
    assert (group_dir / "MovieA.mkv").is_symlink()
    assert str((group_dir / "MovieA.mkv").readlink()) == str(flat_dir / "MovieA.mkv")


def test_fetch_items_for_collection_group_preserves_boxset_order():
    boxsets = [
        {"Id": "bs-mcu", "Name": "Marvel Cinematic Universe (Chronologisch)"},
    ]
    mcu_items = [
        {"Id": "m1", "Name": "Captain America", "Type": "Movie", "Path": "/m/cap.mkv"},
        {"Id": "m2", "Name": "Captain Marvel", "Type": "Movie", "Path": "/m/cm.mkv"},
    ]

    with (
        patch.object(sync, "fetch_jellyfin_items", return_value=boxsets),
        patch.object(sync, "_resolve_watch_state_user_id", return_value="u-1"),
        patch.object(sync, "fetch_all_jellyfin_items", return_value=mcu_items),
    ):
        items, err, code = sync._fetch_items_for_collection_group(
            "Filmreihen/MCU (Chronologisch)",
            "Marvel Cinematic Universe (Chronologisch)",
            "collection_order",
            "http://jf",
            "api-key",
        )

    assert err is None
    assert code == 200
    assert [i["Name"] for i in items] == ["Captain America", "Captain Marvel"]


def test_match_year_supports_decade_range():
    assert sync._year_value_needs_local_match("year", "1980-1989") is True
    assert sync._match_year(1985, "1980-1989") is True
    assert sync._match_year(1980, "1980-1989") is True
    assert sync._match_year(1989, "1980-1989") is True
    assert sync._match_year(1979, "1980-1989") is False
    assert sync._match_year(1990, "1980-1989") is False
