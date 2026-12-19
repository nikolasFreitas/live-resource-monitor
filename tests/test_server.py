"""Tests for live_resource_monitor/server.py and the app side of live_resource_monitor/app.py.

Run from the project root (only these; the other test files send real pings):

    python -m pytest tests/test_server.py -v

Real sockets on 127.0.0.1 with port 0, and fake collectors. Nothing pings the network.
"""

import asyncio
import base64
import collections
import contextlib
import io
import itertools
import json
import os
import struct
import tempfile
import threading
import time
import tracemalloc
import unittest
from unittest import mock

from live_resource_monitor import server as srv
from live_resource_monitor.addresses import validate_game_server
from live_resource_monitor.app import DEFAULT_CONFIG_PATH, MonitorApp, _check_interval, _finite, _parse_args
from live_resource_monitor.server import MonitorServer, accept_key, encode_frame
from live_resource_monitor.thresholds import METRICS, default_config, load_config

HOST = "127.0.0.1"
KEY = base64.b64encode(bytes(range(16))).decode("ascii")  # base64 of 16 bytes
TIMEOUT = 5.0
OP_TEXT, OP_BINARY, OP_CLOSE, OP_PING, OP_PONG = 0x1, 0x2, 0x8, 0x9, 0xA


# ------------------------------------------------------------------ client helpers


def client_frame(opcode, payload=b"", *, fin=True, rsv=0, masked=True, declared=None) -> bytes:
    """A client frame. declared sets the length field without sending that many bytes."""
    size = len(payload) if declared is None else declared
    first = (0x80 if fin else 0) | (rsv << 4) | opcode
    mask_bit = 0x80 if masked else 0
    if size < 126:
        head = struct.pack("!BB", first, mask_bit | size)
    elif size <= 0xFFFF:
        head = struct.pack("!BBH", first, mask_bit | 126, size)
    else:
        head = struct.pack("!BBQ", first, mask_bit | 127, size)
    if not masked:
        return head + payload
    key = os.urandom(4)
    return head + key + bytes(b ^ key[i % 4] for i, b in enumerate(payload))


def ws_request(port, *, origin=None, host=None, key=KEY, version="13",
               connection="Upgrade", upgrade="websocket", omit=()) -> bytes:
    if origin is None:
        origin = f"http://127.0.0.1:{port}"
    fields = [
        ("Host", host or f"127.0.0.1:{port}"),
        ("Upgrade", upgrade),
        ("Connection", connection),
        ("Sec-WebSocket-Version", version),
        ("Sec-WebSocket-Key", key),
        ("Origin", origin),
    ]
    lines = ["GET /ws HTTP/1.1"] + [f"{name}: {value}" for name, value in fields if name not in omit]
    return ("\r\n".join(lines) + "\r\n\r\n").encode("ascii")


def get(port, path="/", host=None, method="GET", extra=()) -> bytes:
    host_value = host or f"127.0.0.1:{port}"
    lines = [f"{method} {path} HTTP/1.1", f"Host: {host_value}", *extra]
    return ("\r\n".join(lines) + "\r\n\r\n").encode("ascii")


def body_of(data: bytes) -> bytes:
    return data.partition(b"\r\n\r\n")[2]


async def http_exchange(port, data: bytes) -> bytes:
    """Send raw bytes, return everything the server sends before it closes."""
    reader, writer = await asyncio.open_connection(HOST, port)
    chunks = []
    try:
        writer.write(data)
        await writer.drain()
        while True:
            chunk = await asyncio.wait_for(reader.read(65536), TIMEOUT)
            if not chunk:
                break
            chunks.append(chunk)
    except (ConnectionResetError, BrokenPipeError):
        pass
    finally:
        writer.close()
    return b"".join(chunks)


class WsConn:
    """A WebSocket after a successful handshake, as a raw client sees it."""

    def __init__(self, reader, writer) -> None:
        self.reader = reader
        self.writer = writer

    def write(self, data: bytes) -> None:
        self.writer.write(data)

    def send(self, opcode, payload=b"", **kwargs) -> None:
        self.writer.write(client_frame(opcode, payload, **kwargs))

    async def _frame(self) -> tuple:
        first, second = await self.reader.readexactly(2)
        if not first & 0x80 or second & 0x80:
            raise AssertionError("server frames must be FIN and unmasked")
        size = second & 0x7F
        if size == 126:
            (size,) = struct.unpack("!H", await self.reader.readexactly(2))
        elif size == 127:
            (size,) = struct.unpack("!Q", await self.reader.readexactly(8))
        return first & 0x0F, await self.reader.readexactly(size)

    async def next_frame(self, opcode, timeout=TIMEOUT) -> bytes:
        """Payload of the next frame with this opcode; other frames are skipped."""
        async def go():
            while True:
                got, payload = await self._frame()
                if got == opcode:
                    return payload
        return await asyncio.wait_for(go(), timeout)

    async def next_json(self, kind=None, timeout=TIMEOUT) -> dict:
        """Next text message as a dict. With kind, messages of other types are skipped."""
        async def go():
            while True:
                got, payload = await self._frame()
                if got != OP_TEXT:
                    continue
                message = json.loads(payload)
                if kind is None or message.get("type") == kind:
                    return message
        return await asyncio.wait_for(go(), timeout)

    async def close_code(self, timeout=TIMEOUT):
        """Read until a close frame arrives and return its code (None if it carries none or the peer just closes)."""
        async def go():
            while True:
                try:
                    opcode, payload = await self._frame()
                except (EOFError, ConnectionResetError):
                    return None
                if opcode == OP_CLOSE:
                    return struct.unpack("!H", payload[:2])[0] if len(payload) >= 2 else None
        return await asyncio.wait_for(go(), timeout)

    def close(self) -> None:
        self.writer.close()


async def connect_ws(port, **kwargs):
    """Handshake. Returns (status, WsConn or None)."""
    reader, writer = await asyncio.open_connection(HOST, port)
    writer.write(ws_request(port, **kwargs))
    await writer.drain()
    head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), TIMEOUT)
    status = int(head.split(b" ", 2)[1])
    if status != 101:
        writer.close()
        return status, None
    return status, WsConn(reader, writer)


