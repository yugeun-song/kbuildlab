#!/usr/bin/env python3
"""Run what presets/soft/subsystems.config turns on: each subsystem does real work in a guest
while gdb stands on the kernel function that does it.

    subsystems-guest.py TREE [--only WORD[,WORD...]] [--set main|virtio|cxl] [--list] [-- RUN-OPTION...]

A case passes when its commands say what they should and gdb's breakpoint is hit meanwhile.  A
case whose symbols the tree's .config has off is skipped, and says which.  The sets differ in the
machine that they boot: main has the machine's IOMMU, an edu and an igb device; virtio has
virtio-iommu, virtio-mem and virtio-pmem; cxl has a CXL host bridge with a type 3 device, and
on arm64 boots by ACPI, through the UEFI firmware that QEMU's descriptors name.

    KBL_GUEST_TIMEOUT   seconds that one boot may take (default 1800)
    KBL_GUEST_LOG       directory that receives the consoles
"""

import functools
import http.server
import importlib.util
import os
import re
import select
import signal
import subprocess
import sys
import tempfile
import threading
import time

here = os.path.dirname(os.path.abspath(__file__))
repo = os.path.dirname(here)
sys.path.insert(0, os.path.join(repo, "lib"))
import treeinfo  # noqa: E402
from guestpty import ANSI, Guest  # noqa: E402

spec = importlib.util.spec_from_file_location("gdb_guest", os.path.join(here, "gdb-guest.py"))
gdb_guest = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gdb_guest)

TIMEOUT = float(os.environ.get("KBL_GUEST_TIMEOUT", "1800"))
CASE_TIMEOUT = 120
SHELL_WIDTH = 900

