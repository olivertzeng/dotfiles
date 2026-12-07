#!/usr/bin/env python3
"""
yt.py - YouTube + Niconico Playlist Downloader

Dependencies:
    sudo pacman -S python-rich python-requests python-mutagen yt-dlp ffmpeg

Options:
    -c, --check         Check existing songs for SponsorBlock changes, missing lyrics,
                        AND missing/corrupt thumbnails
    --check-sb          Check existing songs for SponsorBlock changes only
    --check-lyrics      Check existing songs for missing lyrics only
    --check-thumbnail   Check existing songs for missing/corrupt thumbnails only
    --wipe-lyrics       Delete all .lrc files and embedded lyrics, then re-fetch for all songs
    --wipe-thumbnail    Strip all embedded thumbnails and re-embed for all songs
"""

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from threading import BoundedSemaphore
from urllib.parse import parse_qs, urlparse

import requests
from mutagen.mp4 import MP4, MP4Cover
from rich.console import Console
from rich.progress import (
    BarColumn,
    MofNCompleteColumn,
    Progress,
    SpinnerColumn,
    TaskProgressColumn,
    TextColumn,
    TimeRemainingColumn,
)

# ============================================================
# Config
# ============================================================
PARALLEL_DOWNLOADS = 4
SB_CONCURRENCY = 16
SB_API_DELAY = 0.05
TIMEOUT = 300
MAX_FILENAME_BYTES = 240  # Leave headroom under Linux NAME_MAX (255 bytes)

CONFIG_PATH = Path.home() / ".config" / "yt-dlp" / "config"
YT_API_KEY_PATH = Path.home() / ".config" / "yt-dlp" / "youtube_api_key"
INDEX_FILE = ".yt_index.json"
STAGING_DIR = ".staging"

# True = newest added to playlist/mylist first when merging Niconico into YouTube order
# False = oldest added first
SORT_NEWEST_FIRST = True

# Subtitle languages to fetch, ordered by preference for selection scoring
LYRIC_SUB_LANGS = "en,en-orig,ja,zh-Hant,zh-TW,zh-Hans,zh-CN,zh"
LYRIC_LANG_PREF = ["en", "zh-hant", "zh-tw", "ja", "zh-hans", "zh-cn", "zh"]

ALIASES: dict[str, str] = {
    "homebrew": "https://www.youtube.com/playlist?list=PLNv1Xy2Vg8K1kjniRx00Tbtqh7Ob30m5v",
    "h": "https://www.youtube.com/playlist?list=PLNv1Xy2Vg8K1kjniRx00Tbtqh7Ob30m5v",
    "topgrade": "https://www.youtube.com/playlist?list=PLNv1Xy2Vg8K2foVHjRnuc3t44TGfeo0Ft",
    "t": "https://www.youtube.com/playlist?list=PLNv1Xy2Vg8K2foVHjRnuc3t44TGfeo0Ft",
    "kyuKurarin": "https://www.youtube.com/playlist?list=PLNv1Xy2Vg8K33VK5QZdyZy6OUsLljItgp",
    "k": "https://www.youtube.com/playlist?list=PLNv1Xy2Vg8K33VK5QZdyZy6OUsLljItgp",
}

DIR_ALIASES: dict[str, str] = {
    "homebrew": ALIASES["homebrew"],
    "topgrade": ALIASES["topgrade"],
    "kyuKurarin": ALIASES["kyuKurarin"],
}

# Public Niconico mylists paired with each YouTube playlist
NICO_PLAYLISTS: dict[str, str] = {
    ALIASES["topgrade"]: "https://www.nicovideo.jp/mylist/79775847",
    ALIASES["kyuKurarin"]: "https://www.nicovideo.jp/mylist/79775846",
    ALIASES["homebrew"]: "https://www.nicovideo.jp/mylist/79775848",
}

PLAYLIST_YEAR: dict[str, str] = {
    "https://www.youtube.com/playlist?list=PLNv1Xy2Vg8K1kjniRx00Tbtqh7Ob30m5v": "2024",
    "https://www.youtube.com/playlist?list=PLNv1Xy2Vg8K2foVHjRnuc3t44TGfeo0Ft": "2024",
    "https://www.youtube.com/playlist?list=PLNv1Xy2Vg8K33VK5QZdyZy6OUsLljItgp": "2025",
}

NICO_ID_RE = re.compile(r"^(?:sm|nm|so)\d+$")
YT_ID_RE = re.compile(r"^[a-zA-Z0-9_-]{11}$")
ID_RE = re.compile(r"\[((?:sm|nm|so)\d+|[a-zA-Z0-9_-]{11})]")

INVALID_TITLES: frozenset[str] = frozenset(
    {
        "",
        "Unknown",
        "[Deleted video]",
        "[Private video]",
        "[Unavailable video]",
    }
)
INVALID_ARTISTS: frozenset[str] = frozenset({"", "Unknown", "NA", "None"})

sb_sem = BoundedSemaphore(SB_CONCURRENCY)
console = Console(highlight=False)


# ============================================================
# Data
# ============================================================
@dataclass
class RemoteSong:
    id: str
    track: int
    title: str
    source: str = "youtube"  # "youtube" | "nicovideo"
    artist: str = ""
    upload_year: str = ""
    description: str = ""
    thumbnail_url: str = ""
    added_at: float = 0.0
    source_order: int = 0


# ============================================================
# Source, ID & Validation Helpers
# ============================================================
def detect_source_from_id(vid: str) -> str:
    return "nicovideo" if NICO_ID_RE.match(vid) else "youtube"


def get_video_url(vid: str, source: str | None = None) -> str:
    src = source or detect_source_from_id(vid)
    if src == "nicovideo":
        return f"https://www.nicovideo.jp/watch/{vid}"
    return f"https://www.youtube.com/watch?v={vid}"


def is_valid_title(title: str | None) -> bool:
    return bool(title and title.strip() not in INVALID_TITLES)


def is_valid_artist(artist: str | None) -> bool:
    return bool(artist and artist.strip() not in INVALID_ARTISTS)


def _extract_title_from_filename(path: Path, vid: str) -> str:
    stem = path.stem
    m = re.match(r"^(?:\d+\s*-\s*)?(.*?)\s*\[" + re.escape(vid) + r"\]$", stem)
    if m:
        candidate = m.group(1).strip()
        if is_valid_title(candidate):
            return candidate
    return ""


def backfill_from_local(song: RemoteSong, path: Path) -> None:
    """Fallback: recover title/artist from existing local .m4a tags or filename."""
    if is_valid_title(song.title) and is_valid_artist(song.artist):
        return
    try:
        audio = MP4(path)
        tags = audio.tags or {}
        if not is_valid_title(song.title):
            nam = tags.get("\xa9nam", [])
            if nam and is_valid_title(nam[0]):
                song.title = nam[0].strip()
        if not is_valid_artist(song.artist):
            art = tags.get("\xa9ART", [])
            if art and is_valid_artist(art[0]):
                song.artist = art[0].strip()
    except Exception:
        pass

    if not is_valid_title(song.title):
        fname_title = _extract_title_from_filename(path, song.id)
        if fname_title:
            song.title = fname_title