class ServerTestBase(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.static_dir = tmp.name
        with open(os.path.join(self.static_dir, "index.html"), "w", encoding="utf-8") as handle:
            handle.write("<!doctype html><title>t</title><p>Live monitor test page</p>")

    async def start_server(self, **overrides) -> MonitorServer:
        kwargs = dict(
            static_dir=self.static_dir,
            hello=lambda: {"type": "hello", "interval_ms": 500},
            history=lambda: [],
            on_message=lambda message: None,
            health=lambda: {"ok": True, "clients": 0},
            port=0,
        )
        kwargs.update(overrides)
        server = MonitorServer(**kwargs)
        await server.start()
        self.addAsyncCleanup(server.stop)
        return server


# ------------------------------------------------------------------ pure pieces


class FrameCodecTest(unittest.TestCase):
    def test_accept_key_matches_rfc_example(self):
        self.assertEqual(accept_key("dGhlIHNhbXBsZSBub25jZQ=="), "s3pPLMBiTxaQ9kYGzzhZRbK+xOo=")

    def test_header_forms_for_125_126_65535_65536(self):
        for size, header_len, length_byte in ((125, 2, 125), (126, 4, 126), (65535, 4, 126), (65536, 10, 127)):
            with self.subTest(size=size):
                frame = encode_frame(OP_TEXT, b"x" * size)
                self.assertEqual(len(frame), header_len + size)
                self.assertEqual(frame[0], 0x81)  # FIN and text
                self.assertEqual(frame[1], length_byte)  # mask bit clear: server frames are unmasked
                if length_byte == 126:
                    declared = struct.unpack("!H", frame[2:4])[0]
                elif length_byte == 127:
                    declared = struct.unpack("!Q", frame[2:10])[0]
                else:
                    declared = length_byte
                self.assertEqual(declared, size)

    def test_unmask_reverses_client_masking(self):
        key = b"\x01\x02\x03\x04"
        for size in (0, 1, 3, 4, 5, 4096):
            with self.subTest(size=size):
                payload = os.urandom(size)
                masked = bytes(b ^ key[i % 4] for i, b in enumerate(payload))
                self.assertEqual(srv._unmask(masked, key), payload)

    def test_history_stream_matches_a_plain_join_at_chunk_boundaries(self):
        for count in (0, 1, 255, 256, 257, 600):
            for ascii_only in (True, False):
                with self.subTest(count=count, ascii_only=ascii_only):
                    samples = [json.dumps({"t": i, "name": "café"}, ensure_ascii=ascii_only)
                               for i in range(count)]
                    stream = srv._history_stream(samples)
                    segments = list(stream.segments)
                    expected = ('{"type":"history","samples":[' + ",".join(samples) + "]}").encode("utf-8")
                    self.assertEqual(b"".join(segments), expected)
                    self.assertEqual(stream.size, len(expected))
                    self.assertEqual(stream.header, srv._frame_head(OP_TEXT, len(expected)))
                    # No segment holds more than HISTORY_CHUNK samples (each sample starts with {"t").
                    self.assertLessEqual(max(segment.count(b'{"t"') for segment in segments), srv.HISTORY_CHUNK)
                    self.assertEqual(sum(segment.count(b'{"t"') for segment in segments), count)


# ------------------------------------------------------------------ HTTP


class HttpRoutesTest(ServerTestBase):
    async def test_page_is_served_with_security_headers(self):
        server = await self.start_server()
        data = await http_exchange(server.port, get(server.port, "/"))
        head = data.partition(b"\r\n\r\n")[0]
        self.assertTrue(head.startswith(b"HTTP/1.1 200 OK"), head[:60])
        for line in (b"Cache-Control: no-store", b"X-Content-Type-Options: nosniff", b"Connection: close"):
            self.assertIn(line, head)
        csp = [line for line in head.split(b"\r\n") if line.startswith(b"Content-Security-Policy: ")]
        self.assertEqual(len(csp), 1)
        self.assertIn(b"default-src 'none'", csp[0])
        self.assertIn(f"connect-src 'self' ws://127.0.0.1:{server.port} ws://localhost:{server.port}".encode(), csp[0])
        self.assertIn(b"frame-ancestors 'none'", csp[0])
        self.assertIn(b"Live monitor test page", body_of(data))

    async def test_index_html_route_and_query_is_ignored(self):
        server = await self.start_server()
        data = await http_exchange(server.port, get(server.port, "/index.html?x=1&y=2"))
        self.assertTrue(data.startswith(b"HTTP/1.1 200 OK"))

    async def test_healthz_returns_json_without_csp(self):
        server = await self.start_server(health=lambda: {"ok": True, "samples": 3, "clients": 0, "interval_ms": 500})
        data = await http_exchange(server.port, get(server.port, "/healthz"))
        head = data.partition(b"\r\n\r\n")[0]
        self.assertTrue(head.startswith(b"HTTP/1.1 200 OK"))
        self.assertIn(b"Content-Type: application/json", head)
        self.assertIn(b"Cache-Control: no-store", head)
        self.assertNotIn(b"Content-Security-Policy", head)
        self.assertEqual(json.loads(body_of(data)), {"ok": True, "samples": 3, "clients": 0, "interval_ms": 500})

    async def test_host_must_be_loopback_with_this_port(self):
        server = await self.start_server()
        port = server.port
        for host in (f"127.0.0.1:{port}", f"localhost:{port}", f"LOCALHOST:{port}"):
            with self.subTest(host=host):
                data = await http_exchange(port, get(port, "/healthz", host=host))
                self.assertTrue(data.startswith(b"HTTP/1.1 200 OK"), data[:40])
        for host in ("evil.example", f"example.com:{port}", f"127.0.0.1:{port + 1}", "127.0.0.1"):
            with self.subTest(host=host):
                data = await http_exchange(port, get(port, "/", host=host))
                self.assertTrue(data.startswith(b"HTTP/1.1 403"), data[:40])
        data = await http_exchange(port, b"GET / HTTP/1.1\r\n\r\n")
        self.assertTrue(data.startswith(b"HTTP/1.1 403"), data[:40])

    async def test_only_get_is_allowed(self):
        server = await self.start_server()
        for method in ("POST", "PUT", "DELETE", "HEAD"):
            with self.subTest(method=method):
                data = await http_exchange(server.port, get(server.port, "/", method=method))
                self.assertTrue(data.startswith(b"HTTP/1.1 405"), data[:40])
                self.assertIn(b"Allow: GET", data)

    async def test_other_paths_are_404(self):
        server = await self.start_server()
        for path in ("/nope", "/index.htm", "//index.html", "/%2e%2e/index.html", "/ws/", "/healthz/x"):
            with self.subTest(path=path):
                data = await http_exchange(server.port, get(server.port, path))
                self.assertTrue(data.startswith(b"HTTP/1.1 404"), data[:40])

    async def test_malformed_heads_get_400(self):
        server = await self.start_server()
        port = server.port
        cases = [
            b"GET /\r\n\r\n",
            b"GET  / HTTP/1.1\r\n\r\n",
            b"GET / HTTP/2\r\nHost: x\r\n\r\n",
            b"GET / HTTP/1.1\r\nBad Header\r\n\r\n",
            b"GET / HTTP/1.1\r\nHost: caf\xc3\xa9\r\n\r\n",
            b"GET / HTTP/1.1\r\nHost: 127.0.0.1:%d\r\nHost: 127.0.0.1:%d\r\n\r\n" % (port, port),
        ]
        for raw in cases:
            with self.subTest(raw=raw[:30]):
                data = await http_exchange(port, raw)
                self.assertTrue(data.startswith(b"HTTP/1.1 400"), data[:40])

    async def test_oversized_head_is_refused(self):
        server = await self.start_server()
        port = server.port
        raw = b"GET / HTTP/1.1\r\nHost: 127.0.0.1:%d\r\nX: " % port + b"a" * 9000 + b"\r\n\r\n"
        data = await http_exchange(port, raw)
        # The 400 may be lost to a reset because the unread tail is still in the socket.
        self.assertTrue(data == b"" or data.startswith(b"HTTP/1.1 400"), data[:40])

    async def test_slow_head_is_closed(self):
        server = await self.start_server()
        with mock.patch.object(srv, "HEAD_TIMEOUT_S", 0.3):
            reader, writer = await asyncio.open_connection(HOST, server.port)
            writer.write(b"GET / HT")
            await writer.drain()
            data = await asyncio.wait_for(reader.read(), 3)
            writer.close()
        self.assertEqual(data, b"")

    async def test_port_zero_picks_a_port_and_a_taken_port_raises(self):
        server = await self.start_server()
        self.assertNotEqual(server.port, 0)
        other = MonitorServer(static_dir=self.static_dir, hello=dict, history=list,
                              on_message=lambda message: None, health=dict, port=server.port)
        with self.assertRaises(OSError):
            await other.start()


# ------------------------------------------------------------------ POST /stop


class StopRouteTest(ServerTestBase):
    """POST /stop: only from the page of this monitor (its Origin), with no body, and only where stopping is wired
    (never on 0.0.0.0)."""

    async def test_post_with_the_page_origin_gives_202_and_calls_the_handler_once(self):
        calls = []
        server = await self.start_server(on_stop=lambda: calls.append("stop"))
        port = server.port
        for origin in (f"http://127.0.0.1:{port}", f"http://localhost:{port}"):
            with self.subTest(origin=origin):
                before = len(calls)
                data = await http_exchange(port, get(port, "/stop", method="POST", extra=[f"Origin: {origin}"]))
                head = data.partition(b"\r\n\r\n")[0]
                self.assertTrue(head.startswith(b"HTTP/1.1 202 Accepted"), head[:60])
                self.assertIn(b"Content-Type: application/json; charset=utf-8", head)
                for line in (b"Cache-Control: no-store", b"X-Content-Type-Options: nosniff", b"Connection: close"):
                    self.assertIn(line, head)
                self.assertEqual(body_of(data), b'{"ok":true}')
                self.assertEqual(len(calls), before + 1)

    async def test_content_length_zero_is_an_empty_body_and_still_stops(self):
        calls = []
        server = await self.start_server(on_stop=lambda: calls.append("stop"))
        port = server.port
        data = await http_exchange(port, get(port, "/stop", method="POST",
                                             extra=[f"Origin: http://127.0.0.1:{port}", "Content-Length: 0"]))
        self.assertTrue(data.startswith(b"HTTP/1.1 202 Accepted"), data[:40])
        self.assertEqual(calls, ["stop"])

    async def test_a_missing_or_other_origin_gets_403_and_no_stop(self):
        calls = []
        server = await self.start_server(on_stop=lambda: calls.append("stop"))
        port = server.port
        origins = (None, "", "http://example.com", f"http://127.0.0.1:{port + 1}", f"http://localhost:{port + 1}",
                   f"https://127.0.0.1:{port}", "null", f"http://127.0.0.1.evil.example:{port}", "http://127.0.0.1")
        for origin in origins:
            with self.subTest(origin=origin):
                extra = [] if origin is None else [f"Origin: {origin}"]
                data = await http_exchange(port, get(port, "/stop", method="POST", extra=extra))
                self.assertTrue(data.startswith(b"HTTP/1.1 403"), data[:40])
        self.assertEqual(calls, [])

    async def test_a_wrong_host_is_refused_first_even_for_a_get_or_a_good_origin(self):
        calls = []
        server = await self.start_server(on_stop=lambda: calls.append("stop"))
        port = server.port
        origin = f"Origin: http://127.0.0.1:{port}"
        cases = {
            "wrong host, right origin": get(port, "/stop", host="evil.example", method="POST", extra=[origin]),
            "wrong host, GET": get(port, "/stop", host="evil.example", method="GET"),
            "wrong host, no origin": get(port, "/stop", host="evil.example", method="POST"),
            "host with another port": get(port, "/stop", host=f"127.0.0.1:{port + 1}", method="POST", extra=[origin]),
            "host without port": get(port, "/stop", host="127.0.0.1", method="POST", extra=[origin]),
        }
        for name, raw in cases.items():
            with self.subTest(case=name):
                data = await http_exchange(port, raw)
                self.assertTrue(data.startswith(b"HTTP/1.1 403"), data[:40])
        self.assertEqual(calls, [])

    async def test_get_and_other_methods_on_stop_are_405_and_name_post(self):
        calls = []
        server = await self.start_server(on_stop=lambda: calls.append("stop"))
        port = server.port
        for method in ("GET", "PUT", "DELETE", "HEAD"):
            with self.subTest(method=method):
                data = await http_exchange(port, get(port, "/stop", method=method,
                                                     extra=[f"Origin: http://127.0.0.1:{port}"]))
                self.assertTrue(data.startswith(b"HTTP/1.1 405"), data[:40])
                self.assertIn(b"Allow: POST", data)
                self.assertNotIn(b"Allow: GET", data)
        self.assertEqual(calls, [])

    async def test_the_other_paths_still_allow_only_get(self):
        calls = []
        server = await self.start_server(on_stop=lambda: calls.append("stop"))
        port = server.port
        for path in ("/", "/healthz", "/ws", "/stop/", "/vendor/gridstack/gridstack.min.css"):
            with self.subTest(path=path):
                data = await http_exchange(port, get(port, path, method="POST",
                                                     extra=[f"Origin: http://127.0.0.1:{port}"]))
                self.assertTrue(data.startswith(b"HTTP/1.1 405"), data[:40])
                self.assertIn(b"Allow: GET", data)
                self.assertNotIn(b"Allow: POST", data)
        self.assertEqual(calls, [])

    async def test_a_body_is_refused_with_400_and_never_stops(self):
        calls = []
        server = await self.start_server(on_stop=lambda: calls.append("stop"))
        port = server.port
        origin = f"Origin: http://127.0.0.1:{port}"
        cases = {
            "Content-Length 5 with its body": get(port, "/stop", method="POST", extra=[origin, "Content-Length: 5"])
                                              + b"hello",
            "Content-Length 5 and no body": get(port, "/stop", method="POST", extra=[origin, "Content-Length: 5"]),
            "Content-Length 0 with bytes after it": get(port, "/stop", method="POST",
                                                       extra=[origin, "Content-Length: 0"]) + b"x",
            "bytes after a head with no length": get(port, "/stop", method="POST", extra=[origin]) + b"hello",
            "Transfer-Encoding chunked with a body": get(port, "/stop", method="POST",
                                                         extra=[origin, "Transfer-Encoding: chunked"]) + b"0\r\n\r\n",
            "Transfer-Encoding and no body": get(port, "/stop", method="POST",
                                                 extra=[origin, "Transfer-Encoding: chunked"]),
        }
        for name, raw in cases.items():
            with self.subTest(case=name):
                data = await http_exchange(port, raw)
                self.assertTrue(data.startswith(b"HTTP/1.1 400"), data[:40])
        self.assertEqual(calls, [])

    async def test_a_server_on_all_interfaces_never_stops_even_with_a_handler(self):
        calls = []
        server = MonitorServer(
            static_dir=self.static_dir,
            hello=lambda: {"type": "hello", "interval_ms": 500},
            history=lambda: [],
            on_message=lambda message: None,
            health=lambda: {"ok": True, "clients": 0},
            port=0,
            bind="0.0.0.0",
            on_stop=lambda: calls.append("stop"),
        )
        self.assertIsNone(server._on_stop)  # the guard in __init__ drops the handler
        # the guard acts in __init__, so bind can go back to loopback here: the test then opens no port to the network
        server._bind = HOST
        await server.start()
        self.addAsyncCleanup(server.stop)
        port = server.port
        data = await http_exchange(port, get(port, "/stop", method="POST", extra=[f"Origin: http://127.0.0.1:{port}"]))
        self.assertTrue(data.startswith(b"HTTP/1.1 403"), data[:40])
        self.assertEqual(calls, [])

    async def test_without_a_handler_a_good_request_is_403(self):
        server = await self.start_server()  # no on_stop: stopping is not wired up
        port = server.port
        data = await http_exchange(port, get(port, "/stop", method="POST", extra=[f"Origin: http://127.0.0.1:{port}"]))
        self.assertTrue(data.startswith(b"HTTP/1.1 403"), data[:40])
        self.assertNotIn(b"Allow:", data)

    async def test_a_failing_handler_is_logged_and_the_answer_is_still_202(self):
        def boom():
            raise RuntimeError("stop failed")

        server = await self.start_server(on_stop=boom)
        port = server.port
        with self.assertLogs("live_resource_monitor.server", level="ERROR") as logs:
            data = await http_exchange(port, get(port, "/stop", method="POST",
                                                 extra=[f"Origin: http://127.0.0.1:{port}"]))
        self.assertTrue(data.startswith(b"HTTP/1.1 202 Accepted"), data[:40])
        self.assertEqual(len(logs.records), 1)
        healthz = await http_exchange(port, get(port, "/healthz"))
        self.assertTrue(healthz.startswith(b"HTTP/1.1 200 OK"), healthz[:40])


# ------------------------------------------------------------------ vendored library files

VENDOR_STATIC = os.path.join(os.path.dirname(srv.__file__), "static")
VENDOR_ROUTES = {
    "/vendor/gridstack/gridstack-all.js": "text/javascript; charset=utf-8",
    "/vendor/gridstack/gridstack.min.css": "text/css; charset=utf-8",
}


class VendorRoutesTest(ServerTestBase):
    async def start_with_vendor_files(self) -> MonitorServer:
        return await self.start_server(static_dir=VENDOR_STATIC)

    async def test_the_two_library_files_are_served_unchanged(self):
        server = await self.start_with_vendor_files()
        for path, content_type in VENDOR_ROUTES.items():
            with self.subTest(path=path):
                data = await http_exchange(server.port, get(server.port, path))
                head = data.partition(b"\r\n\r\n")[0]
                self.assertTrue(head.startswith(b"HTTP/1.1 200 OK"), head[:60])
                self.assertIn(f"Content-Type: {content_type}".encode("ascii"), head)
                for line in (b"Cache-Control: no-store", b"X-Content-Type-Options: nosniff", b"Connection: close"):
                    self.assertIn(line, head)
                self.assertNotIn(b"Content-Security-Policy", head)
                with open(os.path.join(VENDOR_STATIC, *path.lstrip("/").split("/")), "rb") as handle:
                    self.assertEqual(body_of(data), handle.read())

    async def test_every_other_vendor_path_is_404(self):
        server = await self.start_with_vendor_files()
        paths = (
            "/vendor/gridstack/LICENSE",
            "/vendor/gridstack/gridstack-all.js.map",
            "/vendor/gridstack/gridstack.css",
            "/vendor/gridstack/",
            "/vendor/",
            "/vendor",
            "/vendor/gridstack/../gridstack/gridstack-all.js",
            "/vendor/gridstack/%2e%2e/gridstack/gridstack-all.js",
            "/vendor/gridstack/..%2fgridstack-all.js",
            "//vendor/gridstack/gridstack-all.js",
            "/vendor/gridstack/gridstack-all.js/",
        )
        for path in paths:
            with self.subTest(path=path):
                data = await http_exchange(server.port, get(server.port, path))
                self.assertTrue(data.startswith(b"HTTP/1.1 404"), data[:40])

    async def test_the_host_check_applies_to_the_vendor_files(self):
        server = await self.start_with_vendor_files()
        port = server.port
        for host in ("evil.example", f"example.com:{port}", f"127.0.0.1:{port + 1}", "127.0.0.1"):
            with self.subTest(host=host):
                data = await http_exchange(port, get(port, "/vendor/gridstack/gridstack-all.js", host=host))
                self.assertTrue(data.startswith(b"HTTP/1.1 403"), data[:40])

    async def test_only_get_is_allowed_for_the_vendor_files(self):
        server = await self.start_with_vendor_files()
        data = await http_exchange(server.port, get(server.port, "/vendor/gridstack/gridstack.min.css", method="POST"))
        self.assertTrue(data.startswith(b"HTTP/1.1 405"), data[:40])
        self.assertIn(b"Allow: GET", data)

    async def test_a_missing_vendor_file_is_404(self):
        server = await self.start_server()  # the temporary folder has no vendor files
        data = await http_exchange(server.port, get(server.port, "/vendor/gridstack/gridstack-all.js"))
        self.assertTrue(data.startswith(b"HTTP/1.1 404"), data[:40])

    async def test_the_csp_allows_only_the_own_scripts_and_styles(self):
        server = await self.start_with_vendor_files()
        data = await http_exchange(server.port, get(server.port, "/"))
        head = data.partition(b"\r\n\r\n")[0]
        csp = [line for line in head.split(b"\r\n") if line.startswith(b"Content-Security-Policy: ")]
        self.assertEqual(len(csp), 1)
        self.assertIn(b"default-src 'none'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; "
                      b"img-src data:", csp[0])


# ------------------------------------------------------------------ handshake


class HandshakeTest(ServerTestBase):
    async def test_good_origins_upgrade(self):
        server = await self.start_server()
        port = server.port
        for origin in (f"http://127.0.0.1:{port}", f"http://localhost:{port}"):
            with self.subTest(origin=origin):
                status, ws = await connect_ws(port, origin=origin)
                self.assertEqual(status, 101)
                ws.close()

    async def test_bad_origins_get_403(self):
        server = await self.start_server()
        port = server.port
        for origin in ("http://evil.example", f"https://127.0.0.1:{port}", f"http://127.0.0.1:{port + 1}",
                       "null", f"http://127.0.0.1.evil.example:{port}"):
            with self.subTest(origin=origin):
                status, _ = await connect_ws(port, origin=origin)
                self.assertEqual(status, 403)
        status, _ = await connect_ws(port, omit=("Origin",))
        self.assertEqual(status, 403)

    async def test_bad_upgrade_headers_get_400(self):
        server = await self.start_server()
        port = server.port
        cases = {
            "no Upgrade": dict(omit=("Upgrade",)),
            "Upgrade not websocket": dict(upgrade="h2c"),
            "Connection without upgrade": dict(connection="keep-alive"),
            "version 12": dict(version="12"),
            "key 15 bytes": dict(key=base64.b64encode(b"\x00" * 15).decode("ascii")),
            "key not base64": dict(key="!!not base64!!"),
            "no key": dict(omit=("Sec-WebSocket-Key",)),
        }
        for name, kwargs in cases.items():
            with self.subTest(case=name):
                status, _ = await connect_ws(port, **kwargs)
                self.assertEqual(status, 400)

    async def test_bad_host_on_websocket_gets_403(self):
        server = await self.start_server()
        status, _ = await connect_ws(server.port, host="evil.example")
        self.assertEqual(status, 403)

    async def test_plain_get_on_ws_is_400(self):
        server = await self.start_server()
        port = server.port
        data = await http_exchange(port, get(port, "/ws", extra=[f"Origin: http://127.0.0.1:{port}"]))
        self.assertTrue(data.startswith(b"HTTP/1.1 400"), data[:40])


# ------------------------------------------------------------------ WebSocket session


class SessionTest(ServerTestBase):
    async def test_hello_then_history_then_samples(self):
        history = [json.dumps({"t": 1}), json.dumps({"t": 2})]
        server = await self.start_server(history=lambda: list(history),
                                         hello=lambda: {"type": "hello", "interval_ms": 500})
        status, ws = await connect_ws(server.port)
        self.assertEqual(status, 101)
        self.assertEqual(await ws.next_json(), {"type": "hello", "interval_ms": 500})
        self.assertEqual(await ws.next_json(), {"type": "history", "samples": [{"t": 1}, {"t": 2}]})
        self.assertEqual(server.client_count, 1)
        server.broadcast(json.dumps({"type": "sample", "t": 3}))
        self.assertEqual(await ws.next_json(), {"type": "sample", "t": 3})
        ws.close()

    async def test_message_lengths_round_trip(self):
        server = await self.start_server()
        status, ws = await connect_ws(server.port)
        await ws.next_json("hello")
        await ws.next_json("history")
        for size in (0, 125, 126, 65535, 65536):
            with self.subTest(size=size):
                server.broadcast("y" * size)
                self.assertEqual(len(await ws.next_frame(OP_TEXT)), size)
        ws.close()

    async def test_text_messages_get_error_replies_and_keep_the_connection(self):
        seen = []

        def on_message(message):
            seen.append(message)
            if "bad" in message:
                raise ValueError("bad value")
            if "boom" in message:
                raise RuntimeError("internal detail")
            if "reply" in message:
                return {"type": "ack", "n": 1}
            return None

        server = await self.start_server(on_message=on_message)
        status, ws = await connect_ws(server.port)
        await ws.next_json("hello")
        await ws.next_json("history")
        with self.assertLogs("live_resource_monitor.server", level="ERROR"):
            ws.send(OP_TEXT, b"{nope")
            self.assertEqual(await ws.next_json("error"), {"type": "error", "message": "invalid JSON"})
            ws.send(OP_TEXT, b"[1, 2]")
            self.assertEqual(await ws.next_json("error"),
                             {"type": "error", "message": "message must be a JSON object"})
            ws.send(OP_TEXT, b'{"a": NaN}')
            self.assertEqual(await ws.next_json("error"), {"type": "error", "message": "invalid JSON"})
            ws.send(OP_TEXT, json.dumps({"bad": 1}).encode("utf-8"))
            self.assertEqual(await ws.next_json("error"), {"type": "error", "message": "bad value"})
            ws.send(OP_TEXT, json.dumps({"boom": 1}).encode("utf-8"))
            self.assertEqual(await ws.next_json("error"), {"type": "error", "message": "internal error"})
        ws.send(OP_TEXT, json.dumps({"reply": 1}).encode("utf-8"))
        self.assertEqual(await ws.next_json("ack"), {"type": "ack", "n": 1})
        ws.send(OP_TEXT, b"x" * 4096)  # exactly the limit: accepted, then refused as JSON
        self.assertEqual(await ws.next_json("error"), {"type": "error", "message": "invalid JSON"})
        ws.send(OP_PING, b"still here")
        self.assertEqual(await ws.next_frame(OP_PONG), b"still here")
        self.assertEqual(len(seen), 3)
        ws.close()

    async def test_ping_gets_pong_with_same_payload_and_pong_is_ignored(self):
        server = await self.start_server()
        status, ws = await connect_ws(server.port)
        await ws.next_json("hello")
        await ws.next_json("history")
        ws.send(OP_PONG, b"unsolicited")
        ws.send(OP_PING, b"p" * 125)
        self.assertEqual(await ws.next_frame(OP_PONG), b"p" * 125)
        ws.close()

    async def test_close_is_echoed_with_its_code(self):
        server = await self.start_server()
        status, ws = await connect_ws(server.port)
        await ws.next_json("hello")
        ws.send(OP_CLOSE, struct.pack("!H", 1000) + b"bye")
        self.assertEqual(await ws.close_code(), 1000)
        ws.close()

    async def test_close_without_code_is_echoed_without_code(self):
        server = await self.start_server()
        status, ws = await connect_ws(server.port)
        await ws.next_json("hello")
        ws.send(OP_CLOSE, b"")
        self.assertIsNone(await ws.close_code())
        ws.close()

    async def test_protocol_violations_close_with_the_right_code(self):
        server = await self.start_server()
        cases = [
            ("unmasked text", client_frame(OP_TEXT, b"{}", masked=False), 1002),
            ("RSV1 set", client_frame(OP_TEXT, b"{}", rsv=0x4), 1002),
            ("fragmented text", client_frame(OP_TEXT, b"{}", fin=False), 1002),
            ("continuation frame", client_frame(0x0, b"{}"), 1002),
            ("reserved opcode", client_frame(0x3, b"{}"), 1002),
            ("binary frame", client_frame(OP_BINARY, b"\x00\x01"), 1003),
            ("ping over 125 bytes", client_frame(OP_PING, b"x" * 126), 1002),
            ("close with one byte", client_frame(OP_CLOSE, b"x"), 1002),
            ("declared length 4097", client_frame(OP_TEXT, b"", declared=4097), 1009),
            ("invalid UTF-8 text", client_frame(OP_TEXT, b"\xff\xfe"), 1007),
            ("64-bit length with top bit", bytes([0x81, 0x80 | 127]) + struct.pack("!Q", 1 << 63) + b"\x00" * 4,
             1002),
        ]
        for name, raw, expected in cases:
            with self.subTest(case=name):
                status, ws = await connect_ws(server.port)
                self.assertEqual(status, 101)
                ws.write(raw)
                self.assertEqual(await ws.close_code(), expected)
                ws.close()

    async def test_history_arrives_intact_at_chunk_boundaries(self):
        current = []
        server = await self.start_server(history=lambda: list(current))
        for count in (0, 1, 255, 256, 257, 600):
            with self.subTest(count=count):
                current[:] = [json.dumps({"t": i, "name": "café"}, ensure_ascii=bool(count % 2))
                              for i in range(count)]
                status, ws = await connect_ws(server.port)
                await ws.next_json("hello")
                message = await ws.next_json("history")
                self.assertEqual(message["samples"], [json.loads(text) for text in current])
                ws.close()

    async def test_full_hour_history_arrives_intact(self):
        samples = [json.dumps({"t": i, "pad": "x" * 1200}) for i in range(14400)]
        server = await self.start_server(history=lambda: samples)
        status, ws = await connect_ws(server.port)
        await ws.next_json("hello")
        message = await ws.next_json("history", timeout=20)
        self.assertEqual(len(message["samples"]), 14400)
        self.assertEqual(message["samples"][-1]["t"], 14399)
        ws.close()

    async def test_stop_closes_connected_clients_with_1001(self):
        server = await self.start_server()
        status, ws = await connect_ws(server.port)
        await ws.next_json("hello")
        started = time.monotonic()
        await server.stop()
        self.assertLess(time.monotonic() - started, 3.0)
        self.assertEqual(await ws.close_code(), 1001)
        self.assertEqual(server.client_count, 0)
        ws.close()


class ClientQueueTest(unittest.IsolatedAsyncioTestCase):
    """Per-client queues with transports that never read: the broadcast path must not block."""

    @staticmethod
    def make_server() -> MonitorServer:
        return MonitorServer(static_dir=".", hello=dict, history=list,
                             on_message=lambda message: None, health=dict)

    async def test_stuck_client_is_dropped_after_send_timeout_others_keep_receiving(self):
        server = self.make_server()
        slow = srv._Client(StuckWriter())
        fast = srv._Client(ReadingWriter())
        for client in (slow, fast):
            server._clients.add(client)
            client.task = asyncio.create_task(server._sender(client))
        self.addCleanup(fast.task.cancel)
        with mock.patch.object(srv, "SEND_TIMEOUT_S", 0.2):
            started = time.monotonic()
            server.broadcast("a")
            self.assertLess(time.monotonic() - started, 0.1)
            await asyncio.sleep(0.6)
            self.assertTrue(slow.closed)
            self.assertTrue(slow.writer.aborted)
            self.assertFalse(fast.closed)
            self.assertEqual(server.client_count, 1)
            server.broadcast("b")
            await asyncio.sleep(0.05)
        self.assertEqual(fast.writer.writes[-1], b"b")

    async def test_full_queue_drops_only_that_client(self):
        server = self.make_server()
        stuck = srv._Client(StuckWriter())
        server._clients.add(stuck)  # no sender task: the queue just fills
        for _ in range(srv.CLIENT_QUEUE_MAX):
            server.broadcast("m")
        self.assertFalse(stuck.closed)
        server.broadcast("overflow")
        self.assertTrue(stuck.closed)
        self.assertTrue(stuck.writer.aborted)
        self.assertEqual(server.client_count, 0)

    async def test_two_full_hour_streams_hold_about_one_chunk_extra_each(self):
        server = self.make_server()
        samples = [json.dumps({"t": i, "pad": "x" * 1200}) for i in range(14400)]
        writers = [DiscardingWriter(), DiscardingWriter()]
        streams = [srv._history_stream(samples), srv._history_stream(samples)]
        tracemalloc.start()
        try:
            await asyncio.gather(*(server._send_stream(srv._Client(writer), stream)
                                   for writer, stream in zip(writers, streams, strict=True)))
            _, peak = tracemalloc.get_traced_memory()
        finally:
            tracemalloc.stop()
        for writer, stream in zip(writers, streams, strict=True):
            self.assertEqual(writer.count, len(stream.header) + stream.size)
        # A whole-history copy would be about 19 MB per client; one chunk is about 0.3 MB.
        self.assertLess(peak, 4 * 1024 * 1024, peak)

    async def test_close_during_a_partial_history_aborts_without_a_close_frame(self):
        server = self.make_server()
        writer = StuckWriter()
        client = srv._Client(writer)
        server._clients.add(client)
        client.task = asyncio.create_task(server._sender(client))
        client.queue.put_nowait(srv._history_stream([json.dumps({"t": i}) for i in range(1000)]))
        await asyncio.sleep(0.05)  # the sender is stuck inside the stream: its drain never returns
        self.assertTrue(client.partial)
        server._finish(client, 1000)
        self.assertTrue(client.closed)
        self.assertTrue(writer.aborted)
        self.assertFalse(any(b"\x88\x02\x03\xe8" in part for part in writer.writes))


class StuckWriter:
    """Stands in for a StreamWriter whose peer never reads: drain() never returns."""

    def __init__(self) -> None:
        self.writes = []
        self.aborted = False
        self.transport = self

    def write(self, data) -> None:
        self.writes.append(data)

    async def drain(self) -> None:
        await asyncio.Event().wait()

    def abort(self) -> None:
        self.aborted = True

    def close(self) -> None:
        pass


class ReadingWriter(StuckWriter):
    async def drain(self) -> None:
        return None


# ------------------------------------------------------------------ app side


class FakeCpu:
    def __init__(self, fail=None) -> None:
        self.fail = fail
        self.closed = False

    def info(self) -> dict:
        return {"name": "Fake CPU", "logical": 8, "base_mhz": 3000}

    def sample(self) -> dict:
        if self.fail is not None:
            raise self.fail
        return {"total": 12.5, "cores": [1.0] * 8, "dpc_pct": 0.5, "irq_pct": 0.1, "freq_mhz": 4000,
                "ram_used_gb": 8.0, "ram_total_gb": 16.0, "ram_pct": 50.0}

    def close(self) -> None:
        self.closed = True


class FakeGpu:
    """Reads run on the worker thread. plan_*() queues one-shot misbehaviour for the next reads.

    util_pct is the read count, so a reading reused from an earlier read shows the same value.
    """

    def __init__(self) -> None:
        self.closed = False
        self.reads = 0
        self._plan = collections.deque()

    def plan_sleep(self, seconds: float) -> None:
        self._plan.append(("sleep", seconds))

    def plan_hang(self, release: threading.Event) -> None:
        self._plan.append(("hang", release))

    def plan_raise(self, exc: BaseException) -> None:
        self._plan.append(("raise", exc))

    def info(self) -> dict:
        return {"name": "Fake GPU", "driver": "1.0"}

    def sample(self) -> dict:
        self.reads += 1
        if self._plan:
            kind, arg = self._plan.popleft()
            if kind == "sleep":
                time.sleep(arg)
            elif kind == "hang":
                arg.wait(10)  # bounded, so a broken test cannot hang forever
            else:
                raise arg
        return {"util_pct": self.reads, "mem_util_pct": 10, "vram_used_mb": 2000, "vram_total_mb": 8000,
                "temp_c": float("nan"), "power_w": 120.0, "power_limit_w": 200.0, "clock_mhz": 1800,
                "mem_clock_mhz": 7000, "pstate": 2, "throttle_raw": 0, "throttle": []}

    def close(self) -> None:
        self.closed = True


class DiscardingWriter:
    """A writer that accepts everything at once and keeps only a count."""

    def __init__(self) -> None:
        self.count = 0
        self.transport = self

    def write(self, data) -> None:
        self.count += len(data)

    async def drain(self) -> None:
        return None

    def abort(self) -> None:
        pass


class FakeNet:
    def __init__(self) -> None:
        self.game = None
        self.started = False
        self.closed = False

    def start(self) -> None:
        self.started = True

    def close(self) -> None:
        self.closed = True

    def info(self) -> dict:
        return {"adapter": "Fake adapter", "gateway": "192.168.1.1", "link_mbps": 1000.0,
                "targets": {"router": "192.168.1.1", "cloudflare": "1.1.1.1", "google": "8.8.8.8",
                            "game": self.game}}

    def sample(self) -> dict:
        return {"targets": {"router": None, "cloudflare": None, "google": None, "game": None},
                "down_mbps": 0.5, "up_mbps": 0.1, "wifi": None}

    def set_game_server(self, ip) -> None:
        self.game = None if ip is None else validate_game_server(ip)


class AppTest(unittest.IsolatedAsyncioTestCase):
    async def start_app(self, *, cpu=None, gpu=None, net=None, interval_ms=250) -> MonitorApp:
        app = MonitorApp(port=0, interval_ms=interval_ms,
                         cpu=FakeCpu() if cpu is None else cpu,
                         gpu=FakeGpu() if gpu is None else gpu,
                         net=FakeNet() if net is None else net)
        await app.start()
        self.addAsyncCleanup(app.stop)
        return app

    async def test_stream_has_samples_diagnosis_and_nan_as_null(self):
        app = await self.start_app()
        status, ws = await connect_ws(app.port)
        self.assertEqual(status, 101)
        hello = await ws.next_json("hello")
        self.assertEqual(hello["interval_ms"], 250)
        self.assertEqual(hello["cpu"]["name"], "Fake CPU")
        self.assertEqual(hello["net"]["targets"]["router"], "192.168.1.1")
        await ws.next_json("history")
        message = await ws.next_json("sample")
        self.assertEqual(set(message["sample"]), {"t", "cpu", "gpu", "net"})
        self.assertIsInstance(message["sample"]["t"], int)
        self.assertIsNone(message["sample"]["gpu"]["temp_c"])
        self.assertIsInstance(message["diagnosis"], list)
        ws.close()

    async def test_set_interval_is_validated_and_broadcast(self):
        app = await self.start_app()
        status, ws = await connect_ws(app.port)
        await ws.next_json("hello")
        await ws.next_json("history")
        ws.send(OP_TEXT, json.dumps({"type": "set_interval", "interval_ms": 300}).encode("utf-8"))
        self.assertEqual(await ws.next_json("config"), {"type": "config", "interval_ms": 300, "game_server": None})
        self.assertEqual(app.interval_ms, 300)
        for bad in (100, 1001, True, 500.0, "500", None):
            with self.subTest(bad=bad):
                ws.send(OP_TEXT, json.dumps({"type": "set_interval", "interval_ms": bad}).encode("utf-8"))
                reply = await ws.next_json("error")
                self.assertIn("interval", reply["message"])
        self.assertEqual(app.interval_ms, 300)
        ws.close()

    async def test_set_game_server_is_validated_and_broadcast(self):
        app = await self.start_app()
        status, ws = await connect_ws(app.port)
        await ws.next_json("hello")
        await ws.next_json("history")
        ws.send(OP_TEXT, json.dumps({"type": "set_game_server", "ip": "1.2.3.4"}).encode("utf-8"))
        self.assertEqual(await ws.next_json("config"), {"type": "config", "interval_ms": 250, "game_server": "1.2.3.4"})
        self.assertEqual(app.net.game, "1.2.3.4")
        for bad in ({"ip": "127.0.0.1"}, {"ip": "1.2.3"}, {"ip": 5}, {"ip": "example.com"}):
            with self.subTest(bad=bad):
                ws.send(OP_TEXT, json.dumps({"type": "set_game_server", **bad}).encode("utf-8"))
                self.assertEqual((await ws.next_json("error"))["type"], "error")
        self.assertEqual(app.net.game, "1.2.3.4")
        ws.send(OP_TEXT, json.dumps({"type": "set_game_server", "ip": ""}).encode("utf-8"))
        self.assertEqual(await ws.next_json("config"), {"type": "config", "interval_ms": 250, "game_server": None})
        ws.send(OP_TEXT, json.dumps({"type": "set_game_server", "ip": None}).encode("utf-8"))
        self.assertEqual(await ws.next_json("config"), {"type": "config", "interval_ms": 250, "game_server": None})
        ws.close()

    async def test_unknown_message_types_are_errors(self):
        app = await self.start_app()
        status, ws = await connect_ws(app.port)
        await ws.next_json("hello")
        await ws.next_json("history")
        ws.send(OP_TEXT, json.dumps({"type": "nope"}).encode("utf-8"))
        self.assertEqual(await ws.next_json("error"), {"type": "error", "message": "unknown message type"})
        ws.send(OP_TEXT, b"[1, 2]")
        self.assertEqual((await ws.next_json("error"))["message"], "message must be a JSON object")
        ws.close()

    async def test_healthz_through_the_app(self):
        app = await self.start_app()
        data = await http_exchange(app.port, get(app.port, "/healthz"))
        self.assertTrue(data.startswith(b"HTTP/1.1 200 OK"))
        body = json.loads(body_of(data))
        self.assertEqual(body["ok"], True)
        self.assertEqual(body["clients"], 0)
        self.assertEqual(body["interval_ms"], 250)
        self.assertGreaterEqual(body["samples"], 0)

    async def test_collector_failure_is_null_and_logged_once_per_error_type(self):
        cpu = FakeCpu(fail=RuntimeError("boom"))
        with self.assertLogs("live_resource_monitor.app", level="WARNING") as logs:
            app = await self.start_app(cpu=cpu)
            await asyncio.sleep(0.8)  # several ticks with the same error type
            cpu.fail = KeyError("other")  # a new type is logged again
            await asyncio.sleep(0.5)
        self.assertEqual(len(logs.records), 2)
        status, ws = await connect_ws(app.port)
        await ws.next_json("hello")
        await ws.next_json("history")
        message = await ws.next_json("sample")
        self.assertIsNone(message["sample"]["cpu"])
        self.assertIsNotNone(message["sample"]["gpu"])
        ws.close()

    async def test_interval_change_takes_effect_at_once(self):
        app = await self.start_app(interval_ms=1000)
        status, ws = await connect_ws(app.port)
        await ws.next_json("hello")
        await ws.next_json("history")
        while len(app.history) < 2:  # the second tick is the last one, one second after the first
            await asyncio.sleep(0.02)
        ws.send(OP_TEXT, json.dumps({"type": "set_interval", "interval_ms": 250}).encode("utf-8"))
        await ws.next_json("config")
        started = time.monotonic()
        await ws.next_json("sample")
        # Rescheduled from the last tick: about 0.25 s after it. The old 1 s sleep would take about 1 s.
        self.assertLess(time.monotonic() - started, 0.7)
        ws.close()

    async def test_port_in_use_cleans_up_and_stop_is_safe_twice(self):
        first = await self.start_app()
        cpu, net = FakeCpu(), FakeNet()
        second = MonitorApp(port=first.port, cpu=cpu, gpu=FakeGpu(), net=net)
        with self.assertRaises(OSError):
            await second.start()
        self.assertTrue(net.started)
        self.assertTrue(cpu.closed)
        self.assertTrue(net.closed)
        await second.stop()
        await second.stop()
        started = time.monotonic()
        await first.stop()
        self.assertLess(time.monotonic() - started, 5.0)
        self.assertTrue(first.cpu.closed)
        self.assertTrue(first.net.closed)
        self.assertTrue(first.gpu.closed)
        await first.stop()

    async def connect_with_history(self, app) -> WsConn:
        status, ws = await connect_ws(app.port)
        self.assertEqual(status, 101)
        await ws.next_json("hello")
        await ws.next_json("history")
        return ws

    async def test_gpu_stall_keeps_the_stream_on_time_and_reuses_the_last_reading(self):
        gpu = FakeGpu()
        app = await self.start_app(gpu=gpu, interval_ms=250)
        ws = await self.connect_with_history(app)
        await ws.next_json("sample")  # a good reading exists before the stall
        gpu.plan_sleep(0.45)
        arrivals, utils = [], []
        for _ in range(9):  # about 2.2 s at 250 ms
            message = await ws.next_json("sample")
            arrivals.append(time.monotonic())
            reading = message["sample"]["gpu"]
            self.assertIsNotNone(reading)
            utils.append(reading["util_pct"])
        ws.close()
        gaps = [later - earlier for earlier, later in itertools.pairwise(arrivals)]
        self.assertLess(max(gaps), 0.6, gaps)
        # The ticks that wait for the stalled read reuse the last good reading (same read count).
        self.assertTrue(any(a == b for a, b in itertools.pairwise(utils)), utils)

    async def test_gpu_hang_keeps_the_stream_flowing_and_goes_null_after_about_two_seconds(self):
        gpu = FakeGpu()
        app = await self.start_app(gpu=gpu, interval_ms=250)
        ws = await self.connect_with_history(app)
        await ws.next_json("sample")
        release = threading.Event()
        self.addCleanup(release.set)
        gpu.plan_hang(release)
        planned = time.monotonic()
        arrivals, readings = [], []
        while time.monotonic() - planned < 3.5:
            message = await ws.next_json("sample")
            arrivals.append(time.monotonic())
            readings.append(message["sample"]["gpu"])
        release.set()
        ws.close()
        gaps = [later - earlier for earlier, later in itertools.pairwise(arrivals)]
        self.assertLess(max(gaps), 0.6, gaps)
        self.assertIn(None, readings)
        first_null = readings.index(None)
        self.assertTrue(1.5 <= arrivals[first_null] - planned <= 3.0, arrivals[first_null] - planned)
        self.assertTrue(all(reading is not None for reading in readings[:first_null]))
        self.assertTrue(all(reading is None for reading in readings[first_null:]))

    async def test_a_failing_gpu_read_is_null_not_an_older_reading(self):
        gpu = FakeGpu()
        with self.assertLogs("live_resource_monitor.app", level="WARNING") as logs:
            app = await self.start_app(gpu=gpu, interval_ms=250)
            ws = await self.connect_with_history(app)
            await ws.next_json("sample")  # a good reading, well under 2 s old
            gpu.plan_raise(RuntimeError("nvml boom"))
            readings = []
            for _ in range(6):
                readings.append((await ws.next_json("sample"))["sample"]["gpu"])
            ws.close()
        self.assertIn(None, readings)
        first_null = readings.index(None)
        self.assertTrue(all(reading is not None for reading in readings[:first_null]))
        self.assertTrue(any(reading is not None for reading in readings[first_null + 1:]))
        self.assertEqual(len(logs.records), 1)

    async def test_stop_returns_while_a_gpu_read_hangs_and_leaves_the_collector_open(self):
        gpu = FakeGpu()
        app = await self.start_app(gpu=gpu, interval_ms=250)
        release = threading.Event()
        self.addCleanup(release.set)
        gpu.plan_hang(release)
        await asyncio.sleep(0.4)  # the hung read is in flight by now
        self.assertGreaterEqual(gpu.reads, 1)
        started = time.monotonic()
        with self.assertLogs("live_resource_monitor.app", level="WARNING"):
            await app.stop()
        self.assertLess(time.monotonic() - started, 3.0)
        self.assertFalse(gpu.closed)
        release.set()


class StopFromPageAppTest(unittest.IsolatedAsyncioTestCase):
    """hello says whether the page may offer Stop; a demo on 0.0.0.0 can never be stopped from the page."""

    async def start_app(self, **kwargs) -> MonitorApp:
        app = MonitorApp(port=0, cpu=FakeCpu(), gpu=FakeGpu(), net=FakeNet(), **kwargs)
        await app.start()
        self.addAsyncCleanup(app.stop)
        return app

    async def hello_of(self, app) -> dict:
        status, ws = await connect_ws(app.port)
        self.assertEqual(status, 101)
        hello = await ws.next_json("hello")
        ws.close()
        return hello

    async def test_hello_can_stop_on_loopback_with_a_handler_and_post_stop_calls_it(self):
        calls = []
        app = await self.start_app(stop_handler=lambda: calls.append("stop"))
        hello = await self.hello_of(app)
        self.assertEqual(list(hello)[1:4], ["demo", "can_stop", "interval_ms"])
        self.assertIs(hello["demo"], False)
        self.assertIs(hello["can_stop"], True)
        port = app.port
        data = await http_exchange(port, get(port, "/stop", method="POST", extra=[f"Origin: http://127.0.0.1:{port}"]))
        self.assertTrue(data.startswith(b"HTTP/1.1 202 Accepted"), data[:40])
        self.assertEqual(calls, ["stop"])

    async def test_hello_cannot_stop_without_a_handler_and_post_stop_is_403(self):
        app = await self.start_app()
        hello = await self.hello_of(app)
        self.assertIs(hello["can_stop"], False)
        port = app.port
        data = await http_exchange(port, get(port, "/stop", method="POST", extra=[f"Origin: http://127.0.0.1:{port}"]))
        self.assertTrue(data.startswith(b"HTTP/1.1 403"), data[:40])

    async def test_a_demo_on_all_interfaces_cannot_be_stopped_from_the_page(self):
        calls = []
        app = await self.start_app(demo=True, bind="0.0.0.0", stop_handler=lambda: calls.append("stop"))
        hello = await self.hello_of(app)
        self.assertIs(hello["demo"], True)
        self.assertIs(hello["can_stop"], False)
        port = app.port
        data = await http_exchange(port, get(port, "/stop", method="POST", extra=[f"Origin: http://127.0.0.1:{port}"]))
        self.assertTrue(data.startswith(b"HTTP/1.1 403"), data[:40])
        self.assertEqual(calls, [])


class HelperTest(unittest.TestCase):
    def test_finite_replaces_non_finite_numbers(self):
        value = {"a": float("inf"), "b": [float("nan"), 1.5, {"c": -float("inf")}], "d": True}
        self.assertEqual(_finite(value), {"a": None, "b": [None, 1.5, {"c": None}], "d": True})

    def test_check_interval_range_and_type(self):
        for ok in (250, 500, 1000):
            self.assertEqual(_check_interval(ok), ok)
        for bad in (249, 1001, True, 500.0, "500", None):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                _check_interval(bad)

    def test_command_line_values(self):
        args = _parse_args(["--port", "8799", "--interval-ms", "750", "--game-server", "10.0.0.5", "--no-browser"])
        self.assertEqual((args.port, args.interval_ms, args.game_server, args.no_browser),
                         (8799, 750, "10.0.0.5", True))
        defaults = _parse_args([])
        self.assertEqual((defaults.port, defaults.interval_ms, defaults.game_server, defaults.no_browser),
                         (8765, 500, None, False))

    def test_bad_command_line_exits_2(self):
        cases = (["--interval-ms", "100"], ["--interval-ms", "1001"], ["--interval-ms", "abc"],
                 ["--game-server", "127.0.0.1"], ["--game-server", "localhost"], ["--port", "70000"])
        for argv in cases:
            with self.subTest(argv=argv), contextlib.redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit) as caught:
                    _parse_args(argv)
                self.assertEqual(caught.exception.code, 2)


