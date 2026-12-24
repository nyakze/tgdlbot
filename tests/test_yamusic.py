"""Yandex Music support: URL matching, OAuth token resolution, API download.

(The site's web handlers that yt-dlp uses are dead — downloads go through the
official API with an OAuth token, like yandex-music-api / yamusic-tui do.)"""

import hashlib
import json
import shutil
import subprocess
import types

import pytest
from yt_dlp.utils import DownloadError

import media
import storage


# ---------------------------------------------------------------------------
# URL matching
# ---------------------------------------------------------------------------

def test_track_id_matching():
    assert media.yamusic_track_id(
        "https://music.yandex.ru/album/40488986/track/703856?utm_medium=copy_link"
    ) == ("40488986", "703856")
    assert media.yamusic_track_id("https://music.yandex.com/album/1/track/2") == ("1", "2")
    assert media.yamusic_track_id("https://music.yandex.ru/album/1") is None
    assert media.yamusic_track_id("https://youtube.com/watch?v=x") is None
    assert media.yamusic_track_id("https://youtube.com/album/1/track/2") is None
    assert media.yamusic_track_id(None) is None


def test_album_id_matching():
    assert media.yamusic_album_id(
        "https://music.yandex.ru/album/5046385"
    ) == "5046385"
    assert media.yamusic_album_id(
        "https://music.yandex.ru/album/5046385?utm_medium=copy_link"
    ) == "5046385"
    assert media.yamusic_album_id("https://music.yandex.com/album/1/") == "1"
    assert media.yamusic_album_id("https://music.yandex.ru/album/1/track/2") is None
    assert media.yamusic_album_id("https://music.yandex.ru/users/me/playlists/1") is None
    assert media.yamusic_album_id("https://youtube.com/album/1") is None
    assert media.yamusic_album_id(None) is None


def test_playlist_id_matching():
    assert media.yamusic_playlist_id(
        "https://music.yandex.ru/playlists/8612fb11-a8b5-eaed-b00d-6a8840046de3"
        "?utm_medium=copy_link&ref_id=19e0535f"
    ) == {"uuid": "8612fb11-a8b5-eaed-b00d-6a8840046de3"}
    assert media.yamusic_playlist_id(
        "https://music.yandex.com/users/someone/playlists/7"
    ) == {"user": "someone", "kind": "7"}
    assert media.yamusic_playlist_id(
        "https://music.yandex.ru/users/me/playlists/1"
    ) == {"user": "me", "kind": "1"}
    assert media.yamusic_playlist_id("https://music.yandex.ru/album/1/track/2") is None
    assert media.yamusic_playlist_id("https://music.yandex.ru/album/1") is None
    assert media.yamusic_playlist_id("https://youtube.com/playlists/123") is None
    assert media.yamusic_playlist_id(None) is None
    assert media.looks_like_audio(
        "https://music.yandex.ru/playlists/8612fb11-a8b5-eaed-b00d-6a8840046de3"
    )


def test_non_track_detection():
    # tracks, albums and playlists are supported — only artist pages remain
    assert not media.yamusic_non_track("https://music.yandex.ru/album/40488986")
    assert not media.yamusic_non_track("https://music.yandex.ru/users/me/playlists/1")
    assert not media.yamusic_non_track(
        "https://music.yandex.ru/playlists/8612fb11-a8b5-eaed-b00d-6a8840046de3"
    )
    assert media.yamusic_non_track("https://music.yandex.ru/artist/12345")
    assert not media.yamusic_non_track("https://music.yandex.ru/album/1/track/2")
    assert not media.yamusic_non_track("https://youtube.com/album/1")


# ---------------------------------------------------------------------------
# OAuth token resolution
# ---------------------------------------------------------------------------

def test_token_from_config(monkeypatch):
    monkeypatch.setattr(media, "yandex_oauth_token", "cfg-token")
    assert media.yamusic_token() == "cfg-token"


def test_token_missing_raises_helpful_error(monkeypatch):
    monkeypatch.setattr(media, "yandex_oauth_token", None)
    with pytest.raises(DownloadError, match="/yamusic"):
        media.yamusic_token()