# What the guest runs, one function for each action that no command of the root file system does.
GUEST_SIDE = r'''
import ctypes, fcntl, glob, hashlib, mmap, os, socket, struct, sys, threading, time

def write(path, text):
    with open(path, "w") as f:
        f.write(text)

def read(path):
    with open(path) as f:
        return f.read().strip()

def find(vendor, device):
    for d in sorted(glob.glob("/sys/bus/pci/devices/*")):
        if read(d + "/vendor") == vendor and read(d + "/device") == device:
            return os.path.basename(d)
    raise SystemExit("no PCI device %s:%s" % (vendor, device))

def to_vfio(bdf):
    d = "/sys/bus/pci/devices/" + bdf
    if os.path.exists(d + "/driver"):
        write(d + "/driver/unbind", bdf)
    write(d + "/driver_override", "vfio-pci")
    write("/sys/bus/pci/drivers_probe", bdf)
    assert os.readlink(d + "/driver").endswith("vfio-pci")

IO = lambda nr: (ord(";") << 8) | nr
VFIO = lambda nr: IO(100 + nr)
IOVA = 0x100000

def edu_dma(device, buffer):
    """The edu device copies a page into itself and back to the page after it, by IOVA."""
    def region(index):
        info = bytearray(struct.pack("<IIIIQQ", 32, 0, index, 0, 0, 0))
        fcntl.ioctl(device, VFIO(8), info)
        return struct.unpack("<IIIIQQ", info)[4:]
    _, config = region(7)
    command, = struct.unpack("<H", os.pread(device, 2, config + 4))
    os.pwrite(device, struct.pack("<H", command | 6), config + 4)
    size, offset = region(0)
    bar = mmap.mmap(device, size, offset=offset)
    register = lambda at: ctypes.c_uint32.from_buffer(bar, at)
    assert register(0).value & 0xFF == 0xED, hex(register(0).value)
    pattern = os.urandom(4096)
    buffer[:4096] = pattern
    for source, target, command in ((IOVA, 0x40000, 1), (0x40000, IOVA + 4096, 3)):
        register(0x80).value, register(0x88).value = source, target
        register(0x90).value = 4096
        register(0x98).value = command
        while register(0x98).value & 1:
            time.sleep(0.01)
    print("DMA", "matches" if buffer[4096:8192] == pattern else "DIFFERS")

def vfio_cdev():
    bdf = find("0x1234", "0x11e8")
    to_vfio(bdf)
    node = os.listdir("/sys/bus/pci/devices/%s/vfio-dev" % bdf)[0]
    iommufd = os.open("/dev/iommu", os.O_RDWR)
    device = os.open("/dev/vfio/devices/" + node, os.O_RDWR)
    fcntl.ioctl(device, VFIO(18), bytearray(struct.pack("<IIiI", 16, 0, iommufd, 0)))
    space = bytearray(struct.pack("<III", 12, 0, 0))
    fcntl.ioctl(iommufd, IO(0x81), space)
    ioas = struct.unpack("<III", space)[2]
    fcntl.ioctl(device, VFIO(19), bytearray(struct.pack("<III", 12, 0, ioas)))
    buffer = mmap.mmap(-1, 8192)
    at = ctypes.addressof(ctypes.c_char.from_buffer(buffer))
    fcntl.ioctl(iommufd, IO(0x85), bytearray(struct.pack("<IIIIQQQ", 40, 7, ioas, 0, at, 8192, IOVA)))
    edu_dma(device, buffer)

def vfio_group():
    bdf = find("0x1234", "0x11e8")
    to_vfio(bdf)
    group = os.path.basename(os.readlink("/sys/bus/pci/devices/%s/iommu_group" % bdf))
    container = os.open("/dev/vfio/vfio", os.O_RDWR)
    g = os.open("/dev/vfio/" + group, os.O_RDWR)
    status = bytearray(struct.pack("<II", 8, 0))
    fcntl.ioctl(g, VFIO(3), status)
    assert struct.unpack("<II", status)[1] & 1, "the group is not viable"
    fcntl.ioctl(g, VFIO(4), struct.pack("<i", container))
    fcntl.ioctl(container, VFIO(2), 3)
    buffer = mmap.mmap(-1, 8192)
    at = ctypes.addressof(ctypes.c_char.from_buffer(buffer))
    fcntl.ioctl(container, VFIO(13), bytearray(struct.pack("<IIQQQ", 32, 3, at, IOVA, 8192)))
    edu_dma(fcntl.ioctl(g, VFIO(6), bytearray(bdf.encode() + b"\0")), buffer)

def aer():
    for d in sorted(glob.glob("/sys/bus/pci_express/devices/*:pcie*")):
        if os.path.exists(d + "/driver") and os.readlink(d + "/driver").endswith("/aer"):
            port = os.path.basename(d).rsplit(":", 1)[0]
            break
    else:
        raise SystemExit("no root port with AER")
    domain, bus, rest = port.split(":")
    dev, fn = rest.split(".")
    record = struct.pack("<BBBxIIIIIII", int(bus, 16), int(dev, 16), int(fn), 0, 0x40, 0, 0, 0, 0, int(domain, 16))
    with open("/dev/aer_inject", "wb", buffering=0) as f:
        f.write(record)
    time.sleep(1)
    print("injected at", port)

def poison():
    page = mmap.mmap(-1, 4096)
    page[:4] = b"KBL!"
    page.madvise(100)  # MADV_HWPOISON
    print("poisoned")

def benchmark():
    bdf = find("0x1234", "0x11e8")
    d = "/sys/bus/pci/devices/" + bdf
    if os.path.exists(d + "/driver"):
        write(d + "/driver/unbind", bdf)
    write(d + "/driver_override", "\n")  # a case before this one may have named vfio-pci
    driver = "/sys/bus/pci/drivers/dma_map_benchmark"
    write(driver + "/new_id", "1234 11e8")
    request = bytearray(struct.pack("=4Q2Ii4IB75x", 0, 0, 0, 0, 2, 1, -1, 32, 0, 0, 1, 0))
    try:
        with open("/sys/kernel/debug/dma_map_benchmark") as f:
            fcntl.ioctl(f, 3 << 30 | len(request) << 16 | ord("d") << 8 | 1, request)
        mapped, _, unmapped = struct.unpack_from("=3Q", request)
        print("a page took %.1f us to map, %.1f us to unmap" % (mapped / 10, unmapped / 10))
    finally:
        write(driver + "/remove_id", "1234 11e8")
        write(d + "/driver/unbind", bdf)

def zones():
    disks = [d for d in glob.glob("/sys/block/nvme*") if os.path.exists("/dev/" + os.path.basename(d))]
    disk, = [d for d in disks if read(d + "/queue/zoned") == "host-managed"]
    report = bytearray(struct.pack("=QII", 0, 32, 0) + bytes(32 * 64))
    with open("/dev/" + os.path.basename(disk), "rb") as f:
        fcntl.ioctl(f, 3 << 30 | 16 << 16 | 0x12 << 8 | 130, report)
    n, = struct.unpack_from("=I", report, 8)
    size, = struct.unpack_from("=Q", report, 16 + 8)
    print("%d zones of %d MiB, %s in sysfs" % (n, size >> 11, read(disk + "/queue/nr_zones")))

def dmaheap():
    heap = os.open("/dev/dma_heap/system", os.O_RDWR | os.O_CLOEXEC)
    request = bytearray(struct.pack("<QIIQ", 1 << 20, 0, os.O_RDWR | os.O_CLOEXEC, 0))
    fcntl.ioctl(heap, 0xC0184800, request)
    fd = struct.unpack("<QIIQ", request)[1]
    memory = mmap.mmap(fd, 1 << 20)
    memory[:5] = b"heap!"
    print("dma-buf holds", memory[:5].decode(), os.readlink("/proc/self/fd/%d" % fd))

def rds():
    a, b = (socket.socket(21, socket.SOCK_SEQPACKET) for _ in range(2))
    a.bind(("10.9.0.1", 4000))
    b.bind(("10.9.0.1", 4001))
    a.sendto(b"over RDS", ("10.9.0.1", 4001))
    print(b.recvfrom(64)[0].decode())

def netlink(s, family, command, attribute, value):
    """One generic netlink request with one attribute; the answer's attributes."""
    a = struct.pack("=HH", 4 + len(value), attribute) + value
    body = struct.pack("=BBH", command, 1, 0) + a + bytes(-len(a) % 4)
    s.send(struct.pack("=IHHII", 16 + len(body), family, 5, 1, 0) + body)
    said = s.recv(65536)
    kind, = struct.unpack_from("=H", said, 4)
    if kind == 2 and struct.unpack_from("=i", said, 16)[0]:
        raise OSError(-struct.unpack_from("=i", said, 16)[0], "netlink")
    at, found = 20, {}
    while kind != 2 and at + 4 <= struct.unpack_from("=I", said)[0]:
        size, which = struct.unpack_from("=HH", said, at)
        found[which] = said[at + 4 : at + size]
        at += size + (-size % 4)
    return found

def smc_id():
    """SMC over memory (SMC-D) wants an ID that the administrator gave (SMC_NETLINK_ADD_UEID)."""
    s = socket.socket(socket.AF_NETLINK, socket.SOCK_RAW, 16)
    family, = struct.unpack("=H", netlink(s, 16, 3, 2, b"SMC_GEN_NETLINK\0")[1])
    s = socket.socket(socket.AF_NETLINK, socket.SOCK_RAW, 16)
    try:
        netlink(s, family, 10, 1, b"KBUILDLAB".ljust(32) + b"\0")
    except FileExistsError:
        pass

def smc():
    # Python knows no address of this family; it is that of IPv4.
    libc = ctypes.CDLL(None, use_errno=True)
    address = struct.pack("=H", 2) + struct.pack(">H", 5005) + socket.inet_aton("127.0.0.1") + bytes(8)
    def call(f, s):
        if f(s.fileno(), address, 16):
            raise OSError(ctypes.get_errno(), f.__name__)
    server = socket.socket(43, socket.SOCK_STREAM, 0)
    call(libc.bind, server)
    server.listen()
    def echo():
        c = socket.socket(43, socket.SOCK_STREAM, 0, fileno=libc.accept(server.fileno(), None, None))
        c.sendall(c.recv(64).upper())
        time.sleep(1)
    t = threading.Thread(target=echo, daemon=True)
    t.start()
    c = socket.socket(43, socket.SOCK_STREAM, 0)
    call(libc.connect, c)
    c.sendall(b"over smc")
    print(c.recv(64).decode())
    t.join(10)

def corescheduling():
    libc = ctypes.CDLL(None, use_errno=True)
    r = libc.prctl(62, 1, 0, 0, 0)  # PR_SCHED_CORE, PR_SCHED_CORE_CREATE
    cookie = ctypes.c_ulong()
    libc.prctl(62, 0, 0, 0, ctypes.byref(cookie))
    try:
        smt = read("/sys/devices/system/cpu/smt/active") == "1"
    except OSError:
        smt = False
    if smt:
        print("cookie", "set" if r == 0 and cookie.value else "no: errno %d" % ctypes.get_errno())
    else:
        print("no SMT in this machine, and", "refused" if ctypes.get_errno() == 19 else "NOT REFUSED")

def compare(a, b, size):
    data = os.urandom(int(size))
    fd = os.open(a, os.O_RDWR | os.O_SYNC)
    os.pwrite(fd, data, 0)
    os.fsync(fd)
    os.posix_fadvise(fd, 0, 0, os.POSIX_FADV_DONTNEED)
    there = os.pread(fd, len(data), 0)
    behind = open(b, "rb").read(len(data))
    print("blocks", "match" if there == data == behind else "DIFFER")

globals()[sys.argv[1]](*sys.argv[2:])
'''