class ValidateGameServerTests(unittest.TestCase):
    """The match-server address rules (addresses.py, shared by the real and the demo monitor)."""

    def test_accepts_private_and_public_ipv4(self):
        cases = {
            "192.168.1.10": "192.168.1.10",
            " 10.0.0.5 ": "10.0.0.5",
            "172.16.4.4": "172.16.4.4",
            "8.8.8.8": "8.8.8.8",
            "192.0.2.1": "192.0.2.1",
        }
        for text, expected in cases.items():
            with self.subTest(text=text):
                self.assertEqual(validate_game_server(text), expected)

    def test_rejects_bad_values(self):
        bad = [
            "::1",
            "2001:db8::1",
            "fe80::1",
            "example.com",
            "localhost",
            "",
            "   ",
            "127.0.0.1",
            "0.0.0.0",
            "0.1.2.3",
            "224.0.0.1",
            "169.254.10.10",
            "240.0.0.1",
            "255.255.255.255",
            "1.2.3",
            "1.2.3.4.5",
            "256.1.1.1",
            "1.2.3.4/24",
            None,
            12345,
            b"10.0.0.5",
            ["10.0.0.5"],
        ]
        for value in bad:
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    validate_game_server(value)


# ------------------------------------------------------------------ thresholds: server and app

