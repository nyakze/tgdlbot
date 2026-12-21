"""Regression tests for the cookie upload flow (interactive progress stages)."""

import types

import main
import pytest
import storage
from conftest import make_message, make_user
from strings import t

COOKIE_TXT = (
    "# Netscape HTTP Cookie File\n"
    ".youtube.com\tTRUE\t/\tTRUE\t0\tSID\tsecret-value\n"
)


def _doc_message(user):
    msg = make_message("/cookies", user=user)
    msg.document = types.SimpleNamespace(file_id="fid", file_size=100)
    return msg


def test_admin_upload_shows_every_stage(m, fake_bot, monkeypatch):
    monkeypatch.setattr(main, "_tg_fetch_file", lambda p: COOKIE_TXT.encode())
    monkeypatch.setattr(main, "validate_platform_cookies", lambda p: (True, "ok"))

    m.handle_cookie(_doc_message(make_user(uid=42424242)))

    # stages appear in order: receive -> check -> validate -> result
    assert fake_bot.sent[0] == t("cookie_stage_download")
    assert t("cookie_stage_check") in fake_bot.sent
    assert t("cookie_stage_validate", platform="youtube") in fake_bot.sent
    assert fake_bot.sent[-1] == t(
        "cookies_global_updated",
        results=t("cookie_line_ok", platform="youtube")
        + t("cookie_action_added", n=1),
    )
    # the progress message is edited, not spammed with new replies
    assert fake_bot.sent.count(t("cookie_stage_check")) == 1


def test_admin_upload_reports_validation_failure(m, fake_bot, monkeypatch):
    monkeypatch.setattr(main, "_tg_fetch_file", lambda p: COOKIE_TXT.encode())
    monkeypatch.setattr(
        main, "validate_platform_cookies", lambda p: (False, "HTTP 401")
    )

    m.handle_cookie(_doc_message(make_user(uid=42424242)))

    assert "HTTP 401" in fake_bot.sent[-1]


def test_personal_upload_saves_and_confirms(m, fake_bot, monkeypatch):
    monkeypatch.setattr(main, "_tg_fetch_file", lambda p: COOKIE_TXT.encode())

    m.handle_cookie(_doc_message(make_user(uid=42)))

    assert fake_bot.sent[0] == t("cookie_stage_download")
    assert fake_bot.sent[-1] == t("cookies_saved_personal")
    row = storage.db_query(
        "SELECT 1 FROM user_cookies WHERE user_id = 42", fetchone=True
    )
    assert row


def test_fetch_error_is_reported(m, fake_bot, monkeypatch):
    def boom(path):
        raise RuntimeError("local file not found")

    monkeypatch.setattr(main, "_tg_fetch_file", boom)

    m.handle_cookie(_doc_message(make_user(uid=42424242)))

    assert fake_bot.sent[0] == t("cookie_stage_download")
    assert "local file not found" in fake_bot.sent[-1]


# ---------------------------------------------------------------------------
# platform grouping (facebook used to be silently dropped here)
# ---------------------------------------------------------------------------

FB_COOKIE_TXT = (
    "# Netscape HTTP Cookie File\n"
    "#HttpOnly_.facebook.com\tTRUE\t/\tTRUE\t0\tc_user\t1000123\n"
    "#HttpOnly_.facebook.com\tTRUE\t/\tTRUE\t0\txs\tsecret\n"
    ".facebook.com\tTRUE\t/\tTRUE\t0\tdatr\tabc\n"
)


def test_ytdlnis_microsecond_expiry_is_normalized():
    data = (
        "# Netscape HTTP Cookie File\n"
        "#HttpOnly_.instagram.com\tTRUE\t/\tTRUE\t13473881913778966\tsessionid\tabc\n"
        ".instagram.com\tTRUE\t/\tTRUE\t1797897600\tcsrftoken\ttok\n"
        ".instagram.com\tTRUE\t/\tTRUE\t0\trur\tvalue\n"
    )
    grouped = storage.group_cookies_by_platform(data)["instagram"]
    assert "\t1829408313\tsessionid\tabc" in grouped
    assert "#HttpOnly_" in grouped
    assert "\t1797897600\tcsrftoken\ttok" in grouped
    assert "\t0\trur\tvalue" in grouped