def truncate_utf8(text: str, max_bytes: int, suffix: str = "...") -> str:
    """Truncate text so its UTF-8 representation never exceeds max_bytes."""
    if max_bytes <= 0:
        return ""
    encoded = text.encode("utf-8")
    if len(encoded) <= max_bytes:
        return text
    suffix_bytes = suffix.encode("utf-8")
    if max_bytes <= len(suffix_bytes):
        return encoded[:max_bytes].decode("utf-8", errors="ignore")
    cut = max_bytes - len(suffix_bytes)
    truncated = encoded[:cut].decode("utf-8", errors="ignore").rstrip()
    return f"{truncated}{suffix}"


# ============================================================
# Utilities
# ============================================================
def extract_id(filename: str) -> str | None:
    m = ID_RE.search(filename)
    return m.group(1) if m else None


def _unlink_with_lrc(path: Path) -> None:
    """Hard-delete an m4a file and its associated .lrc sidecar."""
    path.unlink()
    lrc = path.with_suffix(".lrc")
    if lrc.exists():
        lrc.unlink()


def scan_and_clean(
    work_dir: Path,
    remote_ids: set[str],
    protect_nico_fallback: bool = False,
) -> dict[str, Path]:
    """Scan work_dir for .m4a files; delete orphans/duplicates, return valid map."""
    id_to_files: dict[str, list[Path]] = {}
    no_id_files: list[Path] = []

    for f in work_dir.glob("*.m4a"):
        if ".temp." in f.name or ".part" in f.name:
            continue
        vid = extract_id(f.name)
        if vid:
            id_to_files.setdefault(vid, []).append(f)
        else:
            no_id_files.append(f)

    result: dict[str, Path] = {}
    removed = 0

    def _delete(f: Path) -> bool:
        nonlocal removed
        try:
            _unlink_with_lrc(f)
            removed += 1
            return True
        except OSError:
            return False

    for f in no_id_files:
        console.log(f"[yellow]No ID, deleting:[/yellow] {f.name}")
        _delete(f)

    for vid, files in id_to_files.items():
        if vid not in remote_ids:
            if protect_nico_fallback and detect_source_from_id(vid) == "nicovideo":
                console.log(
                    f"[yellow]⚠ Protected Niconico (mylist fetch failed):[/yellow] {files[0].name}"
                )
                continue
            for f in files:
                console.log(f"[yellow]Not in playlist, deleting:[/yellow] {f.name}")
                _delete(f)
        elif len(files) == 1:
            result[vid] = files[0]
        else:
            files.sort()
            result[vid] = files[0]
            for f in files[1:]:
                console.log(f"[yellow]Duplicate ID {vid}, deleting:[/yellow] {f.name}")
                _delete(f)

    if removed:
        console.log(f"[yellow]Removed {removed} file(s)[/yellow]")

    return result


TEMP_EXTS: frozenset[str] = frozenset(
    {
        ".temp.m4a",
        ".part",
        ".ytdl",
        ".f140.m4a",
        ".f251.webm",
        ".f140.webm",
        ".info.json",
    }
)
ART_EXTS: frozenset[str] = frozenset({".jpg", ".jpeg", ".webp", ".png"})
KILL_EXTS = TEMP_EXTS | ART_EXTS

# Filenames that must never be deleted (album covers, folder art, etc.)
# Case-insensitive matching is applied in cleanup()
PROTECTED_IMAGES: frozenset[str] = frozenset(
    {
        "cover.png",
        "cover.jpg",
    }
)


def cleanup(work_dir: Path, vid: str | None = None) -> int:
    """Remove temp/art files (hard delete — these are build artifacts)."""
    removed = 0
    for f in work_dir.iterdir():
        if not f.is_file():
            continue
        if vid is not None and f"[{vid}]" not in f.name:
            continue
        if f.name.startswith("cover."):
            continue
        if f.name.lower() in PROTECTED_IMAGES:
            continue
        if any(f.name.endswith(e) for e in KILL_EXTS):
            try:
                f.unlink()
                removed += 1
            except OSError:
                pass
    return removed


def cleanup_subtitle_temps(work_dir: Path) -> int:
    """Remove leftover .temp_subs_* files from interrupted lyrics fetches."""
    removed = 0
    for f in work_dir.glob(".temp_subs_*"):
        try:
            f.unlink()
            removed += 1
        except OSError:
            pass
    return removed


def run(
    cmd: list[str], timeout: int = TIMEOUT, cwd: Path | None = None
) -> tuple[bool, str]:
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, cwd=cwd)
        return r.returncode == 0, r.stdout + r.stderr
    except subprocess.TimeoutExpired:
        return False, f"timed out after {timeout}s"
    except Exception as e:
        return False, str(e)


def make_progress() -> Progress:
    return Progress(
        SpinnerColumn(),
        TextColumn("[bold]{task.description}"),
        BarColumn(),
        MofNCompleteColumn(),
        TaskProgressColumn(),
        TimeRemainingColumn(),
        console=console,
    )


# ============================================================
# Thumbnail
# ============================================================
def has_thumbnail(path: Path) -> bool:
    try:
        audio = MP4(path)
        return bool(audio.tags and "covr" in audio.tags and len(audio.tags["covr"]) > 0)
    except Exception:
        return False


def _fetch_nico_thumb_url(vid: str) -> str:
    """Fetch thumbnail URL for a Niconico video via official getthumbinfo API."""
    try:
        r = requests.get(f"https://ext.nicovideo.jp/api/getthumbinfo/{vid}", timeout=10)
        if r.status_code != 200:
            return ""
        root = ET.fromstring(r.text)
        if root.attrib.get("status") != "ok":
            return ""
        thumb_el = root.find(".//thumbnail_url")
        if thumb_el is not None and thumb_el.text:
            base = thumb_el.text.strip()
            # Niconico often serves higher-res ".L" variant; try it first in caller
            return base
    except Exception:
        pass
    return ""


def fetch_thumbnail(song: RemoteSong, work_dir: Path) -> Path | None:
    vid = song.id
    urls: list[str] = []

    if song.source == "nicovideo":
        if song.thumbnail_url:
            urls.append(song.thumbnail_url)
        api_thumb = _fetch_nico_thumb_url(vid)
        if api_thumb:
            if not api_thumb.endswith(".L"):
                urls.append(f"{api_thumb}.L")
            urls.append(api_thumb)
    else:
        urls.extend(
            [
                f"https://img.youtube.com/vi/{vid}/maxresdefault.jpg",
                f"https://img.youtube.com/vi/{vid}/hqdefault.jpg",
                f"https://img.youtube.com/vi/{vid}/mqdefault.jpg",
            ]
        )
        if song.thumbnail_url and song.thumbnail_url not in urls:
            urls.append(song.thumbnail_url)

    for url in urls:
        try:
            r = requests.get(url, timeout=10)
            if r.status_code == 200 and len(r.content) > 1000:
                is_png = r.content.startswith(b"\x89PNG\r\n\x1a\n")
                ext = "png" if is_png else "jpg"
                thumb_path = work_dir / f".thumb_{vid}.{ext}"
                with open(thumb_path, "wb") as f:
                    f.write(r.content)
                return thumb_path
        except Exception:
            continue
    return None


def embed_thumbnail(path: Path, thumb_path: Path) -> bool:
    try:
        audio = MP4(path)
        if audio.tags is None:
            audio.add_tags()
        data = thumb_path.read_bytes()
        fmt = (
            MP4Cover.FORMAT_PNG
            if data.startswith(b"\x89PNG\r\n\x1a\n")
            else MP4Cover.FORMAT_JPEG
        )
        audio.tags["covr"] = [MP4Cover(data, imageformat=fmt)]
        audio.save()
        return True
    except Exception:
        return False


