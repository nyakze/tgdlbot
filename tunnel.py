"""Publish downloaded files over HTTPS for guest/inline query results.

Files are served only under an unguessable random token path and are removed
after `ttl` seconds. Public exposure and TLS are handled by Caddy (see
caddy/Caddyfile); this module serves plain HTTP on localhost only.
"""

import mimetypes
import os
import re
import secrets
import shutil
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import quote, unquote

_SAFE_NAME = re.compile(r"[^A-Za-z0-9._-]+")
_TOKEN_RE = re.compile(r"[A-Za-z0-9_-]{10,64}")


def _safe_name(name: str) -> str:
    name = os.path.basename(name) or "file"
    return _SAFE_NAME.sub("_", name)[:120]


class FileTunnel:
    """Moves files into a public token directory and expires them after TTL."""

    def __init__(self, root: str, base_url: str, ttl: int = 86400):
        self.root = root
        self.base_url = base_url.rstrip("/")
        self.ttl = ttl
        self._lock = threading.Lock()
        self._entries: dict[str, float] = {}
        os.makedirs(root, exist_ok=True)

    def publish(self, src_path: str, name: str | None = None) -> str:
        """Move `src_path` into the tunnel and return its public URL."""
        token = secrets.token_urlsafe(24)
        fname = _safe_name(name or os.path.basename(src_path))
        dest_dir = os.path.join(self.root, token)
        os.makedirs(dest_dir, exist_ok=True)
        dest = os.path.join(dest_dir, fname)
        shutil.move(src_path, dest)
        with self._lock:
            self._entries[token] = time.time() + self.ttl
        return f"{self.base_url}/t/{token}/{quote(fname)}"

    def alive(self, token: str, fname: str) -> bool:
        return os.path.isfile(os.path.join(self.root, token, _safe_name(fname)))

    def cleanup(self) -> int:
        """Remove expired entries; returns the number of removed tokens.

        Also scans the root directory by mtime: the expiry registry is
        in-memory, so files published before a restart must still expire.
        """
        now = time.time()
        with self._lock:
            expired = [t for t, exp in self._entries.items() if exp <= now]
            for token in expired:
                self._entries.pop(token, None)
        removed = set(expired)
        try:
            names = os.listdir(self.root)
        except OSError:
            names = []
        for name in names:
            path = os.path.join(self.root, name)
            if not os.path.isdir(path) or not _TOKEN_RE.fullmatch(name):
                continue  # placeholders and stray files stay
            try:
                if now - os.path.getmtime(path) >= self.ttl:
                    removed.add(name)
            except OSError:
                continue
        for token in removed:
            shutil.rmtree(os.path.join(self.root, token), ignore_errors=True)
            with self._lock:
                self._entries.pop(token, None)
        return len(removed)


class _TunnelHandler(BaseHTTPRequestHandler):
    tunnel: FileTunnel = None  # set via subclassing in start_server
    server_version = "tunnel"

    def do_GET(self) -> None:
        path = self.path.split("?")[0]
        if path in ("/placeholder.mp4", "/placeholder.jpg"):
            fname = path.lstrip("/")
            fpath = os.path.join(self.tunnel.root, fname)
            if not os.path.isfile(fpath):
                self.send_error(404)
                return
            ctype = mimetypes.guess_type(fpath)[0] or "application/octet-stream"
            size = os.path.getsize(fpath)
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(size))
            self.send_header("Cache-Control", "private, max-age=3600")
            self.end_headers()
            with open(fpath, "rb") as f:
                shutil.copyfileobj(f, self.wfile)
            return

        parts = [unquote(p) for p in path.split("/") if p]
        if len(parts) != 3 or parts[0] != "t":
            self.send_error(404)
            return
        _, token, fname = parts
        if not _TOKEN_RE.fullmatch(token):
            self.send_error(404)
            return
        fpath = os.path.join(self.tunnel.root, token, _safe_name(fname))
        if not os.path.isfile(fpath):
            self.send_error(404)
            return
        ctype = mimetypes.guess_type(fpath)[0] or "application/octet-stream"
        size = os.path.getsize(fpath)
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(size))
        self.send_header(
            "Content-Disposition", f'inline; filename="{_safe_name(fname)}"'
        )
        self.send_header("Cache-Control", "private, max-age=3600")
        self.end_headers()
        with open(fpath, "rb") as f:
            shutil.copyfileobj(f, self.wfile)

    def log_message(self, fmt, *args) -> None:  # silence per-request logging
        pass


def start_server(
    tunnel: FileTunnel, host: str = "127.0.0.1", port: int = 8090
) -> ThreadingHTTPServer:
    handler = type("Handler", (_TunnelHandler,), {"tunnel": tunnel})
    server = ThreadingHTTPServer((host, port), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server