class RttNet(FakeNet):
    """FakeNet whose router ping reports a settable round trip. None means the ping was lost."""

    def __init__(self) -> None:
        super().__init__()
        self.router_rtt = None

    def sample(self) -> dict:
        router = None if self.router_rtt is None else {"rtt_ms": self.router_rtt, "n": 40}
        return {"targets": {"router": router, "cloudflare": None, "google": None, "game": None},
                "down_mbps": 0.5, "up_mbps": 0.1, "wifi": None}


def net_sample(t, rtt=None, wifi=None) -> dict:
    """A sample for the app's threshold feed: only the router ping and the Wi-Fi are set."""
    router = None if rtt is None else {"rtt_ms": rtt, "n": 40}
    return {"t": t, "cpu": None, "gpu": None, "net": {"targets": {"router": router}, "wifi": wifi}}


def stored_row(t, **values) -> tuple:
    """One stored (t_ms, values) item, the values in METRICS order, as the app keeps them."""
    full = {mid: None for mid in METRICS}
    full.update(values)
    return (t, tuple(full[mid] for mid in METRICS))


class ExtraTest(ServerTestBase):
    async def test_extra_messages_follow_the_history(self):
        extra_items = [{"type": "events", "reset": True, "events": [{"id": 1}]}]
        server = await self.start_server(history=lambda: [json.dumps({"t": 1})],
                                         extra=lambda: list(extra_items))
        status, ws = await connect_ws(server.port)
        self.assertEqual(await ws.next_json(), {"type": "hello", "interval_ms": 500})
        self.assertEqual(await ws.next_json(), {"type": "history", "samples": [{"t": 1}]})
        self.assertEqual(await ws.next_json(), extra_items[0])
        server.broadcast(json.dumps({"type": "events", "reset": False, "events": []}))
        self.assertEqual(await ws.next_json(), {"type": "events", "reset": False, "events": []})
        ws.close()

    async def test_extra_that_fails_gives_a_500_and_no_connection(self):
        def boom():
            raise RuntimeError("no events")

        server = await self.start_server(extra=boom)
        with self.assertLogs("live_resource_monitor.server", level="ERROR"):
            status, ws = await connect_ws(server.port)
        self.assertEqual(status, 500)
        self.assertIsNone(ws)
        self.assertEqual(server.client_count, 0)


