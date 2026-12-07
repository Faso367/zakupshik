"""Serve the built Nuxt app and forward the API on the same loopback origin."""

import http.client
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlsplit

HOP_HEADERS = {
    "connection", "keep-alive", "proxy-authenticate", "proxy-authorization", "te",
    "trailer", "transfer-encoding", "upgrade",
}


def end_to_end_headers(headers, *drop):
    hop = HOP_HEADERS | set(drop)
    hop |= {token.strip().lower() for value in headers.get_all("Connection", []) for token in value.split(",")}
    return [(key, value) for key, value in headers.items() if key.lower() not in hop]


class OriginHandler(SimpleHTTPRequestHandler):
    def __init__(self, *args, directory: Path, api_port: int):
        self.api_port = api_port
        super().__init__(*args, directory=directory)

    def handle(self):
        try:
            super().handle()
        except (BrokenPipeError, ConnectionResetError):
            # The browser can cancel a fetch when the buyer changes routes.
            pass

    def send_head(self):
        path = urlsplit(self.path).path
        if not Path(self.translate_path(path)).exists() and not (
            unquote(path).startswith("/_nuxt/") or Path(unquote(path)).suffix
        ):
            self.path = "/200.html"
        return super().send_head()

    def list_directory(self, path):
        self.send_error(404)
        return None

    def _dispatch(self):
        path = unquote(urlsplit(self.path).path)
        if path == "/api" or path.startswith("/api/"):
            self._proxy()
        elif self.command == "GET":
            super().do_GET()
        elif self.command == "HEAD":
            super().do_HEAD()
        else:
            self.send_error(405)

    def _proxy(self):
        headers = dict(end_to_end_headers(self.headers, "host", "forwarded", "x-forwarded-for",
                                          "x-forwarded-host", "x-forwarded-proto"))
        headers["Host"] = f"127.0.0.1:{self.server.server_port}"
        size = int(self.headers.get("Content-Length", 0))
        body = self.rfile.read(size) if size else None
        upstream = http.client.HTTPConnection("127.0.0.1", self.api_port, timeout=30)
        try:
            upstream.request(self.command, self.path, body, headers)
            reply = upstream.getresponse()
            payload = reply.read()
        except (OSError, http.client.HTTPException):
            self.send_error(502, "FastAPI is unavailable")
            return
        finally:
            upstream.close()

        self.send_response_only(reply.status, reply.reason)
        for key, value in end_to_end_headers(reply.headers, "content-length"):
            self.send_header(key, value)
        length = reply.headers.get("Content-Length") if self.command == "HEAD" else str(len(payload))
        if length is not None:
            self.send_header("Content-Length", length)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(payload)

    do_GET = do_HEAD = do_POST = do_PUT = do_PATCH = do_DELETE = do_OPTIONS = _dispatch


def origin_server(public_dir: Path, api_port: int, port: int) -> ThreadingHTTPServer:
    handler = partial(OriginHandler, directory=public_dir, api_port=api_port)
    return ThreadingHTTPServer(("127.0.0.1", port), handler)
