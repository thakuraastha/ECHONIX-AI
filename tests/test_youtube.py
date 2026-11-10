import pytest

from core.youtube import download_youtube_audio, validate_youtube_url


@pytest.mark.parametrize(
    "url",
    [
        "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
        "https://youtu.be/dQw4w9WgXcQ",
        "https://www.youtube.com/shorts/dQw4w9WgXcQ",
        "https://www.youtube-nocookie.com/embed/dQw4w9WgXcQ",
    ],
)
def test_validate_youtube_url_accepts_video_urls(url):
    assert validate_youtube_url(url) == url


@pytest.mark.parametrize(
    "url",
    [
        "",
        "javascript:alert(1)",
        "https://example.com/watch?v=dQw4w9WgXcQ",
        "https://youtube.com/playlist?list=example",
        "https://youtube.com/@channel",
    ],
)
def test_validate_youtube_url_rejects_unsupported_urls(url):
    with pytest.raises(ValueError):
        validate_youtube_url(url)


def test_download_youtube_audio_uses_single_video_limits(tmp_path, monkeypatch):
    captured_options = {}

    class FakeYoutubeDL:
        def __init__(self, options):
            captured_options.update(options)

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, traceback):
            return False

        def extract_info(self, url, download):
            audio = tmp_path / "video-id.m4a"
            audio.write_bytes(b"audio")
            return {
                "id": "video-id",
                "title": "Test Video",
                "duration": 60,
                "webpage_url": url,
                "requested_downloads": [{"filepath": str(audio)}],
            }

    monkeypatch.setattr("yt_dlp.YoutubeDL", FakeYoutubeDL)
    path, metadata = download_youtube_audio(
        "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
        tmp_path,
    )

    assert path.read_bytes() == b"audio"
    assert metadata["id"] == "video-id"
    assert captured_options["noplaylist"] is True
    assert captured_options["playlist_items"] == "1"
    assert captured_options["max_filesize"] > 0
