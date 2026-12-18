"""Language policy: Russian by default, English strictly opt-in via /lang.

The Telegram client language must never leak into the answer, and the default
must not be persisted (otherwise a one-time default switch could not reach
users whose language older versions inferred and stored).
"""

import types

from conftest import make_user


def _row_language(m, user_id):
    row = m.db_query(
        "SELECT language FROM access_users WHERE user_id = ?",
        (user_id,),
        fetchone=True,
    )
    return row[0] if row else "<no row>"


def test_english_client_gets_russian_by_default(m):
    user = make_user(uid=1001, language_code="en")

    assert m.get_user_lang(user) == "ru"


def test_russian_client_gets_russian_by_default(m):
    user = make_user(uid=1002, language_code="ru")

    assert m.get_user_lang(user) == "ru"


def test_saved_explicit_choice_wins(m):
    user = make_user(uid=1003, language_code="ru")
    m.ensure_access_user(user)
    m.db_query(
        "UPDATE access_users SET language = 'en' WHERE user_id = ?",
        (user.id,),
        commit=True,
    )
    m._lang_cache.clear()

    assert m.get_user_lang(user) == "en"


def test_default_is_not_persisted(m):
    user = make_user(uid=1004, language_code="en")
    m.ensure_access_user(user)

    assert m.get_user_lang(user) == "ru"
    assert _row_language(m, user.id) is None


def test_lang_callback_saves_explicit_english(m, monkeypatch):
    class _FakeBot:
        def __init__(self):
            self.answers = []

        def answer_callback_query(self, call_id, text=None, **kwargs):
            self.answers.append((call_id, text))

    fake = _FakeBot()
    monkeypatch.setattr(m, "bot", fake)
    user = make_user(uid=1005, language_code="ru")
    m.ensure_access_user(user)

    call = types.SimpleNamespace(id="cb-lang", data="lang:en", from_user=user)
    m.callback(call)

    assert m.get_user_lang(user) == "en"
    assert _row_language(m, user.id) == "en"
    assert fake.answers  # confirmation sent


def test_language_reset_clears_stored_languages_once(m):
    first = make_user(uid=1006, language_code="en")
    second = make_user(uid=1007, language_code="ru")
    m.ensure_access_user(first)
    m.ensure_access_user(second)
    m.db_query(
        "UPDATE access_users SET language = 'en' WHERE user_id IN (?, ?)",
        (first.id, second.id),
        commit=True,
    )
    m._lang_cache[first.id] = "en"

    m.reset_languages_to_default()

    assert _row_language(m, first.id) is None
    assert _row_language(m, second.id) is None
    assert first.id not in m._lang_cache
    assert m.db_query(
        "SELECT 1 FROM bot_kv WHERE key = ?",
        (m._LANGUAGE_RESET_KEY,),
        fetchone=True,
    )

    # the migration is one-off: a later explicit choice must survive a restart
    m.db_query(
        "UPDATE access_users SET language = 'en' WHERE user_id = ?",
        (first.id,),
        commit=True,
    )
    m.reset_languages_to_default()
    assert _row_language(m, first.id) == "en"


def test_language_reset_does_not_run_under_english_default(m, monkeypatch):
    monkeypatch.setattr(m, "default_lang", lambda: "en")
    user = make_user(uid=1008, language_code="en")
    m.ensure_access_user(user)
    m.db_query(
        "UPDATE access_users SET language = 'en' WHERE user_id = ?",
        (user.id,),
        commit=True,
    )

    m.reset_languages_to_default()

    assert _row_language(m, user.id) == "en"
    assert not m.db_query(
        "SELECT 1 FROM bot_kv WHERE key = ?",
        (m._LANGUAGE_RESET_KEY,),
        fetchone=True,
    )
