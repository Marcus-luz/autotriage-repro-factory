"""Lightweight stdlib HTTP server with SPA fallback for target-app/frontend."""

from __future__ import annotations

import json
import os
from http import HTTPStatus
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

FRONTEND_DIR = Path(__file__).resolve().parent
SPA_ROUTES = {"/", "/products", "/cart", "/profile", "/checkout"}


def make_handler(
    directory: Path = FRONTEND_DIR,
    api_url: str | None = None,
) -> type[SimpleHTTPRequestHandler]:
    """Create a static + SPA-fallback request handler bound to directory and API URL."""
    resolved_api_url = api_url or os.environ.get("TARGET_APP_API_URL", "http://localhost:8001")

    class TargetAppFrontendHandler(SimpleHTTPRequestHandler):
        def __init__(self, *args: object, **kwargs: object) -> None:
            super().__init__(*args, directory=str(directory), **kwargs)

        def do_GET(self) -> None:  # noqa: N802
            parsed_path = urlsplit(self.path).path

            if parsed_path == "/favicon.ico":
                self.send_response(HTTPStatus.NO_CONTENT)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return

            if parsed_path == "/config.js":
                body = f"window.__TARGET_APP_API_URL__ = {json.dumps(resolved_api_url)};\n".encode()
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "application/javascript; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(body)
                return

            normalized = parsed_path.rstrip("/") or "/"
            if normalized in SPA_ROUTES:
                self.path = "/index.html"

            super().do_GET()

        def log_message(self, format: str, *args: object) -> None:  # noqa: A002
            if os.environ.get("TARGET_APP_FRONTEND_QUIET") == "1":
                return
            super().log_message(format, *args)

    return TargetAppFrontendHandler


def create_server(
    host: str = "127.0.0.1",
    port: int = 3000,
    api_url: str | None = None,
) -> ThreadingHTTPServer:
    """Instantiate the frontend ThreadingHTTPServer."""
    handler_cls = make_handler(directory=FRONTEND_DIR, api_url=api_url)
    return ThreadingHTTPServer((host, port), handler_cls)


def main() -> None:
    host = os.environ.get("TARGET_APP_FRONTEND_HOST", "127.0.0.1")
    port = int(os.environ.get("TARGET_APP_FRONTEND_PORT", "3000"))
    api_url = os.environ.get("TARGET_APP_API_URL", "http://localhost:8001")

    server = create_server(host=host, port=port, api_url=api_url)
    print(f"[target-app frontend] Servindo em http://{host}:{port} (API: {api_url})")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
