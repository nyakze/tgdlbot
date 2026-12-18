"""Regression tests for _probe_video_meta / _video_send_params.

Telegram's own media detection gives up on bigger files and stamps default
320x320 / duration 0 attributes on the message — iOS then renders a square,
unsavable video. The bot probes width/height/duration locally (rotation-aware)
and sends them explicitly with send_video.

Uses real ffmpeg to build tiny clips — skipped when ffmpeg/ffprobe are not
installed."""

import os
import shutil
import subprocess

import pytest

import media

requires_ffmpeg = pytest.mark.skipif(
    shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None,
    reason="ffmpeg/ffprobe not installed",
)


def _clip(path, size="64x32", duration="2", rotation=None):
    target = str(path)
    base = target if rotation is None else target + ".base.mp4"
    subprocess.run(
        ["ffmpeg", "-y", "-f", "lavfi", "-i", f"color=c=red:s={size}:d={duration}",
         "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", base],
        check=True, capture_output=True,
    )
    if rotation is not None:
        subprocess.run(
            ["ffmpeg", "-y", "-display_rotation", str(rotation), "-i", base,
             "-c", "copy", target],
            check=True, capture_output=True,
        )
        os.remove(base)


@requires_ffmpeg
def test_probe_reads_codec_dimensions_duration(tmp_path):
    src = str(tmp_path / "clip.mp4")
    _clip(src, size="64x32", duration="2")

    meta = media._probe_video_meta(src)

    assert meta["codec"] == "h264"
    assert meta["width"] == 64
    assert meta["height"] == 32
    assert meta["duration"] == 2


@requires_ffmpeg
def test_probe_reports_display_dimensions_after_rotation(tmp_path):
    src = str(tmp_path / "rot.mp4")
    _clip(src, size="64x32", duration="2", rotation=90)

    meta = media._probe_video_meta(src)

    # display (swapped) dimensions, not the storage ones — that is what
    # Telegram clients frame the player with
    assert (meta["width"], meta["height"]) == (32, 64)


def test_probe_never_raises_on_junk(tmp_path):
    src = tmp_path / "junk.mp4"
    src.write_bytes(b"this is not a video")

    meta = media._probe_video_meta(str(src))

    assert meta == {"codec": "", "width": None, "height": None, "duration": None}


def test_probe_never_raises_on_missing_file(tmp_path):
    meta = media._probe_video_meta(str(tmp_path / "nope.mp4"))
    assert meta["width"] is None
    assert meta["duration"] is None


@requires_ffmpeg
def test_send_params_prefer_probe_over_fallback(tmp_path):
    src = str(tmp_path / "clip.mp4")
    _clip(src)

    params = media._video_send_params(src, {"width": 1, "height": 1, "duration": 99})

    assert params == {"width": 64, "height": 32, "duration": 2}


def test_send_params_fall_back_to_download_entry(tmp_path):
    src = tmp_path / "junk.mp4"
    src.write_bytes(b"this is not a video")

    params = media._video_send_params(
        str(src), {"width": 720, "height": 1280, "duration": 84.4}
    )

    assert params == {"width": 720, "height": 1280, "duration": 84}


def test_send_params_omit_unknowns(tmp_path):
    src = tmp_path / "junk.mp4"
    src.write_bytes(b"this is not a video")

    assert media._video_send_params(str(src)) == {}


@requires_ffmpeg
def test_probe_audio_meta_reads_duration_and_tags(tmp_path):
    mp3 = str(tmp_path / "song.mp3")
    subprocess.run(
        ["ffmpeg", "-y", "-f", "lavfi", "-i", "sine=frequency=440:duration=2",
         "-c:a", "libmp3lame", "-q:a", "9",
         "-metadata", "title=Название", "-metadata", "artist=Артист", mp3],
        check=True, capture_output=True,
    )

    meta = media._probe_audio_meta(mp3)

    assert meta["duration"] == 2
    assert meta["title"] == "Название"
    assert meta["artist"] == "Артист"


@requires_ffmpeg
def test_audio_send_params_prefer_file_tags_and_cap_lengths(tmp_path):
    import main

    mp3 = str(tmp_path / "song.mp3")
    subprocess.run(
        ["ffmpeg", "-y", "-f", "lavfi", "-i", "sine=frequency=440:duration=3",
         "-c:a", "libmp3lame", "-q:a", "9",
         "-metadata", "title=T", "-metadata", "artist=A", mp3],
        check=True, capture_output=True,
    )

    params = main._audio_send_params(mp3, {"title": "fallback", "duration": 99})

    assert params == {"duration": 3, "title": "T", "performer": "A"}


def test_audio_send_params_fall_back_to_post_info(tmp_path):
    import main

    junk = tmp_path / "junk.mp3"
    junk.write_bytes(b"not audio")

    params = main._audio_send_params(
        str(junk),
        {"title": "Пост " * 30, "artist": "Канал", "duration": 84.4},
    )

    assert params["duration"] == 84
    assert params["artist" if False else "performer"] == "Канал"
    assert len(params["title"]) == 64  # Telegram's limit


@requires_ffmpeg
def test_extract_audio_names_the_file_after_the_post(tmp_path):
    import main

    video = str(tmp_path / "123_.mp4")
    subprocess.run(
        ["ffmpeg", "-y", "-f", "lavfi", "-i", "color=c=red:s=64x64:d=0.4",
         "-f", "lavfi", "-i", "sine=frequency=440:duration=0.4",
         "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
         "-c:a", "aac", video],
        check=True, capture_output=True,
    )

    out = main._extract_audio(video, "Мой ролик/с сюрпризом?")

    assert out is not None
    assert os.path.basename(out) == "Мой ролик с сюрпризом.m4a"
