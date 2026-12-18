"""`/nocache` forces a fresh download and replaces the cached delivery.

PM uses the command, guest/inline queries carry a `nocache` token (they have
no command parsing). PM/guest drop the cache row up front; an inline query
only skips the cached preview card and lets the picked job overwrite the row.
"""

import types

import pytest

import main
import storage
from conftest import make_message, make_user
from test_guest_audio import _cache_row, _guest_message, _handler_harness


# ---------------------------------------------------------------------------
# request token detection (guest/inline text)
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    "text,expected",
    [
        ("/nocache https://youtu.be/x", True),
        ("nocache https://youtu.be/x", True),
        ("NOCACHE https://youtu.be/x", True),
        ("https://youtu.be/x /nocache", True),
        ("https://youtu.be/x nocache", True),
        ("audio nocache https://youtu.be/x", True),
        ("https://youtu.be/x", False),
        # the word inside the URL itself is not a command
        ("https://example.com/nocache", False),
        ("https://example.com/watch?q=nocache", False),
        ("", False),
        (None, False),
    ],
)
def test_wants_nocache(text, expected):
    assert main._wants_nocache(text) is expected


# ---------------------------------------------------------------------------
# cache helper
# ---------------------------------------------------------------------------

def test_cache_drop_removes_the_row(m):
    url = "https://www.youtube.com/watch?v=x"
    _cache_row(url, file_id="fid-video", kind="video")

    storage.cache_drop(url)

    row = storage.db_query(
        "SELECT 1 FROM tunnel_cache WHERE url = ?",
        (storage._cache_key(url),),
        fetchone=True,
    )
    assert row is None


# ---------------------------------------------------------------------------
# PM command and download path
# ---------------------------------------------------------------------------

class _Queue:
    def __init__(self):
        self.items = []

    def put(self, item):
        self.items.append(item)

    def qsize(self):
        return len(self.items)


def _queue_nocache(m, monkeypatch, message):
    queue = _Queue()
    monkeypatch.setattr(m, "download_queue", queue)
    monkeypatch.setattr(m, "queued_user_downloads", {})
    monkeypatch.setattr(m, "active_user_downloads", {})
    m.nocache_command(message)
    _prio, _seq, job = queue.items[0]
    return job


def test_nocache_command_queues_a_cache_bypassing_job(m, monkeypatch):
    message = make_message(
        "/nocache https://youtu.be/HEujiMLFUsA", user=make_user(uid=42424242)
    )

    job = _queue_nocache(m, monkeypatch, message)

    assert job["nocache"] is True
    assert job["url"] == "https://youtu.be/HEujiMLFUsA"


def test_nocache_command_reads_the_reply_caption_entity(m, monkeypatch):
    message = make_message("/nocache", user=make_user(uid=42424242))
    message.reply_to_message = types.SimpleNamespace(
        text=None,
        caption="🎬 source",
        caption_entities=[
            types.SimpleNamespace(
                type="text_link", url="https://www.youtube.com/watch?v=HEujiMLFUsA"
            )
        ],
        entities=None,
    )

    job = _queue_nocache(m, monkeypatch, message)

    assert job["nocache"] is True
    assert job["url"] == "https://www.youtube.com/watch?v=HEujiMLFUsA"


def test_pm_nocache_drops_cache_and_skips_cached_delivery(
    m, fake_bot, monkeypatch
):
    url = "https://youtu.be/abc"
    checked = []
    dropped = []
    monkeypatch.setattr(
        m, "_cached_delivery", lambda *a, **k: checked.append("cache") or True
    )
    monkeypatch.setattr(m, "cache_drop", lambda u: dropped.append(u))

    def stop(*args, **kwargs):
        raise RuntimeError("stop before download")

    monkeypatch.setattr(m.gate, "acquire", stop)

    with pytest.raises(RuntimeError):
        m._perform_download(make_message(url), url, nocache=True)

    assert dropped == [url]
    assert checked == []


# ---------------------------------------------------------------------------
# guest path
# ---------------------------------------------------------------------------

def test_guest_nocache_skips_the_cache_and_drops_the_row(m, monkeypatch):
    user, jobs, urls, _modes = _handler_harness(m, monkeypatch)
    cached_calls = []
    dropped = []
    monkeypatch.setattr(
        m, "_cached_tunnel_result", lambda *a, **k: cached_calls.append("cache")
    )
    monkeypatch.setattr(m, "cache_drop", lambda u: dropped.append(u))

    m.guest_handler(_guest_message("/nocache https://www.youtube.com/watch?v=x", user))

    assert cached_calls == []
    assert dropped == ["https://www.youtube.com/watch?v=x"]
    assert urls == ["https://www.youtube.com/watch?v=x"]
    assert jobs  # the fresh job was started


def test_guest_without_nocache_still_uses_the_cache(m, monkeypatch):
    user, _jobs, _urls, _modes = _handler_harness(m, monkeypatch)
    cached_calls = []
    dropped = []
    monkeypatch.setattr(
        m, "_cached_tunnel_result", lambda *a, **k: cached_calls.append("cache")
    )
    monkeypatch.setattr(m, "cache_drop", lambda u: dropped.append(u))

    m.guest_handler(_guest_message("https://www.youtube.com/watch?v=x", user))

    assert cached_calls == ["cache"]
    assert dropped == []
