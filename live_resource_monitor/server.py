"""Localhost HTTP and WebSocket server for the Live Resource Monitor. Standard library only.

Serves one static page, two vendored library files, a health check and a WebSocket (RFC 6455) that streams the samples.
POST /stop asks the monitor to stop, from the page only. Listens on 127.0.0.1, or on 0.0.0.0 in demo mode only. Every
route is fixed; no file path is ever built from the URL.
"""

import asyncio
import base64
import hashlib
import json
import logging
import os
import re
import struct
from collections.abc import Callable

log = logging.getLogger("live_resource_monitor.server")

HOST = "127.0.0.1"
ALL_INTERFACES = "0.0.0.0"  # demo mode only: a container publishes the port to the host
LISTEN_ADDRESSES = (HOST, ALL_INTERFACES)
HEAD_LIMIT = 8 * 1024  # request head in bytes, including the blank line
HEAD_TIMEOUT_S = 5.0
SEND_TIMEOUT_S = 10.0  # per client: drain() must finish within this
CLIENT_QUEUE_MAX = 40
MAX_CLIENT_PAYLOAD = 4096
HISTORY_CHUNK = 256  # samples per history segment: the most one client copies at a time
CLOSE_GRACE_S = 1.0  # after a graceful close, abort if the peer still has not read it
STOP_WAIT_S = 1.5
WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"

OP_TEXT = 0x1
OP_BINARY = 0x2
OP_CLOSE = 0x8
OP_PING = 0x9
OP_PONG = 0xA
_CONTROL_BIT = 0x8

_PAGE_PATHS = ("/", "/index.html")
# The two vendored GridStack files, as (path inside the static folder, content type). A fixed table: a URL never names a file.
_VENDOR_FILES = {
    "/vendor/gridstack/gridstack-all.js": (("vendor", "gridstack", "gridstack-all.js"), "text/javascript; charset=utf-8"),
    "/vendor/gridstack/gridstack.min.css": (("vendor", "gridstack", "gridstack.min.css"), "text/css; charset=utf-8"),
}
_REASONS = {
    101: "Switching Protocols",
    200: "OK",
    202: "Accepted",
    400: "Bad Request",
    403: "Forbidden",
    404: "Not Found",
    405: "Method Not Allowed",
    500: "Internal Server Error",
}
_TOKEN = re.compile(r"[!#$%&'*+.^_`|~0-9A-Za-z-]+\Z")
_CSP = (
    "default-src 'none'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; "
    "img-src data:; connect-src 'self' ws://127.0.0.1:{port} ws://localhost:{port}; "
    "base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
)


class _Refuse(Exception):
    """Ends an HTTP exchange with a plain status code."""

    def __init__(self, status: int) -> None:
        super().__init__(status)
        self.status = status


class _WsClose(Exception):
    """Ends a WebSocket session with a close code."""

    def __init__(self, code: int) -> None:
        super().__init__(code)
        self.code = code


# ------------------------------------------------------------------ pure helpers


def accept_key(key: str) -> str:
    """Sec-WebSocket-Accept for a Sec-WebSocket-Key (RFC 6455 section 4.2.2)."""
    digest = hashlib.sha1((key + WS_GUID).encode("ascii")).digest()
    return base64.b64encode(digest).decode("ascii")


def _frame_head(opcode: int, size: int) -> bytes:
    """Header of one unmasked server frame with this payload size (FIN set, shortest length form)."""
    if size < 126:
        return struct.pack("!BB", 0x80 | opcode, size)
    if size <= 0xFFFF:
        return struct.pack("!BBH", 0x80 | opcode, 126, size)
    return struct.pack("!BBQ", 0x80 | opcode, 127, size)


def _frame_parts(opcode: int, payload: bytes) -> tuple:
    """Header and payload of one frame, kept apart so a large payload is never copied to add its header."""
    return _frame_head(opcode, len(payload)), payload


_HISTORY_PREFIX = b'{"type":"history","samples":['
_HISTORY_SUFFIX = b"]}"


