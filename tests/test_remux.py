"""Regression tests for _remux_faststart: H.264 passthrough, compatibility
transcode for VP9/AV1 (iOS), the size limit that protects the VPS, and the
(path, transcoded) contract used by the /stats counter.

Uses real ffmpeg to build tiny clips (0.4 s, 64x64) — fast, but skipped when
ffmpeg/ffprobe are not installed."""

import os
import shutil
import subprocess

import pytest

import media

requires_ffmpeg = pytest.mark.skipif(
    shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None,
    reason="ffmpeg/ffprobe not installed",
)


def _make_clip(path, vcodec_args, audio_args=("-c:a", "aac", "-b:a", "64k")):
    cmd = [
        "ffmpeg", "-y",
        "-f", "lavfi", "-i", "color=c=red:s=64x64:d=0.4",
        "-f", "lavfi", "-i", "sine=frequency=440:duration=0.4",
        *vcodec_args,
        "-pix_fmt", "yuv420p",
        *audio_args,
    ]
    if path.endswith((".mp4", ".m4v", ".mov")):
        cmd += ["-movflags", "+faststart"]
    cmd.append(path)
    subprocess.run(cmd, check=True, capture_output=True)


def _codec(path):
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0",
         "-show_entries", "stream=codec_name", "-of", "csv=p=0", path],
        check=True, capture_output=True, text=True,
    )
    return out.stdout.strip()


@requires_ffmpeg
def test_h264_passes_through_without_transcode(tmp_path):
    src = str(tmp_path / "clip.mp4")
    _make_clip(src, ["-c:v", "libx264", "-preset", "ultrafast"])
    stages = []

    path, transcoded = media._remux_faststart(src, on_stage=lambda: stages.append(1))

    assert path == src  # remuxed in place
    assert transcoded is False
    assert _codec(src) == "h264"
    assert stages == []  # no conversion stage shown
    assert not os.path.exists(src + ".fs.mp4")


@requires_ffmpeg
def test_vp9_transcodes_to_h264(tmp_path):
    src = str(tmp_path / "clip.mp4")
    _make_clip(src, ["-c:v", "libvpx-vp9", "-b:v", "80k"])
    assert _codec(src) == "vp9"
    stages = []

    path, transcoded = media._remux_faststart(src, on_stage=lambda: stages.append(1))

    assert path == src
    assert transcoded is True
    assert _codec(src) == "h264"
    assert stages == [1]  # conversion stage shown in chat


@requires_ffmpeg
def test_av1_transcodes_to_h264(tmp_path):
    src = str(tmp_path / "clip.mp4")
    _make_clip(src, ["-c:v", "libaom-av1", "-cpu-used", "8", "-b:v", "60k"])
    if _codec(src) != "av01":
        pytest.skip("this ffmpeg build cannot produce AV1")
    path, transcoded = media._remux_faststart(src)
    assert transcoded is True
    assert _codec(src) == "h264"


@requires_ffmpeg
def test_oversized_file_skips_transcode(tmp_path, monkeypatch):
    monkeypatch.setattr(media, "transcode_maxsize", 1)  # everything is oversized
    src = str(tmp_path / "big.mp4")
    _make_clip(src, ["-c:v", "libvpx-vp9", "-b:v", "80k"])
    stages = []

    path, transcoded = media._remux_faststart(src, on_stage=lambda: stages.append(1))

    assert path == src
    assert transcoded is False  # counts as NOT transcoded in /stats
    assert _codec(src) == "vp9"  # delivered as-is
    assert stages == []


@requires_ffmpeg
def test_non_mp4_is_untouched(tmp_path):
    src = str(tmp_path / "clip.webm")
    _make_clip(src, ["-c:v", "libvpx-vp9", "-b:v", "80k"],
               audio_args=("-c:a", "libopus", "-b:a", "64k"))
    before = open(src, "rb").read()

    path, transcoded = media._remux_faststart(src)

    assert path == src
    assert transcoded is False
    assert open(src, "rb").read() == before
    assert not os.path.exists(src + ".fs.mp4")


def test_corrupt_file_does_not_raise(tmp_path):
    src = str(tmp_path / "broken.mp4")
    with open(src, "wb") as f:
        f.write(b"this is not a video")

    path, transcoded = media._remux_faststart(src)

    assert path == src
    assert transcoded is False


def test_missing_file_does_not_raise(tmp_path):
    src = str(tmp_path / "nope.mp4")
    path, transcoded = media._remux_faststart(src)
    assert path == src
    assert transcoded is False


def test_return_contract_is_tuple_str_bool(tmp_path):
    src = str(tmp_path / "x.mp4")
    with open(src, "wb") as f:
        f.write(b"")
    result = media._remux_faststart(src)
    assert isinstance(result, tuple) and len(result) == 2
    assert isinstance(result[0], str) and isinstance(result[1], bool)