def test_token_from_db(m, monkeypatch):
    monkeypatch.setattr(media, "yandex_oauth_token", None)
    storage.db_query(
        "INSERT INTO bot_kv (key, value) VALUES ('yandex_oauth', ?)",
        (storage.encrypt_cookie("db-token"),),
        commit=True,
    )
    assert media.yamusic_token() == "db-token"


def test_forget_deletes_token(m, fake_bot, monkeypatch):
    import main
    from conftest import make_message, make_user
    from strings import t

    storage.db_query(
        "INSERT INTO bot_kv (key, value) VALUES ('yandex_oauth', ?)",
        (storage.encrypt_cookie("db-token"),),
        commit=True,
    )
    calls = []

    def fake_post(url, **kwargs):
        calls.append((url, kwargs.get("data")))
        return _Resp({"status": "ok"})

    monkeypatch.setattr(main.requests, "post", fake_post)
    msg = make_message("/yamusic forget", user=make_user(uid=42424242))

    main.yamusic_command(msg)

    assert fake_bot.sent == [t("yamusic_forgot")]
    # the token is revoked on Yandex's side, not just dropped locally
    assert calls and calls[0][0] == "https://oauth.yandex.ru/revoke_token"
    assert calls[0][1]["access_token"] == "db-token"
    with pytest.raises(DownloadError):
        media.yamusic_token()


# ---------------------------------------------------------------------------
# download flow
# ---------------------------------------------------------------------------

class _Resp:
    def __init__(self, json_data=None, text="", content=b""):
        self._json = json_data
        self.text = text
        self.content = content

    def json(self):
        return self._json

    def raise_for_status(self):
        pass


def test_fetch_track_flow(m, monkeypatch, tmp_path):
    monkeypatch.setattr(media, "yandex_oauth_token", "tok")
    track = {
        "title": "Song",
        "artists": [{"name": "Artist"}],
        "durationMs": 5000,
        "albums": [{"coverUri": "avatars.yandex.net/x/%%"}],
    }
    infos = [
        {"downloadInfoUrl": "https://storage/info-aac.xml", "codec": "aac", "bitrate": 256},
        {"downloadInfoUrl": "https://storage/info-mp3.xml", "codec": "mp3", "bitrate": 128},
    ]
    xml = (
        "<download-info><host>storage.mds.yandex.net</host>"
        "<path>/get-file/x</path><ts>111</ts><s>sigs</s></download-info>"
    )

    def fake_post(url, **kwargs):
        if url.endswith("/tracks"):
            assert kwargs["data"]["track-ids"] == "703856"
            return _Resp({"result": [track]})
        raise AssertionError(f"unexpected post: {url}")

    def fake_get(url, **kwargs):
        if url.endswith("/tracks/703856/download-info"):
            return _Resp({"result": infos})
        if url.endswith("info-mp3.xml"):
            return _Resp(text=xml)
        if url.startswith("https://storage.mds.yandex.net/get-mp3/"):
            key = hashlib.md5(b"XGRlBW9FXlekgbPrRHuSiA" + b"get-file/x" + b"sigs").hexdigest()
            assert f"/get-mp3/{key}/111/get-file/x?track-id=703856" == url.split("storage.mds.yandex.net")[1]
            return _Resp(content=b"MP3DATA")
        raise AssertionError(f"unexpected url: {url}")

    monkeypatch.setattr(media.requests, "post", fake_post)
    monkeypatch.setattr(media.requests, "get", fake_get)
    tagged = []
    monkeypatch.setattr(media, "_tag_mp3", lambda p, meta, cover_url=None: tagged.append((meta, cover_url)))

    path, info = media._fetch_yamusic_track(
        "https://music.yandex.ru/album/1/track/703856", str(tmp_path)
    )

    assert open(path, "rb").read() == b"MP3DATA"
    assert path.endswith("yamusic_703856.mp3")
    assert info["title"] == "Artist - Song"
    assert info["thumbnail"] == "https://avatars.yandex.net/x/orig"
    assert info["duration"] == 5.0
    # ID3 tags carry song + artist, cover goes with them
    assert tagged == [
        (
            {
                "title": "Song",
                "artist": "Artist",
                "album": "",
                "date": "",
                "track": "",
                "genre": "",
            },
            "https://avatars.yandex.net/x/orig",
        )
    ]


