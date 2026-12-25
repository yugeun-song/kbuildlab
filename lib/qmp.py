#!/usr/bin/env python3
"""Query or resume a running guest over its QEMU monitor."""

import argparse
import json
import math
import os
import socket
import struct
import sys
import time

MAX_MESSAGE = 1 << 20


class CommandError(OSError):
    pass


def deadline_after(seconds: float) -> float:
    if not math.isfinite(seconds) or seconds <= 0:
        raise ValueError("the timeout must be a positive, finite number")
    return time.monotonic() + seconds


class Monitor:
    def __init__(self, endpoint: str | tuple[str, int], deadline: float, peer_pid: int | None = None):
        family = socket.AF_UNIX if isinstance(endpoint, str) else socket.AF_INET
        self.sock = socket.socket(family, socket.SOCK_STREAM)
        self.buffer = bytearray()
        self.sequence = 0
        try:
            self.set_timeout(deadline)
            self.sock.connect(endpoint)
            if not isinstance(self.receive(deadline).get("QMP"), dict):
                raise ConnectionError("invalid QMP greeting")
            if peer_pid is not None:
                self.check_peer(peer_pid)
            self.ask("qmp_capabilities", deadline)
        except BaseException:
            self.close()
            raise

    def close(self):
        self.sock.close()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def check_peer(self, pid: int):
        if self.sock.family == socket.AF_UNIX:
            credentials = self.sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i"))
            if struct.unpack("3i", credentials)[0] == pid:
                return
        else:

            def proc_address(endpoint):
                ip, port = endpoint
                encoded_ip = int.from_bytes(socket.inet_aton(ip), sys.byteorder)
                return f"{encoded_ip:08X}:{port:04X}"

            local = proc_address(self.sock.getpeername())
            remote = proc_address(self.sock.getsockname())
            with open(f"/proc/{pid}/net/tcp") as table:
                inode = next((row[9] for row in map(str.split, table) if row[1:4] == [local, remote, "01"]), None)
            if inode and inode != "0":
                with os.scandir(f"/proc/{pid}/fd") as entries:
                    for entry in entries:
                        try:
                            if os.readlink(entry.path) == f"socket:[{inode}]":
                                return
                        except FileNotFoundError:
                            continue
        raise ConnectionError(f"the QMP connection is not owned by QEMU pid {pid}")

    def set_timeout(self, deadline: float):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("the QMP monitor timed out")
        self.sock.settimeout(remaining)

    def receive(self, deadline: float) -> dict:
        start = 0
        while True:
            self.set_timeout(deadline)
            end = self.buffer.find(b"\n", start)
            if end >= 0:
                if end >= MAX_MESSAGE:
                    raise ConnectionError("QMP message exceeds the size limit")
                line = self.buffer[:end]
                del self.buffer[: end + 1]
                try:
                    message = json.loads(line)
                except (ValueError, RecursionError) as e:
                    raise ConnectionError("invalid JSON from the QMP monitor") from e
                if not isinstance(message, dict):
                    raise ConnectionError("invalid QMP message")
                return message
            start = len(self.buffer)
            if start >= MAX_MESSAGE:
                raise ConnectionError("QMP message exceeds the size limit")
            data = self.sock.recv(min(65536, MAX_MESSAGE - start))
            if not data:
                raise ConnectionError("the QMP monitor closed the connection")
            self.buffer.extend(data)

    def ask(self, name: str, deadline: float, **arguments):
        self.sequence += 1
        request = {"execute": name, "id": self.sequence}
        if arguments:
            request["arguments"] = arguments
        try:
            self.set_timeout(deadline)
            self.sock.sendall(json.dumps(request).encode() + b"\n")
            while True:
                message = self.receive(deadline)
                if message.get("id") != self.sequence:
                    if "error" in message and "id" not in message:
                        raise ConnectionError("QMP rejected the request without a command ID")
                    continue
                if "error" in message:
                    error = message["error"]
                    if not isinstance(error, dict) or not isinstance(error.get("desc"), str):
                        raise ConnectionError("invalid QMP error reply")
                    raise CommandError(f"{name}: {error['desc']}")
                if "return" in message:
                    return message["return"]
                raise ConnectionError(f"invalid QMP reply to {name}")
        except CommandError:
            raise
        except OSError:
            self.close()
            raise

    def status(self, deadline: float) -> str:
        status = self.ask("query-status", deadline)
        if not isinstance(status, dict) or not isinstance(status.get("status"), str) or not status["status"]:
            raise ConnectionError("invalid QMP query-status reply")
        return status["status"]


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    endpoint = ap.add_mutually_exclusive_group(required=True)
    endpoint.add_argument("--port", type=int)
    endpoint.add_argument("--socket")
    ap.add_argument("--peer-pid", type=int)
    ap.add_argument("--timeout", type=float, default=5.0)
    ap.add_argument("name", choices=("query-status", "cont", "resume"))
    args = ap.parse_args()
    try:
        if args.port is not None and not 1 <= args.port <= 65535:
            raise ValueError("the QMP port must be between 1 and 65535")
        deadline = deadline_after(args.timeout)
        address = args.socket if args.socket is not None else ("127.0.0.1", args.port)
        with Monitor(address, deadline, args.peer_pid) as monitor:
            if args.name == "query-status":
                print(monitor.status(deadline))
            elif args.name == "cont":
                monitor.ask("cont", deadline)
                print("OK")
            else:
                state = monitor.status(deadline)
                if state == "running":
                    print("already running")
                elif state in ("paused", "debug"):
                    monitor.ask("cont", deadline)
                    state = monitor.status(deadline)
                    if state != "running":
                        raise CommandError(f"the guest did not reach running (runstate {state})")
                    print("runstate now running")
                else:
                    raise CommandError(f"cannot resume a guest in runstate {state}")
    except (OSError, ValueError, OverflowError) as e:
        print(e, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
