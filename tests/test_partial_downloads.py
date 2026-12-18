"""Regression tests for the aborted-stream trap.

yt-dlp returns the info dict normally when it aborts a stream halfway (the
`max-filesize` check is re-applied to a resumed download and compares the
already-downloaded bytes plus the remainder against the cap). The final file
is therefore never postprocessed, `requested_downloads[0]['filepath']` is
None, and a partial `*.part` file stays in the output folder. The guest/inline
path used to serve the biggest leftover file — users received a `.part` file
instead of a video.
"""

import os
import threading

import pytest

import media


# ---------------------------------------------------------------------------
# format selection uses the effective (guest) cap
# ---------------------------------------------------------------------------

def _fmt(format_id, *, vcodec="avc1.64001f", acodec="none", ext="mp4",
         height=720, width=1280, filesize=None, filesize_approx=None,
         protocol="https"):
    return {
        "format_id": format_id,
        "vcodec": vcodec,
        "acodec": acodec,
        "ext": ext,
        "height": height,
        "width": width,
        "filesize": filesize,
        "filesize_approx": filesize_approx,
        "protocol": protocol,
    }


AUDIO = _fmt("m4a", vcodec="none", acodec="mp4a.40.2", ext="m4a",
             height=None, width=None, filesize=50)


def test_explicit_budget_overrides_global_max_filesize(monkeypatch):
    monkeypatch.setattr(media, "max_filesize", 10**9)  # global cap is huge
    formats = [  # sorted worst -> best, like yt-dlp
        _fmt("v720", height=720, filesize=100),
        _fmt("v1080", height=1080, filesize=600),
        AUDIO,
    ]

    picked = list(
        media._select_format({"formats": formats}, max_height=1080, max_size=200)
    )

    # 1080p pair (650) does not fit the guest budget (190), 720p pair (150) does
    assert picked[0]["format_id"] == "v720+m4a"


def test_global_budget_is_used_without_explicit_max_size(monkeypatch):
    monkeypatch.setattr(media, "max_filesize", 10**9)
    formats = [  # sorted worst -> best, like yt-dlp
        _fmt("v720", height=720, filesize=100),
        _fmt("v1080", height=1080, filesize=600),
        AUDIO,
    ]

    picked = list(media._select_format({"formats": formats}, max_height=1080))

    assert picked[0]["format_id"] == "v1080+m4a"


# ---------------------------------------------------------------------------
# partial files are never listed as downloads
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    "name,partial",
    [
        ("123_.mp4.part", True),
        ("123_1.f137.mp4.part", True),
        ("123_.f137.mp4.ytdl", True),
        ("123_.temp.mp4", True),
        ("123_.mp4.fs.mp4", True),
        ("123_.mp4", False),
        ("123_.mp3", False),
        ("123_1.mp4", False),
    ],
)
def test_is_partial_download(name, partial):
    assert media._is_partial_download(name) is partial


def test_fetch_media_files_skips_partial_leftovers(m, monkeypatch, tmp_path):
    monkeypatch.setattr(media, "_cookie_for", lambda url, tag: None)
    monkeypatch.setattr(media.config, "output_folder", str(tmp_path))
    monkeypatch.setattr(media, "_proxy_chain", lambda: [None])

    class FakeYDL:
        def __init__(self, opts):
            self.opts = opts

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def extract_info(self, url, download=True):
            token = os.path.basename(self.opts["outtmpl"]).split("_")[0]
            # what an aborted video + successful audio download leaves behind
            (tmp_path / f"{token}_.f137.mp4.part").write_bytes(b"partial")
            (tmp_path / f"{token}_.f140.m4a").write_bytes(b"audio")
            return {
                "title": "t",
                "id": "x",
                "requested_downloads": [{"filepath": None}],
            }

    monkeypatch.setattr(media.yt_dlp, "YoutubeDL", FakeYDL)

    files, _info, _route = media._fetch_media_files("https://youtu.be/abc")

    assert len(files) == 1
    assert files[0].endswith("_.f140.m4a")


# ---------------------------------------------------------------------------
# guest/inline job must report the abort instead of publishing the leftover
# ---------------------------------------------------------------------------

class _Gate:
    def acquire(self, small=False):
        return object()

    def release(self, entry):
        pass


class _Tunnel:
    def __init__(self, root=""):
        self.root = root
        self.published = []

    def publish(self, src_path, name=None):
        self.published.append(src_path)
        return f"https://example.invalid/t/token/{name or 'video.mp4'}"


def test_run_job_rejects_incomplete_ytdlp_result(m, monkeypatch, tmp_path):
    partial = tmp_path / "123_.f137.mp4.part"
    partial.write_bytes(b"partial")
    audio = tmp_path / "123_.f140.m4a"
    audio.write_bytes(b"audio")

    monkeypatch.setattr(m, "gate", _Gate())
    tunnel = _Tunnel()
    monkeypatch.setattr(m, "tunnel", tunnel)
    monkeypatch.setattr(
        m,
        "_fetch_media_files",
        lambda *a, **kw: (
            [str(partial), str(audio)],
            {"title": "t", "requested_downloads": [{"filepath": None}]},
            "direct",
        ),
    )

    job, _owner = m._start_job("https://youtu.be/abc")
    m._run_job(job, "https://youtu.be/abc")

    assert job["data"] is None
    assert job["error"] == "too large"
    assert tunnel.published == []


def test_run_job_uses_requested_download_path(m, monkeypatch, tmp_path):
    final = tmp_path / "123_.mp4"
    final.write_bytes(b"video")
    stray = tmp_path / "123_.f137.mp4.part"
    stray.write_bytes(b"x" * 1000)  # larger than the final file

    remuxed = []

    def fake_remux(path, on_stage=None):
        remuxed.append(path)
        return path, False

    monkeypatch.setattr(m, "gate", _Gate())
    tunnel = _Tunnel()
    monkeypatch.setattr(m, "tunnel", tunnel)
    monkeypatch.setattr(m, "_remux_faststart", fake_remux)
    monkeypatch.setattr(
        m,
        "_fetch_media_files",
        lambda *a, **kw: (
            [str(stray), str(final)],
            {"title": "t", "requested_downloads": [{"filepath": str(final)}]},
            "direct",
        ),
    )

    job, _owner = m._start_job("https://youtu.be/abc")
    m._run_job(job, "https://youtu.be/abc")

    assert remuxed == [str(final)]
    assert tunnel.published == [str(final)]
    assert job["data"]["paths"] and job["data"]["paths"][0].endswith("video.mp4")


def test_run_job_keeps_yamusic_files_as_final(m, monkeypatch, tmp_path):
    track = tmp_path / "track.mp3"
    track.write_bytes(b"audio")

    monkeypatch.setattr(m, "gate", _Gate())
    tunnel = _Tunnel()
    monkeypatch.setattr(m, "tunnel", tunnel)
    monkeypatch.setattr(
        m,
        "_fetch_media_files",
        lambda *a, **kw: ([str(track)], {"title": "T", "artist": "A"}, "direct"),
    )

    job, _owner = m._start_job("https://music.yandex.ru/album/1/track/2")
    m._run_job(job, "https://music.yandex.ru/album/1/track/2")

    assert job["error"] is None
    assert tunnel.published == [str(track)]


def test_deliver_job_reports_guest_size_limit(m, fake_bot):
    job = {"event": threading.Event(), "data": None, "error": "too large"}
    job["event"].set()

    m._deliver_job_inner(job, "imid", "en")

    assert "400MB" in fake_bot.sent[-1]
