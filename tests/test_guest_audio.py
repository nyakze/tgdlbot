"""Guest requests can ask for the soundtrack explicitly.

The request text is scanned for audio keywords (URLs ignored); the mode then
feeds the normal audio job path. A video-only cache row must not swallow the
audio request, while an already cached soundtrack is served instantly.
"""

import time
import types

import pytest

import main
import storage
from conftest import make_user


@pytest.mark.parametrize(
    "text,expected",
    [
        ("audio https://youtu.be/x", True),
        ("АУДИО https://youtu.be/x", True),
        ("звук https://youtu.be/x", True),
        ("трек https://youtu.be/x", True),
        ("песня https://youtu.be/x", True),
        ("музыка https://youtu.be/x", True),
        ("Sound https://youtu.be/x", True),
        ("song https://youtu.be/x", True),
        ("music https://youtu.be/x", True),
        ("https://youtu.be/x", False),
        # keywords inside the URL itself never flip the mode
        ("https://soundcloud.com/artist/track", False),
        ("https://example.com/audio/1", False),
        ("", False),
        (None, False),
    ],
)
def test_guest_audio_keywords(text, expected):
    assert main._guest_wants_audio(text) is expected


def _cache_row(
    url,
    *,
    file_id="",
    file_ids="",
    audio_file_id="",
    kind="video",
    created_at=None,
):
    storage.db_query(
        "INSERT INTO tunnel_cache "
        "(url, result_url, title, thumb, created_at, file_id, file_ids, "
        "audio_file_id, kind) VALUES (?, '', 'T', '', ?, ?, ?, ?, ?)",
        (
            storage._cache_key(url),
            time.time() if created_at is None else created_at,
            file_id or None,
            file_ids or None,
            audio_file_id or None,
            kind,
        ),
        commit=True,
    )


def test_audio_request_prefers_the_cached_soundtrack(m):
    url = "https://www.youtube.com/watch?v=x"
    _cache_row(url, file_id="fid-video", audio_file_id="fid-audio", kind="video")

    audio = m._cached_tunnel_result(url, "en", audio=True)
    video = m._cached_tunnel_result(url, "en", audio=False)

    assert audio.kwargs["audio_file_id"] == "fid-audio"
    assert video.kwargs["video_file_id"] == "fid-video"


def test_audio_request_ignores_a_video_only_cache_row(m):
    url = "https://www.youtube.com/watch?v=x"
    _cache_row(url, file_id="fid-video", kind="video")

    assert m._cached_tunnel_result(url, "en", audio=True) is None
    assert m._cached_tunnel_result(url, "en", audio=False) is not None


def test_audio_only_cache_row_serves_both_modes(m):
    url = "https://soundcloud.com/artist/track"
    _cache_row(url, file_id="fid-audio", kind="audio")

    assert m._cached_tunnel_result(url, "en", audio=True).kwargs["audio_file_id"] == "fid-audio"
    assert m._cached_tunnel_result(url, "en", audio=False).kwargs["audio_file_id"] == "fid-audio"


def test_audio_request_does_not_serve_a_photo_cache(m):
    url = "https://www.instagram.com/p/abc/"
    _cache_row(url, file_ids="fid-1,fid-2", kind="photo")

    assert m._cached_tunnel_result(url, "en", audio=True) is None
    assert m._cached_tunnel_result(url, "en", audio=False) is not None


def _guest_message(text, user):
    return types.SimpleNamespace(
        text=text,
        caption=None,
        from_user=user,
        guest_bot_caller_user=user,
        guest_query_id="q1",
        reply_to_message=None,
    )


def test_entities_url_reads_the_hidden_source_link(m):
    caption = types.SimpleNamespace(
        caption="🎬 source",
        caption_entities=[
            types.SimpleNamespace(type="blockquote", url=None),
            types.SimpleNamespace(
                type="text_link", url="https://www.youtube.com/watch?v=x"
            ),
        ],
    )

    assert m._entities_url(caption) == "https://www.youtube.com/watch?v=x"
    assert m._entities_url(types.SimpleNamespace()) is None
    assert m._entities_url(None) is None


def _handler_harness(m, monkeypatch):
    """Wire the guest handler to recording fakes; returns (user, jobs, urls, modes)."""
    user = make_user()
    monkeypatch.setattr(m, "get_user_lang", lambda _user: "en")
    monkeypatch.setattr(m, "is_permitted", lambda _user: True)
    monkeypatch.setattr(m, "_cached_tunnel_result", lambda *a, **k: None)
    monkeypatch.setattr(m, "tunnel", object())
    monkeypatch.setattr(m, "_inline_progress_callbacks", lambda *a, **k: (None, None, None))
    monkeypatch.setattr(m, "_run_job", lambda *a, **k: None)
    monkeypatch.setattr(m, "_deliver_job", lambda *a, **k: None)

    jobs = []
    urls = []

    def fake_start_job(url):
        job = {"id": "jid", "url": url, "mode": "auto"}
        jobs.append(job)
        urls.append(url)
        return job, True

    monkeypatch.setattr(m, "_start_job", fake_start_job)

    modes = []

    def fake_placeholder(result_id, url, lang, switch=True, mode="auto"):
        modes.append(mode)
        return "placeholder"

    monkeypatch.setattr(m, "_query_working_result", fake_placeholder)

    class _GuestBot:
        def answer_guest_query(self, query_id, result):
            return types.SimpleNamespace(inline_message_id="imid")

    monkeypatch.setattr(m, "bot", _GuestBot())
    return user, jobs, urls, modes


@pytest.mark.parametrize(
    "text,wants_audio",
    [
        ("audio https://www.youtube.com/watch?v=x", True),
        ("трек https://www.youtube.com/watch?v=x", True),
        ("https://www.youtube.com/watch?v=x", False),
    ],
)
def test_guest_handler_starts_the_job_in_the_requested_mode(
    m, monkeypatch, text, wants_audio
):
    user, jobs, _urls, modes = _handler_harness(m, monkeypatch)

    m.guest_handler(_guest_message(text, user))

    assert jobs[0]["mode"] == ("audio" if wants_audio else "auto")
    assert modes == [("audio" if wants_audio else "auto")]


def test_guest_handler_reads_the_url_from_a_reply_caption_entity(m, monkeypatch):
    """Replying to the bot's own video: the source link lives in the entity."""
    user, jobs, urls, modes = _handler_harness(m, monkeypatch)
    bot_video = types.SimpleNamespace(
        text=None,
        caption="🎬 source",
        caption_entities=[
            types.SimpleNamespace(
                type="text_link", url="https://www.youtube.com/watch?v=x"
            )
        ],
    )
    message = _guest_message("аудио", user)
    message.reply_to_message = bot_video

    m.guest_handler(message)

    assert urls == ["https://www.youtube.com/watch?v=x"]
    assert jobs[0]["mode"] == "audio"
    assert modes == ["audio"]
