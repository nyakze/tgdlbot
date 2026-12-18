"""Cached re-delivery: file_id rows live long (cache_ttl), URL rows expire
together with the public tunnel file (tunnel_ttl)."""

import time

import main
import storage
from conftest import make_message


def _store(key, *, file_id="", created_at):
    storage.db_query(
        "INSERT OR REPLACE INTO tunnel_cache "
        "(url, result_url, title, thumb, created_at, file_id, file_ids, kind) "
        "VALUES (?, '', 'T', '', ?, ?, '', 'audio')",
        (key, created_at, file_id),
        commit=True,
    )


def test_file_id_cache_outlives_tunnel_ttl(m, fake_bot, monkeypatch):
    monkeypatch.setattr(main, "tunnel_ttl", 60)
    monkeypatch.setattr(main, "cache_ttl", 3600)
    key = storage._cache_key("https://music.yandex.ru/album/1/track/2")
    _store(key, file_id="fid-audio", created_at=time.time() - 300)  # 5 min old

    assert m._cached_delivery(make_message("/x"), "https://music.yandex.ru/album/1/track/2") is True
    assert fake_bot.calls == ["send_audio"]  # instant re-send, no download


def test_url_only_cache_expires_with_tunnel(m, fake_bot, monkeypatch):
    monkeypatch.setattr(main, "tunnel_ttl", 60)
    monkeypatch.setattr(main, "cache_ttl", 3600)
    key = storage._cache_key("https://example.com/v")
    _store(key, file_id="", created_at=time.time() - 300)

    assert m._cached_delivery(make_message("/x"), "https://example.com/v") is False


def test_cache_expires_after_cache_ttl(m, fake_bot, monkeypatch):
    monkeypatch.setattr(main, "tunnel_ttl", 60)
    monkeypatch.setattr(main, "cache_ttl", 3600)
    key = storage._cache_key("https://music.yandex.ru/album/1/track/2")
    _store(key, file_id="fid-audio", created_at=time.time() - 4000)  # beyond cache_ttl

    assert m._cached_delivery(make_message("/x"), "https://music.yandex.ru/album/1/track/2") is False


def test_cached_audio_card_has_no_title_kwarg(m, monkeypatch):
    """Regression: InlineQueryResultCachedAudio has no `title` field — passing
    one crashed both the guest and inline cached-audio paths."""
    monkeypatch.setattr(main, "cache_ttl", 3600)
    key = storage._cache_key("https://music.yandex.ru/album/1/track/2")
    _store(key, file_id="fid-audio", created_at=time.time() - 60)

    result = m._cached_tunnel_result("https://music.yandex.ru/album/1/track/2", "en")

    assert result is not None
    assert "title" not in result.kwargs
    assert result.kwargs.get("audio_file_id") == "fid-audio"


def test_cache_touch_preserves_minted_file_ids(m):
    """Regression: re-publishing a result must not wipe the minted file_id
    (INSERT OR REPLACE used to zero it out on every repeat download)."""
    key = storage._cache_key("https://music.yandex.ru/album/1/track/2")
    _store(key, file_id="fid-audio", created_at=time.time() - 60)

    storage.cache_touch(
        "https://music.yandex.ru/album/1/track/2?utm_source=x",
        "https://x/t/abc/video.mp3",
        "T",
        "",
    )

    row = storage.db_query(
        "SELECT file_id, result_url FROM tunnel_cache WHERE url = ?", (key,), fetchone=True
    )
    assert row[0] == "fid-audio"  # survived the re-publish
    assert row[1] == "https://x/t/abc/video.mp3"  # URL refreshed


def test_cache_store_keeps_the_caption_title(m):
    """PM deliveries store the post caption with the file_id — otherwise a
    later cache-hit delivery loses the caption (domain-only link)."""
    url = "https://www.instagram.com/reel/Df4kDntoabG/"
    key = storage._cache_key(url)

    storage._cache_store(url, "video", file_id="fid-1", title="Подпись поста")

    row = storage.db_query(
        "SELECT title, file_id FROM tunnel_cache WHERE url = ?", (key,), fetchone=True
    )
    assert row == ("Подпись поста", "fid-1")


def test_cache_store_empty_title_does_not_wipe_existing(m):
    url = "https://www.instagram.com/reel/xyz/"
    key = storage._cache_key(url)
    storage._cache_store(url, "video", file_id="fid-1", title="Подпись поста")

    storage._cache_store(url, "video", file_id="fid-2", title="")

    row = storage.db_query(
        "SELECT title, file_id FROM tunnel_cache WHERE url = ?", (key,), fetchone=True
    )
    assert row == ("Подпись поста", "fid-2")  # title survived, file_id refreshed


