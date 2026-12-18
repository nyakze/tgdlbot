"""Live status reporting for download jobs.

Two pieces keep the user informed at every step instead of staring at a
silent card:

- `YdlStageLogger` — a yt-dlp `logger` that maps extractor output lines to
  stage keys (fetching the page, preparing the player, generating the PO
  token, solving JS challenges...) while still printing everything, so the
  docker logs stay as they were.
- `StatusTracker` — a heartbeat for the status card: real stage changes are
  shown immediately, one-off updates (download progress, route switches)
  flash over them, and whenever nothing happens for `interval` seconds a
  pulse re-shows the current stage with a spinner and elapsed time.
"""

import threading
import time

from formatting import _fmt_eta
from strings import t

# Moon phases: unlike braille spinner glyphs (U+28xx) they render differently
# on every client — some fonts show all braille patterns as identical boxes,
# which makes the spinner look frozen.
_SPINNER = "🌑🌒🌓🌔🌕"

# Ordered most-specific first: the first marker found in a yt-dlp line wins.
_STAGE_MARKERS = (
    ("js challenge", "challenges"),
    ("jsc:", "challenges"),
    ("po token", "token"),
    ("pot:", "token"),
    ("client config", "player"),
    ("player", "player"),
    ("manifest", "fetching"),
    ("webpage", "fetching"),
    ("extracting url", "fetching"),
)


class YdlStageLogger:
    """yt-dlp `logger` that reports download phases via `on_stage(key)`.

    Every message still goes to `sink` (stdout by default) so yt-dlp output
    remains visible in the container logs. Consecutive lines mapping to the
    same stage are collapsed into a single report.
    """

    def __init__(self, on_stage=None, sink=print):
        self._on_stage = on_stage
        self._sink = sink
        self._last: str | None = None

    def debug(self, msg: str) -> None:
        self._screen(msg)

    def warning(self, msg: str) -> None:
        self._screen(msg)

    def error(self, msg: str) -> None:
        self._screen(msg)

    def _screen(self, msg: str) -> None:
        try:
            self._sink(msg)
        except Exception:
            pass
        self._map(msg)

    def _map(self, msg: str) -> None:
        if self._on_stage is None:
            return
        low = msg.lower()
        for marker, key in _STAGE_MARKERS:
            if marker in low:
                if key != self._last:
                    self._last = key
                    try:
                        self._on_stage(key)
                    except Exception:
                        pass
                return


class StatusTracker:
    """Keeps a status card alive while a job runs.

    `stage()` announces a new phase — shown immediately and kept as the
    pulse base (a later stage simply replaces it). `flash()` shows a one-off
    update (download progress) without changing the base. When the job goes
    silent for `interval` seconds, a pulse re-shows the base with a spinner
    and elapsed time so long extractions never look like a dead bot.

    The emit callable takes `(text, force=False)`; `force=True` bypasses
    any client-side edit throttling (used for stage changes and pulses).
    """

    def __init__(self, emit, lang: str | None = None, interval: float = 6.0):
        self._emit = emit
        self._lang = lang
        self._interval = interval
        self._lock = threading.Lock()
        self._base = ""
        self._updated = time.time()
        self._started = time.time()
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    def stage(self, text: str) -> None:
        """Show a new phase (replaces the previous one)."""
        with self._lock:
            changed = text != self._base
            self._base = text
            self._updated = time.time()
        if changed:
            self._safe_emit(text, force=True)

    def flash(self, text: str) -> None:
        with self._lock:
            self._updated = time.time()
        self._safe_emit(text)

    def stop(self) -> None:
        self._stop.set()

    def _loop(self) -> None:
        spin = 0
        while not self._stop.wait(self._interval):
            with self._lock:
                # 50ms tolerance: timer wakeups may land a hair early and must
                # not push a pulse a whole interval away
                if time.time() - self._updated < self._interval - 0.05:
                    continue
                self._updated = time.time()
                base = self._base
            spin += 1
            self._safe_emit(
                t(
                    "stage_pulse",
                    lang=self._lang,
                    spin=_SPINNER[spin % len(_SPINNER)],
                    stage=base or t("stage_working", lang=self._lang),
                    elapsed=_fmt_eta(time.time() - self._started, lang=self._lang),
                ),
                force=True,
            )

    def _safe_emit(self, text: str, force: bool = False) -> None:
        try:
            self._emit(text, force=force)
        except Exception:
            pass
