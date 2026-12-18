"""Regression tests for the hidden per-user /quality command and
_user_max_height (default 720p cap)."""

import main
import media
import storage
from conftest import make_message, make_user
from strings import t

VALID_CHOICES = "360 · 480 · 720 · 1080 · 1440 · 2160 · original"


def test_default_cap_is_720(m):
    assert media._user_max_height(None) == 720
    assert media._user_max_height(42) == 720  # unknown user -> config default


def test_override_roundtrip(m):
    storage.db_query(
        "INSERT INTO bot_kv (key, value) VALUES ('quality:42', '1080')",
        commit=True,
    )
    assert media._user_max_height(42) == 1080
    assert media._user_max_height(43) == 720  # per-user, not global


def test_command_sets_quality(m, fake_bot, monkeypatch):
    monkeypatch.setattr(main, "is_permitted", lambda u: True)
    msg = make_message("/quality 1080", user=make_user(uid=42))

    m.quality_command(msg)

    assert fake_bot.sent == [t("quality_saved", value="1080")]
    assert media._user_max_height(42) == 1080


def test_command_original_maps_to_4320(m, fake_bot, monkeypatch):
    monkeypatch.setattr(main, "is_permitted", lambda u: True)
    m.quality_command(make_message("/quality original"))
    assert media._user_max_height(42) == 4320


def test_command_shows_current_value(m, fake_bot, monkeypatch):
    monkeypatch.setattr(main, "is_permitted", lambda u: True)
    m.quality_command(make_message("/quality"))
    assert fake_bot.sent == [
        t("quality_hint", current="720", choices=VALID_CHOICES)
    ]


def test_command_rejects_invalid_value(m, fake_bot, monkeypatch):
    monkeypatch.setattr(main, "is_permitted", lambda u: True)
    m.quality_command(make_message("/quality 555"))
    assert fake_bot.sent == [
        t("quality_hint", current="720", choices=VALID_CHOICES)
    ]
    assert media._user_max_height(42) == 720  # nothing stored


def test_command_requires_permission(m, fake_bot, monkeypatch):
    monkeypatch.setattr(main, "is_permitted", lambda u: False)
    m.quality_command(make_message("/quality 1080"))
    assert fake_bot.sent == [t("not_allowed")]
    assert media._user_max_height(42) == 720


def test_quality_is_not_advertised_in_command_menu():
    """The user asked for the command to stay hidden — guard against regressions."""
    with open(main.__file__, encoding="utf-8") as f:
        src = f.read()
    menu = src.split("BOT_COMMANDS = [")[1].split("]")[0]
    assert "quality" not in menu