def test_personal_cookie_upload_normalizes_ytdlnis_expiry():
    data = (
        "# Netscape HTTP Cookie File\n"
        ".instagram.com\tTRUE\t/\tTRUE\t13473881913778966\tsessionid\tabc\n"
    )
    filtered = storage.filter_cookies_by_domain(data)
    assert "\t1829408313\tsessionid\tabc" in filtered


def test_facebook_cookies_are_grouped():
    groups = storage.group_cookies_by_platform(FB_COOKIE_TXT)
    assert "facebook" in groups
    assert "c_user" in groups["facebook"]


def test_facebook_session_cookies_count_as_auth():
    groups = storage.group_cookies_by_platform(FB_COOKIE_TXT)
    names = storage._cookie_names(groups["facebook"])
    assert names & storage.AUTH_COOKIE_NAMES  # c_user / xs are auth cookies


YANDEX_COOKIE_TXT = (
    "# Netscape HTTP Cookie File\n"
    "#HttpOnly_.yandex.ru\tTRUE\t/\tTRUE\t0\tSession_id\tabc\n"
    ".yandex.ru\tTRUE\t/\tTRUE\t0\tyandex_login\tuser\n"
    ".yandex.com\tTRUE\t/\tTRUE\t0\tSession_id\tdef\n"
    ".music.yandex.ru\tTRUE\t/\tTRUE\t0\tgdpr\t0\n"
)


def test_yandex_apex_cookies_are_grouped():
    # browsers export Session_id on .yandex.ru — subdomain-only mapping dropped it
    groups = storage.group_cookies_by_platform(YANDEX_COOKIE_TXT)
    assert "yandex" in groups
    names = storage._cookie_names(groups["yandex"])  # names are lowercased
    assert "session_id" in names
    assert names & storage.AUTH_COOKIE_NAMES  # no more "WARN no auth cookies"


def test_facebook_urls_map_to_platform():
    assert storage.platform_for_url("https://www.facebook.com/share/r/x") == "facebook"
    assert storage.platform_for_url("https://fb.watch/xyz") == "facebook"


@pytest.mark.parametrize(
    "url,platform",
    [
        ("https://www.twitch.tv/videos/123", "twitch"),
        ("https://clips.twitch.tv/abc", "twitch"),
        ("https://www.reddit.com/r/x/comments/1/", "reddit"),
        ("https://v.redd.it/abc", "reddit"),
        ("https://redd.it/abc", "reddit"),
        ("https://vimeo.com/123", "vimeo"),
        ("https://www.dailymotion.com/video/x1", "dailymotion"),
        ("https://dai.ly/x1", "dailymotion"),
        ("https://ok.ru/video/123", "okru"),
        ("https://www.odnoklassniki.ru/video/123", "okru"),
        ("https://rutube.ru/video/abc/", "rutube"),
        ("https://on.soundcloud.com/abc", "soundcloud"),
        ("https://streamable.com/abc", "streamable"),
        ("https://video.mail.ru/mail/x/1", "mailru"),
        ("https://artist.bandcamp.com/track/x", "bandcamp"),
        ("https://www.mixcloud.com/user/x/", "mixcloud"),
        ("https://audiomack.com/user/song/x", "audiomack"),
        ("https://hearthis.at/user/x/", "hearthis"),
        ("https://music.yandex.ru/track/123", "yandex"),
        ("https://disk.yandex.ru/d/abc", "yandex"),
    ],
)
def test_new_platform_urls_map_to_platform(url, platform):
    assert storage.platform_for_url(url) == platform


# --- cookie pool: burner accounts are rotated --------------------------------


