"""VK audio playlists: URL matching, web-session API flow, PM-only guard."""

import pytest
from yt_dlp.utils import DownloadError

import media
import storage


# ---------------------------------------------------------------------------
# URL matching
# ---------------------------------------------------------------------------

def test_playlist_url_matching():
    assert media.vk_audio_playlist_id(
        "https://vk.ru/audio_playlist-2000098905_28098905"
    ) == {"owner_id": -2000098905, "playlist_id": 28098905, "access_key": None}
    assert media.vk_audio_playlist_id(
        "https://m.vk.com/audio_playlist-2000098905_28098905?from=share"
    ) == {"owner_id": -2000098905, "playlist_id": 28098905, "access_key": None}
    assert media.vk_audio_playlist_id(
        "https://vk.com/music/playlist/-204353299_426_abc123"
    ) == {"owner_id": -204353299, "playlist_id": 426, "access_key": "abc123"}
    assert media.vk_audio_playlist_id(
        "https://vk.com/music/album/-123_456?access_key=key99"
    ) == {"owner_id": -123, "playlist_id": 456, "access_key": "key99"}
    assert media.vk_audio_playlist_id("https://vk.com/video-1_2") is None
    assert media.vk_audio_playlist_id("https://youtube.com/audio_playlist-1_2") is None
    assert media.vk_audio_playlist_id(None) is None


def test_looks_like_audio():
    assert media.looks_like_audio(
        "https://vk.ru/audio_playlist-2000098905_28098905"
    )
    assert not media.looks_like_audio("https://vk.com/video-1_2")


def test_platform_cookie_grouping():
    data = (
        "# Netscape HTTP Cookie File\n"
        ".vk.ru\tTRUE\t/\tTRUE\t0\tremixsid\tsecret\n"
        ".example.org\tTRUE\t/\tTRUE\t0\tother\tx\n"
    )
    groups = storage.group_cookies_by_platform(data)
    assert "vk" in groups and "remixsid" in groups["vk"]
    assert "example.org" not in groups["vk"]


def test_cookie_header_prefers_vk_ru(tmp_path):
    path = tmp_path / "cookies.txt"
    path.write_text(
        "# Netscape HTTP Cookie File\n"
        ".vk.com\tTRUE\t/\tTRUE\t0\tremixsid\told\n"
        ".vk.ru\tTRUE\t/\tTRUE\t0\tremixsid\tnew\n"
        ".example.org\tTRUE\t/\tTRUE\t0\tother\tx\n"
    )
    header = media._vk_cookie_header(str(path))
    assert "remixsid=new" in header
    assert "old" not in header
    assert "other" not in header


def test_guest_path_refuses_playlist(m):
    with pytest.raises(DownloadError, match="vk-audio-playlist-pm-only"):
        media._fetch_media_files(
            "https://vk.ru/audio_playlist-2000098905_28098905"
        )


def test_error_messages(m):
    import main
    from strings import t

    assert main._download_error_message(
        "vk-audio-playlist-pm-only", lang="en"
    ) == t("vk_audio_playlist_pm_only", lang="en")
    assert main._download_error_message(
        "vk-audio-needs-cookies", lang="ru"
    ) == t("vk_audio_needs_cookies", lang="ru")


# ---------------------------------------------------------------------------
# API flow
# ---------------------------------------------------------------------------

class _Resp:
    def __init__(self, payload=None, status_code=200):
        self._payload = payload
        self.status_code = status_code

    def json(self):
        if isinstance(self._payload, Exception):
            raise self._payload
        return self._payload


_VK_COOKIES = (
    "# Netscape HTTP Cookie File\n"
    ".vk.ru\tTRUE\t/\tTRUE\t0\tremixsid\tsession-secret\n"
)


def _save_vk_cookies():
    storage.save_global_cookies("vk", _VK_COOKIES)


