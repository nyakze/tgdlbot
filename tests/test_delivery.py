"""Regression tests for media delivery: audio sources must go out as audio.

(SoundCloud/Bandcamp/etc. links used to be sent with send_video and failed.)"""

import pytest

import main
from conftest import make_message


def _no_remux(path, on_stage=None):
    return path, False


def test_send_media_auto_detects_audio_source(m, fake_bot, monkeypatch, tmp_path):
    monkeypatch.setattr(main, "_remux_faststart", _no_remux)
    track = tmp_path / "track.mp3"
    track.write_bytes(b"x")
    download = {"filepath": str(track), "title": "song"}

    fid = main._send_media(make_message("/x"), download, audio=False)

    assert fake_bot.calls == ["send_audio"]
    assert fid == "fid-audio"
    assert download["is_audio"] is True
    assert "transcoded" not in download  # no remux for audio


def test_send_media_video_stays_video(m, fake_bot, monkeypatch, tmp_path):
    monkeypatch.setattr(main, "_remux_faststart", _no_remux)
    clip = tmp_path / "clip.mp4"
    clip.write_bytes(b"x")
    download = {"filepath": str(clip), "title": "v"}

    fid = main._send_media(make_message("/x"), download, audio=False)

    assert fake_bot.calls == ["send_video"]
    assert fid == "fid-video"
    assert download["is_audio"] is False


def test_send_media_audio_mode_forces_audio(m, fake_bot, monkeypatch, tmp_path):
    monkeypatch.setattr(main, "_remux_faststart", _no_remux)
    track = tmp_path / "track.m4a"
    track.write_bytes(b"x")
    download = {"filepath": str(track)}

    main._send_media(make_message("/x"), download, audio=True)

    assert fake_bot.calls == ["send_audio"]
    assert download["is_audio"] is True


def test_send_media_opus_flac_ogg_detected(m, fake_bot, monkeypatch, tmp_path):
    monkeypatch.setattr(main, "_remux_faststart", _no_remux)
    for name in ("a.opus", "b.flac", "c.ogg", "d.wav"):
        f = tmp_path / name
        f.write_bytes(b"x")
        main._send_media(make_message("/x"), {"filepath": str(f)}, audio=False)
    assert fake_bot.calls == ["send_audio"] * 4


def test_send_media_passes_probed_dimensions(m, fake_bot, monkeypatch, tmp_path):
    """iOS renders the message box from width/height/duration — they must ride
    along with every send_video (the API's own detection fails on big files)."""
    monkeypatch.setattr(main, "_remux_faststart", _no_remux)
    monkeypatch.setattr(
        main,
        "_video_send_params",
        lambda path, fallback=None: {"width": 720, "height": 1280, "duration": 84},
    )
    clip = tmp_path / "clip.mp4"
    clip.write_bytes(b"x")

    main._send_media(make_message("/x"), {"filepath": str(clip)}, audio=False)

    sent = fake_bot.video_kwargs[0]
    assert (sent["width"], sent["height"], sent["duration"]) == (720, 1280, 84)


class _Recorder:
    """Captures how a telebot.types constructor was called."""

    def __init__(self, name, *args, **kwargs):
        self.name, self.args, self.kwargs = name, args, kwargs


class _RecorderTypes:
    """Drop-in for `main.types` that records instead of building."""

    def __getattr__(self, name):
        return lambda *a, **k: _Recorder(name, *a, **k)


class _EditSpy:
    """Records the html/text of every card edit."""

    def __init__(self):
        self.html = []

    def edit_message_text(self, *args, **kwargs):
        rich = kwargs.get("rich_message")
        if rich is not None:
            self.html.append(rich.kwargs.get("html"))
        else:
            self.html.append(args[0] if args else kwargs.get("text"))


def _finished_job(**over):
    import threading

    event = threading.Event()
    event.set()
    job = {
        "event": event,
        "key": "example.com/x",
        "url": "https://example.com/x",
        "mint_chat": 1,
        "data": {"kind": "video", "paths": ["/tmp/x.mp4"], "title": "clip"},
    }
    job.update(over)
    return job


