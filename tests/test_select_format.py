"""Regression tests for _select_format: H.264 preference, resolution cap,
size budget — the iOS compatibility and 720p default behaviour."""

import pytest

import media


def _fmt(format_id, *, vcodec="avc1.64001f", acodec="none", ext="mp4",
         height=720, width=1280, filesize=None, filesize_approx=None,
         protocol="https"):
    f = {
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
    return f


# yt-dlp feeds formats sorted worst -> best
AUDIO = _fmt("m4a", vcodec="none", acodec="mp4a.40.2", ext="m4a",
             height=None, width=None, filesize=50)


def select(formats, max_height=None):
    return list(media._select_format({"formats": formats}, max_height=max_height))


# ---------------------------------------------------------------------------
# video + audio merging
# ---------------------------------------------------------------------------

def test_merges_video_only_with_best_audio():
    formats = [
        _fmt("v1", filesize=100),
        _fmt("m4a-low", vcodec="none", acodec="mp4a.40.2", ext="m4a",
             height=None, width=None, filesize=10),
        AUDIO,
    ]
    picked = select(formats, max_height=0)
    assert len(picked) == 1
    f = picked[0]
    assert f["format_id"] == "v1+m4a"
    assert f["ext"] == "mp4"
    assert len(f["requested_formats"]) == 2
    assert f["acodec"] == "mp4a.40.2"


def test_muxed_format_needs_no_audio_pairing():
    formats = [_fmt("muxed", acodec="mp4a.40.2", filesize=100)]
    picked = select(formats, max_height=0)
    assert picked[0]["format_id"] == "muxed"


# ---------------------------------------------------------------------------
# iOS compatibility: never pick VP9/AV1/HEVC while H.264 exists
# ---------------------------------------------------------------------------

def test_prefers_h264_over_vp9_even_with_unknown_size():
    formats = [
        _fmt("vp9", vcodec="vp09.00.10.08", filesize=100),
        _fmt("h264", filesize=None),
        AUDIO,
    ]
    picked = select(formats, max_height=0)
    assert picked[0]["format_id"] == "h264+m4a"


@pytest.mark.parametrize(
    "bad_codec",
    ["vp09.00.10.08", "vp8", "av01.0.08M.08", "hev1.1.6.L120", "hvc1.2.4",
     "h265", "bytevc1"],
)
def test_never_picks_incompatible_codec_when_h264_exists(bad_codec):
    formats = [
        _fmt("bad", vcodec=bad_codec, filesize=100),
        _fmt("h264", filesize=200),
        AUDIO,
    ]
    picked = select(formats, max_height=0)
    assert picked[0]["format_id"] == "h264+m4a"


def test_incompatible_codec_allowed_when_nothing_else():
    formats = [
        _fmt("vp9", vcodec="vp09.00.10.08", filesize=100),
        AUDIO,
    ]
    picked = select(formats, max_height=0)
    assert picked[0]["format_id"] == "vp9+m4a"


def test_vp9_preferred_among_incompatible_as_last_resort():
    # both non-h264: keep the better (later) one
    formats = [
        _fmt("vp9", vcodec="vp09.00.10.08", filesize=100),
        _fmt("av1", vcodec="av01.0.08M.08", filesize=100),
        AUDIO,
    ]
    picked = select(formats, max_height=0)
    assert picked[0]["format_id"] == "av1+m4a"


# ---------------------------------------------------------------------------
# resolution cap (default 720p, per-user via /quality)
# ---------------------------------------------------------------------------

def test_cap_keeps_best_within_limit():
    formats = [
        _fmt("v480", height=480, filesize=10),
        _fmt("v720", height=720, filesize=20),
        _fmt("v1080", height=1080, filesize=40),
        AUDIO,
    ]
    picked = select(formats, max_height=720)
    assert picked[0]["format_id"] == "v720+m4a"


def test_cap_falls_back_to_smallest_when_only_larger_exist():
    formats = [
        _fmt("v1440", height=1440, filesize=10),
        _fmt("v1080", height=1080, filesize=20),
        AUDIO,
    ]
    picked = select(formats, max_height=720)
    assert picked[0]["format_id"] == "v1080+m4a"


def test_cap_zero_means_no_limit():
    formats = [
        _fmt("v720", height=720, filesize=20),
        _fmt("v1080", height=1080, filesize=40),
        AUDIO,
    ]
    picked = select(formats, max_height=0)
    assert picked[0]["format_id"] == "v1080+m4a"


def test_original_quality_selects_best_available():
    # /quality original stores 4320 — effectively uncapped
    formats = [
        _fmt("v720", height=720, filesize=20),
        _fmt("v2160", height=2160, filesize=90),
        AUDIO,
    ]
    picked = select(formats, max_height=4320)
    assert picked[0]["format_id"] == "v2160+m4a"


def test_unknown_height_survives_cap_filter():
    formats = [
        _fmt("mystery", height=None, filesize=20),
        _fmt("v1080", height=1080, filesize=40),
        AUDIO,
    ]
    picked = select(formats, max_height=720)
    assert len(picked) == 1  # must not crash or yield nothing


def test_default_cap_applies_when_max_height_omitted():
    # stub config: max_height = 720
    formats = [
        _fmt("v720", height=720, filesize=20),
        _fmt("v1080", height=1080, filesize=40),
        AUDIO,
    ]
    picked = select(formats)
    assert picked[0]["format_id"] == "v720+m4a"


# ---------------------------------------------------------------------------
# size budget (max_filesize)
# ---------------------------------------------------------------------------

def test_budget_prefers_fitting_format(monkeypatch):
    monkeypatch.setattr(media, "max_filesize", 1000)  # budget = 950
    formats = [
        _fmt("small", acodec="mp4a.40.2", filesize=100),
        _fmt("huge", acodec="mp4a.40.2", filesize=9000),
    ]
    picked = select(formats, max_height=0)
    assert picked[0]["format_id"] == "small"


def test_budget_takes_unknown_size_when_none_fit(monkeypatch):
    monkeypatch.setattr(media, "max_filesize", 1000)
    formats = [
        _fmt("known-big", acodec="mp4a.40.2", filesize=9000),
        _fmt("unknown", acodec="mp4a.40.2", filesize=None),
    ]
    picked = select(formats, max_height=0)
    assert picked[0]["format_id"] == "unknown"


def test_budget_picks_smallest_when_everything_too_big(monkeypatch):
    monkeypatch.setattr(media, "max_filesize", 1000)
    formats = [
        _fmt("huge", acodec="mp4a.40.2", filesize=9000),
        _fmt("big", acodec="mp4a.40.2", filesize=5000),
    ]
    picked = select(formats, max_height=0)
    assert picked[0]["format_id"] == "big"


def test_budget_prefers_known_fitting_size_over_unknown(monkeypatch):
    monkeypatch.setattr(media, "max_filesize", 1000)
    formats = [
        _fmt("known-small", acodec="mp4a.40.2", filesize=100),
        _fmt("unknown", acodec="mp4a.40.2", filesize=None),
    ]
    picked = select(formats, max_height=0)
    assert picked[0]["format_id"] == "known-small"


# ---------------------------------------------------------------------------
# ordering and edges
# ---------------------------------------------------------------------------

def test_later_format_wins_among_equals():
    formats = [
        _fmt("older", acodec="mp4a.40.2", filesize=100),
        _fmt("newer", acodec="mp4a.40.2", filesize=100),
    ]
    picked = select(formats, max_height=0)
    assert picked[0]["format_id"] == "newer"


def test_audio_only_source_yields_best_audio():
    formats = [
        _fmt("a1", vcodec="none", acodec="mp4a.40.2", ext="m4a",
             height=None, width=None, filesize=10),
        _fmt("a2", vcodec="none", acodec="mp4a.40.2", ext="m4a",
             height=None, width=None, filesize=20),
    ]
    # no video formats: candidates stay empty -> fall back to formats[-1]
    picked = select(formats)
    assert picked[0]["format_id"] == "a2"


def test_empty_formats_yield_nothing():
    assert select([]) == []


def test_format_size_prefers_exact_over_approx():
    f = _fmt("x", filesize=100, filesize_approx=999)
    assert media._format_size(f) == 100
    assert media._format_size(_fmt("y", filesize_approx=999)) == 999
    assert media._format_size(_fmt("z")) is None


def test_generic_direct_media_format_is_selected():
    # yt-dlp's generic extractor describes a bare MP4 with unknown codecs and
    # no height; the selector must still pick it instead of failing.
    direct = _fmt(
        "mp4", vcodec=None, acodec=None, height=None, width=None,
        filesize_approx=15_221_494,
    )
    picked = select([direct], max_height=720)
    assert picked == [direct]
