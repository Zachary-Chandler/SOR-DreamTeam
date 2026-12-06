"""Tests for check_photo_links.py (R12). No database or internet needed; HTTP goes to a local stub."""
import http.server
import socket
import threading
import unittest

import check_photo_links as cpl


class Stub(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path.endswith("ok"):
            self.send_response(200); self.send_header("Content-Type", "image/jpeg"); self.end_headers()
            self.wfile.write(b"\xff\xd8\xff\xe0fakejpeg")
        elif self.path.endswith("html"):
            self.send_response(200); self.send_header("Content-Type", "text/html"); self.end_headers()
            self.wfile.write(b"<html>error</html>")
        elif self.path.endswith("empty"):
            self.send_response(200); self.send_header("Content-Type", "image/jpeg"); self.end_headers()
        elif self.path.endswith("boom"):
            self.send_response(500); self.end_headers()
        else:
            self.send_response(404); self.end_headers()

    def log_message(self, *a):
        pass


class Classify(unittest.TestCase):
    def test_statuses(self):
        self.assertEqual(cpl.classify(200, "image/jpeg", b"x")[0], "ok")
        self.assertEqual(cpl.classify(200, "IMAGE/PNG", b"x")[0], "ok")
        self.assertEqual(cpl.classify(404, None, b"")[0], "not_found")
        self.assertEqual(cpl.classify(200, "text/html", b"x")[0], "not_image")
        self.assertEqual(cpl.classify(200, None, b"x")[0], "not_image")
        self.assertEqual(cpl.classify(200, "image/jpeg", b"")[0], "not_image")
        self.assertEqual(cpl.classify(503, None, b""), ("http_error", "HTTP 503"))


class Fetch(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Stub)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        cls.base = f"http://127.0.0.1:{cls.srv.server_address[1]}/photo?sid="

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()

    def test_real_http(self):
        self.assertEqual(cpl.fetch(self.base + "ok", 5)[:2], ("ok", 200))
        self.assertEqual(cpl.fetch(self.base + "missing", 5)[:2], ("not_found", 404))
        self.assertEqual(cpl.fetch(self.base + "html", 5)[:2], ("not_image", 200))
        self.assertEqual(cpl.fetch(self.base + "empty", 5)[:2], ("not_image", 200))
        self.assertEqual(cpl.fetch(self.base + "boom", 5)[:2], ("http_error", 500))

    def test_unreachable(self):
        s = socket.socket(); s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]; s.close()
        status, code, detail = cpl.fetch(f"http://127.0.0.1:{port}/x", 2)
        self.assertEqual((status, code), ("unreachable", None))
        self.assertTrue(detail)


class CheckAll(unittest.TestCase):
    def run_check(self, rows, fetcher):
        saved = []
        counts, aborted = cpl.check_all(rows, fetcher, 2, saved.extend, say=lambda *_: None)
        return counts, aborted, saved

    def test_flags_are_saved_not_skipped(self):
        rows = [("99000001", "u/ok"), ("99000002", "u/404"), ("99000003", "u/html")]
        res = {"u/ok": ("ok", 200, None), "u/404": ("not_found", 404, "HTTP 404"),
               "u/html": ("not_image", 200, "text/html")}
        counts, aborted, saved = self.run_check(rows, res.get)
        self.assertIsNone(aborted)
        self.assertEqual(counts, {"ok": 1, "not_found": 1, "not_image": 1})
        self.assertEqual({s[0]: s[2] for s in saved},
                         {"99000001": "ok", "99000002": "not_found", "99000003": "not_image"})

    def test_outage_aborts_without_saving(self):
        rows = [(f"99{i:06d}", f"u/{i}") for i in range(50)]
        counts, aborted, saved = self.run_check(rows, lambda u: ("unreachable", None, "timed out"))
        self.assertIn("no HTTP answer", aborted)
        self.assertEqual((counts, saved), ({}, []))

    def test_some_unreachable_is_not_an_outage(self):
        rows = [(f"99{i:06d}", f"u/{i}") for i in range(50)]
        fetcher = lambda u: ("ok", 200, None) if u.endswith("7") else ("unreachable", None, "reset")
        counts, aborted, saved = self.run_check(rows, fetcher)
        self.assertIsNone(aborted)
        self.assertEqual(len(saved), 50)
        self.assertEqual(counts["ok"], 5)

    def test_batches(self):
        rows = [(f"99{i:06d}", "u") for i in range(cpl.BATCH * 2 + 5)]
        batches = []
        cpl.check_all(rows, lambda u: ("ok", 200, None), 4, batches.append, say=lambda *_: None)
        self.assertEqual([len(b) for b in batches], [cpl.BATCH, cpl.BATCH, 5])


class SaveSql(unittest.TestCase):
    def test_quoting(self):
        sql = cpl.save_sql([("99000001", "http://x/?a='b'", "not_image", 200, "it's html")], 7)
        self.assertIn("'http://x/?a=''b'''", sql)
        self.assertIn("'it''s html'", sql)
        self.assertIn("ON CONFLICT (dps_nbr) DO UPDATE", sql)
        sql = cpl.save_sql([("99000001", "u", "unreachable", None, None)], 7)
        self.assertIn("'unreachable', NULL, NULL", sql)


if __name__ == "__main__":
    unittest.main()