def _account_cookies(account_id, session="sess"):
    return (
        "# Netscape HTTP Cookie File\n"
        f".instagram.com\tTRUE\t/\tTRUE\t0\tds_user_id\t{account_id}\n"
        f".instagram.com\tTRUE\t/\tTRUE\t0\tsessionid\t{session}-{account_id}\n"
    )


def test_cookie_pool_keeps_accounts_as_separate_slots(m):
    storage._cookie_rotation.clear()
    storage.save_global_cookies("instagram", _account_cookies("111"))
    storage.save_global_cookies("instagram", _account_cookies("222"), add=True)

    row = storage.db_query(
        "SELECT COUNT(*) FROM cookie_pool WHERE platform = 'instagram'",
        fetchone=True,
    )
    assert row[0] == 2
    summary = {
        p: (count, slots)
        for p, count, slots, _ in storage.global_cookie_summary()
    }
    count, slots = summary["instagram"]
    assert count == 2
    assert "111" in slots and "222" in slots


def test_cookie_pool_reupload_replaces_the_same_account(m):
    storage.save_global_cookies("instagram", _account_cookies("333", "old"))
    storage.save_global_cookies("instagram", _account_cookies("333", "new"))

    row = storage.db_query(
        "SELECT COUNT(*), MAX(cookie_data) FROM cookie_pool "
        "WHERE platform = 'instagram'",
        fetchone=True,
    )
    assert row[0] == 1
    assert "new-333" in storage.decrypt_cookie(row[1])


def test_cookie_pool_alternates_between_accounts(m, tmp_path):
    storage._cookie_rotation.clear()
    storage.save_global_cookies("altplat", _account_cookies("a1", "s1"))
    storage.save_global_cookies("altplat", _account_cookies("a2", "s2"), add=True)

    seen = []
    for i in range(4):
        dest = str(tmp_path / f"c{i}.txt")
        assert storage.get_global_cookie_file("altplat", dest)
        seen.append(open(dest).read().splitlines()[-1])

    assert "s1-a1" in seen[0] and "s2-a2" in seen[1]
    assert seen[2] == seen[0] and seen[3] == seen[1]  # round-robin wraps


def test_cookie_pool_platform_without_account_id_keeps_one_slot(m):
    plain = (
        "# Netscape HTTP Cookie File\n"
        ".example.com\tTRUE\t/\tTRUE\t0\tauth\tabc\n"
    )
    storage.save_global_cookies("plainplat", plain)
    storage.save_global_cookies("plainplat", plain.replace("abc", "def"))

    row = storage.db_query(
        "SELECT COUNT(*) FROM cookie_pool WHERE platform = 'plainplat'",
        fetchone=True,
    )
    assert row[0] == 1


def test_cookie_pool_plain_upload_replaces_the_stale_set(m):
    """The common case: expired credentials are refreshed with another
    account — a plain upload replaces the least recently updated slot."""
    storage._cookie_rotation.clear()
    storage.save_global_cookies("instagram", _account_cookies("old1", "s1"))
    storage.save_global_cookies("instagram", _account_cookies("new1", "s2"))

    rows = storage.db_query(
        "SELECT slot FROM cookie_pool WHERE platform = 'instagram'",
    )
    assert [r[0] for r in rows] == ["ds_user_id:new1"]


def test_delete_global_cookies_by_account(m):
    storage.save_global_cookies("instagram", _account_cookies("old", "dead"))
    storage.save_global_cookies("instagram", _account_cookies("new", "live"), add=True)

    assert storage.delete_global_cookies("instagram", "old") == 1
    rows = storage.db_query(
        "SELECT slot FROM cookie_pool WHERE platform = 'instagram'"
    )
    assert [r[0] for r in rows] == ["ds_user_id:new"]
    legacy = storage.db_query(
        "SELECT cookie_data FROM global_cookies WHERE platform = 'instagram'",
        fetchone=True,
    )
    assert legacy and "live" in storage.decrypt_cookie(legacy[0])