SCX = r"""
#include "vmlinux.h"
#include <bpf/bpf_helpers.h>
#include <bpf/bpf_tracing.h>
char _license[] SEC("license") = "GPL";
SEC("struct_ops/kbl_enqueue")
void BPF_PROG(kbl_enqueue, struct task_struct *p, u64 flags)
{
	INSERT(p, SCX_DSQ_GLOBAL, SCX_SLICE_DFL, flags);
}
SEC(".struct_ops.link")
struct sched_ext_ops kbl_ops = { .enqueue = (void *)kbl_enqueue, .name = "kbl" };
"""

ROCE = (
    "rdma link show | grep -q rxe0 || { modprobe -q rdma_rxe; ip link set eth1 up; ip addr add 10.9.0.1/24 dev eth1; "
    "rdma link add rxe0 type rxe netdev eth1; }; "
)
NVMET = (
    "modprobe -q -a nvmet_{t} nvme_{t};cd /sys/kernel/config/nvmet && truncate -s 16M /tmp/{t}.img && mkdir subsystems/{t} && "
    "echo 1 >subsystems/{t}/attr_allow_any_host && mkdir subsystems/{t}/namespaces/1 && "
    "echo -n /tmp/{t}.img >subsystems/{t}/namespaces/1/device_path && echo 1 >subsystems/{t}/namespaces/1/enable && "
    "mkdir ports/{p} && echo {t} >ports/{p}/addr_trtype && echo ipv4 >ports/{p}/addr_adrfam && "
    "echo 10.9.0.1 >ports/{p}/addr_traddr && echo {p} >ports/{p}/addr_trsvcid && "
    "ln -s /sys/kernel/config/nvmet/subsystems/{t} ports/{p}/subsystems/{t}; cd /"
)
NVME = (
    "nvme connect -t {t} -n {t} -a 10.9.0.1 -s {p} && sleep 2 && udevadm settle; "
    'for n in /sys/class/nvme/nvme*; do [ "$(cat $n/subsysnqn)" = {t} ] && d=$(ls -d $n/nvme*n1 | head -1); done; '
    "d=$(basename $d | sed 's/c[0-9]*n/n/'); python3 /tmp/k.py compare /dev/$d /tmp/{t}.img 1048576; "
    "nvme disconnect -n {t}"
)


class Case:
    """set: the machine; model: the QEMU device, or machine.OPTION, that it works on; needs: symbols; before:
    commands that prepare; does: the commands that work while gdb waits at one of the functions;
    says: what they must print; monitor: what QEMU is told once they have begun; asks: what the
    tree must say, as (architecture or None, file, text, why the case fails without)."""

    def __init__(self, name, needs, functions, does, says, before="", set="main", model=None, monitor=None, asks=()):
        self.name, self.needs, self.functions = name, needs.split(), functions.split()
        self.does, self.says, self.before, self.set = does, says, before.rstrip("; "), set
        self.model, self.monitor, self.asks = model, monitor, asks

    def lacks(self, arch, on, models, source):
        """Why the case cannot run, or None."""
        off = [s for s in self.needs if s not in on]
        if off:
            return "off: " + " ".join(off)
        if self.model is not None and self.model not in models:
            return "QEMU has no %s for %s" % (self.model.replace("machine.", "machine option "), arch)
        for only, path, text, why in self.asks:
            if only in (None, arch):
                with open(os.path.join(source, path)) as f:
                    if text not in f.read():
                        return why
        return None


