#!/usr/bin/env python3
from pathlib import Path
import py_compile
import re
import shutil

YT_PATH = Path("yt.py")
BACKUP_PATH = Path("yt.py.bili.bak")


def tabify(s: str) -> str:
    return re.sub(
        r"^ +",
        lambda m: "\t" * (len(m.group(0)) // 4) + " " * (len(m.group(0)) % 4),
        s,
        flags=re.M,
    )


def replace_exact(
    src: str, old: str, new: str, name: str, use_tabs: bool = True, expected: int = 1
) -> str:
    if use_tabs:
        old = tabify(old)
        new = tabify(new)
    count = src.count(old)
    if count != expected:
        raise RuntimeError(
            f"Patch anchor failed [{name}]: expected {expected} match, got {count}"
        )
    return src.replace(old, new)


def main() -> None:
    if not YT_PATH.exists():
        raise SystemExit("yt.py not found in current directory")

    src = YT_PATH.read_text(encoding="utf-8")
    shutil.copy2(YT_PATH, BACKUP_PATH)

    # 1. Docstring (spaces)
    src = replace_exact(
        src,
        r'''yt.py - YouTube + Niconico Playlist Downloader

Dependencies:
    sudo pacman -S python-rich python-requests python-mutagen yt-dlp ffmpeg

Options:
    -c, --check         Check existing songs for SponsorBlock changes, missing lyrics,
                        missing/corrupt thumbnails, otoDB tags, AND Niconico tags
    --check-sb          Check existing songs for SponsorBlock changes only
    --check-lyrics      Check existing songs for missing lyrics only
    --check-thumbnail   Check existing songs for missing/corrupt thumbnails only
    --check-otodb       Check existing songs for otoDB tags only
    --check-nico        Check existing Niconico songs for tags only''',
        r'''yt.py - YouTube + Niconico + Bilibili Playlist Downloader

Dependencies:
    sudo pacman -S python-rich python-requests python-mutagen yt-dlp ffmpeg

Options:
    -c, --check         Check existing songs for SponsorBlock changes, missing lyrics,
                        missing/corrupt thumbnails, otoDB tags, Niconico tags, AND Bilibili tags
    --check-sb          Check existing songs for SponsorBlock changes only
    --check-lyrics      Check existing songs for missing lyrics only
    --check-thumbnail   Check existing songs for missing/corrupt thumbnails only
    --check-otodb       Check existing songs for otoDB tags only
    --check-nico        Check existing Niconico songs for tags only
    --check-bili        Check existing Bilibili songs for tags only''',
        "docstring",
        use_tabs=False,
    )

    # 2. Imports
    src = replace_exact(
        src,
        r'''import argparse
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
from dataclasses import dataclass''',
        r'''import argparse
import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from http.cookiejar import MozillaCookieJar''',
        "imports",
        use_tabs=False,
    )

    # 3. Config
    src = replace_exact(
        src,
        r'''NICO_CONCURRENCY = 4
NICO_API_DELAY = 0.2
TIMEOUT = 300
MAX_FILENAME_BYTES = 240  # Leave headroom under Linux NAME_MAX (255 bytes)

CONFIG_PATH = Path.home() / ".config" / "yt-dlp" / "config"
YT_API_KEY_PATH = Path.home() / ".config" / "yt-dlp" / "youtube_api_key"''',
        r'''NICO_CONCURRENCY = 4
NICO_API_DELAY = 0.2
BILI_CONCURRENCY = 3
BILI_API_DELAY = 0.35
TIMEOUT = 300
MAX_FILENAME_BYTES = 240  # Leave headroom under Linux NAME_MAX (255 bytes)

CONFIG_PATH = Path.home() / ".config" / "yt-dlp" / "config"
YT_API_KEY_PATH = Path.home() / ".config" / "yt-dlp" / "youtube_api_key"
BILI_COOKIES_PATH = Path.home() / ".config" / "yt-dlp" / "bilibili_cookies.txt"
BILI_HEADERS: dict[str, str] = {
    "User-Agent": (
        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
    "Referer": "https://www.bilibili.com/",
    "Origin": "https://www.bilibili.com",
}''',
        "config",
    )

    # 4. BILI_PLAYLISTS + ID regex + semaphore
    src = replace_exact(
        src,
        r'''# Public Niconico mylists paired with each YouTube playlist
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
ID_RE = re.compile(r"\[((?:sm|nm|so)\d+|[a-zA-Z0-9_-]{11})]")''',
        r'''# Public Niconico mylists paired with each YouTube playlist
NICO_PLAYLISTS: dict[str, str] = {
    ALIASES["topgrade"]: "https://www.nicovideo.jp/mylist/79775847",
    ALIASES["kyuKurarin"]: "https://www.nicovideo.jp/mylist/79775846",
    ALIASES["homebrew"]: "https://www.nicovideo.jp/mylist/79775848",
}

# Bilibili favlists paired with each YouTube playlist
BILI_PLAYLISTS: dict[str, str] = {
    ALIASES["homebrew"]: "https://www.bilibili.com/medialist/detail/ml4866593248",
    ALIASES["topgrade"]: "https://www.bilibili.com/medialist/detail/ml4920558548",
    ALIASES["kyuKurarin"]: "https://www.bilibili.com/medialist/detail/ml4863576148",
}

PLAYLIST_YEAR: dict[str, str] = {
    "https://www.youtube.com/playlist?list=PLNv1Xy2Vg8K1kjniRx00Tbtqh7Ob30m5v": "2024",
    "https://www.youtube.com/playlist?list=PLNv1Xy2Vg8K2foVHjRnuc3t44TGfeo0Ft": "2024",
    "https://www.youtube.com/playlist?list=PLNv1Xy2Vg8K33VK5QZdyZy6OUsLljItgp": "2025",
}

NICO_ID_RE = re.compile(r"^(?:sm|nm|so)\d+$")
BILI_ID_RE = re.compile(r"^BV[0-9A-Za-z]{10}$")
YT_ID_RE = re.compile(r"^[a-zA-Z0-9_-]{11}$")
ID_RE = re.compile(r"\[((?:sm|nm|so)\d+|BV[0-9A-Za-z]{10}|[a-zA-Z0-9_-]{11})]")''',
        "playlists_and_regex",
    )

    src = replace_exact(
        src,
        r'''nico_sem = BoundedSemaphore(NICO_CONCURRENCY)''',
        r'''nico_sem = BoundedSemaphore(NICO_CONCURRENCY)
bili_sem = BoundedSemaphore(BILI_CONCURRENCY)''',
        "semaphore",
    )

    # 5. RemoteSong
    src = replace_exact(
        src,
        r'''    source: str = "youtube"  # "youtube" | "nicovideo"
    artist: str = ""
    upload_year: str = ""
    description: str = ""
    thumbnail_url: str = ""
    added_at: float = 0.0
    source_order: int = 0
    grouping: str = ""
    comment_text: str = ""''',
        r'''    source: str = "youtube"  # "youtube" | "nicovideo" | "bilibili"
    artist: str = ""
    upload_year: str = ""
    description: str = ""
    thumbnail_url: str = ""
    added_at: float = 0.0
    source_order: int = 0
    grouping: str = ""
    comment_text: str = ""
    bili_tags: list[str] = field(default_factory=list)''',
        "RemoteSong",
    )

    # 6. detect_source_from_id + get_video_url
    src = replace_exact(
        src,
        r'''def detect_source_from_id(vid: str) -> str:
    return "nicovideo" if NICO_ID_RE.match(vid) else "youtube"


def get_video_url(vid: str, source: str | None = None) -> str:
    src = source or detect_source_from_id(vid)
    if src == "nicovideo":
        return f"https://www.nicovideo.jp/watch/{vid}"
    return f"https://www.youtube.com/watch?v={vid}"''',
        r'''def detect_source_from_id(vid: str) -> str:
    if NICO_ID_RE.match(vid):
        return "nicovideo"
    if BILI_ID_RE.match(vid):
        return "bilibili"
    return "youtube"


def get_video_url(vid: str, source: str | None = None) -> str:
    src = source or detect_source_from_id(vid)
    if src == "nicovideo":
        return f"https://www.nicovideo.jp/watch/{vid}"
    if src == "bilibili":
        return f"https://www.bilibili.com/video/{vid}"
    return f"https://www.youtube.com/watch?v={vid}"''',
        "source_helpers",
    )

    # 7. scan_and_clean protect_bili_fallback
    src = replace_exact(
        src,
        r'''def scan_and_clean(
    work_dir: Path,
    remote_ids: set[str],
    protect_nico_fallback: bool = False,
) -> dict[str, Path]:''',
        r'''def scan_and_clean(
    work_dir: Path,
    remote_ids: set[str],
    protect_nico_fallback: bool = False,
    protect_bili_fallback: bool = False,
) -> dict[str, Path]:''',
        "scan_and_clean_sig",
    )

    src = replace_exact(
        src,
        r'''            if protect_nico_fallback and detect_source_from_id(vid) == "nicovideo":
                console.log(
                    f"[yellow]⚠ Protected Niconico (mylist fetch failed):[/yellow] {files[0].name}"
                )
                continue''',
        r'''            if protect_nico_fallback and detect_source_from_id(vid) == "nicovideo":
                console.log(
                    f"[yellow]⚠ Protected Niconico (mylist fetch failed):[/yellow] {files[0].name}"
                )
                continue
            if protect_bili_fallback and detect_source_from_id(vid) == "bilibili":
                console.log(
                    f"[yellow]⚠ Protected Bilibili (favlist fetch failed):[/yellow] {files[0].name}"
                )
                continue''',
        "scan_and_clean_protect",
    )

    # 8. Bilibili cookie/URL helpers + thumbnail support
    src = replace_exact(
        src,
        r'''def _fetch_nico_thumb_url(vid: str) -> str:''',
        r'''def _extract_bili_fid(fav_url: str) -> str:
    m = re.search(r"[?&]fid=(\d+)", fav_url) or re.search(r"/ml(\d+)", fav_url)
    return m.group(1) if m else ""


def _normalize_bili_url(fav_url: str) -> str:
    """Normalize Bilibili favlist URL (strip locale prefix like /zh-Hant/) for yt-dlp."""
    fid = _extract_bili_fid(fav_url)
    m_uid = re.search(r"space\.bilibili\.com/(?:[^/]+/)*(\d+)", fav_url)
    if m_uid and fid:
        return f"https://space.bilibili.com/{m_uid.group(1)}/favlist?fid={fid}"
    if fid:
        return f"https://www.bilibili.com/medialist/detail/ml{fid}"
    return fav_url


def _load_bili_cookies() -> MozillaCookieJar | None:
    """Load Netscape cookies.txt from bilibili_cookies.txt or yt-dlp --cookies config."""
    candidates: list[Path] = [BILI_COOKIES_PATH]
    if CONFIG_PATH.exists():
        try:
            tokens = shlex.split(CONFIG_PATH.read_text(encoding="utf-8"))
            for i, tok in enumerate(tokens):
                if tok == "--cookies" and i + 1 < len(tokens):
                    candidates.append(Path(tokens[i + 1]).expanduser())
                elif tok.startswith("--cookies="):
                    candidates.append(Path(tok.split("=", 1)[1]).expanduser())
        except Exception:
            pass
    for p in candidates:
        if p.exists():
            try:
                jar = MozillaCookieJar(str(p))
                jar.load(ignore_discard=True, ignore_expires=True)
                return jar
            except Exception:
                continue
    return None


def _fetch_bili_thumb_url(vid: str) -> str:
    """Fetch thumbnail URL for a Bilibili video via view API."""
    try:
        r = requests.get(
            "https://api.bilibili.com/x/web-interface/view",
            params={"bvid": vid},
            headers=BILI_HEADERS,
            cookies=_load_bili_cookies(),
            timeout=10,
        )
        if r.status_code != 200:
            return ""
        data = r.json()
        if data.get("code") != 0:
            return ""
        pic = (data.get("data") or {}).get("pic", "")
        if pic.startswith("http://"):
            pic = "https://" + pic[7:]
        return pic.strip()
    except Exception:
        return ""


def _fetch_nico_thumb_url(vid: str) -> str:''',
        "bili_helpers_and_thumb",
    )

    src = replace_exact(
        src,
        r'''    if song.source == "nicovideo":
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
            r = requests.get(url, timeout=10)''',
        r'''    if song.source == "nicovideo":
        if song.thumbnail_url:
            urls.append(song.thumbnail_url)
        api_thumb = _fetch_nico_thumb_url(vid)
        if api_thumb:
            if not api_thumb.endswith(".L"):
                urls.append(f"{api_thumb}.L")
            urls.append(api_thumb)
    elif song.source == "bilibili":
        if song.thumbnail_url:
            u = song.thumbnail_url
            urls.append("https://" + u[7:] if u.startswith("http://") else u)
        api_thumb = _fetch_bili_thumb_url(vid)
        if api_thumb and api_thumb not in urls:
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

    req_headers = BILI_HEADERS if song.source == "bilibili" else None
    for url in urls:
        try:
            r = requests.get(url, headers=req_headers, timeout=10)''',
        "fetch_thumbnail",
    )

    # 9. _apply_info_dict captures tags for Bilibili
    src = replace_exact(
        src,
        r'''    thumb = d.get("thumbnail", "")
    if thumb:
        song.thumbnail_url = thumb

    return song''',
        r'''    thumb = d.get("thumbnail", "")
    if thumb:
        song.thumbnail_url = thumb

    if song.source == "bilibili" and isinstance(d.get("tags"), list):
        clean_tags: list[str] = []
        seen_lower: set[str] = set()
        for t in d["tags"]:
            val = str(t).replace("|", "/").replace("_", "-").strip()
            if val and val.lower() not in seen_lower:
                seen_lower.add(val.lower())
                clean_tags.append(val)
        if clean_tags:
            song.bili_tags = clean_tags

    return song''',
        "apply_info_dict",
    )

    # 10. do_download handles Bilibili multi-page + exact [BV...] filename
    src = replace_exact(
        src,
        r'''    # Plan A: Download using pure ID-based temporary filenames to avoid NAME_MAX (Errno 36).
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
    ]''',
        r'''    # Plan A: Download using pure ID-based temporary filenames to avoid NAME_MAX (Errno 36).
    # Keep [%(id)s] brackets so _read_info_json(), cleanup(), and scan_and_clean() match cleanly.
    # For Bilibili, force literal [song.id] and --no-playlist so multi-page videos don't add "_p1".
    out_tmpl = f"[{song.id}].%(ext)s" if song.source == "bilibili" else "[%(id)s].%(ext)s"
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
        out_tmpl,
        "--no-mtime",
        "--no-write-thumbnail",
        "--no-embed-thumbnail",
        "--write-info-json",
    ]
    if song.source == "bilibili":
        cmd_base.append("--no-playlist")''',
        "do_download",
    )

    # 11. _build_grouping, _build_comment, and do_bili_tags
    src = replace_exact(
        src,
        r'''def _build_grouping(otodb_tags: list[str], nico_tags: list[str]) -> str:
    """Merge otoDB and Niconico tags (case-insensitive dedup, preserving order)."""
    merged: list[str] = []
    seen_lower: set[str] = set()
    for raw in [*otodb_tags, *nico_tags]:
        val = raw.replace("|", "/").replace("_", "-").strip()
        if not val:
            continue
        key = val.lower()
        if key not in seen_lower:
            seen_lower.add(key)
            merged.append(val)
    return f"|{'|'.join(merged)}|" if merged else ""


def _build_comment(
    url: str, otodb_tags: list[str], nico_tags: list[str], max_chars: int = 4000
) -> str:
    """Format video URL + readable tags for \\xa9cmt within Navidrome's 4096-char limit."""
    display: list[str] = []
    seen_lower: set[str] = set()
    for raw in [*otodb_tags, *nico_tags]:
        val = raw.replace("|", "/").replace("_", "-").strip()
        if not val or val.lower() == "otodb":
            continue
        key = val.lower()
        if key not in seen_lower:
            seen_lower.add(key)
            display.append(val)''',
        r'''def _build_grouping(
    otodb_tags: list[str], nico_tags: list[str], bili_tags: list[str] | None = None
) -> str:
    """Merge otoDB, Niconico, and Bilibili tags (case-insensitive dedup, preserving order)."""
    merged: list[str] = []
    seen_lower: set[str] = set()
    for raw in [*otodb_tags, *nico_tags, *(bili_tags or [])]:
        val = raw.replace("|", "/").replace("_", "-").strip()
        if not val:
            continue
        key = val.lower()
        if key not in seen_lower:
            seen_lower.add(key)
            merged.append(val)
    return f"|{'|'.join(merged)}|" if merged else ""


def _build_comment(
    url: str,
    otodb_tags: list[str],
    nico_tags: list[str],
    bili_tags: list[str] | None = None,
    max_chars: int = 4000,
) -> str:
    """Format video URL + readable tags for \\xa9cmt within Navidrome's 4096-char limit."""
    display: list[str] = []
    seen_lower: set[str] = set()
    for raw in [*otodb_tags, *nico_tags, *(bili_tags or [])]:
        val = raw.replace("|", "/").replace("_", "-").strip()
        if not val or val.lower() == "otodb":
            continue
        key = val.lower()
        if key not in seen_lower:
            seen_lower.add(key)
            display.append(val)''',
        "build_grouping_comment",
    )

    src = replace_exact(
        src,
        r'''    return vid, "error", [], "retry exhausted"


# ============================================================
# Rename''',
        r'''    return vid, "error", [], "retry exhausted"


def do_bili_tags(vid: str) -> tuple[str, str, list[str], str]:
    """Fetch Bilibili video tags via archive/tags API, falling back to yt-dlp -j."""
    url = "https://api.bilibili.com/x/tag/archive/tags"
    cookies = _load_bili_cookies()
    with bili_sem:
        time.sleep(BILI_API_DELAY)
        for attempt in range(2):
            try:
                r = requests.get(
                    url,
                    params={"bvid": vid},
                    headers=BILI_HEADERS,
                    cookies=cookies,
                    timeout=15,
                )
                if r.status_code == 412:
                    break  # Fallback to yt-dlp (uses browser cookies if configured)
                if r.status_code == 429 and attempt == 0:
                    time.sleep(2.0)
                    continue
                if r.status_code == 404:
                    return vid, "not_found", [], ""
                r.raise_for_status()
                body = r.json()
                code = body.get("code")
                if code in (62002, -404):
                    return vid, "not_found", [], ""
                if code == -412:
                    break
                if code != 0:
                    return vid, "error", [], f"Bili code {code}"
                tags: list[str] = []
                seen_lower: set[str] = set()
                for item in body.get("data") or []:
                    raw = str(item.get("tag_name") or "").strip()
                    val = raw.replace("|", "/").replace("_", "-").strip()
                    if val and val.lower() not in seen_lower:
                        seen_lower.add(val.lower())
                        tags.append(val)
                return vid, "found", tags, ""
            except requests.exceptions.Timeout:
                if attempt == 0:
                    time.sleep(1.5)
                    continue
                return vid, "error", [], "timed out"
            except Exception as e:
                return vid, "error", [], str(e)

    # Fallback via yt-dlp --skip-download -j
    cmd = ["yt-dlp"]
    if CONFIG_PATH.exists():
        cmd.extend(["--config-location", str(CONFIG_PATH)])
    cmd.extend(["--no-playlist", "-j", "--skip-download", get_video_url(vid, "bilibili")])
    ok, out = run(cmd, timeout=45)
    if ok and out.strip():
        for line in reversed(out.strip().splitlines()):
            line = line.strip()
            if not line.startswith("{"):
                continue
            try:
                d = json.loads(line)
                tags: list[str] = []
                seen_lower: set[str] = set()
                for raw in d.get("tags") or []:
                    val = str(raw).replace("|", "/").replace("_", "-").strip()
                    if val and val.lower() not in seen_lower:
                        seen_lower.add(val.lower())
                        tags.append(val)
                return vid, "found", tags, ""
            except json.JSONDecodeError:
                continue
    return vid, "error", [], "HTTP 412 / yt-dlp fallback failed"


# ============================================================
# Rename''',
        "do_bili_tags",
    )

    # 12. _fetch_playlist_items + _fetch_bili_added_dates
    src = replace_exact(
        src,
        r'''def _fetch_playlist_items(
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
                    vid = m.group(1)''',
        r'''def _fetch_playlist_items(
    playlist_url: str, source: str
) -> tuple[bool, str, list[RemoteSong], str]:
    target_url = _normalize_bili_url(playlist_url) if source == "bilibili" else playlist_url
    cmd = ["yt-dlp"]
    if CONFIG_PATH.exists():
        cmd.extend(["--config-location", str(CONFIG_PATH)])
    cmd.extend(["--flat-playlist", "-j", target_url])
    ok, out = run(cmd)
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
            if vid and source == "bilibili":
                vid = re.sub(r"_p\d+$", "", str(vid))
            if not vid and d.get("url"):
                m = re.search(
                    r"((?:sm|nm|so)\d+|BV[0-9A-Za-z]{10}|[a-zA-Z0-9_-]{11})",
                    str(d["url"]),
                )
                if m:
                    vid = m.group(1)''',
        "fetch_playlist_items",
    )

    src = replace_exact(
        src,
        r'''    return added_map


# ============================================================
# Sync''',
        r'''    return added_map


def _fetch_bili_added_dates(fav_url: str) -> dict[str, float]:
    """Fetch exact favlist-added timestamps (fav_time) via Bilibili fav API."""
    fid = _extract_bili_fid(fav_url)
    if not fid:
        return {}

    added_map: dict[str, float] = {}
    page = 1
    cookies = _load_bili_cookies()

    while True:
        try:
            r = requests.get(
                "https://api.bilibili.com/x/v3/fav/resource/list",
                params={
                    "media_id": fid,
                    "pn": page,
                    "ps": 20,
                    "platform": "web",
                    "order": "mtime",
                },
                headers=BILI_HEADERS,
                cookies=cookies,
                timeout=15,
            )
            if r.status_code != 200:
                console.log(f"[yellow]⚠ Bilibili fav API HTTP {r.status_code}[/yellow]")
                return {}
            body = r.json()
            if body.get("code") != 0:
                console.log(
                    f"[yellow]⚠ Bilibili fav API code {body.get('code')}: "
                    f"{body.get('message', '')}[/yellow]"
                )
                return {}
            data = body.get("data") or {}
        except Exception as e:
            console.log(f"[yellow]⚠ Bilibili fav API error: {e}[/yellow]")
            return {}

        for item in data.get("medias") or []:
            bvid = item.get("bvid") or item.get("bv_id")
            fav_time = item.get("fav_time") or 0
            if bvid and fav_time > 0:
                added_map[str(bvid)] = float(fav_time)

        if not data.get("has_more"):
            break
        page += 1
        time.sleep(0.15)

    return added_map


# ============================================================
# Sync''',
        "fetch_bili_added_dates",
    )

    # 13. sync() signature + Bilibili fetch & 3-way merge
    src = replace_exact(
        src,
        r'''def sync(
    url: str,
    check_sb: bool = False,
    check_lyrics: bool = False,
    check_thumbnail: bool = False,
    check_otodb: bool = False,
    check_nico: bool = False,
) -> None:''',
        r'''def sync(
    url: str,
    check_sb: bool = False,
    check_lyrics: bool = False,
    check_thumbnail: bool = False,
    check_otodb: bool = False,
    check_nico: bool = False,
    check_bili: bool = False,
) -> None:''',
        "sync_sig",
    )

    src = replace_exact(
        src,
        r'''    # -- Merge Niconico into YouTube order by added date (preserve YT order) --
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
                )''',
        r'''    # -- Fetch paired Bilibili favlist (if configured) --
    bili_url = BILI_PLAYLISTS.get(url)
    bili_fetch_failed = False
    bili_songs: list[RemoteSong] = []
    if bili_url:
        console.log("[cyan]Fetching Bilibili favlist...[/cyan]")
        bili_ok, _, bili_songs, bili_out = _fetch_playlist_items(bili_url, "bilibili")
        if bili_ok:
            console.log(f"[green]Bilibili favlist:[/green] {len(bili_songs)} song(s)")
            for i, s in enumerate(bili_songs):
                s.source_order = i
            remote_songs.extend(bili_songs)
        else:
            bili_fetch_failed = True
            console.log(
                "[yellow]⚠ Failed to fetch Bilibili favlist. "
                "Existing Bilibili files will be protected from deletion.[/yellow]"
            )
            console.log(f"[dim]{_extract_error_summary(bili_out)}[/dim]")

    # -- Merge Niconico & Bilibili into YouTube order by added date (preserve YT order) --
    has_extra_nico = bool(nico_url and nico_songs and not nico_fetch_failed)
    has_extra_bili = bool(bili_url and bili_songs and not bili_fetch_failed)
    if has_extra_nico or has_extra_bili:
        yt_api_key = _load_yt_api_key()
        if not yt_api_key:
            console.log(
                "[yellow]⚠ No YouTube API key found "
                "(set YOUTUBE_API_KEY or ~/.config/yt-dlp/youtube_api_key); "
                "keeping default YT→Nico→Bili order.[/yellow]"
            )
        else:
            yt_dates = _fetch_yt_added_dates(url, yt_api_key)
            for s in yt_songs:
                s.added_at = yt_dates.get(s.id, 0.0)
            yt_has_dates = any(s.added_at > 0 for s in yt_songs)

            extra_to_merge: list[RemoteSong] = []
            extra_tail: list[RemoteSong] = []

            if has_extra_nico:
                nico_dates = _fetch_nico_added_dates(nico_url)
                for s in nico_songs:
                    s.added_at = nico_dates.get(s.id, 0.0)
                if yt_has_dates and any(s.added_at > 0 for s in nico_songs):
                    extra_to_merge.extend(nico_songs)
                else:
                    extra_tail.extend(nico_songs)

            if has_extra_bili:
                bili_dates = _fetch_bili_added_dates(bili_url)
                for s in bili_songs:
                    s.added_at = bili_dates.get(s.id, 0.0)
                if yt_has_dates and any(s.added_at > 0 for s in bili_songs):
                    extra_to_merge.extend(bili_songs)
                else:
                    extra_tail.extend(bili_songs)

            if extra_to_merge:
                if SORT_NEWEST_FIRST:
                    extra_sorted = sorted(
                        extra_to_merge,
                        key=lambda s: (
                            0 if s.added_at > 0 else 1,
                            -s.added_at,
                            0 if s.source == "nicovideo" else 1,
                            s.source_order,
                        ),
                    )
                else:
                    extra_sorted = sorted(
                        extra_to_merge,
                        key=lambda s: (
                            0 if s.added_at > 0 else 1,
                            s.added_at,
                            0 if s.source == "nicovideo" else 1,
                            s.source_order,
                        ),
                    )

                merged: list[RemoteSong] = []
                extra_idx = 0
                extra_len = len(extra_sorted)

                for yt_song in yt_songs:
                    while extra_idx < extra_len:
                        ex = extra_sorted[extra_idx]
                        if ex.added_at <= 0 or yt_song.added_at <= 0:
                            break
                        should_insert = (
                            ex.added_at > yt_song.added_at
                            if SORT_NEWEST_FIRST
                            else ex.added_at < yt_song.added_at
                        )
                        if should_insert:
                            merged.append(ex)
                            extra_idx += 1
                        else:
                            break
                    merged.append(yt_song)

                merged.extend(extra_sorted[extra_idx:])
                merged.extend(extra_tail)
                remote_songs = merged

                mode_label = (
                    "newest → oldest" if SORT_NEWEST_FIRST else "oldest → newest"
                )
                parts = [
                    f"YT {sum(1 for s in yt_songs if s.added_at > 0)}/{len(yt_songs)} (order preserved)"
                ]
                if has_extra_nico:
                    parts.append(
                        f"Nico {sum(1 for s in nico_songs if s.added_at > 0)}/{len(nico_songs)}"
                    )
                if has_extra_bili:
                    parts.append(
                        f"Bili {sum(1 for s in bili_songs if s.added_at > 0)}/{len(bili_songs)}"
                    )
                console.log(
                    f"[green]Merged into YouTube order by added date ({mode_label}):[/green] "
                    + ", ".join(parts)
                )
            else:
                console.log(
                    "[yellow]⚠ Could not fetch added dates from extra sources; "
                    "keeping default YT→Nico→Bili order.[/yellow]"
                )''',
        "merge_bili",
    )

    # 14. Index load + backfill + scan_and_clean
    src = replace_exact(
        src,
        r'''    old_nico_status: dict[str, str] = {}
    old_nico_tags: dict[str, list[str]] = {}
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
                    old_otodb_status[s["id"]] = s.get("otodb_status", "")
                    old_otodb_work_id[s["id"]] = s.get("otodb_work_id")
                    old_otodb_tags[s["id"]] = s.get("otodb_tags") or []
                    old_nico_status[s["id"]] = s.get("nico_status", "")
                    old_nico_tags[s["id"]] = s.get("nico_tags") or []
                    old_meta[s["id"]] = s''',
        r'''    old_nico_status: dict[str, str] = {}
    old_nico_tags: dict[str, list[str]] = {}
    old_bili_status: dict[str, str] = {}
    old_bili_tags: dict[str, list[str]] = {}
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
                    old_otodb_status[s["id"]] = s.get("otodb_status", "")
                    old_otodb_work_id[s["id"]] = s.get("otodb_work_id")
                    old_otodb_tags[s["id"]] = s.get("otodb_tags") or []
                    old_nico_status[s["id"]] = s.get("nico_status", "")
                    old_nico_tags[s["id"]] = s.get("nico_tags") or []
                    old_bili_status[s["id"]] = s.get("bili_status", "")
                    old_bili_tags[s["id"]] = s.get("bili_tags") or []
                    old_meta[s["id"]] = s''',
        "load_bili_cache",
    )

    src = replace_exact(
        src,
        r'''        song.grouping = _build_grouping(
            old_otodb_tags.get(song.id, []),
            old_nico_tags.get(song.id, []),
        )
        song.comment_text = _build_comment(
            get_video_url(song.id, song.source),
            old_otodb_tags.get(song.id, []),
            old_nico_tags.get(song.id, []),
        )

    # -- Clean duplicates and orphans --
    remote_ids = {s.id for s in remote_songs}
    local_map = scan_and_clean(
        work_dir,
        remote_ids,
        protect_nico_fallback=nico_fetch_failed,
    )''',
        r'''        song.grouping = _build_grouping(
            old_otodb_tags.get(song.id, []),
            old_nico_tags.get(song.id, []),
            old_bili_tags.get(song.id, []),
        )
        song.comment_text = _build_comment(
            get_video_url(song.id, song.source),
            old_otodb_tags.get(song.id, []),
            old_nico_tags.get(song.id, []),
            old_bili_tags.get(song.id, []),
        )

    # -- Clean duplicates and orphans --
    remote_ids = {s.id for s in remote_songs}
    local_map = scan_and_clean(
        work_dir,
        remote_ids,
        protect_nico_fallback=nico_fetch_failed,
        protect_bili_fallback=bili_fetch_failed,
    )''',
        "backfill_and_scan",
    )

    # Both Phase 1 and Phase 7 staging scans
    src = replace_exact(
        src,
        r'''            staged_map = scan_and_clean(
                staging_dir,
                remote_ids,
                protect_nico_fallback=nico_fetch_failed,
            )''',
        r'''            staged_map = scan_and_clean(
                staging_dir,
                remote_ids,
                protect_nico_fallback=nico_fetch_failed,
                protect_bili_fallback=bili_fetch_failed,
            )''',
        "staging_scan",
        expected=2,
    )

    # 15. Phase 3d: Bilibili tags + merged grouping/comment before Phase 4
    src = replace_exact(
        src,
        r'''        for s in remote_songs:
            if s.id in working_map:
                s.grouping = _build_grouping(
                    new_otodb_tags.get(s.id, []),
                    new_nico_tags.get(s.id, []),
                )
                s.comment_text = _build_comment(
                    get_video_url(s.id, s.source),
                    new_otodb_tags.get(s.id, []),
                    new_nico_tags.get(s.id, []),
                )''',
        r'''        # -- Phase 3d: Bilibili tags (bilibili only: new, unchecked/errored, or --check-bili) --
        if check_bili:
            songs_check_bili = [
                s
                for s in remote_songs
                if s.id in working_map and s.source == "bilibili"
            ]
        else:
            songs_check_bili = [
                s
                for s in remote_songs
                if s.id in working_map
                and s.source == "bilibili"
                and (
                    s.id in newly_downloaded
                    or old_bili_status.get(s.id, "") in ("", "error")
                )
            ]

        new_bili_status: dict[str, str] = {}
        new_bili_tags: dict[str, list[str]] = {}
        check_bili_ids = {s.id for s in songs_check_bili}

        for s in remote_songs:
            if s.id not in working_map:
                continue
            if s.source != "bilibili":
                new_bili_status[s.id] = "n/a"
                new_bili_tags[s.id] = []
            elif s.id not in check_bili_ids:
                new_bili_status[s.id] = old_bili_status.get(s.id, "")
                new_bili_tags[s.id] = old_bili_tags.get(s.id, [])

        # If download already captured .info.json tags, skip extra API call unless --check-bili
        bili_need_api: list[RemoteSong] = []
        for s in songs_check_bili:
            if not check_bili and s.bili_tags:
                new_bili_status[s.id] = "found"
                new_bili_tags[s.id] = s.bili_tags
                console.log(
                    f"[cyan]BiliTag ok[/cyan] [green]{len(s.bili_tags)} tags[/green] {s.title}"
                )
            else:
                bili_need_api.append(s)

        if bili_need_api:
            console.log(f"[dim]Bilibili tags: checking {len(bili_need_api)} songs[/dim]")
            with make_progress() as p:
                task = p.add_task("BiliTags", total=len(bili_need_api))
                with ThreadPoolExecutor(max_workers=BILI_CONCURRENCY) as pool:
                    futures = {
                        pool.submit(do_bili_tags, s.id): s.id
                        for s in bili_need_api
                    }
                    for fut in as_completed(futures):
                        vid, status, tags, err_msg = fut.result()
                        song = otodb_song_by_id[vid]
                        if status == "error":
                            console.log(
                                f"[red]BiliTag error[/red] {song.title} [dim]({err_msg})[/dim]"
                            )
                            new_bili_status[vid] = old_bili_status.get(vid, "error")
                            new_bili_tags[vid] = old_bili_tags.get(vid, [])
                        elif status == "not_found":
                            console.log(f"[dim]BiliTag none {song.title}[/dim]")
                            new_bili_status[vid] = "not_found"
                            new_bili_tags[vid] = []
                        else:
                            console.log(
                                f"[cyan]BiliTag ok[/cyan] [green]{len(tags)} tags[/green] {song.title}"
                            )
                            new_bili_status[vid] = "found"
                            new_bili_tags[vid] = tags
                        p.advance(task)
        elif not songs_check_bili:
            console.log("[dim]Bilibili tags: nothing to check[/dim]")

        for s in remote_songs:
            if s.id in working_map:
                s.grouping = _build_grouping(
                    new_otodb_tags.get(s.id, []),
                    new_nico_tags.get(s.id, []),
                    new_bili_tags.get(s.id, []),
                )
                s.comment_text = _build_comment(
                    get_video_url(s.id, s.source),
                    new_otodb_tags.get(s.id, []),
                    new_nico_tags.get(s.id, []),
                    new_bili_tags.get(s.id, []),
                )''',
        "phase_3d",
    )

    # 16. Save index
    src = replace_exact(
        src,
        r'''                    "nico_status": new_nico_status.get(s.id, ""),
                    "nico_tags": new_nico_tags.get(s.id, []),
                }
            )

    with open(index_path, "w", encoding="utf-8") as f:
        json.dump(
            {
                "album": album_name,
                "url": url,
                "nico_url": nico_url,
                "year": album_year,''',
        r'''                    "nico_status": new_nico_status.get(s.id, ""),
                    "nico_tags": new_nico_tags.get(s.id, []),
                    "bili_status": new_bili_status.get(s.id, ""),
                    "bili_tags": new_bili_tags.get(s.id, []),
                }
            )

    with open(index_path, "w", encoding="utf-8") as f:
        json.dump(
            {
                "album": album_name,
                "url": url,
                "nico_url": nico_url,
                "bili_url": bili_url,
                "year": album_year,''',
        "save_index",
    )

    # 17. CLI flags & __main__
    src = replace_exact(
        src,
        r'''    parser.add_argument(
        "-c",
        "--check",
        action="store_true",
        help="Check existing songs for SponsorBlock changes, missing lyrics, missing/corrupt thumbnails, otoDB tags, AND Niconico tags",
    )''',
        r'''    parser.add_argument(
        "-c",
        "--check",
        action="store_true",
        help="Check existing songs for SponsorBlock changes, missing lyrics, missing/corrupt thumbnails, otoDB tags, Niconico tags, AND Bilibili tags",
    )''',
        "parse_args_check",
    )

    src = replace_exact(
        src,
        r'''    parser.add_argument(
        "--check-nico",
        action="store_true",
        help="Check existing Niconico songs for tags only",
    )''',
        r'''    parser.add_argument(
        "--check-nico",
        action="store_true",
        help="Check existing Niconico songs for tags only",
    )
    parser.add_argument(
        "--check-bili",
        action="store_true",
        help="Check existing Bilibili songs for tags only",
    )''',
        "parse_args_bili",
    )

    src = replace_exact(
        src,
        r'''    check_nico = opts.check or opts.check_nico

    if not opts.target:
        cwd = Path.cwd().name
        url = DIR_ALIASES.get(cwd)
        if not url:
            console.print(
                "[red]Usage:[/red] ./yt.py [-c|--check] [--check-sb] "
                "[--check-lyrics] [--check-thumbnail] [--check-otodb] [--check-nico] [--wipe-lyrics] [--wipe-thumbnail] [url|alias]"
            )''',
        r'''    check_nico = opts.check or opts.check_nico
    check_bili = opts.check or opts.check_bili

    if not opts.target:
        cwd = Path.cwd().name
        url = DIR_ALIASES.get(cwd)
        if not url:
            console.print(
                "[red]Usage:[/red] ./yt.py [-c|--check] [--check-sb] "
                "[--check-lyrics] [--check-thumbnail] [--check-otodb] [--check-nico] [--check-bili] [--wipe-lyrics] [--wipe-thumbnail] [url|alias]"
            )''',
        "main_flags",
    )

    src = replace_exact(
        src,
        r'''            check_nico=check_nico,
        )''',
        r'''            check_nico=check_nico,
            check_bili=check_bili,
        )''',
        "main_sync_call",
    )

    YT_PATH.write_text(src, encoding="utf-8")
    py_compile.compile(str(YT_PATH), doraise=True)
    print("OK: yt.py patched with Bilibili favlist + tags + fav_time merge (backup: yt.py.bili.bak)")


if __name__ == "__main__":
    main()