def test_fetch_track_api_error(m, monkeypatch, tmp_path):
    monkeypatch.setattr(media, "yandex_oauth_token", "tok")

    def fake_post(url, **kwargs):
        return _Resp({"error": {"name": "oauth-token-invalid", "message": "bad token"}})

    monkeypatch.setattr(media.requests, "post", fake_post)
    with pytest.raises(DownloadError, match="bad token"):
        media._fetch_yamusic_track(
            "https://music.yandex.ru/album/1/track/2", str(tmp_path)
        )


def test_fetch_album_flow(m, monkeypatch, tmp_path):
    monkeypatch.setattr(media, "yandex_oauth_token", "tok")
    album = {
        "id": "5046385",
        "title": "Album",
        "year": 2005,
        "coverUri": "avatars.yandex.net/album/%%",
        "volumes": [
            [
                {
                    "id": 11,
                    "title": "One",
                    "artists": [{"name": "A"}],
                    "durationMs": 1000,
                    "trackPosition": {"index": 1},
                },
                {
                    "id": 12,
                    "title": "Two",
                    "artists": [{"name": "B"}],
                    "durationMs": 2000,
                },
            ],
            [
                {
                    "id": 13,
                    "title": "Three",
                    "artists": [{"name": "C"}],
                    "durationMs": 3000,
                    "available": False,
                }
            ],
        ],
    }
    infos = [
        {
            "downloadInfoUrl": "https://storage/info.xml",
            "codec": "mp3",
            "bitrate": 320,
        }
    ]
    xml = (
        "<download-info><host>storage.mds.yandex.net</host>"
        "<path>/get-file/x</path><ts>111</ts><s>sigs</s></download-info>"
    )

    def fake_get(url, **kwargs):
        if url.endswith("/albums/5046385/with-tracks"):
            return _Resp({"result": album})
        if any(
            url.endswith(f"/tracks/{track_id}/download-info")
            for track_id in (11, 12, 13)
        ):
            return _Resp({"result": infos})
        if url.endswith("info.xml"):
            return _Resp(text=xml)
        if url.startswith("https://storage.mds.yandex.net/get-mp3/"):
            track_id = url.rsplit("track-id=", 1)[1]
            return _Resp(content=f"MP3:{track_id}".encode())
        raise AssertionError(f"unexpected url: {url}")

    monkeypatch.setattr(media.requests, "get", fake_get)
    tagged = []
    monkeypatch.setattr(
        media,
        "_tag_mp3",
        lambda p, meta, cover_url=None: tagged.append((meta, cover_url)),
    )
    progress = []

    paths, track_infos, album_info = media._fetch_yamusic_album(
        "https://music.yandex.ru/album/5046385",
        str(tmp_path),
        on_track=lambda i, n, title: progress.append((i, n, title)),
    )

    assert [p.rsplit("/", 1)[-1] for p in paths] == [
        "yamusic_11.mp3",
        "yamusic_12.mp3",
    ]
    assert [t["webpage_url"] for t in track_infos] == [
        "https://music.yandex.ru/album/5046385/track/11",
        "https://music.yandex.ru/album/5046385/track/12",
    ]
    assert progress == [(1, 2, "One"), (2, 2, "Two")]
    # unavailable tracks are filtered out and do not count as playable
    assert album_info["track_count"] == 2
    assert album_info["downloaded"] == 2
    assert album_info["truncated"] == 0
    assert album_info["limit"] == 50
    # every track gets the album-level title/year/cover tags
    assert tagged == [
        (
            {
                "title": "One",
                "artist": "A",
                "album": "Album",
                "date": 2005,
                "track": 1,
                "genre": "",
            },
            "https://avatars.yandex.net/album/orig",
        ),
        (
            {
                "title": "Two",
                "artist": "B",
                "album": "Album",
                "date": 2005,
                "track": 2,
                "genre": "",
            },
            "https://avatars.yandex.net/album/orig",
        ),
    ]


