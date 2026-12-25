#!/usr/bin/env python3
"""Copy a device tree out of a running guest's memory, over QMP.

    dtcap.py --qmp SOCKET --addr ADDR --limit BYTES --out FILE
             [--bootargs TEXT] [--pid PID] [--timeout SECONDS]

Waits until a well-formed tree stands at ADDR and reads the same twice; with
--bootargs, until its /chosen bootargs is TEXT.  Ends without one when PID is
gone or the timeout passes.
"""

import argparse
import os
import struct
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import fdt  # noqa: E402
import qmp  # noqa: E402

INTERVAL = 0.3
REPLY_TIMEOUT = 5.0


def alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        pass
    return True


def read_guest(monitor, addr, size, scratch, deadline):
    monitor.ask("pmemsave", deadline, val=addr, size=size, filename=scratch)
    with open(scratch, "rb") as f:
        data = f.read(size + 1)
    if len(data) != size:
        raise OSError("short or oversized QMP memory dump")
    return data


def sample(args, scratch, deadline):
    with qmp.Monitor(args.qmp, deadline) as monitor:
        head = read_guest(monitor, args.addr, fdt.HEADER, scratch, deadline)
        magic, total = struct.unpack_from(">II", head)
        if magic != fdt.MAGIC or not fdt.HEADER < total <= args.limit:
            return None
        blob = read_guest(monitor, args.addr, total, scratch, deadline)
    tree = fdt.parse(blob)
    if args.bootargs is not None:
        chosen = tree.node("/chosen")
        if chosen is None or chosen.text("bootargs") != args.bootargs:
            return None
    return blob


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--qmp", required=True)
    ap.add_argument("--addr", required=True, type=lambda v: int(v, 0))
    ap.add_argument("--limit", required=True, type=lambda v: int(v, 0))
    ap.add_argument("--out", required=True)
    ap.add_argument("--bootargs")
    ap.add_argument("--pid", type=int)
    ap.add_argument("--timeout", type=float)
    a = ap.parse_args()
    try:
        end = qmp.deadline_after(a.timeout) if a.timeout is not None else float("inf")
    except ValueError as e:
        ap.error(str(e))
    if a.pid is not None and a.pid <= 0:
        ap.error("--pid must be positive")

    last = None
    with tempfile.TemporaryDirectory(prefix=".kbl-dt-", dir=os.path.dirname(os.path.abspath(a.out))) as tmp:
        scratch = os.path.join(tmp, "memory")
        while True:
            now = time.monotonic()
            if now >= end or (a.pid is not None and not alive(a.pid)):
                return 1
            time.sleep(min(INTERVAL, end - now))
            try:
                blob = sample(a, scratch, min(end, qmp.deadline_after(REPLY_TIMEOUT)))
            except (OSError, ValueError):
                blob = None
            if blob is not None and blob == last:
                if time.monotonic() >= end or (a.pid is not None and not alive(a.pid)):
                    return 1
                os.replace(scratch, a.out)
                return 0
            last = blob


if __name__ == "__main__":
    sys.exit(main())