# ============================================================
# Lyrics
# ============================================================
def has_lyrics(path: Path) -> bool:
    """Check if an m4a has lyrics via external .lrc sidecar or embedded tag."""
    if path.with_suffix(".lrc").exists():
        return True
    try:
        audio = MP4(path)
        tags = audio.tags or {}
        lyr = tags.get("\xa9lyr", [])
        return bool(lyr and lyr[0].strip())
    except Exception:
        return False


def _lyric_lang_score(path: Path) -> int:
    """Score a subtitle file by language preference (lower = better)."""
    name = path.name.lower()
    for i, pref in enumerate(LYRIC_LANG_PREF):
        if f".{pref}." in name or f".{pref}-" in name:
            return i
    return 999


def clean_and_convert_lyrics(content: str) -> str | None:
    """Convert WEBVTT to standard LRC format if needed."""
    content = content.strip()
    if not content:
        return None

    # --- WEBVTT → LRC conversion ---
    if "WEBVTT" in content:
        lines = content.splitlines()
        lrc_lines: list[str] = []
        time_pat = re.compile(r"(?:(\d{2,}):)?(\d{2}):(\d{2})\.(\d{3})\s*-->")

        i = 0
        while i < len(lines):
            line = lines[i].strip()
            match = time_pat.search(line)
            if match:
                hrs = int(match.group(1) or "0")
                mins = int(match.group(2))
                secs = match.group(3)
                ms = match.group(4)

                total_mins = mins + hrs * 60
                lrc_time = f"[{total_mins:02d}:{secs}.{ms[:2]}]"

                text_parts: list[str] = []
                i += 1
                while (
                    i < len(lines)
                    and lines[i].strip()
                    and not time_pat.search(lines[i])
                ):
                    clean_line = re.sub(r"<[^>]+>", "", lines[i]).strip()
                    if clean_line:
                        text_parts.append(clean_line)
                    i += 1

                lyric_text = " ".join(text_parts)
                if lyric_text:
                    lrc_lines.append(f"{lrc_time} {lyric_text}")
                continue
            i += 1

        if not lrc_lines:
            return None
        return "\n".join(lrc_lines)

    # Already LRC — strip stray HTML/VTT tags
    cleaned = re.sub(r"<[^>]+>", "", content)

    text_only = re.sub(r"\[\d{2}:\d{2}\.\d{2,3}\]", "", cleaned)
    text_only = re.sub(r"\[.*?\]", "", text_only).strip()
    if not text_only:
        return None

    return cleaned


def fetch_lrclib(song: RemoteSong) -> str | None:
    """Fetch synced lyrics from LRCLIB as a fallback."""
    if not is_valid_artist(song.artist) or not is_valid_title(song.title):
        return None

    clean_title = re.sub(
        r"\s*[\(\[].*?[\)\]]"
        r"|\s*feat\..*$"
        r"|\s*ft\..*$",
        "",
        song.title,
        flags=re.IGNORECASE,
    ).strip()

    params = {
        "track_name": clean_title,
        "artist_name": song.artist,
    }

    try:
        r = requests.get(
            "https://lrclib.net/api/get",
            params=params,
            headers={
                "User-Agent": "yt-playlist-downloader/1.0 (github.com/olivertzeng)"
            },
            timeout=10,
        )
        if r.status_code == 404:
            return None
        r.raise_for_status()

        data = r.json()
        synced = data.get("syncedLyrics", "")
        if synced and synced.strip():
            return synced.strip()

        return None
    except Exception:
        return None


def do_lyrics(
    song: RemoteSong, m4a_path: Path, work_dir: Path, temp_dir: Path | None = None
) -> tuple[bool, str]:
    """Fetch lyrics with a two-tier strategy (YouTube manual subs -> LRCLIB)."""
    sub_dir = temp_dir or work_dir
    temp_prefix = sub_dir / f".temp_subs_{song.id}"
    url = get_video_url(song.id, song.source)

    content: str | None = None
    source = ""

    # --- Tier 1: YouTube manual subtitles ---
    if song.source == "youtube":
        run(
            [
                "yt-dlp",
                "--skip-download",
                "--write-subs",
                "--sub-langs",
                LYRIC_SUB_LANGS,
                "--convert-subs",
                "lrc",
                "-o",
                str(temp_prefix),
                url,
            ],
            timeout=45,
        )

        subs = sorted(
            sub_dir.glob(f".temp_subs_{song.id}*.lrc"), key=_lyric_lang_score
        )
        if subs:
            for sub_file in subs:
                try:
                    raw = sub_file.read_text(encoding="utf-8").strip()
                    converted = clean_and_convert_lyrics(raw)
                    if converted:
                        content = converted
                        source = "youtube"
                        break
                except Exception:
                    continue

    # --- Tier 2: LRCLIB fallback ---
    if not source:
        lrclib_result = fetch_lrclib(song)
        if lrclib_result:
            content = f"[by:lrclib]\n{lrclib_result}"
            source = "lrclib"

    # --- Write to disk if we got anything ---
    success = False
    if content and source:
        try:
            audio = MP4(m4a_path)
            if audio.tags is None:
                audio.add_tags()
            audio.tags["\xa9lyr"] = [content]
            audio.save()

            m4a_path.with_suffix(".lrc").write_text(content, encoding="utf-8")
            success = True
        except Exception:
            success = False

    for f in sub_dir.glob(f".temp_subs_{song.id}*"):
        f.unlink(missing_ok=True)

    return success, source


def wipe_all_lyrics(work_dir: Path) -> None:
    """Delete all .lrc sidecar files and remove embedded lyrics from all .m4a files."""
    lrc_count = 0
    for lrc_file in work_dir.glob("*.lrc"):
        lrc_file.unlink()
        lrc_count += 1
    console.print(f"  Deleted {lrc_count} .lrc file(s)")

    m4a_count = 0
    for m4a_file in work_dir.glob("*.m4a"):
        try:
            audio = MP4(m4a_file)
            if audio.tags and "\xa9lyr" in audio.tags:
                del audio.tags["\xa9lyr"]
                audio.save()
                m4a_count += 1
        except Exception:
            pass
    console.print(f"  Cleared embedded lyrics from {m4a_count} .m4a file(s)")
    console.print("[green]Lyrics wiped. They will be re-fetched during sync.[/green]")


def wipe_all_thumbnails(work_dir: Path) -> None:
    """Strip all embedded thumbnails from all .m4a files so they are re-embedded on next sync."""
    wiped = 0
    for m4a_file in work_dir.glob("*.m4a"):
        try:
            audio = MP4(m4a_file)
            if audio.tags and "covr" in audio.tags:
                del audio.tags["covr"]
                audio.save()
                wiped += 1
        except Exception:
            pass
    console.print(f"  Stripped thumbnails from {wiped} .m4a file(s)")
    console.print(
        "[green]Thumbnails wiped. They will be re-embedded during sync.[/green]"
    )


