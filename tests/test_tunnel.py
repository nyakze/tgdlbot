"""Tests for the guest/inline file tunnel: token paths and TTL expiry."""

import os
import time

from tunnel import FileTunnel, _TOKEN_RE


def _publish(tunnel, tmp_path, name="video.mp4", content=b"data"):
    src = tmp_path / f"src-{name}"
    src.write_bytes(content)
    return tunnel.publish(str(src), name)


def test_publish_uses_unguessable_token_path(tmp_path):
    tunnel = FileTunnel(str(tmp_path / "root"), "https://x.example:8443", ttl=60)
    src = tmp_path / "src-video.mp4"
    src.write_bytes(b"data")
    url = tunnel.publish(str(src), "my video.mp4")

    # publish() MOVES the source into the tunnel — callers must measure
    # sizes before publishing (this once broke the /stats byte counter)
    assert not src.exists()
    assert url.startswith("https://x.example:8443/t/")
    token = url.split("/t/")[1].split("/")[0]
    assert _TOKEN_RE.fullmatch(token)
    assert url.endswith("/my_video.mp4")  # name sanitized, spaces replaced
    assert tunnel.alive(token, "my_video.mp4")
    assert not tunnel.alive(token, "other.mp4")


def test_cleanup_expires_files_from_before_a_restart(tmp_path):
    root = tmp_path / "root"
    tunnel = FileTunnel(str(root), "https://x.example", ttl=60)
    url = _publish(tunnel, tmp_path)
    token = url.split("/t/")[1].split("/")[0]

    # simulate a restart: the in-memory expiry registry is lost
    restarted = FileTunnel(str(root), "https://x.example", ttl=60)
    old = time.time() - 120
    os.utime(root / token, (old, old))

    assert restarted.cleanup() == 1
    assert not (root / token).exists()


def test_cleanup_keeps_fresh_files(tmp_path):
    root = tmp_path / "root"
    tunnel = FileTunnel(str(root), "https://x.example", ttl=60)
    url = _publish(tunnel, tmp_path)
    token = url.split("/t/")[1].split("/")[0]

    assert tunnel.cleanup() == 0
    assert (root / token).exists()
    assert tunnel.alive(token, "video.mp4")


def test_cleanup_ignores_placeholders_and_stray_names(tmp_path):
    root = tmp_path / "root"
    root.mkdir()
    (root / "placeholder.mp4").write_bytes(b"x")
    (root / "bad.name").mkdir()  # not a token dir name

    tunnel = FileTunnel(str(root), "https://x.example", ttl=0)
    assert tunnel.cleanup() == 0
    assert (root / "placeholder.mp4").exists()
    assert (root / "bad.name").exists()