def test_fetch_album_skips_broken_track(m, monkeypatch, tmp_path):
    monkeypatch.setattr(media, "yandex_oauth_token", "tok")
    album = {
        "title": "Album",
        "volumes": [
            [
                {"id": 11, "title": "Broken", "artists": [{"name": "A"}]},
                {"id": 12, "title": "Fine", "artists": [{"name": "B"}]},
            ]
        ],
    }
    xml = (
        "<download-info><host>storage.mds.yandex.net</host>"
        "<path>/get-file/x</path><ts>111</ts><s>sigs</s></download-info>"
    )

    def fake_get(url, **kwargs):
        if url.endswith("/albums/1/with-tracks"):
            return _Resp({"result": album})
        if url.endswith("/tracks/11/download-info"):
            return _Resp({"error": {"name": "track-not-found"}})
        if url.endswith("/tracks/12/download-info"):
            return _Resp(
                {
                    "result": [
                        {
                            "downloadInfoUrl": "https://storage/info.xml",
                            "codec": "mp3",
                            "bitrate": 320,
                        }
                    ]
                }
            )
        if url.endswith("info.xml"):
            return _Resp(text=xml)
        if url.startswith("https://storage.mds.yandex.net/get-mp3/"):
            return _Resp(content=b"MP3")
        raise AssertionError(f"unexpected url: {url}")

    monkeypatch.setattr(media.requests, "get", fake_get)
    monkeypatch.setattr(media, "_tag_mp3", lambda *a, **k: None)

    paths, track_infos, album_info = media._fetch_yamusic_album(
        "https://music.yandex.ru/album/1", str(tmp_path)
    )

    assert [p.rsplit("/", 1)[-1] for p in paths] == ["yamusic_12.mp3"]
    assert album_info["downloaded"] == 1
    assert album_info["errors"] and "Broken" in album_info["errors"][0]


