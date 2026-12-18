"""Instagram carousel albums: yt-dlp returns carousel posts as playlists with
an entry per item (videos with formats, photos as thumbnail candidates only).
The bot turns that playlist into one mixed album, in carousel order."""

import os

import media


def test_ig_carousel_files_orders_videos_and_downloads_photos(tmp_path, monkeypatch):
    token = 123456
    video1 = tmp_path / f"{token}_1.mp4"
    video1.write_bytes(b"v1")
    video3 = tmp_path / f"{token}_3.mp4"
    video3.write_bytes(b"v3")
    info = {
        "entries": [
            {"formats": [{"format_id": "x"}]},
            {
                "formats": [],
                "thumbnails": [
                    {"url": "https://cdn/small.jpg", "width": 320, "height": 320},
                    {"url": "https://cdn/big.jpg", "width": 1080, "height": 1080},
                ],
            },
            {"formats": [{"format_id": "y"}]},
        ]
    }

    class _Resp:
        content = b"img"

        def raise_for_status(self):
            pass

    requested = []

    def fake_get(url, **kwargs):
        requested.append(url)
        return _Resp()

    monkeypatch.setattr(media.requests, "get", fake_get)

    album = media._ig_carousel_files(info, [str(video3), str(video1)])

    assert [os.path.basename(p) for p in album] == [
        f"{token}_1.mp4",
        f"{token}_2.jpg",
        f"{token}_3.mp4",
    ]
    assert requested == ["https://cdn/big.jpg"]
    assert os.path.exists(tmp_path / f"{token}_2.jpg")


def test_ig_carousel_files_ignores_single_media():
    assert media._ig_carousel_files({"entries": [{"formats": [1]}]}, ["/x/1_1.mp4"]) == []
    assert media._ig_carousel_files({"entries": []}, []) == []


def test_build_ydl_opts_numbers_playlist_entries():
    from media import _build_ydl_opts

    outtmpl = _build_ydl_opts("tok", "b", 1000)["outtmpl"]
    assert "%(playlist_index|)s" in outtmpl