# ============================================================
# Metadata Extraction
# ============================================================
def _apply_info_dict(song: RemoteSong, d: dict) -> RemoteSong:
    """Apply metadata fields from a yt-dlp info dict to a RemoteSong."""
    artist = d.get("uploader") or d.get("channel") or ""
    if artist.endswith(" - Topic"):
        artist = artist[:-8]
    if is_valid_artist(artist):
        song.artist = artist.strip()

    upload_date = d.get("upload_date", "")
    if len(upload_date) >= 4:
        song.upload_year = upload_date[:4]

    desc = d.get("description", "")
    if desc:
        song.description = desc

    title = d.get("title", "")
    if is_valid_title(title):
        song.title = title.strip()

    thumb = d.get("thumbnail", "")
    if thumb:
        song.thumbnail_url = thumb

    return song


def _read_info_json(song: RemoteSong, work_dir: Path) -> RemoteSong:
    """Read .info.json written by yt-dlp, update song fields, delete the file."""
    for f in work_dir.glob("*.info.json"):
        if f"[{song.id}]" not in f.name:
            continue
        try:
            with open(f, encoding="utf-8") as fh:
                song = _apply_info_dict(song, json.loads(fh.read()))
        except Exception:
            pass
        finally:
            f.unlink(missing_ok=True)
        break
    return song


def _fetch_metadata(song: RemoteSong) -> RemoteSong:
    """Fetch full metadata for one video (no download)."""
    url = get_video_url(song.id, song.source)
    ok, out = run(["yt-dlp", "-j", "--skip-download", url], timeout=45)
    if not ok or not out.strip():
        return song
    for line in reversed(out.strip().split("\n")):
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            song = _apply_info_dict(song, json.loads(line))
        except json.JSONDecodeError:
            continue
        break
    return song


# ============================================================
# Tasks
# ============================================================
def _extract_error_summary(output: str) -> str:
    lines = [ln.strip() for ln in output.splitlines() if ln.strip()]
    for ln in reversed(lines):
        if "ERROR:" in ln or "Errno" in ln or "timed out" in ln:
            return ln
    return lines[-1] if lines else "unknown error"


def do_download(
    song: RemoteSong, album: str, work_dir: Path
) -> tuple[RemoteSong, bool, str]:
    base_url = get_video_url(song.id, song.source)
    urls = (
        [base_url, f"https://web.archive.org/web/{base_url}"]
        if song.source == "youtube"
        else [base_url]
    )

    # Plan A: Download using pure ID-based temporary filenames to avoid NAME_MAX (Errno 36).
    # Keep [%(id)s] brackets so _read_info_json(), cleanup(), and scan_and_clean() match cleanly.
    cmd_base = [
        "yt-dlp",
        "--config-location",
        str(CONFIG_PATH),
        "--downloader-args",
        "aria2c:-x 4 -s 4 -k 1M",
        "--parse-metadata",
        f"{album}:%(meta_album)s",
        "--parse-metadata",
        f"{song.track}:%(meta_track)s",
        "-o",
        "[%(id)s].%(ext)s",
        "--no-mtime",
        "--no-write-thumbnail",
        "--no-embed-thumbnail",
        "--write-info-json",
    ]

    errors: list[str] = []
    for i, url in enumerate(urls):
        ok, out = run(cmd_base + [url], cwd=work_dir)
        if ok:
            song = _read_info_json(song, work_dir)
        cleanup(work_dir, song.id)
        if ok:
            existing = [f for f in work_dir.glob("*.m4a") if f"[{song.id}]" in f.name]
            if existing:
                return song, True, ""
            return song, False, "File not found after download"

        err_msg = _extract_error_summary(out)
        errors.append(err_msg)
        # Do not waste time hitting web.archive.org for local FS errors or timeouts
        if i == 0 and ("Errno 36" in out or "timed out" in out):
            break

    return song, False, " | fallback: ".join(errors)


def do_metadata(
    path: Path, song: RemoteSong, album: str, album_year: str
) -> tuple[bool, bool]:
    try:
        audio = MP4(path)
        if audio.tags is None:
            audio.add_tags()

        desired: dict[str, object] = {
            "\xa9alb": [album],
            "aART": ["olivertzeng"],
            "trkn": [(song.track, 0)],
            "\xa9day": [album_year],
            "\xa9cmt": [get_video_url(song.id, song.source)],
        }

        existing_nam = audio.tags.get("\xa9nam", [])
        if is_valid_title(song.title) or not (
            existing_nam and is_valid_title(existing_nam[0])
        ):
            desired["\xa9nam"] = [song.title]

        existing_art = audio.tags.get("\xa9ART", [])
        if is_valid_artist(song.artist) or not (
            existing_art and is_valid_artist(existing_art[0])
        ):
            desired["\xa9ART"] = [song.artist]

        changed = False
        for key, val in desired.items():
            if audio.tags.get(key) != val:
                audio.tags[key] = val
                changed = True

        if changed:
            audio.save()
            path.touch()  # Force mtime update so Navidrome re-reads tags on next scan
        return True, changed
    except Exception as e:
        console.log(f"[red]Metadata write failed ({path.name}):[/red] {e}")
        return False, False


def do_sb(vid: str) -> tuple[str, str, int, str]:
    cats = (
        '["sponsor","selfpromo","interaction","intro","outro",'
        '"preview","music_offtopic","filler"]'
    )
    url = f"https://sponsor.ajay.app/api/skipSegments?videoID={vid}&categories={cats}"
    with sb_sem:
        time.sleep(SB_API_DELAY)
        try:
            r = requests.get(url, timeout=10)
            if r.status_code == 404:
                return vid, "no_segments", 0, ""
            r.raise_for_status()
            data = r.json()
            if not data:
                return vid, "no_segments", 0, ""
            norm = sorted(data, key=lambda x: x.get("segment", [0])[0])
            items = [{"segment": x["segment"], "category": x["category"]} for x in norm]
            h = hashlib.sha256(json.dumps(items, sort_keys=True).encode()).hexdigest()
            return vid, h, len(items), ""
        except requests.exceptions.HTTPError as e:
            return vid, "error", 0, f"HTTP {e.response.status_code}"
        except Exception as e:
            return vid, "error", 0, str(e)


# ============================================================
# Rename
# ============================================================
def enforce_names(
    remote_songs: list[RemoteSong],
    local_map: dict[str, Path],
    work_dir: Path,
) -> tuple[dict[str, Path], bool]:
    renamed = 0
    for song in remote_songs:
        if song.id not in local_map:
            continue
        old_path = local_map[song.id]
        title_for_name = song.title
        if not is_valid_title(title_for_name):
            existing_title = _extract_title_from_filename(old_path, song.id)
            if existing_title:
                title_for_name = existing_title
        safe = (
            re.sub(r'[\\/*?:"<>|]', "", title_for_name or "Unknown").strip()
            or "Unknown"
        )

        prefix = f"{song.track:03d} - "
        suffix = f" [{song.id}].m4a"
        title_budget = (
            MAX_FILENAME_BYTES
            - len(prefix.encode("utf-8"))
            - len(suffix.encode("utf-8"))
        )
        safe_truncated = truncate_utf8(safe, title_budget)

        new_name = f"{prefix}{safe_truncated}{suffix}"
        new_path = work_dir / new_name
        if old_path == new_path:
            continue
        try:
            old_path.rename(new_path)
            old_lrc = old_path.with_suffix(".lrc")
            if old_lrc.exists():
                old_lrc.rename(new_path.with_suffix(".lrc"))
            local_map[song.id] = new_path
            renamed += 1
        except OSError as e:
            console.log(f"[yellow]Rename failed {song.id}: {e}[/yellow]")
    if renamed:
        console.log(f"[green]Renamed {renamed} files[/green]")
    return local_map, renamed > 0