VFIO_ASKS = (
    "riscv64",
    "drivers/iommu/riscv/iommu.c",
    "IOMMU_CAP_CACHE_COHERENCY",
    "this release's RISC-V IOMMU driver does not say that DMA is coherent, and VFIO then takes no device",
)
CASES = [
    Case(
        "iommu: a disk's DMA is mapped",
        "IOMMU_API IOMMU_DMA",
        "dma_iova_link iommu_dma_map_phys iommu_dma_map_page __iommu_dma_map iommu_dma_map_sg",
        "ls /sys/kernel/iommu_groups | wc -l; dd if=$(findmnt -no SOURCE / || echo /dev/vda) of=/dev/null bs=1M count=8 "
        "skip=64 iflag=direct 2>&1 | grep out",
        r"^[1-9]\d*\n8\+0 records out",
        asks=[
            (
                "arm64",
                "drivers/iommu/of_iommu.c",
                "pci_for_each_dma_alias",
                "this release attaches no PCI device to the IOMMU of a device tree",
            )
        ],
    ),
    Case(
        "vfio: a device handed to user space through iommufd copies memory by IOVA",
        "VFIO_PCI IOMMUFD VFIO_DEVICE_CDEV",
        "iommufd_ioas_map",
        "python3 /tmp/k.py vfio_cdev",
        r"DMA matches",
        "echo Y >/sys/module/iommufd/parameters/allow_unsafe_interrupts",
        asks=[VFIO_ASKS],
    ),
    Case(
        "vfio: the same through a group and a type 1 container",
        "VFIO_PCI VFIO_IOMMU_TYPE1",
        "vfio_iommu_type1_ioctl vfio_dma_do_map",
        "python3 /tmp/k.py vfio_group",
        r"DMA matches",
        "echo Y >/sys/module/vfio_iommu_type1/parameters/allow_unsafe_interrupts",
    ),
    Case(
        "iommu: the machine's own page table takes the mapping",
        "VFIO_PCI VFIO_IOMMU_TYPE1",
        "intel_iommu_map_pages arm_smmu_map_pages riscv_iommu_map_pages arm_smmu_map pt_iommu_vtdss_map_pages "
        "pt_iommu_riscv_64_map_pages pt_iommu_vtdss_map_range pt_iommu_riscv_64_map_range iommu_map",
        "python3 /tmp/k.py vfio_group",
        r"DMA matches",
    ),
    Case(
        "dma: the kernel measures its own mappings",
        "DMA_MAP_BENCHMARK",
        "map_benchmark_thread",
        "python3 /tmp/k.py benchmark",
        r"a page took \d",
    ),
    Case(
        "pcie: an injected error reaches AER",
        "PCIEAER PCIEAER_INJECT",
        "aer_isr aer_isr_one_error",
        "dmesg -C; python3 /tmp/k.py aer; dmesg | grep -i aer",
        r"AER: (?:Multiple )?[Cc]orrect",
    ),
    Case(
        "pcie: a device is plugged in",
        "HOTPLUG_PCI_PCIE",
        "pciehp_configure_device acpiphp_enable_slot enable_slot",
        "sleep 8; lspci -n -d 1234:11e8 | wc -l",
        r"^2\n",
        monitor="device_add edu,bus=kblhp,id=kblhot",
    ),
    Case(
        "pcie: its slot is powered off",
        "HOTPLUG_PCI_PCIE",
        "pciehp_sysfs_disable_slot acpiphp_disable_slot disable_slot",
        "b=$(lspci -Dn -d 1234:11e8 | tail -1 | cut -d. -f1); s=$(grep -l $b /sys/bus/pci/slots/*/address | head -1); "
        "echo 0 >${s%/address}/power; sleep 6; lspci -n -d 1234:11e8 | wc -l",
        r"^1\n",
    ),
    Case(
        "pcie: SR-IOV makes two virtual functions of an NVMe disk",
        "PCI_IOV BLK_DEV_NVME IOMMU_API",
        "sriov_enable pci_enable_sriov",
        "d=$(dirname $(grep -l '^[1-9]' /sys/bus/pci/drivers/nvme/*/sriov_totalvfs)); echo 0 >$d/sriov_drivers_autoprobe; "
        "echo 2 >$d/sriov_numvfs; ls -d $d/virtfn* | wc -l; ls -d $d/virtfn*/iommu_group | wc -l; echo 0 >$d/sriov_numvfs",
        r"^2\n2\n",
        model="nvme",
        asks=[(None, "drivers/nvme/host/pci.c", "sriov_configure", "this release's NVMe driver turns no SR-IOV on")],
    ),
    Case(
        "pcie: SR-IOV makes two virtual functions of a network card that VFIO holds",
        "PCI_IOV VFIO_PCI",
        "sriov_enable pci_enable_sriov",
        "d=/sys/bus/pci/devices/$(lspci -Dn -d 8086:10c9 | cut -d' ' -f1); [ -e $d/driver ] && basename $d >$d/driver/unbind; "
        "echo vfio-pci >$d/driver_override; basename $d >/sys/bus/pci/drivers_probe; "
        "echo 2 >$d/sriov_numvfs; lspci -n -d 8086:10ca | wc -l; ls -d $d/virtfn*/iommu_group | wc -l; echo 0 >$d/sriov_numvfs",
        r"^2\n2\n",
        "echo Y >/sys/module/vfio_pci/parameters/enable_sriov; echo Y >/sys/module/vfio_pci_core/parameters/enable_sriov",
        asks=[
            VFIO_ASKS,
            (None, "drivers/vfio/pci/vfio_pci.c", "sriov_configure", "this release's vfio-pci turns no SR-IOV on"),
        ],
    ),
    Case(
        "pcie: the endpoint framework takes a function through configfs",
        "PCI_ENDPOINT_CONFIGFS PCI_EPF_TEST",
        "pci_epf_create pci_epf_make",
        "cd /sys/kernel/config/pci_ep/functions/pci_epf_test && mkdir func1 && ls func1 | grep -c vendorid; rmdir func1; cd /",
        r"^1\n",
    ),
    Case(
        "rdma: a client writes to a server through verbs on Ethernet",
        "INFINIBAND RDMA_RXE INFINIBAND_ADDR_TRANS",
        "rxe_requester rxe_sender",
        "rping -s -a 10.9.0.1 -C 3 & sleep 1; rping -c -a 10.9.0.1 -C 3 -v; wait",
        r"(?s)ping data: rdma-ping-0.*rdma-ping-2",
        ROCE,
    ),
    Case(
        "rdma: verbs measure a write",
        "INFINIBAND_USER_ACCESS RDMA_RXE",
        "rxe_responder rxe_receiver",
        "ib_write_bw -d rxe0 -s 4096 -n 200 -F >/dev/null & sleep 2; ib_write_bw -d rxe0 -s 4096 -n 200 -F 10.9.0.1 | "
        "grep '^ 4096'; wait",
        r"4096 +200 ",
        ROCE,
    ),
    Case(
        "rdma: management datagrams have a device",
        "INFINIBAND_USER_MAD RDMA_RXE",
        "ib_umad_open",
        "cat </dev/null >/dev/infiniband/umad0 && ls /sys/class/infiniband_mad",
        r"umad0",
        ROCE,
    ),
    Case(
        "nvme: a zoned namespace reports its zones",
        "BLK_DEV_ZONED BLK_DEV_NVME",
        "nvme_ns_report_zones",
        "python3 /tmp/k.py zones",
        r"16 zones of 4 MiB, 16 in sysfs",
        model="nvme-ns",
    ),
    Case(
        "nvme: a namespace over TCP keeps what is written",
        "NVME_TCP NVME_TARGET_TCP",
        "nvme_tcp_queue_rq",
        NVME.format(t="tcp", p=4420),
        r"blocks match",
        ROCE + NVMET.format(t="tcp", p=4420),
    ),
    Case(
        "nvme: a namespace over RDMA keeps what is written",
        "NVME_RDMA NVME_TARGET_RDMA RDMA_RXE",
        "nvme_rdma_queue_rq",
        NVME.format(t="rdma", p=4421),
        r"blocks match",
        ROCE + NVMET.format(t="rdma", p=4421),
    ),
    Case(
        "rdma: a block device over RTRS keeps what is written",
        "BLK_DEV_RNBD_CLIENT BLK_DEV_RNBD_SERVER RDMA_RXE",
        "rtrs_clt_request rnbd_queue_rq",
        "c=$(ls -d /sys/class/rnbd?client/ctl | head -1); "
        "echo 'sessname=kbl path=ip:10.9.0.1 device_path=/dev/loop7 access_mode=rw' >$c/map_device; sleep 2; "
        "python3 /tmp/k.py compare /dev/rnbd0 /tmp/rnbd.img 1048576; echo normal >/sys/block/rnbd0/rnbd/unmap_device",
        r"blocks match",
        ROCE
        + "modprobe -q -a rnbd_client rnbd_server; truncate -s 16M /tmp/rnbd.img; losetup /dev/loop7 /tmp/rnbd.img",
    ),
    Case(
        "rdma: RDS delivers a datagram",
        "RDS",
        "rds_sendmsg",
        "python3 /tmp/k.py rds",
        r"over RDS",
        ROCE + "modprobe -q -a rds rds_rdma rds_tcp",
    ),
    Case(
        "rdma: an SMC socket delivers both ways",
        "SMC",
        "smc_tx_sendmsg",
        "python3 /tmp/k.py smc",
        r"OVER SMC",
        "modprobe -q smc; python3 /tmp/k.py smc_id",
    ),
    Case(
        "vdpa: a simulated network device appears on the virtio bus",
        "VDPA_SIM_NET VIRTIO_VDPA",
        "vdpasim_create vdpasim_net_dev_add",
        "vdpa dev add name kbl mgmtdev vdpasim_net && sleep 2; ls /sys/bus/vdpa/devices; readlink /sys/bus/vdpa/devices/kbl/driver; "
        "vdpa dev del kbl",
        r"kbl\n(?s:.*)virtio_vdpa",
        "modprobe -q -a vdpa_sim_net virtio_vdpa",
    ),
    Case(
        "memory: a poisoned page is taken out of use",
        "MEMORY_FAILURE",
        "memory_failure",
        "dmesg -C; python3 /tmp/k.py poison; sleep 1; dmesg | grep -i 'memory failure'; grep HardwareCorrupted /proc/meminfo",
        r"[Mm]emory failure(?s:.*)HardwareCorrupted: +[1-9]",
    ),
    Case(
        "dma: a heap hands out a buffer that user space maps",
        "DMABUF_HEAPS_SYSTEM",
        "system_heap_allocate",
        "python3 /tmp/k.py dmaheap",
        r"dma-buf holds heap! .*dmabuf",
    ),
    Case(
        "sched: a scheduler written in BPF runs the machine",
        "SCHED_CLASS_EXT DEBUG_INFO_BTF",
        "scx_enable_workfn scx_enable bpf_scx_reg scx_root_enable_workfn",
        "bpftool struct_ops register /tmp/scx.o /sys/fs/bpf >/dev/null; sleep 1; cat /sys/kernel/sched_ext/state "
        "/sys/kernel/sched_ext/root/ops; rm -f /sys/fs/bpf/kbl_ops; sleep 1; cat /sys/kernel/sched_ext/state",
        r"enabled\nkbl\ndisabled",
    ),
    Case(
        "bpf: the guest reads its own configuration, as libbpf does",
        "IKCONFIG_PROC",
        "ikconfig_read_current",
        "zcat /proc/config.gz | grep -cE '^CONFIG_[A-Z0-9_]+=y'",
        r"^\d{3,}\n",
    ),
    Case(
        "sched: core scheduling gives a task a cookie",
        "SCHED_CORE",
        "sched_core_share_pid",
        "python3 /tmp/k.py corescheduling",
        r"cookie set|no SMT in this machine, and refused",
    ),
    Case(
        "virtio-iommu: a disk's DMA is mapped",
        "VIRTIO_IOMMU",
        "viommu_map_pages viommu_map",
        "ls /sys/kernel/iommu_groups | wc -l; dd if=$(findmnt -no SOURCE / || echo /dev/vda) of=/dev/null bs=1M count=8 "
        "skip=64 iflag=direct 2>&1 | grep out",
        r"^[1-9]\d*\n8\+0 records out",
        set="virtio",
        model="virtio-iommu-pci",
    ),
    Case(
        "virtio-mem: memory is plugged at run time",
        "VIRTIO_MEM",
        "virtio_mem_sbm_plug_and_add_mb virtio_mem_bbm_plug_and_add_bb virtio_mem_mb_add virtio_mem_add_memory "
        "virtio_mem_send_plug_request",
        "a=$(cat /tmp/memory); for i in $(seq 90); do "
        "b=$(awk '/MemTotal/ { print $2 }' /proc/meminfo); [ $((b - a)) -gt 900000 ] && echo a gigabyte more && break; "
        "sleep 1; done; echo $a then $b",
        r"a gigabyte more",
        "echo online >/sys/devices/system/memory/auto_online_blocks; awk '/MemTotal/ { print $2 }' /proc/meminfo >/tmp/memory",
        set="virtio",
        model="virtio-mem-pci",
        monitor="qom-set vm0 requested-size 1G",
    ),
    Case(
        "virtio-pmem: persistent memory keeps what is written",
        "VIRTIO_PMEM",
        "virtio_pmem_flush async_pmem_flush",
        "ls /dev/pmem0 && mkfs.ext4 -q -F /dev/pmem0 && mkdir -p /mnt/p && mount /dev/pmem0 /mnt/p && echo kept >/mnt/p/f && "
        "sync && umount /mnt/p && mount /dev/pmem0 /mnt/p && cat /mnt/p/f; umount /mnt/p",
        r"kept",
        set="virtio",
        model="virtio-pmem-pci",
    ),
    Case(
        "cxl: a type 3 device answers through its mailbox",
        "CXL_PCI CXL_ACPI CXL_MEM CXL_PORT",
        "__cxl_pci_mbox_send_cmd cxl_pci_mbox_send",
        "cd /sys/bus/cxl/devices; d=$(basename $(dirname $(readlink -f mem0))); p=/sys/bus/pci/drivers/cxl_pci; "
        "echo $d >$p/unbind; ls -d mem* 2>/dev/null | wc -l; echo $d >$p/bind; sleep 2; cat mem*/ram/size; ls -d endpoint* | wc -l; cd /",
        r"^0\n0x20000000\n1\n",
        set="cxl",
        model="machine.cxl",
    ),
    Case(
        "cxl: a region of a type 3 device becomes memory",
        "CXL_PCI CXL_ACPI CXL_REGION",
        "cxl_region_probe",
        "cd /sys/bus/cxl/devices; m=$(ls -d mem* | head -1); e=$(ls -d endpoint* | head -1); d=decoder${e#endpoint}.0; "
        "echo ram >$d/mode; echo $((1<<28)) >$d/dpa_size; r=$(cat decoder0.0/create_ram_region); "
        "echo $r >decoder0.0/create_ram_region; echo 256 >$r/interleave_granularity; echo 1 >$r/interleave_ways; "
        "echo $((1<<28)) >$r/size; echo $d >$r/target0; echo 1 >$r/commit; echo $r >/sys/bus/cxl/drivers/cxl_region/bind; "
        "cat $r/commit $r/mode; ls /sys/bus/dax/devices; cd /",
        r"(?s)1\nram\n.*dax",
        set="cxl",
        model="machine.cxl",
        asks=[
            (
                "arm64",
                ".config",
                "# CONFIG_ARM64_VA_BITS_39 is not set",
                "the CXL window lies at 1 TiB, and the kernel maps no more than 256 GiB with 39-bit addresses",
            )
        ],
    ),
]
# The options of kbuildlab run, and what goes to QEMU with the device model that it is for: a
# group whose model this QEMU does not have for the architecture stays out.
MACHINES = {
    "main": (
        ["--emulate", "--iommu", "--pcie-device", "edu", "--pcie-device", "igb"],
        {
            "pcie-root-port": "-device pcie-root-port,id=kblhp,chassis=90,slot=90",
            "nvme": "-device pcie-root-port,id=kblnv,chassis=91,slot=91 -device nvme-subsys,id=kblsub "
            "-blockdev driver=null-co,node-name=kblz,size=67108864,read-zeroes=on "
            "-device nvme,id=kblvfs,serial=kblsriov,subsys=kblsub,bus=kblnv,sriov_max_vfs=2,sriov_vq_flexible=4,"
            "sriov_vi_flexible=2 -device nvme-ns,bus=kblvfs,drive=kblz,nsid=1,zoned=on,zoned.zone_size=4M,"
            "zoned.zone_capacity=4M",
        },
    ),
    "virtio": (
        ["--emulate", "--no-iommu", "--no-dtb", "--mem", "4G,slots=4,maxmem=12G"],
        {
            "virtio-mem-pci": "-object memory-backend-ram,id=kblvm,size=2G "
            "-device virtio-mem-pci,id=vm0,memdev=kblvm,requested-size=0",
            "virtio-pmem-pci": "-object memory-backend-ram,id=kblpm,size=256M,share=on -device virtio-pmem-pci,memdev=kblpm",
            "virtio-iommu-pci": "-device virtio-iommu-pci",
        },
    ),
    "cxl": (
        ["--mem", "4G,slots=4,maxmem=12G"],
        {
            "machine.cxl": "-machine cxl=on -object memory-backend-ram,id=kblcxl,share=on,size=512M "
            "-device pxb-cxl,bus_nr=12,bus=pcie.0,id=kblhb -device cxl-rp,port=0,bus=kblhb,id=kblrp,chassis=77,slot=9 "
            "-device cxl-type3,bus=kblrp,volatile-memdev=kblcxl,id=kblt3 "
            "-machine cxl-fmw.0.targets.0=kblhb,cxl-fmw.0.size=4G",
        },
    ),
}


