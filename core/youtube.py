"""Safe YouTube URL validation and audio download helpers."""

from pathlib import Path
from urllib.parse import parse_qs, urlparse


MAX_YOUTUBE_BYTES = 500 * 1024 * 1024
MAX_YOUTUBE_DURATION_SECONDS = 6 * 60 * 60

_YOUTUBE_HOSTS = {
    "youtube.com",
    "www.youtube.com",
    "m.youtube.com",
    "music.youtube.com",
    "youtube-nocookie.com",
    "www.youtube-nocookie.com",
    "youtu.be",
}


def validate_youtube_url(value: str) -> str:
    """Return a normalized supported YouTube video URL or raise ValueError."""
    url = value.strip()
    if not url or len(url) > 2048:
        raise ValueError("Enter a valid YouTube video URL")

    parsed = urlparse(url)
    host = (parsed.hostname or "").lower().rstrip(".")
    if parsed.scheme not in {"http", "https"} or host not in _YOUTUBE_HOSTS:
        raise ValueError("Only YouTube video URLs are supported")

    if host == "youtu.be":
        has_video = bool(parsed.path.strip("/"))
    else:
        path = parsed.path.rstrip("/")
        has_video = (
            (path == "/watch" and bool(parse_qs(parsed.query).get("v")))
            or path.startswith(("/shorts/", "/live/", "/embed/"))
        )

    if not has_video:
        raise ValueError("Enter a direct YouTube video URL, not a channel or playlist URL")
    return url


def download_youtube_audio(url: str, output_dir: str | Path) -> tuple[Path, dict]:
    """Download one YouTube video's best available audio stream with yt-dlp."""
    from yt_dlp import YoutubeDL

    safe_url = validate_youtube_url(url)
    destination = Path(output_dir)
    destination.mkdir(parents=True, exist_ok=True)

    def video_filter(info: dict, *, incomplete: bool = False) -> str | None:
        if info.get("is_live") or info.get("live_status") == "is_live":
            return "Live streams are not supported"
        duration = info.get("duration")
        if duration and duration > MAX_YOUTUBE_DURATION_SECONDS:
            return "YouTube videos longer than 6 hours are not supported"
        return None

    options = {
        "format": "bestaudio[ext=m4a]/bestaudio/best",
        "outtmpl": str(destination / "%(id)s.%(ext)s"),
        "noplaylist": True,
        "playlist_items": "1",
        "max_filesize": MAX_YOUTUBE_BYTES,
        "match_filter": video_filter,
        "restrictfilenames": True,
        "quiet": True,
        "noprogress": True,
        "no_warnings": True,
        "socket_timeout": 30,
        "retries": 3,
        "cachedir": False,
    }

    with YoutubeDL(options) as downloader:
        info = downloader.extract_info(safe_url, download=True)

    if info.get("_type") == "playlist":
        entries = [entry for entry in info.get("entries", []) if entry]
        if len(entries) != 1:
            raise ValueError("Only one YouTube video can be imported at a time")
        info = entries[0]

    duration = info.get("duration")
    if duration and duration > MAX_YOUTUBE_DURATION_SECONDS:
        raise ValueError("YouTube videos longer than 6 hours are not supported")

    candidates = []
    for item in info.get("requested_downloads") or []:
        if item.get("filepath"):
            candidates.append(Path(item["filepath"]))
    if info.get("filepath"):
        candidates.append(Path(info["filepath"]))
    candidates.extend(destination.glob("*"))

    audio_path = next((path for path in candidates if path.is_file()), None)
    if audio_path is None:
        raise RuntimeError("YouTube audio download did not produce a file")
    if audio_path.stat().st_size > MAX_YOUTUBE_BYTES:
        raise ValueError("YouTube audio exceeds the 500 MB limit")

    metadata = {
        "id": str(info.get("id") or "video"),
        "title": str(info.get("title") or "YouTube video"),
        "channel": str(info.get("channel") or info.get("uploader") or ""),
        "duration": duration,
        "webpage_url": str(info.get("webpage_url") or safe_url),
    }
    return audio_path, metadata
