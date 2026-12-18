"""Instagram story links are rewritten to /p/<code>/ links before extraction.

The story-tray API yt-dlp uses for /stories/<user>/<id> demands a matching
app identity and answers "You need to log in" even with valid cookies, while
a story item is a plain media object reachable via /p/<shortcode>/ (the
shortcode is the numeric media id in Instagram's base-64 alphabet)."""

import media


def test_story_item_becomes_post_link():
    url = (
        "https://www.instagram.com/stories/bondarrenkko/4040477889587896440"
        "?utm_source=ig_story_item_share&jplx=abc"
    )
    assert media._ig_story_url(url) == "https://www.instagram.com/p/DgSqTuztOB4/"


def test_story_link_without_www_still_rewritten():
    url = "https://instagram.com/stories/someone/4040477889587896440/"
    assert media._ig_story_url(url) == "https://instagram.com/p/DgSqTuztOB4/"


def test_highlight_links_are_left_alone():
    url = "https://www.instagram.com/stories/highlights/18090946048123978/"
    assert media._ig_story_url(url) == url


def test_story_profile_link_without_item_id_untouched():
    url = "https://www.instagram.com/stories/fruits_zipper"
    assert media._ig_story_url(url) == url


def test_non_story_urls_untouched():
    for url in (
        "https://www.instagram.com/reel/DgQSMWKM2K1/",
        "https://www.instagram.com/p/DgSqTuztOB4/",
        "https://example.com/stories/foo/4040477889587896440",
    ):
        assert media._ig_story_url(url) == url


def test_login_wall_is_an_auth_error():
    err = Exception(
        "ERROR: [instagram:story] 123: You need to log in to access this content."
    )
    assert media._is_auth_error(err)


def test_restricted_ruling_is_an_auth_error():
    err = Exception(
        "ERROR: [Instagram] Deqi9YSoVTl: This content isn't available to "
        "everyone: It can't be seen by certain audiences."
    )
    assert media._is_auth_error(err)


def test_restricted_ruling_maps_to_actionable_message():
    import main
    from strings import t

    detail = (
        "ERROR: [Instagram] Deqi9YSoVTl: This content isn't available to "
        "everyone: It can't be seen by certain audiences."
    )
    message = main._download_error_message(detail, lang="en")

    assert message == t("err_restricted", lang="en")
    assert "/cookies" in message


def test_login_wall_maps_to_friendly_message():
    import main
    from strings import t

    detail = (
        "ERROR: [instagram:story] 123: You need to log in to access this "
        "content. Use --cookies-from-browser or --cookies for the authentication."
    )
    message = main._download_error_message(detail, lang="en")

    assert message == t("err_login_required", lang="en")
    assert "ERROR:" not in message  # raw dump must not leak into the hint