def test_fetch_playlist_flow(m, monkeypatch, tmp_path):
    monkeypatch.setattr(media, "yandex_oauth_token", "tok")
    playlist = {
        "title": "My Mix",
        "cover": {"uri": "avatars.yandex.net/pl/%%"},
        "tracks": [
            {
                "id": "21",
                "track": {
                    "id": 21,
                    "title": "One",
                    "artists": [{"name": "A"}],
                    "durationMs": 1000,
                    "albums": [
                        {
                            "id": 500,
                            "title": "Alb",
                            "coverUri": "avatars.yandex.net/a/%%",
                        }
                    ],
                    "trackPosition": {"index": 1},
                },
            },
            {
                "id": 22,
                "track": {
                    "id": 22,
                    "title": "Gone",
                    "artists": [{"name": "B"}],
                    "available": False,
                },
            },
            {"id": "23", "realId": 23},
        ],
    }
    resolved = {
        "id": 23,
        "title": "Three",
        "artists": [{"name": "C"}],
        "durationMs": 3000,
        "albums": [
            {
                "id": 501,
                "title": "Alb2",
                "year": 2020,
                "coverUri": "avatars.yandex.net/b/%%",
            }
        ],
    }
    infos = [
        {
            "downloadInfoUrl": "https://storage/info.xml",
            "codec": "mp3",
            "bitrate": 320,
        }
    ]
    xml = (
        "<download-info><host>storage.mds.yandex.net</host>"
        "<path>/get-file/x</path><ts>111</ts><s>sigs</s></download-info>"
    )

    def fake_get(url, **kwargs):
        if url.startswith("https://api.music.yandex.net/playlist/8612fb11"):
            assert url.endswith("?page-size=100&rich-tracks=true")
            return _Resp({"result": playlist})
        if any(
            url.endswith(f"/tracks/{track_id}/download-info")
            for track_id in (21, 23)
        ):
            return _Resp({"result": infos})
        if url.endswith("info.xml"):
            return _Resp(text=xml)
        if url.startswith("https://storage.mds.yandex.net/get-mp3/"):
            track_id = url.rsplit("track-id=", 1)[1]
            return _Resp(content=f"MP3:{track_id}".encode())
        raise AssertionError(f"unexpected url: {url}")

    posts = []

    def fake_post(url, **kwargs):
        posts.append((url, kwargs.get("data")))
        if url.endswith("/tracks"):
            assert kwargs["data"]["track-ids"] == "23"
            return _Resp({"result": [resolved]})
        raise AssertionError(f"unexpected post: {url}")

    monkeypatch.setattr(media.requests, "get", fake_get)
    monkeypatch.setattr(media.requests, "post", fake_post)
    tagged = []
    monkeypatch.setattr(
        media,
        "_tag_mp3",
        lambda p, meta, cover_url=None: tagged.append((meta, cover_url)),
    )
    progress = []

    paths, track_infos, playlist_info = media._fetch_yamusic_playlist(
        "https://music.yandex.ru/playlists/8612fb11-a8b5-eaed-b00d-6a8840046de3"
        "?utm_medium=copy_link&ref_id=abc",
        str(tmp_path),
        on_track=lambda i, n, title: progress.append((i, n, title)),
    )

    assert [p.rsplit("/", 1)[-1] for p in paths] == [
        "yamusic_21.mp3",
        "yamusic_23.mp3",
    ]
    assert [t["webpage_url"] for t in track_infos] == [
        "https://music.yandex.ru/album/500/track/21",
        "https://music.yandex.ru/album/501/track/23",
    ]
    assert progress == [(1, 2, "One"), (2, 2, "Three")]
    assert playlist_info["title"] == "My Mix"
    assert playlist_info["thumbnail"] == "https://avatars.yandex.net/pl/orig"
    assert playlist_info["track_count"] == 2
    assert playlist_info["downloaded"] == 2
    assert playlist_info["truncated"] == 0
    assert playlist_info["limit"] == 50
    assert tagged == [
        (
            {
                "title": "One",
                "artist": "A",
                "album": "Alb",
                "date": "",
                "track": 1,
                "genre": "",
            },
            "https://avatars.yandex.net/a/orig",
        ),
        (
            {
                "title": "Three",
                "artist": "C",
                "album": "Alb2",
                "date": 2020,
                "track": 2,
                "genre": "",
            },
            "https://avatars.yandex.net/b/orig",
        ),
    ]
    assert posts == [
        (
            "https://api.music.yandex.net/tracks",
            {"track-ids": "23", "with-positions": "False"},
        )
    ]


def test_fetch_playlist_legacy_link_skips_broken_and_truncates(
    m, monkeypatch, tmp_path
):
    monkeypatch.setattr(media, "yandex_oauth_token", "tok")
    playlist = {
        "title": "Legacy",
        "tracks": [
            {"id": 31, "title": "Broken", "artists": [{"name": "A"}]},
            {"id": 32, "title": "Fine", "artists": [{"name": "B"}]},
            {"id": 33, "title": "Extra", "artists": [{"name": "C"}]},
        ],
    }
    xml = (
        "<download-info><host>storage.mds.yandex.net</host>"
        "<path>/get-file/x</path><ts>111</ts><s>sigs</s></download-info>"
    )

    def fake_get(url, **kwargs):
        if url == (
            "https://api.music.yandex.net/users/someone/playlists/7"
            "?page-size=100&rich-tracks=true"
        ):
            return _Resp({"result": playlist})
        if url.endswith("/tracks/31/download-info"):
            return _Resp({"error": {"name": "track-not-found"}})
        if url.endswith("/tracks/32/download-info"):
            return _Resp(
                {
                    "result": [
                        {
                            "downloadInfoUrl": "https://storage/info.xml",
                            "codec": "mp3",
                            "bitrate": 320,
                        }
                    ]
                }
            )
        if url.endswith("info.xml"):
            return _Resp(text=xml)
        if url.startswith("https://storage.mds.yandex.net/get-mp3/"):
            return _Resp(content=b"MP3")
        raise AssertionError(f"unexpected url: {url}")

    monkeypatch.setattr(media.requests, "get", fake_get)
    monkeypatch.setattr(media, "_tag_mp3", lambda *a, **k: None)

    paths, _track_infos, playlist_info = media._fetch_yamusic_playlist(
        "https://music.yandex.ru/users/someone/playlists/7",
        str(tmp_path),
        max_tracks=2,
    )

    assert [p.rsplit("/", 1)[-1] for p in paths] == ["yamusic_32.mp3"]
    assert playlist_info["title"] == "Legacy"
    assert playlist_info["track_count"] == 3
    assert playlist_info["downloaded"] == 1
    assert playlist_info["truncated"] == 1
    assert playlist_info["errors"] and "Broken" in playlist_info["errors"][0]


