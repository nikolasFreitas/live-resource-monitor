# Protocol

Server: `live_resource_monitor/server.py`. Message content: `live_resource_monitor/app.py`. Client: `connect`,
`handleMessage` and `send` in `live_resource_monitor/static/index.html`.

## HTTP routes
| Request | Answer |
|---|---|
| `GET /` or `GET /index.html` | 200, the page, with a `Content-Security-Policy` header (404 if the file cannot be read) |
| `GET /vendor/gridstack/gridstack-all.js` | 200, the bundled script, `text/javascript; charset=utf-8` (404 if unreadable) |
| `GET /vendor/gridstack/gridstack.min.css` | 200, the bundled stylesheet, `text/css; charset=utf-8` (404 if unreadable) |
| `GET /healthz` | 200 JSON `{"ok":true,"samples":120,"clients":1,"interval_ms":500}` |
| `GET /ws` with a valid upgrade | 101, then the WebSocket |
| `POST /stop` with the page's `Origin` and no body | 202 `{"ok":true}`, then the monitor stops. Refusals: [security checks](#security-checks-in-order), step 5 |
| Any other path, other names under `/vendor/` included | 404 |
| Any other method | 405 with `Allow: GET`; on `/stop`, `Allow: POST` |

The two library routes come from a fixed table, `_VENDOR_FILES`; a URL never names a file. The page and library
files are read on every request. Plain responses carry `Cache-Control: no-store`,
`X-Content-Type-Options: nosniff` and `Connection: close`; only the page also carries the CSP. The query string is
ignored. The CSP is `default-src 'none'`, scripts and styles only from `'self'` or inline, `data:` images,
`connect-src` limited to `'self'` and the `ws://` addresses on `127.0.0.1` and `localhost` with this port, and
`base-uri`, `form-action`, `frame-ancestors` all `'none'`. Demo mode serves the same routes and headers.

## Security checks, in order
1. The request head (up to 8 KiB, including the blank line) must arrive within 5 s. A timeout closes with no
   answer.
2. Too long or malformed head: 400. It must be ASCII, `METHOD /path HTTP/1.0` or `HTTP/1.1`, with valid header
   names and no duplicate header.
3. `Host` must be `127.0.0.1:<port>` or `localhost:<port>` (any case), else 403.
4. Method must be `GET`, else 405, except on `/stop`, which step 5 checks.
5. `/stop`, for any method, in this order: method `POST`, else 405 with `Allow: POST`; `Origin` must be
   `http://127.0.0.1:<port>` or `http://localhost:<port>`, else 403 (also when missing); a stop handler must exist,
   else 403 (`MonitorApp` gives none when it listens on `0.0.0.0`); no body, else 400 (a `Transfer-Encoding` header,
   a `Content-Length` other than 0, or bytes after the head). Then 202, and the stop.
6. Route. For `/ws`: first the upgrade headers (`Upgrade: websocket`, `Connection` containing `upgrade`,
   version 13, a base64 key of 16 bytes), else 400; then `Origin` must be `http://127.0.0.1:<port>` or
   `http://localhost:<port>`, else 403 (also when missing).

A failing health callback, or a failure building the first messages of a WebSocket, gives 500. The allowed
`Host` and `Origin` values depend only on the port, so `--bind` does not change them. The stop needs a handler,
which `--bind 0.0.0.0` does not get.

## Connection order
1. `hello`
2. `history`
3. `events` with `reset: true` (every event the engine keeps)
4. Live traffic: `events`, `sample`, `config`, `thresholds`; `error` goes to one client only.

The server builds messages 1 to 3 and joins the client to the broadcast list without an `await` in between. So a
sample is either in `history` or broadcast later, never both and never neither. The client need not send
anything. The server sends no pings of its own.

## Server to client
All messages are one text frame of compact JSON.

| `type` | To | Sent when |
|---|---|---|
| `hello`, `history` | New client | On connect |
| `events` | All (`reset: true` also on connect) | Events changed, or were rebuilt |
| `sample` | All | Every tick |
| `config` | All, including the sender | After `set_interval` or `set_game_server` succeeds |
| `thresholds` | All | After the replay that follows a limit change |
| `error` | Sender | A message was refused, or saving limits failed |

### `hello`
`demo` (`true` when the data is made up); `can_stop` (`true` only when the page may send `POST /stop`: the monitor
has a stop handler and listens on `127.0.0.1`); `interval_ms`; `ttl_s` (3600.0); `cpu`, `gpu`, `net`
([static facts](data-sources.md)); `thresholds` with `config` (current settings), `defaults`, `metrics` (per id:
`label`, `unit`, `direction`, `min`, `max`) and `warning` (string from loading the limits file, or `null`).
Shortened example:

```json
{"type":"hello","demo":false,"can_stop":true,"interval_ms":500,"ttl_s":3600.0,
 "cpu":{"name":"Example CPU","logical":8,"base_mhz":3000},"gpu":{"name":null,"driver":null},
 "net":{"adapter":"Example adapter","gateway":"192.168.1.1","link_mbps":1000.0,
        "targets":{"router":"192.168.1.1","cloudflare":"1.1.1.1","google":"8.8.8.8","game":null}},
 "thresholds":{"config":{"version":1,"metrics":{}},"defaults":{"version":1,"metrics":{}},
               "metrics":{},"warning":null}}
```

### `history`
`samples`: every stored sample, oldest first, without diagnosis. It can be many megabytes.

```json
{"type":"history","samples":[{"t":1700000000000,"cpu":null,"gpu":null,"net":null}]}
```