class _Stream:
    """A message too large to build at once: its header, its payload size, and its segments.

    The segments are a generator, so each one is built only when it is about to be sent.
    """

    __slots__ = ("header", "size", "segments")

    def __init__(self, header: bytes, size: int, segments) -> None:
        self.header = header
        self.size = size  # payload bytes, as declared in the header
        self.segments = segments


def _history_stream(samples: list) -> _Stream:
    """The history message for a snapshot list of JSON strings. Only references are kept.

    The frame length comes from the string lengths (UTF-8 lengths, which equal the lengths for the
    ASCII JSON the app produces). Segments are encoded one chunk of HISTORY_CHUNK samples at a time.
    """
    count = len(samples)
    size = len(_HISTORY_PREFIX) + len(_HISTORY_SUFFIX) + max(count - 1, 0)  # commas between samples
    for text in samples:
        size += len(text) if text.isascii() else len(text.encode("utf-8"))

    def segments():
        yield _HISTORY_PREFIX
        for start in range(0, count, HISTORY_CHUNK):
            part = ",".join(samples[start:start + HISTORY_CHUNK])
            yield (b"," + part.encode("utf-8")) if start else part.encode("utf-8")
        yield _HISTORY_SUFFIX

    return _Stream(_frame_head(OP_TEXT, size), size, segments())


def encode_frame(opcode: int, payload: bytes) -> bytes:
    return b"".join(_frame_parts(opcode, payload))


