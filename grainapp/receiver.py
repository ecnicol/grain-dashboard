"""Tiny web endpoint that takes bid texts straight from MacroDroid.

Runs inside the scheduler container on port 8502. Cloudflare sends
grain.chuckery.com/api/... here (see README).

POST /api/bids   Authorization: Bearer <key>   (or ?token=<key>)
     body: JSON {"text": "...", "from": "..."}, a form with text/from, or the raw text
GET  /api/health

The key is made on Settings -> Connections. Clean bids are saved right away;
anything unusual waits on Cash Bids -> Texts & pictures -> "Texts waiting for a check"."""
from __future__ import annotations

import hmac
import json
import threading
import time
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from . import bidintake, bidparse
from .config import load_config, secret

_quotes = {"at": 0.0, "q": {}}


def _live_quotes(cfg):
    if time.time() - _quotes["at"] > 600:
        _quotes["q"], _ = bidintake.live_grain_quotes(cfg)
        _quotes["at"] = time.time()
    return _quotes["q"]


def read_body(raw: bytes, ctype: str) -> tuple[str, str]:
    text = raw.decode("utf-8", "replace")
    if "json" in ctype or text.lstrip().startswith("{"):
        for attempt in (text, text.replace("\r", "").replace("\n", "\\n")):
            try:   # 2nd try: MacroDroid puts the text's line breaks into the JSON unescaped
                js = json.loads(attempt)
                return (str(js.get("text") or js.get("message") or js.get("body") or ""),
                        str(js.get("from") or js.get("sender") or ""))
            except ValueError:
                continue
        return text, ""
    if "x-www-form-urlencoded" in ctype:
        f = parse_qs(text)
        return (f.get("text") or f.get("message") or [""])[0], (f.get("from") or [""])[0]
    return text, ""


def handle_text(text: str, sender: str, cfg=None) -> dict:
    cfg = cfg or load_config()
    received = datetime.now().isoformat(timespec="minutes")
    res = bidparse.parse_text(text, cfg, _live_quotes(cfg), datetime.now(), sender)
    pf = bidintake.preview_frame([res])
    clean = pf[pf["save"]]
    saved = bidintake.save_bids(clean)[0] if not clean.empty else 0
    review = len(pf) - len(clean)
    status = "no bids" if pf.empty else ("review" if review else "saved")
    bidintake.log_message(text, received, sender, "macrodroid", status, len(pf))
    return {"ok": True, "location": res.location, "bids": len(pf), "saved": saved, "to_check": review}


class Handler(BaseHTTPRequestHandler):
    def _send(self, code, obj):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):   # keep the container log quiet
        pass

    def do_GET(self):
        if urlparse(self.path).path == "/api/health":
            return self._send(200, {"ok": True})
        self._send(404, {"ok": False})

    def do_POST(self):
        u = urlparse(self.path)
        if u.path.rstrip("/") != "/api/bids":
            return self._send(404, {"ok": False, "error": "unknown address"})
        cfg = load_config()
        key = secret(cfg, "bid_receiver", "token")
        given = (self.headers.get("Authorization") or "").replace("Bearer ", "").strip() or \
            (parse_qs(u.query).get("token") or [""])[0]
        if not key or not given or not hmac.compare_digest(given, key):
            return self._send(401, {"ok": False, "error": "bad or missing key"})
        n = min(int(self.headers.get("Content-Length") or 0), 100_000)
        text, sender = read_body(self.rfile.read(n), self.headers.get("Content-Type", ""))
        text = text or (parse_qs(u.query).get("text") or [""])[0]
        if not text.strip():
            return self._send(400, {"ok": False, "error": "no text"})
        try:
            self._send(200, handle_text(text, sender or (parse_qs(u.query).get("from") or [""])[0], cfg))
        except Exception as e:
            self._send(500, {"ok": False, "error": str(e)})


def start(port: int = 8502) -> threading.Thread:
    srv = ThreadingHTTPServer(("0.0.0.0", port), Handler)
    t = threading.Thread(target=srv.serve_forever, daemon=True, name="bid-receiver")
    t.start()
    return t