def test_deliver_job_swaps_video_to_plain_media(m, fake_bot, monkeypatch):
    """Rich-message video blocks can't be saved on iOS/macOS — the final swap
    must be a plain media message."""
    monkeypatch.setattr(main, "types", _RecorderTypes())
    monkeypatch.setattr(main, "_obtain_file_id", lambda chat, path, send_params=None: "fid-x")
    monkeypatch.setattr(main, "_stop_status", lambda job: None)

    main._deliver_job_inner(_finished_job(), "imid-1", "en")

    assert len(fake_bot.media_calls) == 1
    media, kwargs = fake_bot.media_calls[0]
    assert media.name == "InputMediaVideo"
    assert media.kwargs["media"] == "fid-x"
    assert media.kwargs["parse_mode"] == "HTML"
    assert kwargs["inline_message_id"] == "imid-1"


def test_deliver_job_swaps_audio_mode_to_plain_audio(m, fake_bot, monkeypatch):
    monkeypatch.setattr(main, "types", _RecorderTypes())
    monkeypatch.setattr(main, "_obtain_file_id", lambda chat, path, send_params=None: "fid-a")
    monkeypatch.setattr(main, "_stop_status", lambda job: None)

    job = _finished_job(mode="audio", audio_path="/tmp/x.mp3")
    main._deliver_job_inner(job, "imid-2", "en")

    assert len(fake_bot.media_calls) == 1
    media, _ = fake_bot.media_calls[0]
    assert media.name == "InputMediaAudio"
    assert media.kwargs["media"] == "fid-a"


def test_photo_rich_block_mixes_videos_and_photos(m, monkeypatch):
    """A Threads carousel can mix photos and videos — one rich slideshow."""
    monkeypatch.setattr(main, "types", _RecorderTypes())

    block = main._photo_rich_block(
        [("fid-p", False), ("fid-v", True), ("fid-p2", False)],
        "https://example.com/post",
        "mix",
        "en",
    )

    assert block.name == "InputRichBlockSlideshow"
    assert [b.name for b in block.kwargs["blocks"]] == [
        "InputRichBlockPhoto",
        "InputRichBlockVideo",
        "InputRichBlockPhoto",
    ]
    assert main._is_video_file("x.mp4") and not main._is_video_file("x.jpg")


def test_deliver_job_rich_block_is_only_a_fallback(m, fake_bot, monkeypatch):
    """If the plain swap fails, the rich block keeps the video visible."""
    monkeypatch.setattr(main, "types", _RecorderTypes())
    monkeypatch.setattr(main, "_obtain_file_id", lambda chat, path, send_params=None: "fid-x")
    monkeypatch.setattr(main, "_stop_status", lambda job: None)

    def boom(*a, **k):
        raise RuntimeError("no swap")

    monkeypatch.setattr(fake_bot, "edit_message_media", boom)
    main._deliver_job_inner(_finished_job(), "imid-3", "en")

    assert any(text is None for text in fake_bot.sent)  # rich edit attempted


def test_deliver_job_failure_shows_friendly_error_first(m, fake_bot, monkeypatch):
    """Users must see an actionable hint, not only a raw yt-dlp dump."""
    from strings import t

    monkeypatch.setattr(main, "_stop_status", lambda job: None)
    job = _finished_job()
    job["data"] = None
    job["error"] = (
        "ERROR: [instagram:story] 4040477889587896440: You need to log in "
        "to access this content. Use --cookies-from-browser or --cookies"
    )

    main._deliver_job_inner(job, "imid-4", "en")

    text = fake_bot.sent[-1]
    assert t("err_login_required", lang="en") in text
    assert text.index(t("err_login_required", lang="en")) < text.index("<code>")
    assert "ERROR: [instagram:story]" in text  # detail kept for reports


def test_route_switch_is_a_transient_stage(m, monkeypatch):
    """A fallback route switch is a normal status line — the next stage
    replaces it; the initial direct attempt gets no line at all."""
    from strings import t

    monkeypatch.setattr(main, "types", _RecorderTypes())

    spy = _EditSpy()
    monkeypatch.setattr(main, "bot", spy)
    job = {}
    _, on_route, on_stage = main._inline_progress_callbacks("imid-1", "en", job=job)
    try:
        on_route(0, None)  # direct attempt — nothing to announce
        assert spy.html == []

        on_route(1, "socks5://relay.example:1080")  # fallback route switch
        assert t("route_mirror", lang="en", n=1) in spy.html[-1]

        on_stage("fetching")  # the next stage replaces the route line
        assert t("route_mirror", lang="en", n=1) not in spy.html[-1]
        assert "Opening the link" in spy.html[-1]
    finally:
        job["tracker"].stop()


