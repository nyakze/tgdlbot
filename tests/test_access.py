"""Regression tests for access control and URL/domain allowlisting."""

import pytest

from conftest import make_user


# ---------------------------------------------------------------------------
# is_permitted
# ---------------------------------------------------------------------------

def test_admin_is_always_permitted(m):
    assert m.is_permitted(make_user(uid=42424242)) is True


def test_allowed_user_is_permitted(m):
    m.db_query(
        "INSERT INTO access_users (user_id, status) VALUES (42, 'allowed')",
        commit=True,
    )
    assert m.is_permitted(make_user(uid=42)) is True


@pytest.mark.parametrize("status", ["pending", "banned"])
def test_other_statuses_denied(m, status):
    m.db_query(
        "INSERT INTO access_users (user_id, status) VALUES (42, ?)",
        (status,),
        commit=True,
    )
    assert m.is_permitted(make_user(uid=42)) is False


def test_unknown_user_denied(m):
    assert m.is_permitted(make_user(uid=777)) is False


def test_missing_user_denied(m):
    assert m.is_permitted(None) is False


# ---------------------------------------------------------------------------
# is_allowed_domain
# ---------------------------------------------------------------------------

@pytest.fixture()
def domains(m, monkeypatch):
    monkeypatch.setattr(m, "allowed_domains", ["youtube.com", "facebook.com"])
    return m


@pytest.mark.parametrize(
    "url,expected",
    [
        ("https://www.facebook.com/share/r/14w9ddH1Kub", True),
        ("https://facebook.com/watch?v=1", True),
        ("https://m.youtube.com/watch?v=x", True),
        ("https://youtu.be/x", False),  # not in the monkeypatched list
        ("HTTPS://YOUTUBE.COM/watch?v=x", True),  # case-insensitive host
        ("https://youtube.com:443/watch?v=x", True),  # port stripped
        ("https://notyoutube.com/watch", False),  # suffix trick
        ("https://youtube.com.evil.com/watch", False),  # subdomain trick
        ("https://evil.com/youtube.com/watch", False),
        ("https://vimeo.com/123", False),
        ("not a url at all", False),
        ("", False),
    ],
)
def test_domain_allowlist(domains, url, expected):
    assert domains.is_allowed_domain(url) is expected


def test_malformed_input_returns_false(domains):
    assert domains.is_allowed_domain(None) is False
    assert domains.is_allowed_domain("http://") is False


def test_google_wrapped_youtube_passes_allowlist(domains):
    url = domains._extract_url(
        "https://www.google.com/url?sa=i&url="
        "https://www.youtube.com/watch?v%3De74iBBzHmGU&ust=1796572152747000"
    )
    assert url == "https://www.youtube.com/watch?v=e74iBBzHmGU"
    assert domains.is_allowed_domain(url) is True
    assert domains.youtube_url_validation(url)


@pytest.mark.parametrize(
    "url",
    [
        "https://home.bygaga.ru/media-vault/downloads/2128789306076520448.mp4",
        "https://jpg.wtf/ovyocq.mp4",
        "https://www.jpg.wtf/ovyocq.mp4",
    ],
)
def test_builtin_direct_media_host_is_allowed(m, url):
    """Bare MP4 hosts (no extractor) are deployable without a config edit."""
    assert m.is_allowed_domain(url) is True


@pytest.mark.parametrize(
    "url",
    [
        "https://home.bygaga.ru.evil.com/video.mp4",
        "https://www.jpg.wtf.evil.com/ovyocq.mp4",
    ],
)
def test_builtin_direct_media_host_rejects_suffix_trick(m, url):
    assert m.is_allowed_domain(url) is False
