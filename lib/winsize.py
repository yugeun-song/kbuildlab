#!/usr/bin/env python3
import fcntl
import os
import select
import signal
import socket
import struct
import sys
import termios
import time


def size(fd):
    try:
        rows, cols = struct.unpack("HHHH", fcntl.ioctl(fd, termios.TIOCGWINSZ, bytes(8)))[:2]
    except OSError:
        return None
    return (rows, cols) if rows and cols else None


def alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        pass
    return True


def connect(path, pid):
    while alive(pid):
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            sock.settimeout(0.5)
            sock.connect(path)
            return sock
        except OSError:
            sock.close()
            time.sleep(0.05)
    return None


def serve(sock, tty, pid, wake_r):
    sent, guest, asked = None, False, False
    while alive(pid):
        ready, _, _ = select.select([sock, wake_r], [], [], 1.0)
        if wake_r in ready:
            os.read(wake_r, 4096)
        if sock in ready:
            data = sock.recv(256)
            if not data:
                return
            if b"?" in data:
                guest = asked = True
        now = size(tty)
        if guest and now and (asked or now != sent):
            sock.sendall(b"%d %d\n" % now)
            sent, asked = now, False


def main():
    if len(sys.argv) != 4:
        sys.exit("usage: winsize.py SOCKET QEMU_PID TTY_FD")
    path, pid, tty = sys.argv[1], int(sys.argv[2]), int(sys.argv[3])
    wake_r, wake_w = os.pipe2(os.O_NONBLOCK | os.O_CLOEXEC)
    previous_fd = signal.set_wakeup_fd(wake_w)
    previous_handler = signal.signal(signal.SIGWINCH, lambda *_: None)
    try:
        while (sock := connect(path, pid)) is not None:
            with sock:
                try:
                    serve(sock, tty, pid, wake_r)
                except OSError:
                    pass
            time.sleep(0.05)
    finally:
        signal.signal(signal.SIGWINCH, previous_handler)
        signal.set_wakeup_fd(previous_fd)
        os.close(wake_r)
        os.close(wake_w)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
