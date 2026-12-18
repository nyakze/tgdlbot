"""The /sites command: allowlist-derived list, DM delivery from groups."""

import types

import main
from conftest import make_message, make_user
from strings import t


class _Recorder:
    """Minimal bot stand-in distinguishing DM sends from chat replies."""

    def __init__(self, fail_dm=False):
        self.sent = []
        self.fail_dm = fail_dm

    def send_message(self, chat_id, text, **kwargs):
        if self.fail_dm:
            raise RuntimeError("bot can't initiate conversation with a user")
        self.sent.append(("dm", chat_id, text))

    def reply_to(self, message, text, **kwargs):
        self.sent.append(("reply", message.chat.id, text))


def test_sites_text_lists_allowlisted_services_once(m):
    text = main._supported_sites_text("en")

    assert text.startswith(t("sites_title", lang="en"))
    for label in ("YouTube", "TikTok", "Instagram", "Threads", "Facebook"):
        assert f"• {label}" in text
    # youtu.be / youtube.com collapse into one line
    assert text.count("• YouTube") == 1
    # built-in direct-media plumbing is not advertised as a site
    assert "home.bygaga.ru" not in text
    assert t("sites_images_any", lang="en") in text


def test_sites_text_lists_image_allowlist(m, monkeypatch):
    monkeypatch.setattr(
        m.config, "allowed_image_domains", ["pinterest.com", "pin.it"], raising=False
    )

    text = main._supported_sites_text("en")

    assert t("sites_images_list", lang="en", sites="Pinterest") in text


def test_sites_private_replies_in_chat(m, fake_bot, monkeypatch):
    monkeypatch.setattr(m, "get_user_lang", lambda user: "en")

    m.sites_command(make_message("/sites", user=make_user(uid=700001)))

    assert fake_bot.sent == [main._supported_sites_text("en")]


def test_sites_group_sends_list_to_dm(m, monkeypatch):
    recorder = _Recorder()
    monkeypatch.setattr(m, "bot", recorder)
    monkeypatch.setattr(m, "get_user_lang", lambda user: "en")
    message = make_message("/sites", user=make_user(uid=700002))
    message.chat = types.SimpleNamespace(id=-100500, type="supergroup")

    m.sites_command(message)

    assert recorder.sent[0] == ("dm", 700002, main._supported_sites_text("en"))
    assert recorder.sent[1] == (
        "reply",
        -100500,
        t("sites_sent_dm", lang="en"),
    )


def test_sites_group_falls_back_to_chat_when_dm_fails(m, monkeypatch):
    recorder = _Recorder(fail_dm=True)
    monkeypatch.setattr(m, "bot", recorder)
    monkeypatch.setattr(m, "get_user_lang", lambda user: "en")
    message = make_message("/sites", user=make_user(uid=700003))
    message.chat = types.SimpleNamespace(id=-100501, type="group")

    m.sites_command(message)

    assert len(recorder.sent) == 1
    assert recorder.sent[0][0] == "reply"
    assert "• YouTube" in recorder.sent[0][2]


def test_sites_is_in_command_menu():
    with open(main.__file__, encoding="utf-8") as f:
        src = f.read()
    menu = src.split("BOT_COMMANDS = [")[1].split("]")[0]
    assert '"command": "sites"' in menu
