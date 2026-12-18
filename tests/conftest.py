"""Test harness for the downloader bot.

`main.py` is production code: at import time it pulls in telebot/yt_dlp and a
private `config.py` (never committed). The fixtures below stub the Telegram
layer and the config so the business logic — format selection, transcode
policy, statistics, per-user quality, access checks — can be unit-tested
without network access, secrets or a live bot.

SQLite is redirected into a temp dir via DATA_DIR before `main` is imported.
"""

import os
import sys
import tempfile
import types

import pytest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# main.py resolves its SQLite path from DATA_DIR at import time -> isolate it
_DATA_DIR = tempfile.mkdtemp(prefix="yt-dlp-tests-")
os.environ["DATA_DIR"] = _DATA_DIR

if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)


# ---------------------------------------------------------------------------
# stub `telebot` (not installed in the dev environment)
# ---------------------------------------------------------------------------

def _identity_decorator(*args, **kwargs):
    """Stand-in for @bot.<something>_handler decorators."""

    def deco(func):
        return func

    return deco


class _Flexible:
    """Permissive stand-in for telebot.types objects (InlineKeyboard... etc.)."""

    def __init__(self, *args, **kwargs):
        self.args = args
        self.kwargs = kwargs

    def __getattr__(self, name):
        return lambda *a, **k: None


try:
    import telebot  # noqa: F401  (real library available)
except ImportError:
    _telebot = types.ModuleType("telebot")

    class _FakeTeleBot:
        def __init__(self, token, **kwargs):
            self.token = token
            self.user = types.SimpleNamespace(username="testbot")
            self.message_handlers = []
            self.callback_query_handlers = []
            self.inline_query_handlers = []
            self.chosen_inline_result_handlers = []
            self.guest_message_handlers = []

        def message_handler(self, *args, **kwargs):
            def deco(func):
                self.message_handlers.append((func, kwargs))
                return func

            return deco

        def __getattr__(self, name):
            if name.startswith("__"):
                raise AttributeError(name)
            # decorator factories and API calls are both harmless no-ops
            return _identity_decorator

    _apihelper = types.ModuleType("telebot.apihelper")
    _types_mod = types.ModuleType("telebot.types")
    _types_mod.__getattr__ = lambda name: _Flexible  # PEP 562
    _util = types.ModuleType("telebot.util")
    _util.quick_markup = lambda *a, **k: _Flexible()

    _telebot.TeleBot = _FakeTeleBot
    _telebot.apihelper = _apihelper
    _telebot.types = _types_mod
    _telebot.util = _util

    sys.modules["telebot"] = _telebot
    sys.modules["telebot.apihelper"] = _apihelper
    sys.modules["telebot.types"] = _types_mod
    sys.modules["telebot.util"] = _util


# ---------------------------------------------------------------------------
# stub `config` (the real one contains secrets and is gitignored)
# ---------------------------------------------------------------------------

_config = types.ModuleType("config")
_config.token = "000000:TEST-TOKEN"
_config.secret_key = "test-secret-key"
_config.output_folder = os.path.join(_DATA_DIR, "out")
_config.admin_id = 42424242
_config.allowed_domains = [
    "youtube.com",
    "youtu.be",
    "tiktok.com",
    "instagram.com",
    "threads.net",
    "facebook.com",
]
# nothing listens here: register_commands() fails fast without real HTTP calls
_config.api_base_url = "http://127.0.0.1:9"
_config.max_filesize = 2_000_000_000
_config.max_height = 720
_config.transcode_maxsize = 200_000_000
_config.stats_report_interval = "off"
_config.language = "ru"
sys.modules["config"] = _config

import main as bot_main  # noqa: E402  (must come after the stubs above)


# ---------------------------------------------------------------------------
# fixtures and helpers
# ---------------------------------------------------------------------------

class FakeBot:
    """Records what the bot would send."""

    def __init__(self):
        self.sent = []
        self.calls = []
        self.video_kwargs = []
        self.media_calls = []
        self._msg_id = 0

    def _fake_message(self, message):
        self._msg_id += 1
        return types.SimpleNamespace(
            chat=types.SimpleNamespace(id=message.chat.id),
            message_id=self._msg_id,
        )

    def reply_to(self, message, text, **kwargs):
        self.sent.append(text)
        return self._fake_message(message)

    def send_message(self, chat_id, text, **kwargs):
        self.sent.append(text)

    def edit_message_text(self, text=None, **kwargs):
        self.sent.append(text)

    def edit_message_media(self, media=None, **kwargs):
        self.media_calls.append((media, kwargs))

    def delete_message(self, *args, **kwargs):
        pass

    def get_file(self, file_id):
        return types.SimpleNamespace(file_path="/virtual/file.txt")

    def _send_media_stub(self, method, attr):
        self.calls.append(method)
        return types.SimpleNamespace(**{attr: types.SimpleNamespace(file_id=f"fid-{attr}")})

    def send_video(self, chat_id, f, **kwargs):
        self.video_kwargs.append(kwargs)
        return self._send_media_stub("send_video", "video")

    def send_audio(self, chat_id, f, **kwargs):
        return self._send_media_stub("send_audio", "audio")

    def send_photo(self, chat_id, f, **kwargs):
        return self._send_media_stub("send_photo", "photo")

    def send_document(self, chat_id, f, **kwargs):
        return self._send_media_stub("send_document", "document")


def make_user(uid=42, username="tester", first_name="Test",
              last_name="User", language_code="en"):
    return types.SimpleNamespace(
        id=uid,
        username=username,
        first_name=first_name,
        last_name=last_name,
        language_code=language_code,
    )


def make_message(text, user=None, chat_id=None):
    user = user or make_user()
    return types.SimpleNamespace(
        text=text,
        from_user=user,
        chat=types.SimpleNamespace(id=chat_id or user.id),
        message_id=1,
    )


@pytest.fixture()
def m():
    """The imported bot module (with stubs in place)."""
    return bot_main


@pytest.fixture(autouse=True)
def clean_state(m):
    """Isolate DB/cache/job state between tests (the module is imported once)."""
    _tables = (
        "stats_events", "bot_kv", "access_users", "user_cookies",
        "global_cookies", "cookie_pool", "tunnel_cache", "pending_guest",
    )
    for table in _tables:
        m.db_query(f"DELETE FROM {table}", commit=True)
    yield
    for table in _tables:
        m.db_query(f"DELETE FROM {table}", commit=True)
    m._inflight.clear()
    m._query_jobs.clear()
    m.awaiting_cookie_upload.clear()
    m._lang_cache.clear()


@pytest.fixture()
def fake_bot(m, monkeypatch):
    fb = FakeBot()
    monkeypatch.setattr(m, "bot", fb)
    return fb
