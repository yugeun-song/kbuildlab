#!/usr/bin/env python3
"""Boot a tree on one profile and record what its kernel bound.

    drvlive.py boot --tree TREE --qmp-port N --vmlinux FILE --bound OUT [--walk OUT] -- RUN-OPTION...
    drvlive.py walk --qmp-port N --vmlinux FILE --scratch FILE --out FILE

boot logs in on the console, lists every bound device from sysfs, prints the
kernel's taint there for drivers.py dmesg, has walk read the drivers through
QEMU's monitor when --walk is given, and powers the guest off.  walk reads the
driver core with drgn: each driver's bus, name, address, owning module and bound
devices; the cpuidle and cpufreq drivers in use; and the loaded modules.
"""

import argparse
import json
import os
import re
import subprocess
import sys
import time

here = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, here)

PAGE = 4096
TRIES = 20
PAUSE = 0.05
HALT_GRACE = 15
HALTED = re.compile(r"reboot: (?:Power down|System halted)")
BOUND = (
    "for d in /sys/bus/*/devices/*; do l=$(readlink $d/driver 2>/dev/null) || continue; "
    'b=${d#/sys/bus/}; printf \'KBLB|%s|%s|%s\\n\' "${b%%/*}" "${d##*/}" "${l##*/}"; done; '
    "printf 'KBLT|%s\\n' \"$(cat /proc/sys/kernel/tainted)\""
)


def free_port():
    import socket

    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def power_off(guest):
    """Status of the run once the guest powered off.  A machine whose firmware
    cannot power it off (sifive_u: OpenSBI has no system reset there) halts with
    its file systems unmounted and qemu running; that qemu is stopped here."""
    guest.send("poweroff")
    halted = None
    while True:
        if not guest.pump(1.0):
            break
        if halted is None and HALTED.search(guest.text):
            halted = time.monotonic()
        if halted is not None and time.monotonic() - halted > HALT_GRACE:
            guest.kill()
            return 0
        if time.monotonic() > guest.deadline:
            raise RuntimeError("timed out waiting for the guest to power off")
    return guest.wait()


def cmd_boot(a):
    from guestpty import Guest

    a.qmp_port = a.qmp_port or free_port()

    guest = Guest(a.tree, ["--qmp-port", str(a.qmp_port)] + a.options, a.timeout)
    rc = 1
    try:
        guest.login()
        status, out = guest.run(0, BOUND)
        if status:
            raise RuntimeError("listing the bound devices ended with status %d" % status)
        rows = sorted(
            {
                (p[1], p[2], "|".join(p[3:]))
                for p in (line.split("|") for line in out.splitlines())
                if p[0] == "KBLB" and len(p) >= 4
            }
        )
        with open(a.bound, "w", encoding="utf-8") as f:
            f.writelines("\t".join(r) + "\n" for r in rows)
        rc = 0
        if a.walk:
            r = subprocess.run(
                [
                    sys.executable,
                    "-I",
                    os.path.abspath(__file__),
                    "walk",
                    "--qmp-port",
                    str(a.qmp_port),
                    "--vmlinux",
                    a.vmlinux,
                    "--scratch",
                    a.walk + ".page",
                    "--out",
                    a.walk,
                ],
                timeout=max(0.001, guest.deadline - time.monotonic()),
            )
            rc = r.returncode
        if power_off(guest) != 0:
            rc = rc or 1
    except (RuntimeError, subprocess.TimeoutExpired) as e:
        print("drvlive: %s" % e, file=sys.stderr)
        print("\n".join(guest.text.splitlines()[-20:]), file=sys.stderr)
        rc = 1
    finally:
        guest.kill()
        if a.log:
            with open(a.log, "w", encoding="utf-8") as f:
                f.write(guest.text)
    return rc


