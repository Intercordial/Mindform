"""A stand-in for the owner's OpenTelemetry collector in the tests: takes OTLP/HTTP JSON on /v1/logs (and anything on
/v1/metrics and /v1/traces), keeps what it got, and answers with `status`."""

import json
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


class Collector:
    def __init__(self, port=None, token=None):
        self.port = port or free_port()
        self.token, self.status = token, 200
        self.requests = []  # (path, headers, payload)
        collector = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                if collector.token and self.headers.get("Authorization") != f"Bearer {collector.token}":
                    return self.answer(401)
                if collector.status != 200:
                    return self.answer(collector.status)
                payload = json.loads(body) if self.path == "/v1/logs" else body
                collector.requests.append((self.path, dict(self.headers), payload))
                self.answer(200)

            def answer(self, code):
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(b"{}")

            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", self.port), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    @property
    def url(self):
        return f"http://127.0.0.1:{self.port}"

    def close(self):
        self.server.shutdown()
        self.server.server_close()

    def records(self):
        """Every log record received, as {"resource", "body", "attrs", "time", "severity"}."""
        out = []
        for path, _, payload in list(self.requests):
            if path != "/v1/logs":
                continue
            for resource_logs in payload["resourceLogs"]:
                resource = {a["key"]: plain(a["value"]) for a in resource_logs["resource"]["attributes"]}
                for scope in resource_logs["scopeLogs"]:
                    for record in scope["logRecords"]:
                        out.append(
                            {
                                "resource": resource,
                                "body": record["body"]["stringValue"],
                                "attrs": {a["key"]: plain(a["value"]) for a in record["attributes"]},
                                "time": int(record["timeUnixNano"]) / 1e9,
                                "severity": record["severityText"],
                            }
                        )
        return out

    def events(self, name):
        return [r for r in self.records() if r["attrs"].get("event.name") == name]

    def wait(self, condition, seconds=20):
        deadline = time.time() + seconds
        while time.time() < deadline:
            if condition():
                return True
            time.sleep(0.05)
        return False


def plain(value):
    (kind, v), = value.items()
    if kind == "intValue":
        return int(v)
    if kind == "arrayValue":
        return [plain(x) for x in v.get("values", [])]
    return v