class ThresholdAppTest(unittest.IsolatedAsyncioTestCase):
    """Protocol tests over a real socket with fake collectors. The router ping is set by the test."""

    async def asyncSetUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = tmp.name

    async def start_app(self, *, config_path=None, net=None) -> MonitorApp:
        app = MonitorApp(port=0, interval_ms=250, cpu=FakeCpu(), gpu=FakeGpu(),
                         net=RttNet() if net is None else net, config_path=config_path)
        await app.start()
        self.addAsyncCleanup(app.stop)
        return app

    async def connect(self, app) -> WsConn:
        status, ws = await connect_ws(app.port)
        self.assertEqual(status, 101)
        await ws.next_json("hello")
        await ws.next_json("history")
        self.assertEqual(await ws.next_json(), {"type": "events", "reset": True, "events": []})
        return ws

    @staticmethod
    def send(ws, message: dict) -> None:
        ws.send(OP_TEXT, json.dumps(message).encode("utf-8"))

    async def test_hello_carries_the_thresholds(self):
        app = await self.start_app()
        status, ws = await connect_ws(app.port)
        hello = await ws.next_json("hello")
        block = hello["thresholds"]
        self.assertEqual(block["config"], default_config())
        self.assertEqual(block["defaults"], default_config())
        self.assertEqual(list(block["metrics"]), list(METRICS))
        self.assertEqual(block["metrics"]["ping_router"], METRICS["ping_router"])
        self.assertIsNone(block["warning"])
        ws.close()

    async def test_set_applies_saves_broadcasts_and_resets_the_events(self):
        path = os.path.join(self.dir, "thresholds.json")
        app = await self.start_app(config_path=path)
        ws = await self.connect(app)
        self.send(ws, {"type": "set_thresholds", "changes": {"ping_router": {"warn": 25}}})
        config = await ws.next_json("thresholds")
        self.assertEqual(config["config"]["metrics"]["ping_router"]["warn"], 25)
        self.assertEqual(await ws.next_json("events"), {"type": "events", "reset": True, "events": []})
        loaded, warning = load_config(path)
        self.assertIsNone(warning)
        self.assertEqual(loaded["metrics"]["ping_router"]["warn"], 25)
        ws.close()

    async def test_bad_sets_get_an_error_and_change_nothing(self):
        app = await self.start_app()  # no config path: nothing is ever written
        ws = await self.connect(app)
        before = json.dumps(app._config, sort_keys=True)
        self.send(ws, {"type": "set_thresholds", "changes": {"ping_router": {"warn": 60}}})
        self.assertIn("crit must be greater than warn", (await ws.next_json("error"))["message"])
        self.send(ws, {"type": "set_thresholds", "changes": {"nope": {"warn": 1}}})
        self.assertIn("unknown metric", (await ws.next_json("error"))["message"])
        self.send(ws, {"type": "set_thresholds"})
        self.assertIn("changes must be an object", (await ws.next_json("error"))["message"])
        self.assertEqual(json.dumps(app._config, sort_keys=True), before)
        ws.close()

    async def test_reset_restores_the_defaults(self):
        path = os.path.join(self.dir, "thresholds.json")
        app = await self.start_app(config_path=path)
        ws = await self.connect(app)
        self.send(ws, {"type": "set_thresholds", "changes": {"gpu_temp": {"warn": 60}}})
        await ws.next_json("thresholds")
        await ws.next_json("events")
        self.send(ws, {"type": "reset_thresholds"})
        config = await ws.next_json("thresholds")
        self.assertEqual(config["config"], default_config())
        await ws.next_json("events")
        self.assertEqual(load_config(path)[0], default_config())
        ws.close()

    async def test_save_failure_is_reported_to_the_sender_and_the_values_are_kept(self):
        path = os.path.join(self.dir, "no-such-folder", "thresholds.json")
        app = await self.start_app(config_path=path)
        ws = await self.connect(app)
        self.send(ws, {"type": "set_thresholds", "changes": {"ping_router": {"warn": 25}}})
        with self.assertLogs("live_resource_monitor.app", level="WARNING"):
            error = await ws.next_json("error")
        self.assertIn("lost when the monitor restarts", error["message"])
        config = await ws.next_json("thresholds")
        self.assertEqual(config["config"]["metrics"]["ping_router"]["warn"], 25)
        self.assertEqual(app._config["metrics"]["ping_router"]["warn"], 25)
        ws.close()

    async def test_changed_events_go_out_before_the_sample_that_changed_them(self):
        net = RttNet()
        app = await self.start_app(net=net)
        ws = await self.connect(app)
        net.router_rtt = 30.0  # above the warn 20 limit: the next tick opens an event
        while True:
            message = await ws.next_json()
            if message["type"] == "events":
                break
        self.assertFalse(message["reset"])
        self.assertEqual([event["metric"] for event in message["events"]], ["ping_router"])
        self.assertEqual(message["events"][0]["level"], "warn")
        following = await ws.next_json()
        self.assertEqual(following["type"], "sample")
        self.assertEqual(following["sample"]["net"]["targets"]["router"]["rtt_ms"], 30.0)
        ws.close()
        status, late = await connect_ws(app.port)  # a client that joins now gets the open event
        await late.next_json("hello")
        await late.next_json("history")
        reset = await late.next_json("events")
        self.assertTrue(reset["reset"])
        self.assertEqual([event["metric"] for event in reset["events"]], ["ping_router"])
        late.close()


