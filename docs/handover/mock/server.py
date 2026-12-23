"""Loopback-only test harness. No external connections or persistent writes."""
import argparse
import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit, parse_qs
from urllib.request import build_opener, ProxyHandler, Request
from urllib.error import HTTPError
from pathlib import Path
from threading import RLock
import adapter

LOCK = RLock()

class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.api("GET")

    def do_POST(self):
        self.api("POST")

    def api(self, verb):
        uri = urlsplit(self.path)
        try:
            data = {}
            if verb == "POST":
                n = int(self.headers.get("Content-Length", 0))
                if not 0 < n <= 32768:
                    raise ValueError("A JSON object up to 32768 bytes is required.")
                data = json.loads(self.rfile.read(n))
                if not isinstance(data, dict):
                    raise ValueError("Expected a JSON object.")
            with LOCK:
                if verb == "GET" and uri.path == "/health":
                    code, response, headers = 200, {"simulated":True,"project":adapter.NAME}, {}
                else:
                    code, response, headers = adapter.route(verb, uri.path, parse_qs(uri.query), data, self.headers)
        except (ValueError, KeyError, TypeError, IndexError, OverflowError) as err:
            code, response, headers = 400, {"error":str(err)}, {}
        if not isinstance(response, bytes):
            response = json.dumps(response,ensure_ascii=False,allow_nan=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", headers.pop("Content-Type","application/json; charset=utf-8"))
        self.send_header("Content-Length",str(len(response)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Simulation","true")
        for key,val in headers.items():
            self.send_header(key,val)
        self.end_headers()
        self.wfile.write(response)

    def log_message(self, fmt, *args):
        if not self.server.testing:
            super().log_message(fmt, *args)

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true",help="exercise the mock then exit")
    parser.add_argument("--port", type=int, default=adapter.PORT)
    args = parser.parse_args()
    with ThreadingHTTPServer(("127.0.0.1",0 if args.check else args.port),Handler) as server:
        server.testing = args.check
        base = "http://127.0.0.1:%s" % server.server_port
        if not args.check:
            print(adapter.NAME,"SIMULATION",base,"(Ctrl+C stops)", flush=True)
            try:
                server.serve_forever()
            except KeyboardInterrupt:
                pass
            return
        if not __debug__:
            sys.exit("Run the self-tests without Python -O")
        thread = threading.Thread(target=server.serve_forever,daemon=True)
        thread.start()
        opener = build_opener(ProxyHandler({}))
        def call(path, body=None, expected=200, headers=None):
            h = {"Content-Type":"application/json"}
            h.update(headers or {})
            req = Request(base + path, data=None if body is None else json.dumps(body).encode(),headers=h)
            try:
                answer = opener.open(req,timeout=5)
            except HTTPError as exc:
                answer = exc
            with answer as r:
                raw = r.read()
                assert r.code == expected, (path, r.code, expected, raw[:220])
                assert r.headers.get("X-Simulation") == "true"
                return json.loads(raw) if r.headers.get_content_type()=="application/json" else raw
        try:
            assert call("/health")["simulated"]
            adapter.tests(call)
            print("PASS",adapter.NAME,"offline mock checks")
        finally:
            server.shutdown()
            thread.join()
if __name__=="__main__":
    main()