# ============================================================
# Playlist Fetching
# ============================================================
def _fetch_playlist_items(
    playlist_url: str, source: str
) -> tuple[bool, str, list[RemoteSong], str]:
    ok, out = run(["yt-dlp", "--flat-playlist", "-j", playlist_url])
    if not ok:
        return False, "Unknown Album", [], out

    songs: list[RemoteSong] = []
    album_name = "Unknown Album"
    for line in out.strip().split("\n"):
        if not line:
            continue
        try:
            d = json.loads(line)
            if album_name == "Unknown Album" and d.get("playlist_title"):
                album_name = d["playlist_title"]
            vid = d.get("id")
            if not vid and d.get("url"):
                m = re.search(r"((?:sm|nm|so)\d+|[a-zA-Z0-9_-]{11})", str(d["url"]))
                if m:
                    vid = m.group(1)
            idx = d.get("playlist_index") or d.get("index") or (len(songs) + 1)
            raw_title = d.get("title")
            title = raw_title.strip() if is_valid_title(raw_title) else "Unknown"
            if vid:
                song = RemoteSong(
                    id=str(vid),
                    track=int(idx),
                    title=title,
                    source=source,
                )
                # Populate any extra metadata flat-playlist already provides
                if d.get("uploader") or d.get("channel"):
                    artist = d.get("uploader") or d.get("channel") or ""
                    if artist.endswith(" - Topic"):
                        artist = artist[:-8]
                    if is_valid_artist(artist):
                        song.artist = artist.strip()
                if d.get("thumbnail"):
                    song.thumbnail_url = str(d["thumbnail"])
                songs.append(song)
        except Exception:
            continue
    return True, album_name, songs, ""


def _load_yt_api_key() -> str:
    env_key = os.environ.get("YOUTUBE_API_KEY") or os.environ.get("YT_API_KEY")
    if env_key and env_key.strip():
        return env_key.strip()
    if YT_API_KEY_PATH.exists():
        return YT_API_KEY_PATH.read_text(encoding="utf-8").strip()
    return ""


def _parse_iso_ts(iso_str: str) -> float:
    if not iso_str:
        return 0.0
    try:
        return datetime.fromisoformat(iso_str.replace("Z", "+00:00")).timestamp()
    except Exception:
        return 0.0


def _fetch_yt_added_dates(playlist_url: str, api_key: str) -> dict[str, float]:
    """Fetch exact playlist-added timestamps via YouTube Data API v3."""
    if not api_key:
        return {}
    qs = parse_qs(urlparse(playlist_url).query)
    playlist_id = qs.get("list", [""])[0]
    if not playlist_id:
        return {}

    added_map: dict[str, float] = {}
    page_token: str | None = None

    while True:
        params: dict[str, str | int] = {
            "part": "snippet",
            "playlistId": playlist_id,
            "maxResults": 50,
            "key": api_key,
        }
        if page_token:
            params["pageToken"] = page_token

        try:
            r = requests.get(
                "https://www.googleapis.com/youtube/v3/playlistItems",
                params=params,
                timeout=15,
            )
            if r.status_code != 200:
                console.log(
                    f"[yellow]⚠ YouTube API HTTP {r.status_code}: "
                    f"{r.text[:200]}[/yellow]"
                )
                return {}
            data = r.json()
        except Exception as e:
            console.log(f"[yellow]⚠ YouTube API error: {e}[/yellow]")
            return {}

        for item in data.get("items", []):
            snippet = item.get("snippet", {})
            vid = snippet.get("resourceId", {}).get("videoId")
            ts = _parse_iso_ts(snippet.get("publishedAt", ""))
            if vid and ts > 0:
                added_map[vid] = ts

        page_token = data.get("nextPageToken")
        if not page_token:
            break

    return added_map


def _fetch_nico_added_dates(mylist_url: str) -> dict[str, float]:
    """Fetch exact mylist-added timestamps via Niconico nvapi v2."""
    m = re.search(r"/mylist/(\d+)", mylist_url)
    if not m:
        return {}
    mylist_id = m.group(1)

    added_map: dict[str, float] = {}
    page = 1
    headers = {
        "X-Frontend-Id": "6",
        "X-Frontend-Version": "0",
        "User-Agent": "yt-playlist-downloader/1.0",
    }

    while True:
        try:
            r = requests.get(
                f"https://nvapi.nicovideo.jp/v2/mylists/{mylist_id}",
                params={"pageSize": 100, "page": page},
                headers=headers,
                timeout=15,
            )
            if r.status_code != 200:
                console.log(f"[yellow]⚠ Niconico nvapi HTTP {r.status_code}[/yellow]")
                return {}
            mylist = r.json().get("data", {}).get("mylist", {})
        except Exception as e:
            console.log(f"[yellow]⚠ Niconico nvapi error: {e}[/yellow]")
            return {}

        for item in mylist.get("items", []):
            vid = item.get("watchId") or item.get("video", {}).get("id")
            ts = _parse_iso_ts(item.get("addedAt", ""))
            if vid and ts > 0:
                added_map[str(vid)] = ts

        if not mylist.get("hasNext"):
            break
        page += 1

    return added_map