def test_cache_other_mode_result_offers_the_opposite_mode(m):
    video_url = "https://www.youtube.com/watch?v=othermode"
    storage._cache_store(video_url, "video", file_id="fid-v", title="T")
    card = main._cache_other_mode_result(video_url, "en", 42)
    from strings import t
    assert card.kwargs["title"] == t("qr_result_audio_title", lang="en")
    assert card.kwargs["id"].endswith(":audio")

    audio_url = "https://www.youtube.com/watch?v=othermode2"
    storage._cache_store(audio_url, "audio", file_id="fid-a", title="T")
    card = main._cache_other_mode_result(audio_url, "en", 42)
    assert card.kwargs["title"] == t("qr_result_auto_title", lang="en")
    assert card.kwargs["id"].endswith(":auto")


def test_cache_other_mode_result_skips_photo_albums(m):
    url = "https://www.instagram.com/p/photos/"
    storage._cache_store(url, "photo", file_ids="fid-1,fid-2", title="T")
    assert main._cache_other_mode_result(url, "en", 42) is None


def test_cache_store_audio_keeps_the_video_primary(m):
    url = "https://www.youtube.com/watch?v=kept"
    storage._cache_store(url, "video", file_id="fid-v", title="T")
    storage.cache_store_audio(url, "fid-a", title="T")

    row = storage.db_query(
        "SELECT file_id, audio_file_id, kind FROM tunnel_cache WHERE url = ?",
        (storage._cache_key(url),),
        fetchone=True,
    )
    assert row == ("fid-v", "fid-a", "video")


def test_cache_store_audio_creates_an_audio_only_row(m):
    url = "https://www.youtube.com/watch?v=audioonly"
    storage.cache_store_audio(url, "fid-a", title="T")

    row = storage.db_query(
        "SELECT file_id, audio_file_id, kind FROM tunnel_cache WHERE url = ?",
        (storage._cache_key(url),),
        fetchone=True,
    )
    assert row == (None, "fid-a", "audio")


def test_pm_cache_audio_serves_the_soundtrack(m, fake_bot):
    url = "https://www.youtube.com/watch?v=soundtrack"
    storage._cache_store(url, "video", file_id="fid-v", title="T")
    storage.cache_store_audio(url, "fid-a", title="T")
    msg = make_message("/audio x")

    assert main._cached_delivery(msg, url, audio=True) is True
    assert fake_bot.calls == ["send_audio"]
    fake_bot.calls.clear()

    assert main._cached_delivery(msg, url, audio=False) is True
    assert fake_bot.calls == ["send_video"]


def test_pm_cache_audio_falls_back_to_download_without_soundtrack(m, fake_bot):
    url = "https://www.youtube.com/watch?v=novoicetrack"
    storage._cache_store(url, "video", file_id="fid-v", title="T")

    assert main._cached_delivery(make_message("/audio x"), url, audio=True) is False
    assert fake_bot.calls == []


def test_cache_other_mode_uses_cached_soundtrack(m):
    url = "https://www.youtube.com/watch?v=cachedsound"
    storage._cache_store(url, "video", file_id="fid-v", title="T")
    storage.cache_store_audio(url, "fid-a")

    card = main._cache_other_mode_result(url, "en", 42)

    assert card.kwargs.get("audio_file_id") == "fid-a"


def test_partial_cached_url_is_dropped_and_redownloaded(m, fake_bot, monkeypatch):
    """Legacy bug: an aborted download was published as `video.part` and its
    (truncated) file_id got cached. Such a row must never be replayed."""
    monkeypatch.setattr(main, "cache_ttl", 3600)
    url = "https://youtu.be/abc"
    key = storage._cache_key(url)
    storage.db_query(
        "INSERT OR REPLACE INTO tunnel_cache "
        "(url, result_url, title, thumb, created_at, file_id, file_ids, kind) "
        "VALUES (?, ?, 'T', '', ?, 'fid-bad', '', 'video')",
        (key, "https://x/t/abc/video.part", time.time()),
        commit=True,
    )

    assert m._cached_delivery(make_message("/x"), url) is False
    assert fake_bot.calls == []  # nothing replayed
    row = storage.db_query(
        "SELECT 1 FROM tunnel_cache WHERE url = ?", (key,), fetchone=True
    )
    assert row is None  # the bad entry was purged
    assert m._cached_tunnel_result(url, "en") is None
