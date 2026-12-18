#!/usr/bin/env bash
# Generate realistic test media (movies + TV shows + NFO metadata) for E2E tests.
# Requires: ffmpeg, python3
# Usage: ./e2e/generate_test_media.sh

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
MEDIA_DIR="$SCRIPT_DIR/test_media"
OUTPUT_DIR="$SCRIPT_DIR/test_output"

mkdir -p "$MEDIA_DIR/movies" "$MEDIA_DIR/tvshows" "$OUTPUT_DIR"
# Ensure the non-root container user (appuser, uid 1000) can write symlinks and covers
chmod 777 "$OUTPUT_DIR" 2>/dev/null || true

python3 - "$MEDIA_DIR" <<'PY'
import shutil
import subprocess
import sys
from pathlib import Path

media_dir = Path(sys.argv[1])
movies_dir = media_dir / "movies"
tv_dir = media_dir / "tvshows"

tpl = media_dir / ".template.mkv"
if not tpl.exists():
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-f", "lavfi", "-i", "color=c=blue:s=320x240:d=2",
            "-f", "lavfi", "-i", "anullsrc=r=44100:cl=mono", "-t", "2",
            "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "32k",
            str(tpl),
        ],
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )

movies = [
    ("The Matrix", 1999, ["Action", "Sci-Fi"], "Lana Wachowski", ["Keanu Reeves", "Laurence Fishburne"], "Warner Bros.", ["cyberpunk", "classic"], 8.7, "tt0133093", "603", None),
    ("John Wick", 2014, ["Action", "Thriller"], "Chad Stahelski", ["Keanu Reeves", "Ian McShane"], "Lionsgate", ["revenge", "classic"], 7.4, "tt2911666", "245891", None),
    ("Interstellar", 2014, ["Sci-Fi", "Drama"], "Christopher Nolan", ["Matthew McConaughey", "Anne Hathaway"], "Warner Bros.", ["space"], 8.7, "tt0816692", "157336", None),
    ("Inception", 2010, ["Action", "Sci-Fi", "Thriller"], "Christopher Nolan", ["Leonardo DiCaprio", "Joseph Gordon-Levitt"], "Warner Bros.", ["dreams"], 8.8, "tt1375666", "27205", None),
    ("The Grand Budapest Hotel", 2014, ["Comedy", "Drama"], "Wes Anderson", ["Ralph Fiennes", "Tony Revolori"], "Fox Searchlight", ["quirky"], 8.1, "tt2278388", "120467", None),
    ("Spirited Away", 2001, ["Animation", "Fantasy"], "Hayao Miyazaki", ["Rumi Hiiragi"], "Studio Ghibli", ["anime", "classic"], 8.6, "tt0245429", "129", "199"),
    ("Blade Runner", 1982, ["Sci-Fi", "Drama"], "Ridley Scott", ["Harrison Ford", "Rutger Hauer"], "Warner Bros.", ["cyberpunk"], 8.1, "tt0083658", "78", None),
]

for title, year, genres, director, actors, studio, tags, rating, imdb_id, tmdb_id, anime_id in movies:
    mdir = movies_dir / f"{title} ({year})"
    mdir.mkdir(parents=True, exist_ok=True)
    mkv = mdir / f"{title} ({year}).mkv"
    if not mkv.exists():
        shutil.copy2(tpl, mkv)
    genres_xml = "\n".join(f"  <genre>{g}</genre>" for g in genres)
    tags_xml = "\n".join(f"  <tag>{t}</tag>" for t in tags)
    actors_xml = "\n".join(f"  <actor><name>{a}</name><type>Actor</type></actor>" for a in actors)
    extra_ids = ""
    if anime_id:
        extra_ids = (
            f'  <uniqueid type="anilist">{anime_id}</uniqueid>\n'
            f'  <uniqueid type="mal">{anime_id}</uniqueid>\n'
        )
    (mdir / f"{title} ({year}).nfo").write_text(
        f"""<?xml version="1.0" encoding="utf-8" standalone="yes"?>
<movie>
  <title>{title}</title>
  <year>{year}</year>
  <premiered>{year}-06-15</premiered>
  <rating>{rating}</rating>
  <imdbid>{imdb_id}</imdbid>
  <tmdbid>{tmdb_id}</tmdbid>
  <uniqueid type="imdb" default="true">{imdb_id}</uniqueid>
  <uniqueid type="tmdb">{tmdb_id}</uniqueid>
{extra_ids}  <director>{director}</director>
  <studio>{studio}</studio>
{genres_xml}
{tags_xml}
{actors_xml}
</movie>
""",
        encoding="utf-8",
    )

shows = [
    ("Breaking Bad", 2008, ["Drama", "Crime"], ["Bryan Cranston", "Aaron Paul"], "AMC", ["classic"], 9.5, "tt0903747", "1396", None),
    ("Andor", 2022, ["Sci-Fi", "Action", "Drama"], ["Diego Luna"], "Lucasfilm", ["space"], 8.4, "tt9253284", "83867", None),
    ("Attack on Titan", 2013, ["Animation", "Action"], ["Yuki Kaji"], "Wit Studio", ["anime"], 9.1, "tt2560140", "1429", "16498"),
]

for title, year, genres, actors, studio, tags, rating, imdb_id, tmdb_id, anime_id in shows:
    sdir = tv_dir / f"{title} ({year})"
    epdir = sdir / "Season 01"
    epdir.mkdir(parents=True, exist_ok=True)
    mkv = epdir / f"{title} S01E01.mkv"
    if not mkv.exists():
        shutil.copy2(tpl, mkv)
    genres_xml = "\n".join(f"  <genre>{g}</genre>" for g in genres)
    tags_xml = "\n".join(f"  <tag>{t}</tag>" for t in tags)
    actors_xml = "\n".join(f"  <actor><name>{a}</name><type>Actor</type></actor>" for a in actors)
    extra_ids = ""
    if anime_id:
        extra_ids = (
            f'  <uniqueid type="anilist">{anime_id}</uniqueid>\n'
            f'  <uniqueid type="mal">{anime_id}</uniqueid>\n'
        )
    (sdir / "tvshow.nfo").write_text(
        f"""<?xml version="1.0" encoding="utf-8" standalone="yes"?>
<tvshow>
  <title>{title}</title>
  <year>{year}</year>
  <premiered>{year}-01-20</premiered>
  <rating>{rating}</rating>
  <imdb_id>{imdb_id}</imdb_id>
  <tmdbid>{tmdb_id}</tmdbid>
  <uniqueid type="imdb" default="true">{imdb_id}</uniqueid>
  <uniqueid type="tmdb">{tmdb_id}</uniqueid>
{extra_ids}  <studio>{studio}</studio>
{genres_xml}
{tags_xml}
{actors_xml}
</tvshow>
""",
        encoding="utf-8",
    )

print(f"Generated {len(movies)} movies and {len(shows)} TV shows in {media_dir}")
PY