def test_fetch_playlist_flow(m, monkeypatch, tmp_path):
    _save_vk_cookies()
    calls = []
    tracks = [
        {
            "id": 10,
            "owner_id": -1,
            "title": "One",
            "artist": "Artist A",
            "duration": 100,
            "access_key": "k1",
            "album": {
                "title": "Album A",
                "thumb": {"photo_600": "https://img/a.jpg"},
            },
        },
        {
            "id": 11,
            "owner_id": -2,
            "title": "Blocked",
            "artist": "X",
            "content_restricted": 2,
        },
        {
            "id": 12,
            "owner_id": -1,
            "title": "Three",
            "artist": "Artist C",
            "duration": 120,
        },
    ]
    resolved = {
        "-1_10_k1": {
            "id": 10,
            "owner_id": -1,
            "title": "One",
            "artist": "Artist A",
            "duration": 100,
            "url": "https://hls/a.m3u8",
            "access_key": "k1",
            "album": {"title": "Album A"},
        },
        "-1_12": {
            "id": 12,
            "owner_id": -1,
            "title": "Three",
            "artist": "Artist C",
            "duration": 120,
            "url": "https://hls/c.m3u8",
            "album": {"title": "Album A"},
        },
    }

    def fake_post(url, **kwargs):
        data = kwargs.get("data") or {}
        headers = kwargs.get("headers") or {}
        calls.append((url, data, headers))
        if url == media._VK_WEB_TOKEN_URL:
            assert data == {"version": "1", "app_id": "6287487"}
            assert headers["Cookie"] == "remixsid=session-secret"
            return _Resp(
                {
                    "data": {
                        "access_token": "web-token",
                        "expires": 9999999999,
                        "user_id": 1,
                    }
                }
            )
        if url.endswith("/audio.getPlaylists"):
            return _Resp(
                {
                    "response": {
                        "count": 1,
                        "items": [
                            {
                                "id": 28098905,
                                "owner_id": -2000098905,
                                "title": "My Mix",
                                "thumb": {"photo_600": "https://img/pl.jpg"},
                            }
                        ],
                    }
                }
            )
        if url.endswith("/audio.get"):
            assert data["owner_id"] == "-2000098905"
            assert data["album_id"] == "28098905"
            assert data["access_token"] == "web-token"
            return _Resp({"response": {"count": 3, "items": tracks}})
        if url.endswith("/audio.getById"):
            assert data["access_token"] == "web-token"
            return _Resp({"response": [resolved[data["audios"]]]})
        raise AssertionError(f"unexpected url: {url}")

    monkeypatch.setattr(media.requests, "post", fake_post)

    downloads = []

    def fake_download(audio_url, out_path):
        downloads.append((audio_url, out_path))
        with open(out_path, "wb") as f:
            f.write(b"MP3DATA")

    monkeypatch.setattr(media, "_vk_download_track", fake_download)
    tagged = []
    monkeypatch.setattr(
        media, "_tag_mp3", lambda p, meta, cover_url=None: tagged.append((meta, cover_url))
    )
    progress = []

    paths, infos, playlist = media._fetch_vk_audio_playlist(
        "https://vk.ru/audio_playlist-2000098905_28098905",
        str(tmp_path),
        on_track=lambda i, n, title: progress.append((i, n, title)),
    )

    assert [p.rsplit("/", 1)[-1] for p in paths] == ["vk_-1_10.mp3", "vk_-1_12.mp3"]
    assert [u for u, _ in downloads] == [
        "https://hls/a.m3u8",
        "https://hls/c.m3u8",
    ]
    assert progress == [(1, 2, "One"), (2, 2, "Three")]
    assert playlist["title"] == "My Mix"
    assert playlist["thumbnail"] == "https://img/pl.jpg"
    assert playlist["track_count"] == 3
    assert playlist["downloaded"] == 2
    assert playlist["truncated"] == 0
    assert [i["title"] for i in infos] == ["Artist A - One", "Artist C - Three"]
    assert [i["duration"] for i in infos] == [100, 120]
    assert infos[0]["thumbnail"] == "https://img/a.jpg"
    assert tagged[0] == (
        {
            "title": "One",
            "artist": "Artist A",
            "album": "Album A",
            "track": 1,
        },
        "https://img/a.jpg",
    )
    # token is exchanged once, before the API calls; track IDs carry access_key
    assert calls[0][0] == media._VK_WEB_TOKEN_URL
    assert calls[0][1] == {"version": "1", "app_id": "6287487"}
    # temp cookie file is cleaned up
    assert not list(tmp_path.glob("cookies_*"))