### `sample`
`sample` ([shape](data-sources.md)) and `diagnosis`, a list of findings. A finding has `level` (`bad`, `warn`,
`ok`, `info`), `area` (`link`, `wifi`, `internet`, `server`, `bandwidth`, `pc_gpu`, `pc_cpu`, `pc_memory`,
`overall`, `data`), `title`, `detail` and `action` (may be empty).

```json
{"type":"sample","sample":{"t":1700000000500,"cpu":null,"gpu":null,"net":null},
 "diagnosis":[{"level":"info","area":"data","title":"Network data unavailable","detail":"...","action":"..."}]}
```

### `events`
`reset`: `true` replaces the client's list; `false` inserts or updates by `id`. `events`: event objects with
`id`, `metric`, `label`, `unit`, `direction`, `level` (`warn` or `crit`), `limit`, `start`, `end` (`null` while
open), `peak`, `peak_t`. Times are sample times. Changed events go out **before** the sample that changed them.
`id` restarts at 1 after a limit change or a monitor restart. Rules: [limits](limits.md).

```json
{"type":"events","reset":false,"events":[{"id":1,"metric":"ping_router","label":"Ping to router","unit":"ms",
 "direction":"above","level":"warn","limit":20,"start":1700000000500,"end":null,"peak":31.0,
 "peak_t":1700000000500}]}
```

### `config`, `thresholds`, `error`
```json
{"type":"config","interval_ms":250,"game_server":"192.0.2.10"}
{"type":"thresholds","config":{"version":1,"metrics":{"ping_router":{"enabled":true,"warn":25,"crit":50,"for_s":0,"clear_margin":5}}}}
{"type":"error","message":"unknown message type"}
```

The real `thresholds` message holds every id. It is followed by `events` with `reset: true`.

## Client to server
| Message | Rules | Result |
|---|---|---|
| `set_interval` with `interval_ms` | Integer 250 to 1000 (not a boolean or float) | `config` to all |
| `set_game_server` with `ip` | String or `null`. `""`, `null` or a missing `ip` clears it | `config` to all |
| `set_thresholds` with `changes` | `{id: {key: value}}`, any subset; all or nothing ([validation](limits.md#settings-and-validation)) | No direct reply; `thresholds` and `events` to all after replay |
| `reset_thresholds` | No fields | Same, with the defaults |

```json
{"type":"set_interval","interval_ms":250}
{"type":"set_game_server","ip":"192.0.2.10"}
{"type":"set_thresholds","changes":{"ping_router":{"warn":25}}}
{"type":"reset_thresholds"}
```

- A game server must be a dotted IPv4 address (`validate_game_server` in `live_resource_monitor/addresses.py`).
  Host names, IPv6, unspecified, `0.0.0.0/8`, loopback, multicast, link-local, reserved and broadcast addresses
  are refused. Private addresses are allowed.
- If saving the limits fails, the sender gets an `error`; the new limits stay in use and the broadcast follows.
- A newer limit change cancels a running replay, so only the newest one is announced.
- Refusals answer with `error` and keep the connection: `invalid JSON` (also NaN or Infinity),
  `message must be a JSON object`, the text of a `ValueError`, `unknown message type`, or `internal error`.
- Settings are global: one monitor, one interval, one game server, one set of limits for all clients.

## Frames and size limits
| Case | What happens |
|---|---|
| Client payload over 4096 bytes (judged from the declared length) | Close 1009 |
| Unmasked, fragmented or RSV-bit frame; continuation or reserved opcode | Close 1002 |
| Control frame over 125 bytes; close payload of 1 byte; bad 64-bit length | Close 1002 |
| Binary frame / text that is not UTF-8 | Close 1003 / 1007 |
| Ping / pong / close | Pong with same payload / ignored / echoed with its code |
| Server stopping | Close 1001 |
| Client queue full (40 messages) or a send not drained in 10 s | Connection aborted, no close frame; others unaffected |
| Close while a large message is half sent | Aborted, no close frame |
| After a close frame | Connection aborted after a 1 s grace |

`history` is one frame whose payload is built and sent 256 samples at a time; do not build it as one string.
Server frames are unmasked. There is no compression and no sub-protocol.

## What the page does as a client
- Connects to `ws://<page host>/ws`; after a close it retries after 0.5 s, doubling up to 5 s.
- Each `hello` sets or clears the demo badge and title suffix ([dashboard](dashboard.md#demo-badge)).
- `history` replaces its buffer, so reconnecting does not duplicate samples. It ignores unknown message types.
- It shows `Stalled` after more than 3 s without `sample` or `history`. With no socket it shows `Stopped` when the
  close had code 1001 (the monitor is going away: Ctrl+C, SIGTERM or the page's stop) or after its own accepted stop;
  otherwise `Reconnecting`. A killed process or a closed console window sends no 1001, so it shows `Reconnecting`.
  `Stopped` holds until a new connection opens, so the retries that fail after a stop do not change it.
- `hello.can_stop` shows the Stop monitor button. Its click asks first, then sends `POST /stop` with no body. An
  accepted request (202) marks the coming close as a stop; any other answer keeps the dialog open with a message
  while the socket is open. Once the socket has closed, the dialog closes with no message and the Stopped notice shows.
  The Start link in the stopped notice shows only when the last `hello` had `can_stop` true.
- It reconnects only to the same address and port it was loaded from. A monitor started from the link uses the
  defaults (port 8765), so the page does not find it when it was loaded from another port.
- An `error` goes to the limits dialog if it is open, otherwise next to the match-server box.
- It learns a new interval or game server only from `config` (or `hello`), not from its own request.
