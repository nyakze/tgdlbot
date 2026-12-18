"""Live-status ticker (`status.py`): yt-dlp phase mapping + heartbeat pulses."""

import time

from status import _SPINNER, StatusTracker, YdlStageLogger
from strings import t


class Recorder:
    """Records emitted status texts."""

    def __init__(self):
        self.texts = []

    def __call__(self, text, force=False):
        self.texts.append(text)


# --- YdlStageLogger ---------------------------------------------------------


def test_logger_reports_each_phase_once_in_order():
    stages = []
    log = YdlStageLogger(stages.append, sink=lambda m: None)
    for line in [
        "[youtube] Extracting URL: https://www.youtube.com/watch?v=x",
        "[youtube] x: Downloading webpage",
        "[youtube] x: Downloading web creator client config",
        "[youtube] x: Downloading player b485e332-tv",
        "[youtube] x: Downloading web creator player API JSON",
        "[youtube] x: Downloading tv samsung player API JSON",
        "[youtube] [pot:bgutil:http] Generating a gvs PO Token for web_creator client",
        "[youtube] [jsc:node] Solving JS challenges using node",
        "[info] x: Downloading 1 format(s): 18",
        "[download] Destination: /tmp/x.mp4",
    ]:
        log.debug(line)
    assert stages == ["fetching", "player", "token", "challenges"]


def test_logger_reports_phase_again_when_work_resumes():
    stages = []
    log = YdlStageLogger(stages.append, sink=lambda m: None)
    log.debug("[youtube] x: Downloading webpage")
    log.debug("[youtube] [jsc:node] Solving JS challenges using node")
    log.debug("[youtube] x: Downloading webpage")  # e.g. proxy retry re-extracts
    assert stages == ["fetching", "challenges", "fetching"]


def test_logger_preserves_raw_output_and_swallows_stage_errors():
    out = []

    def broken(_key):
        raise RuntimeError("emitter exploded")

    log = YdlStageLogger(broken, sink=out.append)
    log.debug("[youtube] x: Downloading webpage")  # must not raise
    log.warning("WARNING: uh oh")
    log.error("ERROR: boom")
    assert out == [
        "[youtube] x: Downloading webpage",
        "WARNING: uh oh",
        "ERROR: boom",
    ]


# --- StatusTracker ----------------------------------------------------------


def test_stage_shows_once_until_changed_and_flash_does_not_stick():
    rec = Recorder()
    tracker = StatusTracker(rec, lang="en", interval=30.0)  # no pulses in-window
    tracker.stage("A")
    tracker.stage("A")
    tracker.flash("B")
    tracker.stage("C")
    tracker.stop()
    assert rec.texts == ["A", "B", "C"]


def test_pulses_fill_silences_with_stage_spinner_and_elapsed():
    rec = Recorder()
    tracker = StatusTracker(rec, lang="en", interval=0.05)
    tracker.stage("STAGE-ONE")
    tracker.flash("FLASH-TWO")
    time.sleep(0.4)
    tracker.stop()
    assert rec.texts[:2] == ["STAGE-ONE", "FLASH-TWO"]
    pulses = rec.texts[2:]
    assert pulses, "expected heartbeat pulses during the silence"
    for text in pulses:
        assert "STAGE-ONE" in text  # the pulse base survives flashes
        assert "FLASH-TWO" not in text
        assert text.split(" ")[0] in _SPINNER
    # the spinner must actually advance between pulses — a frozen spinner
    # is exactly what users notice (braille glyphs render as identical
    # boxes on some clients; the moons must visibly cycle)
    spinners = [text.split(" ")[0] for text in pulses]
    assert len(set(spinners)) > 1, "the spinner should change between pulses"


def test_stop_halts_pulses():
    rec = Recorder()
    tracker = StatusTracker(rec, lang="en", interval=0.05)
    tracker.stage("A")
    time.sleep(0.2)
    tracker.stop()
    time.sleep(0.1)  # let any in-flight pulse land
    count = len(rec.texts)
    time.sleep(0.2)
    assert len(rec.texts) == count


# --- translations -----------------------------------------------------------


def test_stage_strings_exist_in_all_languages():
    keys = (
        "fetching",
        "player",
        "token",
        "challenges",
        "merging",
        "uploading",
        "converting",
        "publishing",
        "working",
        "pulse",
    )
    for key in keys:
        for lang in ("en", "ru"):
            text = t(f"stage_{key}", lang=lang, spin="x", stage="y", elapsed="z")
            assert text and "{" not in text


def test_build_ydl_opts_wires_stage_logger():
    from media import _build_ydl_opts

    opts = _build_ydl_opts("tok", "b", 1000, on_stage=lambda k: None)
    assert isinstance(opts["logger"], YdlStageLogger)
    assert "logger" not in _build_ydl_opts("tok", "b", 1000)


def test_build_ydl_opts_keeps_cache_inside_data_dir():
    import os

    from media import _build_ydl_opts
    from settings import data_dir

    # /.cache is not writable for the non-root bot user in the container
    opts = _build_ydl_opts("tok", "b", 1000)
    assert opts["cachedir"] == os.path.join(data_dir, "yt-dlp-cache")