class Quiet(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


def bpf_object(source, arch, out):
    """The scheduler for this very kernel, or why there is none."""
    vmlinux = os.path.join(source, "vmlinux")
    header = subprocess.run(["bpftool", "btf", "dump", "file", vmlinux, "format", "c"], capture_output=True, text=True)
    if header.returncode:
        return "bpftool: " + header.stderr.strip()[-200:]
    # resolve_btfids of 7.5's merge window names the arena's attribute with the word around
    # it, which libbpf then writes twice.
    types = re.sub(r"__attribute__\(\((__attribute__\(\(\w+\(\d+\)\)\))\)\)", r"\1", header.stdout)
    with open(os.path.join(out, "vmlinux.h"), "w") as f:
        f.write(types)
    helpers = subprocess.run(
        [
            os.path.join(source, "scripts/bpf_doc.py"),
            "--header",
            "--file",
            os.path.join(source, "include/uapi/linux/bpf.h"),
        ],
        capture_output=True,
        text=True,
    )
    with open(os.path.join(out, "bpf_helper_defs.h"), "w") as f:
        f.write(helpers.stdout)
    insert = "scx_bpf_dsq_insert" if re.search(r"\bscx_bpf_dsq_insert\(", header.stdout) else "scx_bpf_dispatch"
    with open(os.path.join(out, "scx.c"), "w") as f:
        f.write(SCX.replace("INSERT", insert))
    target = {"x86_64": "x86", "arm64": "arm64", "riscv64": "riscv"}[arch]
    words = ["clang", "-g", "-O2", "-w", "-target", "bpf", "-D__TARGET_ARCH_" + target, "-I", out, "-I"]
    words += [os.path.join(source, "tools/lib"), "-c", os.path.join(out, "scx.c"), "-o", os.path.join(out, "scx.o")]
    with tempfile.TemporaryDirectory() as include:
        os.symlink(os.path.join(source, "tools/lib/bpf"), os.path.join(include, "bpf"))
        run = subprocess.run([*words, "-I", include], capture_output=True, text=True)
    return "clang: " + run.stderr.strip()[-400:] if run.returncode else None


class Gdb(gdb_guest.Gdb):
    """One that writes down what it says, and does not wait for an answer for ever."""

    def __init__(self, tree, port, log):
        self.log = open(log, "w", buffering=1) if log else None
        super().__init__(tree, port)

    def read(self, wait):
        if select.select([self.fd], [], [], wait)[0]:
            said = ANSI.sub("", os.read(self.fd, 65536).decode("utf-8", "replace"))
            self.text += said
            if self.log:
                self.log.write(said)

    def answer(self):
        self.asked += 1
        mark = "KBLEND%d" % self.asked
        self.send('python print("KBL" + "END%d")' % self.asked)
        return self.until(mark)

    def until(self, mark):
        end = time.monotonic() + CASE_TIMEOUT
        while mark not in self.text:
            if time.monotonic() > end:
                raise RuntimeError("gdb gave no prompt:\n" + self.text[-2000:])
            self.read(1)
        said, _, self.text = self.text.partition(mark)
        return said

    def stop(self):
        """Interrupt the guest, which has run for a moment at least: a Ctrl-C that comes
        before gdb has resumed it is lost.  The terminal drops what gdb has not read by then."""
        time.sleep(0.5)
        os.write(self.fd, gdb_guest.INTERRUPT)
        return self.answer()


class Console(Guest):
    """One that writes down what its console says as it says it."""

    log = None

    def pump(self, wait):
        had = len(self.text)
        alive = super().pump(wait)
        if self.log:
            self.log.write(self.text[had:])
        return alive


class Lab:
    def __init__(self, tree, arch, machine, models, options, work, log):
        self.port = gdb_guest.free_port()
        ours, groups = MACHINES[machine]
        extra = options[: options.index("--")] if "--" in options else options
        rest = options[options.index("--") + 1 :] if "--" in options else []
        qemu = [w for model, words in groups.items() if model in models for w in words.split()] + rest
        self.qmp = os.path.join(work, "monitor")
        qemu += ["-chardev", "socket,id=kblmon,path=%s,server=on,wait=off" % self.qmp, "-mon", "chardev=kblmon"]
        if machine == "main" and arch == "x86_64":
            ours = [*ours, "--smp", "4,cores=2,threads=2"]
        if machine == "cxl" and arch == "arm64":
            # The CXL window wants more address bits than the smallest cores have.
            found = subprocess.run(
                [sys.executable, os.path.join(repo, "lib", "qemufw.py"), "uefi", "qemu-system-aarch64", "virt"],
                capture_output=True,
                text=True,
                check=True,
            )
            ours = [*ours, "--boot", "direct", "--no-dtb"]
            qemu = ["-bios", found.stdout.split("\n")[0], "-cpu", "neoverse-n2", *qemu]
        self.guest = Console(tree, ["--port", str(self.port), *ours, *extra, "--", *qemu], TIMEOUT)
        if log:
            self.guest.log = open(log + ".console", "w", buffering=1)
        self.gdb = None
        self.count = 0
        self.tree = tree
        self.log = log

    def start(self, url):
        self.guest.login()
        self.guest.run(0, "stty cols %d; dmesg -n 1; export NO_COLOR=1" % SHELL_WIDTH)
        self.guest.run(
            0,
            "for m in configfs:/sys/kernel/config bpf:/sys/fs/bpf debugfs:/sys/kernel/debug; do "
            "mountpoint -q ${m#*:} || mount -t ${m%:*} none ${m#*:}; done",
        )
        for name in ("k.py", "scx.o"):
            self.guest.run(0, "wget -q -O /tmp/%s %s/%s" % (name, url, name))
        self.gdb = Gdb(self.tree, self.port, self.log and self.log + ".gdb")
        self.gdb.ask("set context-sections ''")  # pwndbg's, which gdbtools may have loaded

    def monitor(self, command):
        import socket

        with socket.socket(socket.AF_UNIX) as s:
            s.connect(self.qmp)
            s.sendall(command.encode() + b"\n")
            time.sleep(0.5)

    def do(self, case):
        """What the case printed, and gdb's backtrace of the first stop or None."""
        gdb, guest = self.gdb, self.guest
        if case.before:
            gdb.send("continue")
            rest, guest.deadline = guest.deadline, time.monotonic() + CASE_TIMEOUT
            guest.run(self.next(), case.before)
            guest.deadline = rest
            gdb.stop()
        known = [f for f in case.functions if "No symbol" not in gdb.ask("info address " + f)]
        if not known:
            return "", None, "no function of %s is in the kernel" % " ".join(case.functions)
        gdb.ask("delete")
        for f in known:
            gdb.ask("break " + f)
        n = self.next()
        begin, end = "KBLBEGIN%d\n" % n, r"KBLEND%d (\d+)\n" % n
        stops = None
        gdb.send("continue")
        guest.send("echo KBL''BEGIN%d; { %s; } 2>&1; echo KBL''END%d $?" % (n, case.does, n))
        gdb.asked += 1
        mark = "KBLEND%d" % gdb.asked
        gdb.send('python print("KBL" + "END%d")' % gdb.asked)
        limit = time.monotonic() + CASE_TIMEOUT
        start = None
        while True:
            if start is None and begin in guest.text[guest.seen :]:
                start = guest.text.index(begin, guest.seen) + len(begin)
                if case.monitor:
                    self.monitor(case.monitor)
            done = start is not None and re.search(end, guest.text[start:])
            if stops is None and mark in gdb.text:
                gdb.text = gdb.text.partition(mark)[2]
                stops = gdb.ask("bt 8")
                gdb.ask("delete")
                gdb.send("continue")
            if done:
                break
            if time.monotonic() > limit:
                gdb.stop()
                stuck = gdb.ask("thread apply all bt 6")
                gdb.ask("delete")
                gdb.send("continue")
                said = guest.text[start or guest.seen :]
                os.write(guest.fd, gdb_guest.INTERRUPT)
                guest.deadline, rest = time.monotonic() + 30, guest.deadline
                guest.run(self.next(), "true")
                guest.deadline = rest
                gdb.stop()
                return said, stops, "did not end within %d s\n%s" % (CASE_TIMEOUT, stuck)
            guest.pump(0.1)
            gdb.read(0)
        said = guest.text[start : start + done.start()]
        guest.seen = start + done.end()
        gdb.stop()
        gdb.ask("delete")
        return said, stops, None

    def next(self):
        self.count += 1
        return self.count

    def close(self):
        if self.gdb is not None:
            self.gdb.quit()
        self.guest.kill()
        if self.log:
            print("the console and gdb's side are in %s.*" % self.log)


def device_models(arch):
    qemu = "qemu-system-" + {"arm64": "aarch64"}.get(arch, arch)
    said = subprocess.run([qemu, "-machine", "none", "-device", "help"], capture_output=True, text=True, check=True)
    models = set(re.findall(r'^name "([^"]+)"', said.stdout, re.M))
    # -machine help leaves this one out: ask a machine that never runs.
    machine = "q35" if arch == "x86_64" else "virt"
    said = subprocess.run(
        [qemu, "-machine", machine + ",cxl=on", "-S", "-display", "none", "-monitor", "stdio"],
        input="quit\n",
        capture_output=True,
        text=True,
    )
    return models | {"machine.cxl"} if said.returncode == 0 else models


def frames(stop):
    return re.findall(r"^#\d+ +(?:0x[0-9a-f]+ (?:\[PAC\] )?in )?([\w.$]+)", stop or "", re.M)


def main(argv):
    options = argv[argv.index("--") + 1 :] if "--" in argv else []
    words = argv[: argv.index("--")] if "--" in argv else argv
    only, sets, tree, listing = [], [], None, False
    while words:
        w = words.pop(0)
        if w in ("--only", "--set") and words:
            (only if w == "--only" else sets).extend(words.pop(0).split(","))
        elif w == "--list":
            listing = True
        elif tree is None and not w.startswith("-"):
            tree = w
        else:
            print(__doc__.strip())
            return 2
    if listing:
        for c in CASES:
            print("%-7s %s  [%s]" % (c.set, c.name, " ".join(c.needs)))
        return 0
    if tree is None:
        print(__doc__.strip())
        return 2
    tid = treeinfo.resolve(tree)
    if tid is None:
        print("subsystems-guest.py: no registered tree is called %s" % tree, file=sys.stderr)
        return 2
    conf = os.path.join(treeinfo.TREES, os.path.basename(tid))
    source, arch = treeinfo.norm_src(treeinfo.conf_get(conf, "SRC")), treeinfo.conf_get(conf, "ARCH")
    with open(os.path.join(source, ".config")) as f:
        on = set(re.findall(r"^CONFIG_(\w+)=[ym]$", f.read(), re.M))
    models = device_models(arch)
    passed = failed = skipped = 0
    log = os.environ.get("KBL_GUEST_LOG")
    with tempfile.TemporaryDirectory(prefix="kbl-subsystems.") as work:
        with open(os.path.join(work, "k.py"), "w") as f:
            f.write(GUEST_SIDE)
        no_bpf = bpf_object(source, arch, work) if "SCHED_CLASS_EXT" in on else "off"
        handler = functools.partial(Quiet, directory=work)
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        for machine in MACHINES:
            if sets and machine not in sets:
                continue
            todo = []
            for c in CASES:
                if c.set != machine or (only and not any(w in c.name for w in only)):
                    continue
                lacks = c.lacks(arch, on, models, source)
                if lacks:
                    skipped += 1
                    print("skip  %s: %s" % (c.name, lacks))
                else:
                    todo.append(c)
            if not todo:
                continue
            lab = Lab(tree, arch, machine, models, options, work, log and os.path.join(log, "%s-%s" % (tree, machine)))
            try:
                lab.start("http://10.0.2.2:%d" % server.server_port)
                for c in todo:
                    began = time.monotonic()
                    said, stop, why = lab.do(c)
                    ok = why is None and stop is not None and re.search(c.says, said) is not None
                    if "BPF" in c.name and not ok and no_bpf:
                        why = no_bpf
                    passed += ok
                    failed += not ok
                    print("%s  %s (%d s)" % ("ok  " if ok else "FAIL", c.name, time.monotonic() - began))
                    print("        gdb: %s" % (" <- ".join(frames(stop)[:6]) or "no stop"))
                    if not ok:
                        print("        %s\n%s" % (why or "said:", said[-1800:]))
                    sys.stdout.flush()
            finally:
                lab.close()
        server.shutdown()
    print("%d passed, %d failed, %d skipped" % (passed, failed, skipped))
    return 1 if failed or not passed else 0


if __name__ == "__main__":
    # A test that is told to end takes its guest with it.
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))
    sys.exit(main(sys.argv[1:]))