class ReplayTest(unittest.IsolatedAsyncioTestCase):
    """The replay and the swap, driven directly on an app that is not started (no sampling, no server)."""

    BASE = 1_700_000_000_000

    async def make_app(self) -> MonitorApp:
        app = MonitorApp(port=0, cpu=FakeCpu(), gpu=FakeGpu(), net=RttNet())
        self.addAsyncCleanup(app.stop)
        return app

    def store(self, app, count: int, **values) -> None:
        for index in range(count):
            app._values.append(stored_row(self.BASE + index * 250, **values))

    async def test_replay_feeds_more_than_500_stored_samples_and_catches_up_with_arrivals(self):
        app = await self.make_app()
        self.store(app, 1200, ping_router=30.0)  # one violation over the warn limit 25
        app._on_message({"type": "set_thresholds", "changes": {"ping_router": {"warn": 25}}})
        await asyncio.sleep(0)  # the first slice is at most 500 samples: the replay is not done
        self.assertFalse(app._replay_task.done())
        for index in range(1200, 1210):  # samples arriving while the replay runs
            app._feed_thresholds(net_sample(self.BASE + index * 250, 90.0))
        await app._replay_task
        events = app._engine.events()
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["start"], self.BASE)
        self.assertEqual(events[0]["peak"], 90.0)
        self.assertEqual(events[0]["peak_t"], self.BASE + 1200 * 250)
        self.assertIsNone(events[0]["end"])

    async def test_a_newer_change_cancels_a_running_replay(self):
        app = await self.make_app()
        self.store(app, 1200, ping_router=30.0)
        app._on_message({"type": "set_thresholds", "changes": {"ping_router": {"warn": 25}}})
        await asyncio.sleep(0)
        first = app._replay_task
        app._on_message({"type": "set_thresholds", "changes": {"ping_router": {"warn": 28}}})
        second = app._replay_task
        self.assertIsNot(first, second)
        await asyncio.gather(first, return_exceptions=True)
        self.assertTrue(first.cancelled())
        await second
        self.assertEqual(app._config["metrics"]["ping_router"]["warn"], 28)
        self.assertEqual(len(app._engine.events()), 1)

    async def test_full_hour_replay_never_blocks_the_loop_for_fifty_ms(self):
        app = await self.make_app()
        for index in range(14400):  # an hour at 250 ms, every metric present; the ping swings
            rtt = 60.0 if (index // 300) % 2 == 0 else 5.0
            app._values.append(stored_row(
                self.BASE + index * 250, ping_router=rtt, ping_internet=9.0 + index % 7,
                ping_game=40.0 + index % 11, jitter_internet=2.0 + index % 5, loss_internet=0.0,
                loss_game=0.0, wifi_signal=80.0 + index % 9, gpu_temp=70.0 + index % 5,
                vram_pct=50.0 + index % 10, gpu_drop=80.0 + index % 20, cpu_total=40.0 + index % 30,
                ram_pct=60.0 + index % 5, dpc_pct=0.5, up_mbps=0.2, down_mbps=3.0,
            ))
        gaps = []

        async def probe_loop():
            # Yields on every pass, so each gap is one stretch of work between two loop passes.
            last = time.perf_counter()
            while True:
                await asyncio.sleep(0)
                now = time.perf_counter()
                gaps.append(now - last)
                last = now

        probe = asyncio.create_task(probe_loop())
        app._on_message({"type": "set_thresholds", "changes": {"ping_router": {"warn": 25}}})
        await app._replay_task
        probe.cancel()
        await asyncio.gather(probe, return_exceptions=True)
        self.assertGreater(len(gaps), 1)
        self.assertLess(max(gaps), 0.05, f"the loop was blocked for {max(gaps) * 1000:.1f} ms")
        self.assertEqual(len(app._engine.events()), 24)  # one per high phase, each closed in the next


class LimitFindingTest(unittest.IsolatedAsyncioTestCase):
    BASE = 1_700_000_000_000

    async def make_app(self) -> MonitorApp:
        app = MonitorApp(port=0, cpu=FakeCpu(), gpu=FakeGpu(), net=RttNet())
        self.addAsyncCleanup(app.stop)
        return app

    async def test_a_crossed_limit_adds_one_finding_per_metric(self):
        app = await self.make_app()
        app._feed_thresholds(net_sample(self.BASE, 30.0))  # opens: warn over 20 ms
        app._feed_thresholds(net_sample(self.BASE + 250, 5.0))  # cleared, but still open until the merge window
        app._diagnosis_due = 0.0
        findings = json.loads(app._diagnosis())
        limit = [finding for finding in findings if finding["title"].startswith("Limit crossed")]
        self.assertEqual(len(limit), 1)
        self.assertEqual(limit[0]["title"], "Limit crossed: Ping to router")
        self.assertEqual(limit[0]["level"], "warn")
        self.assertEqual(limit[0]["area"], "link")
        self.assertEqual(limit[0]["action"], "")
        self.assertIn("Peak 30 ms against a limit of 20 ms. 1 event in the last 30 s, latest at ", limit[0]["detail"])
        self.assertRegex(limit[0]["detail"], r"latest at \d\d:\d\d:\d\d\.$")
        levels = [finding["level"] for finding in findings]
        self.assertEqual(levels, sorted(levels, key=["bad", "warn", "ok", "info"].index))

    async def test_crit_is_bad_and_wifi_sets_the_area(self):
        app = await self.make_app()
        app._feed_thresholds(net_sample(self.BASE, 60.0, wifi={"signal_pct": 80}))
        app._diagnosis_due = 0.0
        findings = json.loads(app._diagnosis())
        limit = [finding for finding in findings if finding["title"].startswith("Limit crossed")]
        self.assertEqual((limit[0]["level"], limit[0]["area"]), ("bad", "wifi"))
        self.assertIn("Peak 60 ms against a limit of 50 ms.", limit[0]["detail"])

    async def test_with_limit_findings_drops_the_ok_finding_and_sorts(self):
        app = await self.make_app()
        plain = [{"level": "ok", "area": "overall", "title": "No problem found in the last 30 s",
                  "detail": "", "action": ""},
                 {"level": "info", "area": "data", "title": "Collecting data", "detail": "", "action": ""}]
        self.assertEqual(app._with_limit_findings(plain), plain)  # nothing crossed: unchanged
        app._feed_thresholds(net_sample(self.BASE, 30.0))
        merged = app._with_limit_findings(plain)
        self.assertEqual([finding["level"] for finding in merged], ["warn", "info"])
        self.assertNotIn("No problem found in the last 30 s", [finding["title"] for finding in merged])


class ConfigOptionTest(unittest.TestCase):
    def test_config_option_and_default_path(self):
        self.assertEqual(_parse_args(["--config", "x.json"]).config, "x.json")
        self.assertIsNone(_parse_args([]).config)
        self.assertEqual(os.path.basename(DEFAULT_CONFIG_PATH), "thresholds.json")
        self.assertTrue(os.path.isdir(os.path.dirname(DEFAULT_CONFIG_PATH)))

    def test_empty_config_name_exits_2(self):
        with contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit) as caught:
                _parse_args(["--config", ""])
        self.assertEqual(caught.exception.code, 2)


if __name__ == "__main__":
    unittest.main()