def cmd_walk(a):
    import drgn
    import live
    import qmp
    from drgn import cast, container_of
    from drgn.helpers.linux.list import list_for_each_entry

    class Reader(live.Monitor):
        cpu = None

        def page(self, address):
            if address in self.pages:
                return self.pages[address]
            last = "no CPU of the guest translates it"
            for attempt in range(TRIES):
                if attempt:
                    time.sleep(PAUSE)
                order = [self.cpu] + [c for c in self.cpus if c != self.cpu] if self.cpu is not None else self.cpus
                for cpu in order:
                    try:
                        self.ask("memsave", val=address, size=PAGE, filename=self.scratch, **{"cpu-index": cpu})
                        with open(self.scratch, "rb") as f:
                            data = f.read(PAGE + 1)
                    except qmp.CommandError as e:
                        last = str(e)
                        continue
                    if len(data) == PAGE:
                        self.cpu = cpu
                        self.pages[address] = data
                        return data
            raise drgn.FaultError("qemu does not read %#x of the kernel's memory (%s)" % (address, last), address)

    mon = None
    try:
        mon = Reader([("127.0.0.1", a.qmp_port)], a.scratch)
        prog = drgn.Program()
        made = prog.extra_module("vmlinux", create=True)
        module = made[0] if isinstance(made, tuple) else made
        module.try_file(a.vmlinux, force=True)
        banner = prog.symbol("linux_banner").address
        mon.cpus = [int(c["cpu-index"]) for c in mon.ask("query-cpus-fast")]
        for cpu in mon.cpus:
            mon.cpu = cpu
            mon.pages.clear()
            try:
                if mon.read(banner, 13, 0, False) == b"Linux version":
                    break
            except drgn.FaultError:
                pass
        else:
            raise live.Unread("no CPU of the guest maps the kernel at %#x" % banner)
        mon.pages.clear()
        prog.add_memory_segment(0, 0xFFFFFFFFFFFFFFFF, mon.read, False)
        build = live.identify(prog, module, mon, a.vmlinux)

        def text(o):
            try:
                return o.string_().decode(errors="replace") if o else ""
            except drgn.FaultError:
                return "?"

        def klist(kl, typ, member):
            for node in list_for_each_entry("struct klist_node", kl.k_list.address_of_(), "n_node"):
                if not int(cast("unsigned long", node.n_klist)) & 1:
                    yield container_of(node, typ, member)

        def owner(o):
            try:
                return text(o.owner.name) if o.owner else ""
            except (AttributeError, LookupError):
                return ""

        drivers = []
        for kobj in list_for_each_entry("struct kobject", prog["bus_kset"].list.address_of_(), "entry"):
            sp = container_of(kobj, "struct subsys_private", "subsys.kobj")
            bus = text(sp.bus.name)
            for priv in klist(sp.klist_drivers, "struct driver_private", "knode_bus"):
                drv = priv.driver
                devices = [
                    text(dp.device.kobj.name)
                    for dp in klist(priv.klist_devices, "struct device_private", "knode_driver")
                ]
                drivers.append(
                    {
                        "bus": bus,
                        "driver": text(drv.name),
                        "addr": int(cast("unsigned long", drv)),
                        "owner": owner(drv),
                        "devices": devices,
                    }
                )
        uses = []
        for kind, names in (("cpuidle", ("cpuidle_curr_driver",)), ("cpufreq", ("cpufreq_driver",))):
            for name in names:
                try:
                    p = prog[name]
                except (KeyError, LookupError):
                    continue
                if p:
                    uses.append(
                        {"kind": kind, "name": text(p.name), "addr": int(cast("unsigned long", p)), "owner": owner(p)}
                    )
        if not any(u["kind"] == "cpuidle" for u in uses):
            try:
                from drgn.helpers.linux.cpumask import for_each_online_cpu
                from drgn.helpers.linux.percpu import per_cpu

                seen = set()
                for cpu in for_each_online_cpu(prog):
                    p = per_cpu(prog["cpuidle_drivers"], cpu)
                    if p and int(p) not in seen:
                        seen.add(int(p))
                        uses.append({"kind": "cpuidle", "name": text(p.name), "addr": int(p), "owner": owner(p)})
            except (KeyError, LookupError):
                pass
        mods = [text(m.name) for m in list_for_each_entry("struct module", prog["modules"].address_of_(), "list")]
        with open(a.out, "w", encoding="utf-8") as f:
            json.dump({"build": build, "drivers": drivers, "uses": uses, "modules": mods}, f, indent=1)
        print(
            "walk         %d drivers, %d bound, %d modules"
            % (len(drivers), sum(1 for d in drivers if d["devices"]), len(mods))
        )
        return 0
    except (live.Unread, OSError, drgn.FaultError, LookupError) as e:
        print("drvlive: the guest's driver core is not read: %s" % e, file=sys.stderr)
        return 2
    finally:
        if mon is not None:
            mon.close()


def main(argv):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("boot")
    b.add_argument("--tree", required=True)
    b.add_argument("--qmp-port", type=int, required=True)
    b.add_argument("--vmlinux", required=True)
    b.add_argument("--bound", required=True)
    b.add_argument("--walk")
    b.add_argument("--log")
    b.add_argument("--timeout", type=float, default=float(os.environ.get("KBL_GUEST_TIMEOUT", "1800")))
    b.add_argument("options", nargs="*")
    w = sub.add_parser("walk")
    w.add_argument("--qmp-port", type=int, required=True)
    w.add_argument("--vmlinux", required=True)
    w.add_argument("--scratch", required=True)
    w.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    return cmd_boot(a) if a.cmd == "boot" else cmd_walk(a)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