# ============================================================
# Sync
# ============================================================
def sync(
    url: str,
    check_sb: bool = False,
    check_lyrics: bool = False,
    check_thumbnail: bool = False,
) -> None:
    work_dir = Path.cwd()
    staging_dir = work_dir / STAGING_DIR
    shutil.rmtree(staging_dir, ignore_errors=True)
    staging_dir.mkdir(exist_ok=True)

    removed = cleanup(work_dir)
    if removed:
        console.log(f"[dim]Cleaned {removed} temp files[/dim]")
    removed = cleanup_subtitle_temps(work_dir)
    if removed:
        console.log(f"[dim]Cleaned {removed} leftover subtitle temps[/dim]")

    album_year = PLAYLIST_YEAR.get(url, str(datetime.now().year))

    # -- Fetch YouTube playlist --
    console.log("[cyan]Fetching YouTube playlist...[/cyan]")
    ok, album_name, yt_songs, out = _fetch_playlist_items(url, "youtube")
    if not ok:
        console.log(f"[red]Failed to fetch playlist:\n{out}[/red]")
        sys.exit(1)

    for i, s in enumerate(yt_songs):
        s.source_order = i

    remote_songs: list[RemoteSong] = list(yt_songs)

    # -- Fetch paired Niconico mylist (if configured) --
    nico_url = NICO_PLAYLISTS.get(url)
    nico_fetch_failed = False
    nico_songs: list[RemoteSong] = []
    if nico_url:
        console.log("[cyan]Fetching Niconico mylist...[/cyan]")
        nico_ok, _, nico_songs, nico_out = _fetch_playlist_items(nico_url, "nicovideo")
        if nico_ok:
            console.log(f"[green]Niconico mylist:[/green] {len(nico_songs)} song(s)")
            for i, s in enumerate(nico_songs):
                s.source_order = i
            remote_songs.extend(nico_songs)
        else:
            nico_fetch_failed = True
            console.log(
                "[yellow]⚠ Failed to fetch Niconico mylist (make sure it is set to public!). "
                "Existing Niconico files will be protected from deletion.[/yellow]"
            )
            console.log(f"[dim]{_extract_error_summary(nico_out)}[/dim]")

    # -- Merge Niconico into YouTube order by added date (preserve YT order) --
    if nico_url and nico_songs and not nico_fetch_failed:
        yt_api_key = _load_yt_api_key()
        if not yt_api_key:
            console.log(
                "[yellow]⚠ No YouTube API key found "
                "(set YOUTUBE_API_KEY or ~/.config/yt-dlp/youtube_api_key); "
                "keeping default YT→Nico order.[/yellow]"
            )
        else:
            yt_dates = _fetch_yt_added_dates(url, yt_api_key)
            nico_dates = _fetch_nico_added_dates(nico_url)

            for s in yt_songs:
                s.added_at = yt_dates.get(s.id, 0.0)
            for s in nico_songs:
                s.added_at = nico_dates.get(s.id, 0.0)

            yt_has_dates = any(s.added_at > 0 for s in yt_songs)
            nico_has_dates = any(s.added_at > 0 for s in nico_songs)

            if yt_has_dates and nico_has_dates:
                if SORT_NEWEST_FIRST:
                    nico_sorted = sorted(
                        nico_songs,
                        key=lambda s: (
                            0 if s.added_at > 0 else 1,
                            -s.added_at,
                            s.source_order,
                        ),
                    )
                else:
                    nico_sorted = sorted(
                        nico_songs,
                        key=lambda s: (
                            0 if s.added_at > 0 else 1,
                            s.added_at,
                            s.source_order,
                        ),
                    )

                merged: list[RemoteSong] = []
                nico_idx = 0
                nico_len = len(nico_sorted)

                for yt_song in yt_songs:
                    while nico_idx < nico_len:
                        nc = nico_sorted[nico_idx]
                        if nc.added_at <= 0 or yt_song.added_at <= 0:
                            break
                        should_insert = (
                            nc.added_at > yt_song.added_at
                            if SORT_NEWEST_FIRST
                            else nc.added_at < yt_song.added_at
                        )
                        if should_insert:
                            merged.append(nc)
                            nico_idx += 1
                        else:
                            break
                    merged.append(yt_song)

                merged.extend(nico_sorted[nico_idx:])
                remote_songs = merged

                mode_label = (
                    "newest → oldest" if SORT_NEWEST_FIRST else "oldest → newest"
                )
                console.log(
                    f"[green]Merged Niconico into YouTube order by added date ({mode_label}):[/green] "
                    f"YT {sum(1 for s in yt_songs if s.added_at > 0)}/{len(yt_songs)} (order preserved), "
                    f"Nico {sum(1 for s in nico_songs if s.added_at > 0)}/{len(nico_songs)}"
                )
            else:
                console.log(
                    "[yellow]⚠ Could not fetch added dates from both sources; "
                    "keeping default YT→Nico order.[/yellow]"
                )

    # -- Deduplicate --
    seen_ids: set[str] = set()
    unique_songs: list[RemoteSong] = []
    duplicates: list[RemoteSong] = []
    for song in remote_songs:
        if song.id in seen_ids:
            duplicates.append(song)
        else:
            seen_ids.add(song.id)
            unique_songs.append(song)

    if duplicates:
        console.log(f"[yellow]Skipping {len(duplicates)} duplicate(s):[/yellow]")
        for d in duplicates:
            console.log(f"[dim] - Track {d.track}: {d.title} [{d.id}][/dim]")
        remote_songs = unique_songs

    # -- Squash track numbers (1..N+M in merged order) --
    for i, song in enumerate(remote_songs):
        song.track = i + 1

    console.log(f"[green]Playlist:[/green] {album_name} ({len(remote_songs)} songs)")

    # -- Load old index (cache + SB hashes) --
    old_hashes: dict[str, str] = {}
    old_counts: dict[str, int] = {}
    old_meta: dict[str, dict] = {}
    index_path = work_dir / INDEX_FILE

    if index_path.exists():
        try:
            with open(index_path, encoding="utf-8") as f:
                for s in json.load(f).get("songs", []):
                    if "id" not in s:
                        continue
                    old_hashes[s["id"]] = s.get("sb_hash", "")
                    old_counts[s["id"]] = s.get("sb_count", 0)
                    old_meta[s["id"]] = s
        except Exception:
            pass

    # -- Backfill metadata from cached index (.yt_index.json first) --
    for song in remote_songs:
        cached = old_meta.get(song.id, {})
        cached_title = cached.get("title", "")
        if not is_valid_title(song.title) and is_valid_title(cached_title):
            song.title = cached_title
        cached_artist = cached.get("artist", "")
        if not is_valid_artist(song.artist) and is_valid_artist(cached_artist):
            song.artist = cached_artist
        cached_desc = cached.get("description", "")
        if cached_desc:
            song.description = cached_desc
        cached_year = cached.get("upload_year", "")
        if cached_year:
            song.upload_year = cached_year

    # -- Clean duplicates and orphans --
    remote_ids = {s.id for s in remote_songs}
    local_map = scan_and_clean(
        work_dir,
        remote_ids,
        protect_nico_fallback=nico_fetch_failed,
    )

    # -- Fallback: backfill from existing local .m4a tags/filenames if still missing --
    for song in remote_songs:
        if song.id in local_map:
            backfill_from_local(song, local_map[song.id])

    # -- Identify missing --
    missing = [s for s in remote_songs if s.id not in local_map]
    console.log(f"[dim]Local: {len(local_map)} | Missing: {len(missing)}[/dim]")

    any_changed = False
    try:
        # -- Phase 1: Download (isolated in .staging) --
        newly_downloaded: set[str] = set()
        staged_map: dict[str, Path] = {}

        if missing:
            with make_progress() as p:
                task = p.add_task("Downloading", total=len(missing))
                with ThreadPoolExecutor(max_workers=PARALLEL_DOWNLOADS) as pool:
                    futures = {
                        pool.submit(do_download, s, album_name, staging_dir): s
                        for s in missing
                    }
                    for fut in as_completed(futures):
                        song, ok, err = fut.result()
                        if ok:
                            newly_downloaded.add(song.id)
                            console.log(
                                f"[green]Downloaded ({song.source}):[/green] {song.title}"
                            )
                        else:
                            console.log(
                                f"[red]Failed ({song.source}):[/red] {song.title}\n  [dim]{err}[/dim]"
                            )
                        p.advance(task)

            staged_map = scan_and_clean(
                staging_dir,
                remote_ids,
                protect_nico_fallback=nico_fetch_failed,
            )

        working_map: dict[str, Path] = {**local_map, **staged_map}

        # -- Phase 2: Fetch metadata for songs missing artist or title --
        needs_meta = [
            s
            for s in remote_songs
            if s.id in working_map
            and (not is_valid_artist(s.artist) or not is_valid_title(s.title))
        ]

        if needs_meta:
            console.log(
                f"[cyan]Fetching metadata for {len(needs_meta)} "
                f"songs with missing metadata...[/cyan]"
            )
            with make_progress() as p:
                task = p.add_task("Metadata fetch", total=len(needs_meta))
                with ThreadPoolExecutor(max_workers=PARALLEL_DOWNLOADS) as pool:
                    futures = {pool.submit(_fetch_metadata, s): s for s in needs_meta}
                    for fut in as_completed(futures):
                        song = fut.result()
                        if is_valid_artist(song.artist):
                            console.log(
                                f"[green]Got metadata:[/green] {song.title} → {song.artist}"
                            )
                        else:
                            console.log(f"[dim]No artist: {song.title}[/dim]")
                        p.advance(task)

        # -- Phase 3: Thumbnails (newly downloaded songs) --
        thumb_tasks: list[tuple[Path, RemoteSong]] = []
        for song in remote_songs:
            if song.id not in working_map:
                continue
            is_new = song.id in newly_downloaded
            if not is_new and not check_thumbnail:
                continue
            path = working_map[song.id]
            if not has_thumbnail(path):
                thumb_tasks.append((path, song))

        if thumb_tasks:
            console.log(f"[cyan]Fetching thumbnails for {len(thumb_tasks)} files...[/cyan]")
            with make_progress() as p:
                task = p.add_task("Thumbnails", total=len(thumb_tasks))
                for path, song in thumb_tasks:
                    thumb = fetch_thumbnail(song, staging_dir)
                    if thumb:
                        if embed_thumbnail(path, thumb):
                            console.log(f"[green]Thumbnail:[/green] {path.name}")
                            if song.id in local_map:
                                any_changed = True
                        else:
                            console.log(f"[red]Embed failed:[/red] {path.name}")
                        thumb.unlink(missing_ok=True)
                    else:
                        console.log(f"[dim]No thumbnail: {song.id}[/dim]")
                    p.advance(task)

        # -- Phase 4: Metadata (ALL files) --
        meta_songs = [s for s in remote_songs if s.id in working_map]
        meta_failed: set[str] = set()

        if meta_songs:
            with make_progress() as p:
                task = p.add_task("Metadata", total=len(meta_songs))
                with ThreadPoolExecutor(max_workers=PARALLEL_DOWNLOADS) as pool:
                    futs = {
                        pool.submit(
                            do_metadata, working_map[s.id], s, album_name, album_year
                        ): s.id
                        for s in meta_songs
                    }
                    for fut in as_completed(futs):
                        vid = futs[fut]
                        ok, changed = fut.result()
                        if not ok:
                            meta_failed.add(vid)
                        elif changed and vid in local_map:
                            any_changed = True
                        p.advance(task)

        # -- Phase 5: Rename existing files first (skip metadata-failed), staged inside .staging --
        rename_local = {
            vid: p for vid, p in local_map.items() if vid not in meta_failed
        }
        rename_local, local_renamed = enforce_names(remote_songs, rename_local, work_dir)
        for vid, p in rename_local.items():
            local_map[vid] = p
        if local_renamed:
            any_changed = True
        staged_map, _ = enforce_names(remote_songs, staged_map, staging_dir)
        working_map = {**local_map, **staged_map}
        vid_to_title: dict[str, str] = {s.id: s.title for s in remote_songs}

        # -- Phase 6: SponsorBlock (YouTube only) --
        if check_sb:
            vids_check_sb = [
                s.id for s in remote_songs if s.id in working_map and s.source == "youtube"
            ]
        else:
            vids_check_sb = [
                s.id
                for s in remote_songs
                if s.id in working_map and s.source == "youtube" and s.id in newly_downloaded
            ]

        new_hashes: dict[str, str] = {}
        new_counts: dict[str, int] = {}
        sb_changed: list[str] = []

        for s in remote_songs:
            if s.id not in working_map:
                continue
            if s.source != "youtube":
                new_hashes[s.id] = "n/a"
                new_counts[s.id] = 0
            elif s.id not in vids_check_sb:
                new_hashes[s.id] = old_hashes.get(s.id, "")
                new_counts[s.id] = old_counts.get(s.id, 0)

        if vids_check_sb:
            console.log(f"[dim]SponsorBlock: checking {len(vids_check_sb)} songs[/dim]")
            with make_progress() as p:
                task = p.add_task("SponsorBlock", total=len(vids_check_sb))
                with ThreadPoolExecutor(max_workers=SB_CONCURRENCY) as pool:
                    futures = {pool.submit(do_sb, vid): vid for vid in vids_check_sb}
                    for fut in as_completed(futures):
                        vid, h, count, err_msg = fut.result()
                        title = vid_to_title.get(vid, vid)

                        if h == "error":
                            console.log(
                                f"[red]SB error[/red] {title} [dim]({err_msg})[/dim]"
                            )
                            new_hashes[vid] = old_hashes.get(vid, "error")
                            new_counts[vid] = old_counts.get(vid, 0)

                        elif h == "no_segments":
                            console.log(f"[dim]SB none {title}[/dim]")
                            new_hashes[vid] = "no_segments"
                            new_counts[vid] = 0

                        else:
                            old_count = old_counts.get(vid, 0)
                            diff = count - old_count

                            if vid in newly_downloaded or not old_hashes.get(vid):
                                diff_str = f"[green]+{count}[/green]"
                            elif diff > 0:
                                diff_str = f"[yellow]+{diff}[/yellow]"
                            elif diff < 0:
                                diff_str = f"[red]{diff}[/red]"
                            else:
                                diff_str = "[dim] =[/dim]"

                            console.log(f"[cyan]SB ok[/cyan] {diff_str} {title}")
                            new_hashes[vid] = h
                            new_counts[vid] = count

                            if (
                                vid not in newly_downloaded
                                and old_hashes.get(vid)
                                and old_hashes[vid] != h
                            ):
                                sb_changed.append(vid)
                                console.log(f"[yellow]SB changed:[/yellow] {title}")

                        p.advance(task)
        else:
            console.log("[dim]SponsorBlock: nothing to check[/dim]")

        # Build sets AFTER Phase 6 completes so SB-changed songs are properly included
        sb_changed_set = set(sb_changed)
        always_check = newly_downloaded | sb_changed_set

        # -- Phase 7: Re-download SB-changed (isolated in .staging) --
        if sb_changed:
            console.log(
                f"[yellow]Re-downloading {len(sb_changed)} SB-changed songs...[/yellow]"
            )
            to_redownload = [s for s in remote_songs if s.id in sb_changed_set]

            with make_progress() as p:
                task = p.add_task("Redownload", total=len(to_redownload))
                with ThreadPoolExecutor(max_workers=PARALLEL_DOWNLOADS) as pool:
                    futures = {
                        pool.submit(do_download, s, album_name, staging_dir): s
                        for s in to_redownload
                    }
                    for fut in as_completed(futures):
                        song, ok, err = fut.result()
                        if ok:
                            console.log(f"[green]Redownloaded:[/green] {song.title}")
                        else:
                            console.log(
                                f"[red]Redownload failed:[/red] {song.title}\n  [dim]{err}[/dim]"
                            )
                        p.advance(task)

            staged_map = scan_and_clean(
                staging_dir,
                remote_ids,
                protect_nico_fallback=nico_fetch_failed,
            )
            for s in to_redownload:
                if s.id in staged_map:
                    do_metadata(staged_map[s.id], s, album_name, album_year)
                else:
                    # Roll back hash if re-download failed so next run retries
                    new_hashes[s.id] = old_hashes.get(s.id, "")
                    new_counts[s.id] = old_counts.get(s.id, 0)
            staged_map, _ = enforce_names(remote_songs, staged_map, staging_dir)
            working_map = {**local_map, **staged_map}

        # -- Phase 7b: Re-embed thumbnails for SB-redownloaded songs --
        song_by_id = {s.id: s for s in remote_songs}
        sb_thumb_tasks = [
            (staged_map[vid], song_by_id[vid])
            for vid in sb_changed_set
            if vid in staged_map and vid in song_by_id and not has_thumbnail(staged_map[vid])
        ]

        if sb_thumb_tasks:
            console.log(
                f"[cyan]Re-embedding thumbnails for {len(sb_thumb_tasks)} "
                f"SB-redownloaded songs...[/cyan]"
            )
            with make_progress() as p:
                task = p.add_task("Thumbnails (SB)", total=len(sb_thumb_tasks))
                for path, song in sb_thumb_tasks:
                    thumb = fetch_thumbnail(song, staging_dir)
                    if thumb:
                        if embed_thumbnail(path, thumb):
                            console.log(f"[green]Thumbnail (SB):[/green] {path.name}")
                        else:
                            console.log(f"[red]Embed failed:[/red] {path.name}")
                        thumb.unlink(missing_ok=True)
                    else:
                        console.log(f"[dim]No thumbnail: {song.id}[/dim]")
                    p.advance(task)

        # -- Phase 8: Lyrics --
        if check_lyrics:
            lyric_candidates = [s for s in remote_songs if s.id in working_map]
        else:
            lyric_candidates = [
                s for s in remote_songs if s.id in working_map and s.id in always_check
            ]

        vids_need_lyrics = [
            (s, working_map[s.id])
            for s in lyric_candidates
            if not has_lyrics(working_map[s.id])
        ]

        if vids_need_lyrics:
            console.log(
                f"[cyan]Fetching lyrics for {len(vids_need_lyrics)} songs...[/cyan]"
            )
            with make_progress() as p:
                task = p.add_task("Lyrics", total=len(vids_need_lyrics))
                with ThreadPoolExecutor(max_workers=PARALLEL_DOWNLOADS) as pool:
                    futs = {
                        pool.submit(do_lyrics, s, path, work_dir, staging_dir): s
                        for s, path in vids_need_lyrics
                    }
                    for fut in as_completed(futs):
                        song = futs[fut]
                        ok, source = fut.result()
                        if ok:
                            if song.id in local_map and song.id not in staged_map:
                                any_changed = True
                            if source == "lrclib":
                                console.log(f"[green]Lyrics (lrclib):[/green] {song.title}")
                            else:
                                console.log(
                                    f"[green]Lyrics (youtube):[/green] {song.title}"
                                )
                        else:
                            console.log(f"[dim]No lyrics: {song.title}[/dim]")
                        p.advance(task)
        else:
            console.log("[dim]Lyrics: nothing to fetch[/dim]")

        # -- Commit finished files from .staging into work_dir atomically --
        for song in remote_songs:
            if song.id not in staged_map:
                continue
            src_m4a = staged_map[song.id]
            dst_m4a = work_dir / src_m4a.name
            if song.id in local_map and local_map[song.id].exists():
                _unlink_with_lrc(local_map[song.id])
            src_m4a.replace(dst_m4a)
            src_lrc = src_m4a.with_suffix(".lrc")
            if src_lrc.exists():
                src_lrc.replace(dst_m4a.with_suffix(".lrc"))
            local_map[song.id] = dst_m4a
            any_changed = True

        if any_changed:
            os.utime(work_dir, None)
    finally:
        shutil.rmtree(staging_dir, ignore_errors=True)

    # -- Phase 9: Save index --
    final_songs = []
    for s in remote_songs:
        if s.id in local_map:
            added_at_str = (
                datetime.fromtimestamp(s.added_at).isoformat()
                if s.added_at > 0
                else old_meta.get(s.id, {}).get("added_at", "")
            )
            final_songs.append(
                {
                    "id": s.id,
                    "source": s.source,
                    "track": s.track,
                    "added_at": added_at_str,
                    "title": s.title,
                    "artist": s.artist,
                    "upload_year": s.upload_year,
                    "description": s.description,
                    "file": local_map[s.id].name,
                    "sb_hash": new_hashes.get(s.id),
                    "sb_count": new_counts.get(s.id, 0),
                }
            )

    with open(index_path, "w", encoding="utf-8") as f:
        json.dump(
            {
                "album": album_name,
                "url": url,
                "nico_url": nico_url,
                "year": album_year,
                "updated": datetime.now().isoformat(),
                "songs": final_songs,
            },
            f,
            ensure_ascii=False,
            indent=2,
        )

    console.log(
        f"[bold green]Sync complete![/bold green] {len(final_songs)} songs indexed."
    )