def _unmask(payload: bytes, key: bytes) -> bytes:
    size = len(payload)
    if size == 0:
        return b""
    stream = (key * (size // 4 + 1))[:size]
    return (int.from_bytes(payload, "big") ^ int.from_bytes(stream, "big")).to_bytes(size, "big")


def _reject_constant(name: str):
    raise ValueError(f"invalid JSON constant {name}")


def _error(message: str) -> dict:
    return {"type": "error", "message": message}


def _host_names(port: int) -> tuple:
    return (f"127.0.0.1:{port}", f"localhost:{port}")


def _origins(port: int) -> tuple:
    return (f"http://127.0.0.1:{port}", f"http://localhost:{port}")


def _csp(port: int) -> str:
    return _CSP.format(port=port)


def _has_body(headers: dict, leftover: bytes) -> bool:
    """True when the request has a body: a Transfer-Encoding, a Content-Length other than 0, or bytes past the head."""
    return "transfer-encoding" in headers or headers.get("content-length", "0") != "0" or bool(leftover)


def _response(status: int, body: bytes, content_type: str, extra=()) -> bytes:
    lines = [
        f"HTTP/1.1 {status} {_REASONS[status]}",
        f"Content-Type: {content_type}",
        f"Content-Length: {len(body)}",
        "Cache-Control: no-store",
        "X-Content-Type-Options: nosniff",
        "Connection: close",
        *extra,
    ]
    return ("\r\n".join(lines) + "\r\n\r\n").encode("ascii") + body


def _handshake(key: str) -> bytes:
    return (
        "HTTP/1.1 101 Switching Protocols\r\n"
        "Upgrade: websocket\r\n"
        "Connection: Upgrade\r\n"
        f"Sec-WebSocket-Accept: {accept_key(key)}\r\n\r\n"
    ).encode("ascii")


def _parse_head(head: bytes) -> tuple:
    """Return (method, path without query, lower-cased headers). Malformed input is refused."""
    try:
        lines = head[:-4].decode("ascii").split("\r\n")
    except UnicodeDecodeError:
        raise _Refuse(400) from None
    parts = lines[0].split(" ")
    if len(parts) != 3:
        raise _Refuse(400)
    method, target, version = parts
    if version not in ("HTTP/1.0", "HTTP/1.1") or not target.startswith("/"):
        raise _Refuse(400)
    headers = {}
    for line in lines[1:]:
        name, sep, value = line.partition(":")
        if not sep or not _TOKEN.match(name):
            raise _Refuse(400)
        key = name.lower()
        if key in headers:
            raise _Refuse(400)  # duplicate header: ambiguous, refused
        headers[key] = value.strip(" \t")
    return method, target.split("?", 1)[0], headers


def _websocket_key(headers: dict) -> str:
    """Validate the upgrade headers and return the Sec-WebSocket-Key, or refuse with 400."""
    upgrade = headers.get("upgrade", "").lower()
    connection = [token.strip().lower() for token in headers.get("connection", "").split(",")]
    if upgrade != "websocket" or "upgrade" not in connection:
        raise _Refuse(400)
    if headers.get("sec-websocket-version") != "13":
        raise _Refuse(400)
    key = headers.get("sec-websocket-key", "")
    try:
        raw = base64.b64decode(key, validate=True)
    except ValueError:
        raise _Refuse(400) from None
    if len(raw) != 16:
        raise _Refuse(400)
    return key


async def _read_head(reader: asyncio.StreamReader) -> tuple:
    """Return (head including its blank line, bytes read past it). Heads over HEAD_LIMIT are refused."""
    buf = bytearray()
    while True:
        end = buf.find(b"\r\n\r\n")
        if end != -1:
            if end + 4 > HEAD_LIMIT:
                raise _Refuse(400)
            return bytes(buf[:end + 4]), bytes(buf[end + 4:])
        if len(buf) >= HEAD_LIMIT:
            raise _Refuse(400)
        chunk = await reader.read(HEAD_LIMIT - len(buf))
        if not chunk:
            raise _Refuse(400)
        buf += chunk


class _FrameReader:
    """Reads client frames. Bytes that arrived after the HTTP head are kept, not lost."""

    def __init__(self, reader: asyncio.StreamReader, buffered: bytes) -> None:
        self._reader = reader
        self._buf = bytearray(buffered)

    async def _take(self, count: int) -> bytes:
        while len(self._buf) < count:
            chunk = await self._reader.read(65536)
            if not chunk:
                raise EOFError("peer closed the connection")
            self._buf += chunk
        data = bytes(self._buf[:count])
        del self._buf[:count]
        return data

    async def next_frame(self) -> tuple:
        """Return (opcode, unmasked payload). Protocol violations raise _WsClose with the code."""
        first, second = await self._take(2)
        if first & 0x70:
            raise _WsClose(1002)  # RSV1..3 are never negotiated
        if not first & 0x80:
            raise _WsClose(1002)  # fragmented messages are not supported
        if not second & 0x80:
            raise _WsClose(1002)  # client frames must be masked
        opcode = first & 0x0F
        if opcode == OP_BINARY:
            raise _WsClose(1003)
        if opcode not in (OP_TEXT, OP_CLOSE, OP_PING, OP_PONG):
            raise _WsClose(1002)  # continuation or reserved opcode
        size = second & 0x7F
        if size == 126:
            (size,) = struct.unpack("!H", await self._take(2))
        elif size == 127:
            (size,) = struct.unpack("!Q", await self._take(8))
            if size >> 63:
                raise _WsClose(1002)
        if opcode & _CONTROL_BIT and size > 125:
            raise _WsClose(1002)
        if size > MAX_CLIENT_PAYLOAD:
            raise _WsClose(1009)  # decided from the declared length, before the payload is read
        key = await self._take(4)
        payload = _unmask(await self._take(size), key)
        if opcode == OP_CLOSE and len(payload) == 1:
            raise _WsClose(1002)
        return opcode, payload


class _Client:
    __slots__ = ("writer", "queue", "task", "closed", "partial")

    def __init__(self, writer: asyncio.StreamWriter) -> None:
        self.writer = writer
        self.queue: asyncio.Queue = asyncio.Queue(maxsize=CLIENT_QUEUE_MAX)
        self.task: asyncio.Task | None = None
        self.closed = False
        self.partial = False  # True while a message has been started but not completely written


# ------------------------------------------------------------------ server


class MonitorServer:
    """HTTP and WebSocket server on 127.0.0.1 (or on bind, one of LISTEN_ADDRESSES). Await start() once, stop() once."""

    def __init__(self, static_dir, hello, history, on_message, health, port: int = 8765, extra=None,
                 bind: str = HOST, on_stop=None) -> None:
        if bind not in LISTEN_ADDRESSES:
            raise ValueError(f"bind must be one of {', '.join(LISTEN_ADDRESSES)}")
        self._bind = bind
        self._static_dir = static_dir
        self._hello = hello  # () -> dict
        self._history = history  # () -> list[str], each one a JSON object
        self._on_message = on_message  # (dict) -> dict | None, may raise ValueError
        self._health = health  # () -> dict
        self._extra = extra  # () -> list[dict] | None: queued after the history on connect, in one step
        # () -> None, or None: without it POST /stop is refused (403). Never kept on 0.0.0.0: the stop is
        # accepted only when the server listens on 127.0.0.1, whatever the caller passes.
        self._on_stop: Callable[[], None] | None = on_stop if bind == HOST else None
        self.port = int(port)  # becomes the actual port after start()
        self._listener: asyncio.Server | None = None
        self._clients: set = set()
        self._writers: set = set()
        self._tasks: set = set()
        self._closing = False

    @property
    def client_count(self) -> int:
        return len(self._clients)

    async def start(self) -> None:
        """Start listening. Raises OSError when the port is taken."""
        if self._listener is not None:
            return
        self._closing = False
        self._listener = await asyncio.start_server(self._on_connect, host=self._bind, port=self.port)
        self.port = self._listener.sockets[0].getsockname()[1]

    async def stop(self) -> None:
        """Close every client (1001) and the listener, within about STOP_WAIT_S."""
        self._closing = True
        listener, self._listener = self._listener, None
        if listener is not None:
            listener.close()
        clients = list(self._clients)
        for client in clients:
            self._finish(client, 1001)
        finished = {client.writer for client in clients}
        for writer in list(self._writers):
            if writer not in finished:
                writer.transport.abort()
        if listener is not None:
            try:
                await asyncio.wait_for(listener.wait_closed(), STOP_WAIT_S)
            except TimeoutError:
                log.warning("some connections did not close in time; aborting them")
        for writer in list(self._writers):
            writer.transport.abort()
        current = asyncio.current_task()
        tasks = [task for task in self._tasks if task is not current]
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.wait(tasks, timeout=0.5)

    def broadcast(self, text: str) -> None:
        """Queue one text message for every client. Never blocks; a client that cannot keep up is dropped."""
        if self._closing or not self._clients:
            return
        try:
            parts = _frame_parts(OP_TEXT, text.encode("utf-8"))
        except Exception:
            log.exception("cannot encode a broadcast message")
            return
        for client in list(self._clients):
            self._queue(client, parts)

    # -- connections -----------------------------------------------------

    async def _on_connect(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        task = asyncio.current_task()
        self._tasks.add(task)
        self._writers.add(writer)
        try:
            await self._serve(reader, writer)
        except (OSError, EOFError, TimeoutError) as exc:
            log.debug("connection ended: %s", exc)
        except Exception:
            log.exception("connection failed")
        finally:
            self._writers.discard(writer)
            self._tasks.discard(task)
            writer.close()

    async def _serve(self, reader, writer) -> None:
        key = None
        path = ""
        try:
            head, leftover = await asyncio.wait_for(_read_head(reader), HEAD_TIMEOUT_S)
            method, path, headers = _parse_head(head)
            if headers.get("host", "").lower() not in _host_names(self.port):
                raise _Refuse(403)  # blocks DNS rebinding
            if path == "/stop":
                if method != "POST":
                    raise _Refuse(405)  # the reply says Allow: POST
                if headers.get("origin", "").lower() not in _origins(self.port):
                    raise _Refuse(403)  # only the page of this monitor may stop it
                if self._on_stop is None:
                    raise _Refuse(403)  # no handler: the app listens on 0.0.0.0, or stopping is not wired up
                if _has_body(headers, leftover):
                    raise _Refuse(400)
                await self._answer_stop(writer)
                return
            if method != "GET":
                raise _Refuse(405)
            if path == "/ws":
                key = _websocket_key(headers)
                if headers.get("origin", "").lower() not in _origins(self.port):
                    raise _Refuse(403)  # blocks other websites from this local socket
            elif path in _PAGE_PATHS:
                body = self._read_page()
                response = _response(200, body, "text/html; charset=utf-8",
                                     [f"Content-Security-Policy: {_csp(self.port)}"])
            elif path in _VENDOR_FILES:
                parts, content_type = _VENDOR_FILES[path]
                response = _response(200, self._read_static(parts), content_type)
            elif path == "/healthz":
                response = _response(200, self._health_body(), "application/json; charset=utf-8")
            else:
                raise _Refuse(404)
        except _Refuse as refusal:
            await self._reply_status(writer, refusal.status, path)
            return
        except TimeoutError:
            return  # the head never finished: just close
        if key is not None:
            await self._websocket(reader, writer, leftover, key)
            return
        writer.write(response)
        await asyncio.wait_for(writer.drain(), SEND_TIMEOUT_S)

    def _read_page(self) -> bytes:
        return self._read_static(("index.html",))

    def _read_static(self, parts: tuple) -> bytes:
        try:
            with open(os.path.join(self._static_dir, *parts), "rb") as handle:
                return handle.read()
        except OSError:
            raise _Refuse(404) from None

    def _health_body(self) -> bytes:
        try:
            return json.dumps(self._health(), separators=(",", ":"), allow_nan=False).encode("utf-8")
        except Exception:
            log.exception("health check failed")
            raise _Refuse(500) from None

    async def _reply_status(self, writer, status: int, path: str = "") -> None:
        """A plain reply with a status. A 405 names the one method the path allows: POST for /stop, else GET."""
        allow = "POST" if path == "/stop" else "GET"
        extra = [f"Allow: {allow}"] if status == 405 else []
        body = _REASONS[status].encode("ascii")
        writer.write(_response(status, body, "text/plain; charset=utf-8", extra))
        await asyncio.wait_for(writer.drain(), SEND_TIMEOUT_S)

    async def _answer_stop(self, writer) -> None:
        """202 for an accepted POST /stop: sent and drained first, then on_stop() once. Its exception is logged.

        With no handler nothing is sent: _serve answers 403 before it gets here.
        """
        on_stop = self._on_stop
        if on_stop is None:
            return
        writer.write(_response(202, b'{"ok":true}', "application/json; charset=utf-8"))
        await asyncio.wait_for(writer.drain(), SEND_TIMEOUT_S)
        try:
            on_stop()
        except Exception:
            log.exception("on_stop failed")

    async def _websocket(self, reader, writer, leftover: bytes, key: str) -> None:
        try:
            hello = json.dumps(self._hello(), separators=(",", ":"), allow_nan=False)
            stream = _history_stream(list(self._history()))  # snapshot: references only
            extras = [json.dumps(item, separators=(",", ":"), allow_nan=False)
                      for item in (self._extra() if self._extra is not None else ())]
        except Exception:
            log.exception("cannot build the initial state for a client")
            await self._reply_status(writer, 500)
            return
        # No await from here until the client is in the broadcast set: a sample is then either
        # in the history we send or broadcast to this client, never both and never neither.
        writer.write(_handshake(key))
        client = _Client(writer)
        client.queue.put_nowait(_frame_parts(OP_TEXT, hello.encode("utf-8")))
        client.queue.put_nowait(stream)
        for text in extras:
            client.queue.put_nowait(_frame_parts(OP_TEXT, text.encode("utf-8")))
        self._clients.add(client)
        client.task = asyncio.create_task(self._sender(client))
        try:
            await self._read_loop(client, reader, leftover)
        finally:
            self._drop(client)

    async def _read_loop(self, client: _Client, reader, leftover: bytes) -> None:
        frames = _FrameReader(reader, leftover)
        while True:
            try:
                opcode, payload = await frames.next_frame()
            except _WsClose as close:
                self._finish(client, close.code)
                return
            except (EOFError, OSError):
                self._drop(client)
                return
            if opcode == OP_TEXT:
                try:
                    text = payload.decode("utf-8")
                except UnicodeDecodeError:
                    self._finish(client, 1007)
                    return
                reply = self._handle_text(text)
                if reply is not None:
                    self._send_json(client, reply)
            elif opcode == OP_PING:
                self._queue(client, _frame_parts(OP_PONG, payload))
            elif opcode == OP_CLOSE:
                code = int.from_bytes(payload[:2], "big") if len(payload) >= 2 else None
                self._finish(client, code)  # echo the close and disconnect
                return
            # pong: ignored
            if client.closed:
                return

    def _handle_text(self, text: str) -> dict | None:
        try:
            message = json.loads(text, parse_constant=_reject_constant)
        except Exception:
            return _error("invalid JSON")
        if not isinstance(message, dict):
            return _error("message must be a JSON object")
        try:
            return self._on_message(message)
        except ValueError as exc:
            return _error(str(exc))
        except Exception:
            log.exception("on_message failed")
            return _error("internal error")

    # -- sending and closing -----------------------------------------------

    async def _sender(self, client: _Client) -> None:
        try:
            while True:
                item = await client.queue.get()
                if isinstance(item, _Stream):
                    await self._send_stream(client, item)
                else:
                    for part in item:
                        client.writer.write(part)
                    await asyncio.wait_for(client.writer.drain(), SEND_TIMEOUT_S)
        except Exception as exc:
            # Send timed out or the peer went away: only this client is dropped.
            log.info("dropping a client: %s", type(exc).__name__)
            self._drop(client)

    async def _send_stream(self, client: _Client, stream: _Stream) -> None:
        """Write a large message segment by segment, draining after each one."""
        client.partial = True
        writer = client.writer
        writer.write(stream.header)
        sent = 0
        for segment in stream.segments:
            writer.write(segment)
            sent += len(segment)
            await asyncio.wait_for(writer.drain(), SEND_TIMEOUT_S)
        if sent != stream.size:
            raise RuntimeError(f"history frame is {sent} bytes, its header says {stream.size}")
        client.partial = False

    def _send_json(self, client: _Client, obj) -> None:
        try:
            text = json.dumps(obj, separators=(",", ":"), allow_nan=False)
        except (TypeError, ValueError):
            log.exception("cannot encode a reply")
            return
        self._queue(client, _frame_parts(OP_TEXT, text.encode("utf-8")))

    def _queue(self, client: _Client, parts) -> None:
        if client.closed:
            return
        try:
            client.queue.put_nowait(parts)
        except asyncio.QueueFull:
            log.info("dropping a client that cannot keep up")
            self._drop(client)
        except Exception:
            log.exception("cannot queue a message")
            self._drop(client)

    @staticmethod
    def _stop_sender(client: _Client) -> None:
        task = client.task
        if task is not None and task is not asyncio.current_task():
            task.cancel()

    def _drop(self, client: _Client) -> None:
        """Abort this client's connection at once. Idempotent."""
        if client.closed:
            return
        client.closed = True
        self._clients.discard(client)
        self._stop_sender(client)
        client.writer.transport.abort()

    def _finish(self, client: _Client, code: int | None) -> None:
        """Send a close frame (code may be None), then close once it is flushed. Idempotent."""
        if client.closed:
            return
        client.closed = True
        self._clients.discard(client)
        self._stop_sender(client)
        writer = client.writer
        if client.partial:
            # A message is half written: nothing may follow it on the wire, so abort instead of closing.
            writer.transport.abort()
            return
        payload = b"" if code is None else struct.pack("!H", code)
        try:
            for part in _frame_parts(OP_CLOSE, payload):
                writer.write(part)
            writer.close()
        except Exception:
            writer.transport.abort()
            return
        asyncio.get_running_loop().call_later(CLOSE_GRACE_S, writer.transport.abort)