def test_inline_card_progress_flashes_are_throttled(m, monkeypatch):
    """Chatty progress edits flood-limit the message and later break the
    final swap with 429 — only one flash per gap goes out."""
    monkeypatch.setattr(main, "types", _RecorderTypes())

    spy = _EditSpy()
    monkeypatch.setattr(main, "bot", spy)
    job = {}
    on_progress, _, _ = main._inline_progress_callbacks("imid-2", "en", job=job)
    try:
        on_progress(10, "🌑", "bar", "title")  # goes out
        on_progress(20, "🌒", "bar", "title")  # within the gap — dropped
        assert len(spy.html) == 1
    finally:
        job["tracker"].stop()


def test_edit_waits_out_telegram_flood_limit_and_retries(m, monkeypatch):
    class Flood(Exception):
        result_json = {"parameters": {"retry_after": 7}}

    calls, sleeps = [], []
    monkeypatch.setattr(main.time, "sleep", lambda s: sleeps.append(s))

    def flaky(*a, **k):
        calls.append(1)
        if len(calls) == 1:
            raise Flood("Too Many Requests: retry after 7")
        return "ok"

    assert main._edit_with_flood_retry(flaky, "x") == "ok"
    assert len(calls) == 2
    assert sleeps == [8]  # retry_after + 1


def test_edit_raises_immediately_without_flood_limit(m, monkeypatch):
    calls = []

    def broken(*a, **k):
        calls.append(1)
        raise RuntimeError("nope")

    with pytest.raises(RuntimeError):
        main._edit_with_flood_retry(broken)
    assert len(calls) == 1  # ordinary errors are not retried


def test_working_result_cards_carry_the_mode(m):
    from strings import t

    url = "https://www.youtube.com/watch?v=e-5_GwKjlkw"
    auto = main._query_working_result("jid", url, "en", switch=False, mode="auto")
    audio = main._query_working_result("jid", url, "en", switch=False, mode="audio")

    assert auto.kwargs["id"] == "jid:auto"
    assert audio.kwargs["id"] == "jid:audio"
    assert auto.kwargs["title"] == t("qr_result_auto_title", lang="en")
    assert audio.kwargs["title"] == t("qr_result_audio_title", lang="en")

    # the inline result must carry a keyboard (placeholder stub button)
    card = main._query_working_result("jid", url, "en", switch=True, mode="auto")
    assert card.kwargs["reply_markup"] is not None


def test_send_media_gif_request_sends_document(m, fake_bot, monkeypatch, tmp_path):
    monkeypatch.setattr(main, "_remux_faststart", _no_remux)
    gif = tmp_path / "clip.gif"
    gif.write_bytes(b"GIF89a")
    monkeypatch.setattr(
        main, "_convert_to_gif", lambda path, title="": str(gif)
    )
    clip = tmp_path / "clip.mp4"
    clip.write_bytes(b"x")
    download = {
        "filepath": str(clip),
        "title": "gif",
        "url": "https://video.twimg.com/tweet_video/abc.mp4",
    }

    fid = main._send_media(
        make_message("/x"), download, audio=False, force_gif=True
    )

    assert fake_bot.calls == ["send_document"]
    assert fid == "fid-document"
    assert download["is_gif"] is True
    assert not gif.exists()  # temporary GIF is cleaned up


def test_send_media_gif_conversion_failure_falls_back_to_video(
    m, fake_bot, monkeypatch, tmp_path
):
    monkeypatch.setattr(main, "_remux_faststart", _no_remux)
    monkeypatch.setattr(main, "_convert_to_gif", lambda path, title="": None)
    clip = tmp_path / "clip.mp4"
    clip.write_bytes(b"x")
    download = {
        "filepath": str(clip),
        "title": "gif",
        "url": "https://video.twimg.com/tweet_video/abc.mp4",
    }

    main._send_media(make_message("/x"), download, audio=False, force_gif=True)

    assert fake_bot.calls == ["send_video"]


def test_send_media_gif_request_falls_back_for_regular_video(
    m, fake_bot, monkeypatch, tmp_path
):
    monkeypatch.setattr(main, "_remux_faststart", _no_remux)
    clip = tmp_path / "clip.mp4"
    clip.write_bytes(b"x")
    download = {
        "filepath": str(clip),
        "title": "video",
        "url": "https://video.twimg.com/ext_tw_video/1/pu/vid/1/abc.mp4",
    }

    main._send_media(make_message("/x"), download, audio=False, force_gif=True)

    assert fake_bot.calls == ["send_video"]
