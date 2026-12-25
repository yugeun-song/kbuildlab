#!/usr/bin/env python3
"""Exercise QMP, console resize reconnects and serial command framing."""

import fcntl
import json
import os
import pty
import signal
import socket
import struct
import subprocess
import sys
import tempfile
import termios
import threading
import time
import unittest
from pathlib import Path

LIB = Path(__file__).resolve().parents[1] / "lib"
CLIENT = LIB / "qmp.py"
sys.path.insert(0, str(LIB))
from guestpty import Guest

GREETING = b'{"QMP":{"version":{},"capabilities":[]}}\r\n'


class QmpTests(unittest.TestCase):
    def exchange(self, serve, command="query-status", timeout=1, peer=None):
        errors = []
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            listener.listen()
            listener.settimeout(2)

            def run():
                try:
                    conn, _ = listener.accept()
                    with conn, conn.makefile("rb") as stream:
                        conn.settimeout(2)
                        serve(conn, stream)
                except (BrokenPipeError, ConnectionResetError):
                    pass
                except (AssertionError, OSError, ValueError, KeyError) as e:
                    errors.append(e)

            server = threading.Thread(target=run)
            server.start()
            try:
                args = ["--peer-pid", str(peer)] if peer is not None else []
                result = subprocess.run(
                    [
                        sys.executable,
                        "-I",
                        CLIENT,
                        "--port",
                        str(listener.getsockname()[1]),
                        "--timeout",
                        str(timeout),
                        *args,
                        command,
                    ],
                    capture_output=True,
                    check=False,
                    text=True,
                    timeout=5,
                )
            finally:
                server.join(3)
            self.assertFalse(server.is_alive())
            self.assertFalse(errors)
        return result

    def reply(self, conn, stream, name, **response):
        message = json.loads(stream.readline())
        self.assertEqual(message["execute"], name)
        if "id" in message:
            response["id"] = message["id"]
        conn.sendall(json.dumps(response).encode() + b"\r\n")

    def test_events_and_other_ids(self):
        def serve(conn, stream):
            conn.sendall(GREETING)
            self.reply(conn, stream, "qmp_capabilities", **{"return": {}})
            conn.sendall(b'{"event":"STOP"}\r\n{"id":100,"return":{"status":"prelaunch"}}\r\n')
            self.reply(conn, stream, "query-status", **{"return": {"status": "running"}})

        result = self.exchange(serve, peer=os.getpid())
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), "running")

    def test_wrong_peer(self):
        def serve(conn, stream):
            conn.sendall(GREETING)
            self.assertEqual(stream.readline(), b"")

        result = self.exchange(serve, peer=os.getppid())
        self.assertEqual(result.returncode, 1)
        self.assertIn("not owned by QEMU", result.stderr)

    def test_refused_negotiation(self):
        def serve(conn, stream):
            conn.sendall(GREETING)
            self.reply(conn, stream, "qmp_capabilities", error={"desc": "negotiation refused"})
            self.assertEqual(stream.readline(), b"")

        result = self.exchange(serve, "resume")
        self.assertEqual(result.returncode, 1)
        self.assertIn("negotiation refused", result.stderr)

    def test_peer_closes_mid_reply(self):
        def serve(conn, stream):
            conn.sendall(GREETING)
            self.reply(conn, stream, "qmp_capabilities", **{"return": {}})
            self.assertTrue(stream.readline())
            conn.sendall(b'{"return":')

        result = self.exchange(serve)
        self.assertEqual(result.returncode, 1)
        self.assertIn("closed the connection", result.stderr)
        self.assertNotIn("Traceback", result.stderr)

    def test_non_object_greeting(self):
        result = self.exchange(lambda conn, _: conn.sendall(b"null\r\n"))
        self.assertEqual(result.returncode, 1)
        self.assertIn("invalid QMP message", result.stderr)

    def test_oversized_frame(self):
        result = self.exchange(lambda conn, _: conn.sendall(b" " * (2 << 20)))
        self.assertEqual(result.returncode, 1)
        self.assertIn("exceeds the size limit", result.stderr)

    def test_deadline_with_continuous_events(self):
        def serve(conn, stream):
            conn.sendall(GREETING)
            self.reply(conn, stream, "qmp_capabilities", **{"return": {}})
            self.assertTrue(stream.readline())
            for _ in range(40):
                conn.sendall(b'{"event":"STOP"}\r\n')
                time.sleep(0.04)

        start = time.monotonic()
        result = self.exchange(serve, timeout=0.25)
        self.assertLess(time.monotonic() - start, 1.3)
        self.assertEqual(result.returncode, 1)
        self.assertIn("timed out", result.stderr)

    def test_resume_same_connection(self):
        for initial, final in (
            ("prelaunch", None),
            ("guest-panicked", None),
            ("paused", "running"),
            ("debug", "debug"),
        ):
            with self.subTest(initial=initial, final=final):

                def serve(conn, stream, initial=initial, final=final):
                    conn.sendall(GREETING)
                    self.reply(conn, stream, "qmp_capabilities", **{"return": {}})
                    self.reply(conn, stream, "query-status", **{"return": {"status": initial}})
                    if final:
                        self.reply(conn, stream, "cont", **{"return": {}})
                        self.reply(conn, stream, "query-status", **{"return": {"status": final}})
                    self.assertEqual(stream.readline(), b"")

                result = self.exchange(serve, "resume")
                self.assertEqual(result.returncode, 0 if final == "running" else 1, result.stderr)
                self.assertIn(final or initial, result.stdout + result.stderr)


class ConsoleTests(unittest.TestCase):
    def test_command_status_split_across_reads(self):
        guest = Guest.__new__(Guest)
        guest.deadline = time.monotonic() + 1
        guest.text = ""
        guest.seen = 0
        guest.send = lambda line: None
        chunks = iter(("KBLBEGIN1\noutput\nKBLEND1 1", "27\n"))

        def pump(wait):
            chunk = next(chunks, None)
            if chunk is None:
                return False
            guest.text += chunk
            return True

        guest.pump = pump
        self.assertEqual(guest.run(1, "false"), (127, "output\n"))

    def test_resize_reconnects_after_peer_closes(self):
        with tempfile.TemporaryDirectory(prefix="kbl-winsize-test-") as tmp, socket.socket(socket.AF_UNIX) as listener:
            path = os.path.join(tmp, "s")
            listener.bind(path)
            listener.listen()
            listener.settimeout(2)
            master, slave = pty.openpty()
            try:
                fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", 31, 90, 0, 0))
                helper = subprocess.Popen(
                    [sys.executable, "-I", LIB / "winsize.py", path, str(os.getpid()), str(slave)],
                    pass_fds=(slave,),
                )
                try:
                    for _ in range(2):
                        conn, _ = listener.accept()
                        with conn, conn.makefile("rb") as stream:
                            conn.settimeout(2)
                            conn.sendall(b"?")
                            self.assertEqual(stream.readline(), b"31 90\n")
                    conn, _ = listener.accept()
                    with conn, conn.makefile("rb") as stream:
                        conn.settimeout(2)
                        conn.sendall(b"?")
                        self.assertEqual(stream.readline(), b"31 90\n")
                        fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", 44, 120, 0, 0))
                        helper.send_signal(signal.SIGWINCH)
                        self.assertEqual(stream.readline(), b"44 120\n")
                finally:
                    helper.terminate()
                    try:
                        helper.wait(timeout=2)
                    except subprocess.TimeoutExpired:
                        helper.kill()
                        helper.wait(timeout=2)
            finally:
                os.close(slave)
                os.close(master)


if __name__ == "__main__":
    unittest.main()
