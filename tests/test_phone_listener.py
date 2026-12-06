"""Phone access: one Agent Relay window owns the phone port. A second window must be refused, not share it (a shared port sends the phone to either window at
random, and a pairing code lives in one window only)."""
import pathlib
import socket
import sys
import tempfile
import unittest
from http.server import BaseHTTPRequestHandler
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "dashboard"))
import appapi  # noqa: E402
import phone  # noqa: E402


class Quiet(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200); self.end_headers(); self.wfile.write(b"ok")

    def log_message(self, *args):
        pass


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


class Listener(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.port = free_port()
        patches = [mock.patch.object(appapi, "APPDATA", pathlib.Path(self.tmp.name)),
                   mock.patch.object(phone, "_load", return_value={"enabled": True, "port": self.port, "devices": []})]
        for p in patches:
            p.start(); self.addCleanup(p.stop)
        phone._listener.update(server=None, thread=None, port=None, error="")
        self.addCleanup(phone.stop_listener)

    def test_a_second_listener_on_the_same_port_is_refused_with_a_plain_message(self):
        self.assertEqual(phone.start_listener(Quiet), "")
        other = phone._exclusive_server()
        with self.assertRaises(OSError):
            other(("0.0.0.0", self.port), Quiet)               # what a second window would try
        # the first window still answers
        with socket.create_connection(("127.0.0.1", self.port), timeout=5) as c:
            c.sendall(b"GET / HTTP/1.0\r\n\r\n")
            self.assertIn(b"200", c.recv(100))

    def test_the_error_names_the_other_window(self):
        phone.start_listener(Quiet)
        saved = dict(phone._listener)
        phone._listener.update(server=None, thread=None, port=None, error="")      # as in a second process: it has no listener of its own
        message = phone.start_listener(Quiet)
        phone._listener.update(saved)
        self.assertIn("another Agent Relay window", message)


if __name__ == "__main__":
    unittest.main()
