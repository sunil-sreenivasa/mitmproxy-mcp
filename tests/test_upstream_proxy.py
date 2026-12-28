import asyncio
import socket
import threading
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from mitmproxy_mcp.core import server
from mitmproxy_mcp.core.server import MitmController


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _get_via_proxy(url: str, proxy_port: int) -> bytes:
    opener = urllib.request.build_opener(
        urllib.request.ProxyHandler({"http": f"http://127.0.0.1:{proxy_port}"})
    )
    with opener.open(url, timeout=5) as resp:
        return resp.read()


@pytest.fixture
def controller(monkeypatch):
    ctl = MitmController()
    monkeypatch.setattr(server, "controller", ctl)
    return ctl


@pytest.fixture
def upstream():
    """A stand-in upstream proxy that answers every request itself."""
    seen = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            seen.append(self.path)
            body = b"from upstream"
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    httpd = HTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{httpd.server_port}", seen
    httpd.shutdown()
    httpd.server_close()
    thread.join()


@pytest.mark.asyncio
@pytest.mark.parametrize("source", ["argument", "cli"])
async def test_traffic_goes_through_upstream_proxy(controller, upstream, source):
    upstream_url, seen = upstream
    port = _free_port()
    kwargs = {}
    if source == "argument":
        kwargs["upstream_proxy"] = upstream_url
    else:
        controller.cli_upstream_proxy = upstream_url

    result = await server.start_proxy(port=port, **kwargs)
    try:
        assert controller.running, result
        await asyncio.sleep(0.5)
        # .invalid never resolves, so only the upstream can answer this.
        url = "http://example.invalid/ping"
        assert await asyncio.to_thread(_get_via_proxy, url, port) == b"from upstream"
        assert seen == [url]
    finally:
        await controller.stop()