# ============================================================
# Entry
# ============================================================
def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="YouTube + Niconico Playlist Downloader",
        add_help=True,
    )
    parser.add_argument(
        "-c",
        "--check",
        action="store_true",
        help="Check existing songs for SponsorBlock changes, missing lyrics, AND missing/corrupt thumbnails",
    )
    parser.add_argument(
        "--check-sb",
        action="store_true",
        help="Check existing songs for SponsorBlock changes only",
    )
    parser.add_argument(
        "--check-lyrics",
        action="store_true",
        help="Check existing songs for missing lyrics only",
    )
    parser.add_argument(
        "--check-thumbnail",
        action="store_true",
        help="Check existing songs for missing/corrupt thumbnails only",
    )
    parser.add_argument(
        "--wipe-lyrics",
        action="store_true",
        help="Delete all .lrc files and embedded lyrics, then re-fetch for all songs",
    )
    parser.add_argument(
        "--wipe-thumbnail",
        action="store_true",
        help="Strip all embedded thumbnails and re-embed for all songs",
    )
    parser.add_argument(
        "target",
        nargs="?",
        help="Playlist URL or alias (homebrew/h, topgrade/t, kyuKurarin/k)",
    )
    return parser.parse_args(argv)


if __name__ == "__main__":
    opts = parse_args(sys.argv[1:])

    check_sb = opts.check or opts.check_sb
    check_lyrics = opts.check or opts.check_lyrics
    check_thumbnail = opts.check or opts.check_thumbnail

    if not opts.target:
        cwd = Path.cwd().name
        url = DIR_ALIASES.get(cwd)
        if not url:
            console.print(
                "[red]Usage:[/red] ./yt.py [-c|--check] [--check-sb] "
                "[--check-lyrics] [--check-thumbnail] [--wipe-lyrics] [--wipe-thumbnail] [url|alias]"
            )
            sys.exit(1)
        console.log(f"[dim]Auto-detected: {cwd}[/dim]")
    else:
        arg = opts.target
        url = ALIASES.get(
            arg, arg if "youtube.com" in arg or "youtu.be" in arg else None
        )
        if not url:
            console.print(f"[red]Unknown alias or URL:[/red] {arg}")
            sys.exit(1)

    if opts.wipe_lyrics:
        console.log("[yellow]Wiping all lyrics...[/yellow]")
        wipe_all_lyrics(Path.cwd())
        check_lyrics = True

    if opts.wipe_thumbnail:
        console.log("[yellow]Wiping all thumbnails...[/yellow]")
        wipe_all_thumbnails(Path.cwd())
        check_thumbnail = True

    try:
        sync(
            url,
            check_sb=check_sb,
            check_lyrics=check_lyrics,
            check_thumbnail=check_thumbnail,
        )
    except KeyboardInterrupt:
        console.print("\n[yellow]Interrupted.[/yellow]")
        cleanup(Path.cwd())
        cleanup_subtitle_temps(Path.cwd())
        shutil.rmtree(Path.cwd() / STAGING_DIR, ignore_errors=True)
        sys.exit(130)
