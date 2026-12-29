import http.server
import pathlib
import sys
import threading

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "loadtest"))
import load_test  # noqa: E402


class Stub(http.server.BaseHTTPRequestHandler):
    count = 0
    bodies = []

    def do_POST(self):
        Stub.bodies.append(self.rfile.read(int(self.headers["content-length"])))
        Stub.count += 1
        ok = self.headers["authorization"].startswith("AWS4-HMAC-SHA256") and Stub.count % 10
        self.send_response(200 if ok else 429)
        self.end_headers()

    def log_message(self, *args):
        pass


def test_percentile_is_nearest_rank():
    values = list(range(1, 101))
    assert [load_test.percentile(values, p) for p in (50, 99, 99.9)] == [50, 99, 100]


def start_stub(monkeypatch):
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing")
    Stub.count, Stub.bodies = 0, []
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Stub)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f"http://127.0.0.1:{server.server_port}/o"


def test_signs_requests_and_reports_each_stage(monkeypatch):
    server, url = start_stub(monkeypatch)
    quiet, burst = load_test.run(url, [(20, 1), (100, 0.8)], region="us-east-1")
    server.shutdown()
    assert (quiet["sent"], burst["sent"]) == (20, 80)
    assert quiet["status"][429] + burst["status"][429] == 10


def test_retries_reuse_the_order_id(monkeypatch):
    server, url = start_stub(monkeypatch)
    Stub.count = 9   # the next request is throttled, its retry succeeds
    (report,) = load_test.run(url, [(1, 1)], region="us-east-1", retries=2)
    server.shutdown()
    assert report["status"] == {200: 1} and report["failed_attempts"] == 1
    assert len(Stub.bodies) == 2 and Stub.bodies[0] == Stub.bodies[1]


def test_stage_parsing():
    assert load_test.parse_stages("50:300,800:120") == [(50, 300), (800, 120)]
    with pytest.raises(ValueError):
        load_test.parse_stages("50")


def test_processes_split_the_rate_and_merge_results(monkeypatch):
    server, url = start_stub(monkeypatch)
    (report,) = load_test.run(url, [(40, 1)], region="us-east-1", processes=2)
    server.shutdown()
    assert report["sent"] == 40 and sum(report["status"].values()) == 40