def test_guest_path_intercepts_yamusic(m, monkeypatch):
    monkeypatch.setattr(
        media, "_fetch_yamusic_track", lambda url, out: ("fake.mp3", {"title": "T"})
    )
    files, info, route = media._fetch_media_files(
        "https://music.yandex.ru/album/1/track/2"
    )
    assert files == ["fake.mp3"]
    assert info == {"title": "T"}
    assert route == "direct"


def test_guest_path_refuses_album(m):
    with pytest.raises(DownloadError, match="yamusic-album-pm-only"):
        media._fetch_media_files("https://music.yandex.ru/album/5046385")


def test_guest_path_refuses_playlist(m):
    with pytest.raises(DownloadError, match="yamusic-playlist-pm-only"):
        media._fetch_media_files(
            "https://music.yandex.ru/playlists/8612fb11-a8b5-eaed-b00d-6a8840046de3"
        )


def test_album_refusal_message(m):
    import main
    from strings import t

    assert main._download_error_message(
        "yamusic-album-pm-only", lang="en"
    ) == t("yamusic_album_pm_only", lang="en")


def test_playlist_refusal_message(m):
    import main
    from strings import t

    assert main._download_error_message(
        "yamusic-playlist-pm-only", lang="en"
    ) == t("yamusic_playlist_pm_only", lang="en")


# ---------------------------------------------------------------------------
# ID3 tagging (real ffmpeg)
# ---------------------------------------------------------------------------

requires_ffmpeg = pytest.mark.skipif(
    shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None,
    reason="ffmpeg/ffprobe not installed",
)


@requires_ffmpeg
def test_tag_mp3_writes_id3_and_cover(m, tmp_path, monkeypatch):
    mp3 = str(tmp_path / "t.mp3")
    jpg = str(tmp_path / "cover.jpg")
    subprocess.run(
        ["ffmpeg", "-y", "-f", "lavfi", "-i", "sine=frequency=440:duration=0.3",
         "-c:a", "libmp3lame", "-q:a", "9", mp3],
        check=True, capture_output=True,
    )
    subprocess.run(
        ["ffmpeg", "-y", "-f", "lavfi", "-i", "color=c=red:s=32x32:d=0.1",
         "-frames:v", "1", jpg],
        check=True, capture_output=True,
    )

    # cover downloaded from a URL is what _fetch_yamusic_track passes —
    # stub requests.get with the local jpg
    def fake_get(url, **kwargs):
        return types.SimpleNamespace(status_code=200, content=open(jpg, "rb").read())

    monkeypatch.setattr(media.requests, "get", fake_get)
    media._tag_mp3(
        mp3,
        {"title": "Song", "artist": "Artist", "album": "Album", "date": "2005"},
        cover_url="https://x/cover.jpg",
    )

    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries",
         "format_tags=title,artist:stream=codec_type", "-of", "json", mp3],
        check=True, capture_output=True, text=True,
    )
    data = json.loads(out.stdout)
    tags = data.get("format", {}).get("tags", {})
    assert tags.get("title") == "Song"
    assert tags.get("artist") == "Artist"
    assert any(s.get("codec_type") == "video" for s in data.get("streams", []))  # cover


@requires_ffmpeg
def test_tag_mp3_never_raises_on_garbage(m, tmp_path):
    bad = str(tmp_path / "bad.mp3")
    with open(bad, "wb") as f:
        f.write(b"not audio")
    media._tag_mp3(bad, {"title": "X"})  # must not raise