def test_fetch_playlist_skips_broken_track(m, monkeypatch, tmp_path):
    _save_vk_cookies()
    tracks = [
        {"id": 20, "owner_id": -1, "title": "Broken", "artist": "A"},
        {
            "id": 21,
            "owner_id": -1,
            "title": "Fallback URL",
            "artist": "B",
            "url": "https://hls/fallback.m3u8",
        },
    ]

    def fake_post(url, **kwargs):
        if url == media._VK_WEB_TOKEN_URL:
            return _Resp({"data": {"access_token": "tok", "expires": 9999999999}})
        if url.endswith("/audio.getPlaylists"):
            return _Resp({"response": {"count": 0, "items": []}})
        if url.endswith("/audio.get"):
            return _Resp({"response": {"count": 2, "items": tracks}})
        if url.endswith("/audio.getById"):
            # no fresh record: the first track has no URL and must be skipped
            return _Resp({"response": []})
        raise AssertionError(f"unexpected url: {url}")

    monkeypatch.setattr(media.requests, "post", fake_post)
    monkeypatch.setattr(
        media, "_vk_download_track", lambda u, p: open(p, "wb").write(b"MP3")
    )
    monkeypatch.setattr(media, "_tag_mp3", lambda *a, **k: None)

    paths, infos, playlist = media._fetch_vk_audio_playlist(
        "https://vk.ru/audio_playlist-1_2", str(tmp_path)
    )

    assert [p.rsplit("/", 1)[-1] for p in paths] == ["vk_-1_21.mp3"]
    assert playlist["downloaded"] == 1
    assert playlist["errors"] and "Broken" in playlist["errors"][0]
    assert playlist["title"] == "VK playlist -1_2"


def test_playlist_without_cookies(m):
    with pytest.raises(DownloadError, match="vk-audio-needs-cookies"):
        media._fetch_vk_audio_playlist(
            "https://vk.ru/audio_playlist-2000098905_28098905", "/tmp"
        )


def test_unauthorized_token_exchange(m, monkeypatch):
    _save_vk_cookies()

    def fake_post(url, **kwargs):
        return _Resp({}, status_code=302)

    monkeypatch.setattr(media.requests, "post", fake_post)
    with pytest.raises(DownloadError, match="vk-audio-needs-cookies"):
        media._fetch_vk_audio_playlist(
            "https://vk.ru/audio_playlist-2000098905_28098905", "/tmp"
        )


def test_client_refreshes_token_on_error_5(monkeypatch):
    calls = []
    api_calls = 0

    def fake_post(url, **kwargs):
        nonlocal api_calls
        calls.append(url)
        if url == media._VK_WEB_TOKEN_URL:
            token = "old" if calls.count(media._VK_WEB_TOKEN_URL) == 1 else "new"
            return _Resp({"data": {"access_token": token, "expires": 9999999999}})
        if url.endswith("/audio.get"):
            api_calls += 1
            if api_calls == 1:
                return _Resp({"error": {"error_code": 5, "error_msg": "expired"}})
            assert kwargs["data"]["access_token"] == "new"
            return _Resp({"response": {"count": 0, "items": []}})
        raise AssertionError(url)

    monkeypatch.setattr(media.requests, "post", fake_post)
    monkeypatch.setattr(media.time, "sleep", lambda *_: None)
    client = media._VkAudioClient("remixsid=x")
    result = client.call("audio.get", {"owner_id": "1"})
    assert result == {"count": 0, "items": []}
    assert calls.count(media._VK_WEB_TOKEN_URL) == 2