def test_delete_global_cookies_all(m):
    storage.save_global_cookies("instagram", _account_cookies("a"))
    storage.save_global_cookies("instagram", _account_cookies("b"), add=True)

    assert storage.delete_global_cookies("instagram") == 2
    assert storage.cookie_set_count("instagram") == 0
    legacy = storage.db_query(
        "SELECT 1 FROM global_cookies WHERE platform = 'instagram'", fetchone=True
    )
    assert legacy is None


def test_cookie_pool_add_keeps_two_and_plain_replaces_the_older_one(m):
    storage._cookie_rotation.clear()
    storage.save_global_cookies("instagram", _account_cookies("a", "s1"))
    storage.save_global_cookies("instagram", _account_cookies("b", "s2"), add=True)
    storage.save_global_cookies("instagram", _account_cookies("c", "s3"))

    slots = sorted(
        r[0]
        for r in storage.db_query(
            "SELECT slot FROM cookie_pool WHERE platform = 'instagram'"
        )
    )
    # 'a' was the least recently updated — replaced by 'c'
    assert slots == ["ds_user_id:b", "ds_user_id:c"]


def _upload_after_command(m, monkeypatch, user, command, content):
    monkeypatch.setattr(main, "_tg_fetch_file", lambda p: content.encode())
    m.handle_cookie(make_message(command, user=user))
    doc = make_message("", user=user)
    doc.document = types.SimpleNamespace(file_id="fid", file_size=100)
    m.handle_cookie(doc)


def test_cookies_add_mode_survives_the_two_step_flow(m, fake_bot, monkeypatch):
    """`/cookies add` then a caption-less file — the phone-friendly flow."""
    user = make_user(uid=42424242)
    monkeypatch.setattr(main, "validate_platform_cookies", lambda p: (True, "ok"))

    _upload_after_command(m, monkeypatch, user, "/cookies add", _account_cookies("tu1", "s1"))
    _upload_after_command(m, monkeypatch, user, "/cookies add", _account_cookies("tu2", "s2"))

    assert t("cookie_action_added", n=2) in fake_bot.sent[-1]
    rows = storage.db_query(
        "SELECT COUNT(*) FROM cookie_pool WHERE platform = 'instagram'",
        fetchone=True,
    )
    assert rows[0] == 2


def test_plain_two_step_upload_replaces_instead_of_adding(m, fake_bot, monkeypatch):
    user = make_user(uid=42424242)
    monkeypatch.setattr(main, "validate_platform_cookies", lambda p: (True, "ok"))

    _upload_after_command(m, monkeypatch, user, "/cookies", _account_cookies("r1", "s1"))
    _upload_after_command(m, monkeypatch, user, "/cookies", _account_cookies("r2", "s2"))

    rows = storage.db_query(
        "SELECT COUNT(*) FROM cookie_pool WHERE platform = 'instagram'",
        fetchone=True,
    )
    assert rows[0] == 1


def test_cookie_command_is_wired_to_handle_cookie(m):
    """Regression: the is_cookie_command decorator once sat on a helper, so
    the textual /cookies (and /cookies add) never reached the handler."""
    handlers = getattr(m.bot, "message_handlers", [])
    if not handlers or not isinstance(handlers[0], tuple):
        pytest.skip("real telebot installed; wiring is not introspectable")
    wired = [f for f, kw in handlers if kw.get("func") is m.is_cookie_command]
    assert wired == [m.handle_cookie]


def test_cookie_command_confirms_the_mode(m, fake_bot, monkeypatch):
    user = make_user(uid=42424242)

    m.handle_cookie(make_message("/cookies add", user=user))
    assert t("cookies_mode_add") in fake_bot.sent[-1]

    m.handle_cookie(make_message("/cookies", user=user))
    assert t("cookies_mode_replace") in fake_bot.sent[-1]
