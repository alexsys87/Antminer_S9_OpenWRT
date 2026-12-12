#!/usr/bin/env python3
"""Boot the Antminer S9 OpenWrt SD card image in QEMU and check the system.

The image is started the way QemuLauncher (https://github.com/alexsys87/QemuLauncher)
starts a Zynq-7000 card "through U-Boot", on AMD/Xilinx's QEMU
(https://github.com/Xilinx/qemu, machine arm-generic-fdt-7series, built from
the board's device tree):

- QEMU does not run the SPL (BOOT.BIN sets up the DDR controller QEMU does not
  model), so U-Boot proper is taken from u-boot.img (the data after the 64-byte
  legacy header) and started in the SPL's place at its entry point;
- the boot mode pins say SD card (-boot mode=5) and the SLCR registers are
  written as the FSBL/SPL leaves them;
- CPU1 is parked in a WFI loop until Linux releases it;
- the board is built from the DTB inside fit.itb (the kernel's own DTB).

From there U-Boot runs boot.scr from the FAT partition, which loads fit.itb,
and OpenWrt boots from the SquashFS partition. The test then logs in on the
serial console (ttyPS0 = UART1) and runs the checks listed in CHECKS.

The PL (FPGA) is not emulated: loading system.bit fails in QEMU and boot.scr
goes on without it, as it does on a board without a bitstream.

Usage:
  s9_qemu_test.py --qemu PATH/qemu-system-aarch64 --image openwrt-...-sdcard.img.gz \
      [--workdir DIR] [--timeout SECONDS]
Needs mtools (mcopy). Exit status 0 when every check passed.
"""

import argparse
import os
import re
import select
import shutil
import socket
import struct
import subprocess
import sys
import time
import zlib

# SLCR registers as the FSBL leaves them (the values QemuLauncher and PetaLinux use).
# The PLL and CPU clock values are those of the board's ps7_init (U-Boot SPL):
# ARM PLL x40 = 1333 MHz, CPU 666 MHz. With the reset values the kernel sees
# a 433 MHz CPU, outside its operating points, and cpufreq fails with -EBUSY.
FSBL_REGISTER_WRITES = [
    (0xF8000008, 0xDF0D),      # SLCR_UNLOCK
    (0xF8000100, 0x28008),     # ARM_PLL_CTRL: x40
    (0xF8000104, 0x20008),     # DDR_PLL_CTRL: x32
    (0xF8000120, 0x1F000200),  # ARM_CLK_CTRL: ARM PLL / 2, all CPU clocks on
    (0xF8000140, 0x500801),    # GEM0_RCLK/clock control
    (0xF800012C, 0x1ED044D),   # APER_CLK_CTRL: peripheral clocks on
    (0xF8000108, 0x1E008),     # IO_PLL_CTRL
    (0xF8000910, 0xF),         # LVL_SHFTR_EN
]
SECONDARY_PARK_ADDRESS = 0xFFFFFFF0
# wfi; b <wfi> (little-endian words 0xe320f003, 0xeafffffd)
SECONDARY_PARK_CODE = 0xEAFFFFFDE320F003

PROMPT = "root@OpenWrt:"
# Console silences while booting: reported from 5 s, a hang from 30 s
CONSOLE_PAUSE_REPORT = 5.0
CONSOLE_PAUSE_MAX = 30.0
ANSI_ESCAPE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")

# name, shell command, check(output) -> error text or None
CHECKS = []
# An error text that starts with SKIP is a check QEMU cannot run.
SKIP = "SKIP: "


# busybox ash in OpenWrt edits at most 512 characters per line
# (FEATURE_EDITING_MAX_LEN): a longer command never ends. A check may give a
# list of commands; they run one after another in the same shell.
MAX_COMMAND = 480


def check(name, command, timeout=60):
    commands = command if isinstance(command, list) else [command]
    for c in commands:
        assert len(c) <= MAX_COMMAND, f"check '{name}': command of {len(c)} characters"

    def register(func):
        CHECKS.append((name, commands, func, timeout))
        return func
    return register


# Filled in by main(): the OpenWrt release the image must be (--expect-release)
# and the kernel series of the target (KERNEL_PATCHVER of its Makefile).
EXPECTED = {"release": None, "kernel": None}
TARGET_MAKEFILE = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                               "..", "..", "openwrt", "target", "linux", "zynq", "Makefile")


def target_kernel_series():
    with open(TARGET_MAKEFILE) as f:
        m = re.search(r"^KERNEL_PATCHVER:=(\S+)", f.read(), re.M)
    return m.group(1) if m else None


@check("OpenWrt release and kernel",
       '. /etc/openwrt_release; echo "release=$DISTRIB_RELEASE"; echo "kernel=$(uname -r)"')
def _release(out):
    found = dict(re.findall(r"^(release|kernel)=(\S*)", out, re.M))
    release, kernel = found.get("release", ""), found.get("kernel", "")
    want = EXPECTED["release"]
    if want and release != want.lstrip("v"):
        return f"OpenWrt {release or '?'}, expected {want.lstrip('v')}"
    series = EXPECTED["kernel"]
    if series and not (kernel == series or kernel.startswith(series + ".")):
        return f"kernel {kernel or '?'}, expected {series}.x"
    return None


@check("device tree model", "cat /proc/device-tree/model; echo")
def _model(out):
    if "AntMiner S9" not in out:
        return "model is not the Antminer S9 device tree"
    return None


@check("memory 512 MiB", "grep MemTotal /proc/meminfo")
def _memory(out):
    m = re.search(r"MemTotal:\s+(\d+) kB", out)
    if not m:
        return "no MemTotal"
    kb = int(m.group(1))
    # The kernel reserves a little; anything above 512 MiB means a wrong memory node.
    if not 400 * 1024 < kb <= 512 * 1024:
        return f"MemTotal is {kb} kB, expected up to 512 MiB"
    return None


@check("root filesystem", "mount")
def _rootfs(out):
    if not re.search(r"/dev/root on /rom type squashfs", out):
        return "SquashFS is not mounted on /rom"
    if not re.search(r"overlayfs:/overlay on / type overlay", out):
        return "the overlay is not mounted on /"
    if re.search(r"on /overlay type tmpfs", out):
        return "the overlay is in RAM (tmpfs): settings are lost on reboot"
    return None


# NAND layout shared with U-Boot (mtdparts) and nand_install: (name, offset, size)
NAND_LAYOUT = [
    ("boot", 0x0, 0x100000), ("u-boot", 0x100000, 0x200000),
    ("env", 0x300000, 0x80000), ("script", 0x380000, 0x80000),
    ("fpga", 0x400000, 0x280000), ("kernel", 0x680000, 0x1000000),
    ("rootfs", 0x1680000, 0xE980000),
]


@check("NAND partitions", "cat /proc/mtd")
def _mtd(out):
    found = re.findall(r'mtd(\d+): ([0-9a-f]+) [0-9a-f]+ "([^"]+)"', out)
    if not found:
        # The pl35x model of QEMU has no PrimeCell ID, so Linux does not
        # probe the NAND controller; the layout is checked in the DTB instead.
        return SKIP + "no NAND in QEMU (pl35x model without PrimeCell ID)"
    names = [(name, int(size, 16)) for _, size, name in found]
    expected = [(name, size) for name, _, size in NAND_LAYOUT]
    if names != expected:
        return f"partitions {names}, expected {expected}"
    return None


@check("PL clocks FCLK0..3 on",
       "mount -t debugfs none /sys/kernel/debug 2>/dev/null; grep fclk /sys/kernel/debug/clk/clk_summary")
def _fclk(out):
    # name, enable count, prepare count, ...: a clock that is not enabled
    # was switched off by "clk: Disabling unused clocks" and the PL stops.
    counts = {f[0]: f[1] for f in (line.split() for line in out.splitlines())
              if len(f) > 2 and re.fullmatch(r"fclk\d", f[0])}
    if not counts:
        return SKIP + "no clk_summary in debugfs"
    off = [name for name in ("fclk0", "fclk1", "fclk2", "fclk3") if counts.get(name, "0") == "0"]
    if off:
        return f"switched off: {', '.join(off)}"
    return None


@check("PL UIO devices", "ls /sys/class/uio; cat /sys/class/uio/uio*/name")
def _uio(out):
    if "uio0" not in out:
        return "no UIO devices for the generic-uio nodes"
    return None


@check("U-Boot environment (fw_printenv)", "fw_printenv ethaddr 2>&1; ls /boot/")
def _fw_env(out):
    # SD boot: the environment is uboot.env on the FAT partition (/boot),
    # where boot.scr saved the MAC address on the first boot.
    if "Cannot parse config file" in out or "Failed to find NVMEM" in out:
        return "no /etc/fw_env.config"
    if not re.search(r"^ethaddr=([0-9a-f]{2}:){5}[0-9a-f]{2}$", out, re.M):
        return "fw_printenv shows no ethaddr"
    if "boot.scr" not in out:
        return "the FAT partition is not mounted on /boot"
    return None


@check("Ethernet", "ip link show eth0")
def _eth(out):
    if "eth0:" not in out:
        return "no eth0"
    return None


@check("LEDs", "ls /sys/class/leds")
def _leds(out):
    missing = [n for n in ("Green LED", "Red LED") if n not in out]
    if missing:
        return f"missing LEDs: {missing}"
    return None


# Everything nand_install runs that is not a shell builtin
NAND_TOOLS = ("flash_erase", "nandwrite", "nanddump", "ubiformat", "ubiattach",
              "ubidetach", "ubimkvol", "cmp", "mktemp")


# busybox ash "command -v" looks up only its first argument: one call per tool
@check("NAND tools", "nand_install --help; for t in " + " ".join(NAND_TOOLS)
       + "; do command -v $t || echo \"missing $t\"; done")
def _nand_tools(out):
    if "Usage: nand_install" not in out:
        return "nand_install --help did not print its usage"
    missing = re.findall(r"^missing (\S+)", out, re.M)
    if missing:
        return f"not installed: {', '.join(missing)}"
    return None


@check("kernel errors", "dmesg | grep -E 'Oops|BUG:|Kernel panic|Unable to handle' || echo none")
def _kernel_errors(out):
    if out.strip().splitlines()[-1:] != ["none"]:
        return "kernel reported errors"
    return None


# Boot log anomalies seen on this board before; each one is a firmware bug.
KERNEL_ANOMALIES = [
    "Ignoring memory block",             # kernel loaded at a wrong address
    "no interrupt-affinity property",    # PMU node without interrupt-affinity
    "Failed to change cpu frequency",    # CPU clock outside the operating points
    "failed to set clock rate",
    "unable to create loop device",      # SD card read-only: no overlay on it
    "no usable overlay filesystem",
    "Could not attach to PHY",           # wrong PHY address in the DTS
]


@check("kernel boot log", "dmesg | grep -iE '" + "|".join(KERNEL_ANOMALIES) + "' || echo none")
def _kernel_anomalies(out):
    lines = out.strip().splitlines()
    if lines[-1:] != ["none"]:
        return "; ".join(lines[:5])
    return None


# A pause in the kernel log longer than this, before procd has finished
# starting the system, counts as a hang.
MAX_BOOT_GAP = 10.0


@check("no boot stalls", "dmesg")
def _boot_stalls(out):
    stamps = []
    for line in out.splitlines():
        m = re.match(r"\[\s*(\d+\.\d+)\]\s?(.*)", line)
        if m:
            stamps.append((float(m.group(1)), m.group(2)))
            if "init complete" in line:
                break
    gaps = [(b[0] - a[0], a, b) for a, b in zip(stamps, stamps[1:])]
    for gap, a, b in gaps:
        if gap >= 2:
            log(f"pause of {gap:.1f} s in the kernel log:")
            print(f"    [{a[0]:12.6f}] {a[1]}\n    [{b[0]:12.6f}] {b[1]}")
    if stamps:
        log(f"kernel log up to the end of init: {stamps[-1][0]:.1f} s")
    long_gaps = [g for g in gaps if g[0] >= MAX_BOOT_GAP]
    if long_gaps:
        gap, a, b = max(long_gaps)
        return f"{len(long_gaps)} pause(s) of {MAX_BOOT_GAP:.0f} s or more, longest {gap:.1f} s before '{b[1][:60]}'"
    return None


# The board has no RTC: sysfixtime starts the clock from the newest file in
# /etc (the build date on a new image). savetime (shutdown) and the ntp
# hotplug script keep the synced time in /etc/savetime; the iface hotplug
# script restarts ntpd when a default route appears.
@check("clock keeping without RTC",
       "ls /etc/rc.d/ | grep savetime; ls /etc/hotplug.d/ntp/20-savetime /etc/hotplug.d/iface/30-ntp-sync")
def _clock_files(out):
    missing = [f for f in ("K89savetime", "/etc/hotplug.d/ntp/20-savetime",
                           "/etc/hotplug.d/iface/30-ntp-sync") if f not in out]
    return "missing: " + ", ".join(missing) if missing else None


# Last check: it switches lan to DHCP (QEMU user networking hands out an
# address and a default route) and waits for ntpd to set the clock.
NTP_SYNC_SCRIPT = [
    "t0=$(date +%s); u0=$(cut -d. -f1 /proc/uptime); "
    "uci set network.lan.proto=dhcp; uci commit network; service network restart",
    "i=0; while [ $i -lt 30 ] && ! ip -4 route | grep -q ^default; do sleep 1; i=$((i+1)); done; "
    "ip -4 route | grep -q ^default && echo route=yes || echo route=no; "
    "nslookup 0.openwrt.pool.ntp.org >/dev/null 2>&1 && echo dns=yes || echo dns=no",
    # jump: how far the clock moved beyond the time that passed (uptime)
    "jump() { echo $(( $(date +%s) - t0 - $(cut -d. -f1 /proc/uptime) + u0 )); }; "
    "i=0; while [ $i -lt 60 ] && [ $(jump) -le 3600 ]; do sleep 1; i=$((i+1)); done; echo jump=$(jump)",
    "echo saved=$(( $(date +%s) - $(date -r /etc/savetime +%s 2>/dev/null || echo 0) )); "
    "logread | grep -c ntp-sync | sed 's/^/restarts=/'",
]


@check("clock set by NTP once a route appears", NTP_SYNC_SCRIPT, timeout=150)
def _ntp_sync(out):
    v = dict(re.findall(r"^(route|dns|jump|saved|restarts)=(\S+)", out, re.M))
    if v.get("route") != "yes":
        return SKIP + "no default route from QEMU's DHCP"
    if v.get("dns") != "yes":
        return SKIP + "no DNS for the NTP pool"
    if v.get("restarts", "0") == "0":
        return "the iface hotplug script did not restart ntpd"
    if int(v.get("jump", "0")) <= 3600:
        return "the clock did not move within 60 s of the default route"
    if int(v.get("saved", "999999")) > 120:
        return "the synced time was not stored in /etc/savetime"
    return None


def check_nand_layout(dtb_path):
    """The NAND partitions of the DTB in fit.itb against NAND_LAYOUT."""
    with open(dtb_path, "rb") as f:
        blob = f.read()
    found = []
    for path, props in fdt_nodes(blob):
        if "/partitions/partition@" in "/" + path and "label" in props:
            offset, size = struct.unpack(">II", props["reg"][:8])
            found.append((props["label"].rstrip(b"\0").decode(), offset, size))
    found.sort(key=lambda p: p[1])
    if found != NAND_LAYOUT:
        return f"DTB partitions {found}, expected {NAND_LAYOUT}"
    return None


def log(msg):
    print(f"[s9-qemu-test] {msg}", flush=True)


def decompress(src, dst):
    """gunzip src into dst, ignoring data after the gzip stream."""
    with open(src, "rb") as f:
        data = f.read()
    if data[:2] != b"\x1f\x8b":
        shutil.copyfile(src, dst)
        return
    d = zlib.decompressobj(16 + zlib.MAX_WBITS)
    with open(dst, "wb") as out:
        out.write(d.decompress(data))
        out.write(d.flush())


def pad_to_power_of_two(path):
    """QEMU's SD card model needs a power-of-two size."""
    size = os.path.getsize(path)
    target = 1
    while target < size:
        target <<= 1
    if target != size:
        with open(path, "r+b") as f:
            f.truncate(target)


def first_partition_offset(path):
    with open(path, "rb") as f:
        mbr = f.read(512)
    if mbr[510:512] != b"\x55\xaa":
        raise SystemExit("the image has no MBR")
    start = struct.unpack_from("<I", mbr, 446 + 8)[0]
    return start * 512


def check_overlay_marker(path):
    """The rootfs partition must carry 0xdeadc0de right after the squashfs
    (its size rounded up to 64 KiB, where fstools puts the overlay), so that
    dd of the image onto a used card makes mount_root format a fresh overlay
    instead of mounting the old one."""
    with open(path, "rb") as f:
        mbr = f.read(512)
        start = struct.unpack_from("<I", mbr, 446 + 16 + 8)[0] * 512
        f.seek(start)
        sb = f.read(96)
        if sb[:4] != b"hsqs":
            return "the second partition is not squashfs"
        used = struct.unpack_from("<Q", sb, 40)[0]
        mark = (used + 0xffff) & ~0xffff
        f.seek(start + mark)
        data = f.read(0x2000)
    if data[:4] != b"\xde\xad\xc0\xde":
        return f"no 0xdeadc0de at offset 0x{mark:x} of the rootfs partition"
    if any(data[4:]):
        return "the overlay area after the marker is not zeroed"
    return None


def check_fpga_image(path):
    """fpga.img must suit "fpga loadmk" of boot-nand.scr: a legacy U-Boot
    image whose data is the raw bitstream (dummy words, then the sync word
    0xaa995566), not the .bit file, and that fits the fpga partition."""
    with open(path, "rb") as f:
        data = f.read()
    if len(data) < 64 or struct.unpack_from(">I", data, 0)[0] != 0x27051956:
        return "not a legacy U-Boot image"
    size = struct.unpack_from(">I", data, 12)[0]
    if 64 + size != len(data):
        return f"image size {size} does not match the file"
    payload = data[64:64 + size]
    if payload[:4] != b"\xff\xff\xff\xff" or b"\xaa\x99\x55\x66" not in payload[:256]:
        return "data is not a raw bitstream (.bin); fpga loadmk would reject it"
    fpga_size = next(sz for name, _, sz in NAND_LAYOUT if name == "fpga")
    if len(data) > fpga_size:
        return f"{len(data)} bytes do not fit the fpga partition (0x{fpga_size:x})"
    return None


def mcopy(image, offset, name, dst):
    subprocess.run(["mcopy", "-n", "-i", f"{image}@@{offset}", f"::{name}", dst], check=True)


def fdt_nodes(blob):
    """Walk a flattened device tree: yields (path, {property: bytes})."""
    magic, _, off_struct, off_strings = struct.unpack_from(">IIII", blob, 0)
    if magic != 0xD00DFEED:
        raise ValueError("not a flattened device tree")

    def string_at(off):
        end = blob.index(b"\0", off_strings + off)
        return blob[off_strings + off:end].decode()

    pos = off_struct
    path = []
    props_stack = []
    while True:
        token = struct.unpack_from(">I", blob, pos)[0]
        pos += 4
        if token == 1:  # FDT_BEGIN_NODE
            end = blob.index(b"\0", pos)
            path.append(blob[pos:end].decode())
            pos = (end + 4) & ~3
            props_stack.append({})
        elif token == 3:  # FDT_PROP
            length, nameoff = struct.unpack_from(">II", blob, pos)
            pos += 8
            props_stack[-1][string_at(nameoff)] = blob[pos:pos + length]
            pos = (pos + length + 3) & ~3
        elif token == 2:  # FDT_END_NODE
            yield "/".join(path) or "/", props_stack.pop()
            path.pop()
        elif token == 4:  # FDT_NOP
            continue
        elif token == 9:  # FDT_END
            return
        else:
            raise ValueError(f"bad FDT token {token}")


def dtb_from_fit(fit_path, dst):
    with open(fit_path, "rb") as f:
        blob = f.read()
    for path, props in fdt_nodes(blob):
        if "/images/" in "/" + path and props.get("type", b"").rstrip(b"\0") == b"flat_dt":
            data = props["data"]
            if props.get("compression", b"none\0").rstrip(b"\0") not in (b"none", b""):
                raise SystemExit("compressed DTB in fit.itb is not supported")
            with open(dst, "wb") as out:
                out.write(data)
            return
    raise SystemExit("no flat_dt image in fit.itb")


def uboot_from_img(img_path, dst):
    with open(img_path, "rb") as f:
        data = f.read()
    magic, _, _, size, load, entry = struct.unpack_from(">IIIIII", data, 0)
    if magic != 0x27051956:
        raise SystemExit("u-boot.img is not a legacy U-Boot image")
    with open(dst, "wb") as out:
        out.write(data[64:64 + size])
    return load, entry


class Console:
    """The two UARTs of the board as UNIX sockets; ttyPS0 is UART1."""

    def __init__(self, paths, transcript):
        self.socks = []
        for path in paths:
            for _ in range(100):
                try:
                    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                    s.connect(path)
                    break
                except OSError:
                    s.close()
                    time.sleep(0.1)
            else:
                raise SystemExit(f"cannot connect to {path}")
            self.socks.append(s)
        self.buffers = [""] * len(self.socks)
        self.transcript = transcript
        self.active = len(self.socks) - 1
        # silences on the console while booting: (seconds, line before, line after)
        self.last_output = time.monotonic()
        self.booting = True
        self.pauses = []

    def poll(self, timeout):
        ready, _, _ = select.select(self.socks, [], [], timeout)
        for s in ready:
            i = self.socks.index(s)
            data = s.recv(65536)
            if not data:
                continue
            text = data.decode("utf-8", "replace").replace("\r", "")
            now = time.monotonic()
            if self.booting and now - self.last_output >= CONSOLE_PAUSE_REPORT:
                before = self.buffers[i].rstrip("\n").rsplit("\n", 1)[-1]
                after = text.lstrip("\n").split("\n", 1)[0]
                self.pauses.append((now - self.last_output, before, after))
            self.last_output = now
            self.buffers[i] += text
            self.transcript.write(text)
            self.transcript.flush()
            if "U-Boot" in self.buffers[i]:
                self.active = i

    def text(self):
        return self.buffers[self.active]

    def wait_for(self, pattern, timeout, start=0):
        deadline = time.monotonic() + timeout
        regex = re.compile(pattern)
        while time.monotonic() < deadline:
            m = regex.search(self.text(), start)
            if m:
                return m
            self.poll(1)
        return None

    def send(self, text):
        self.socks[self.active].sendall(text.encode())

    def run(self, command, timeout=60):
        start = len(self.text())
        tag = int(time.monotonic() * 1000)
        marker = f"__END_{tag}__"
        # The quotes keep the marker out of the echoed command line: ash
        # redraws a long line as it wraps, so only the output has it whole.
        self.send(f"{command}; echo __END_\"\"{tag}__\n")
        deadline = time.monotonic() + timeout
        regex = re.compile(r"^" + re.escape(marker) + r"$", re.M)
        while time.monotonic() < deadline:
            chunk = ANSI_ESCAPE.sub("", self.text()[start:])
            m = regex.search(chunk)
            if m:
                body = chunk[:m.start()]
                # drop the echoed command line(s): everything up to the line
                # that ends the command
                end = body.rfind(f'__END_""{tag}__')
                if end >= 0:
                    body = body[end:].split("\n", 1)[1] if "\n" in body[end:] else ""
                return body
            self.poll(1)
        raise TimeoutError(f"no answer to: {command}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--qemu", required=True, help="AMD/Xilinx qemu-system-aarch64")
    ap.add_argument("--image", required=True, help="openwrt-zynq-generic-Antminer_s9-squashfs-sdcard.img.gz")
    ap.add_argument("--workdir", default="qemu-test")
    ap.add_argument("--timeout", type=int, default=600, help="seconds for U-Boot and OpenWrt to boot")
    ap.add_argument("--expect-release", help="OpenWrt release the image must be, e.g. v25.12.6")
    args = ap.parse_args()
    EXPECTED["release"] = args.expect_release
    EXPECTED["kernel"] = target_kernel_series()

    os.makedirs(args.workdir, exist_ok=True)
    work = os.path.abspath(args.workdir)
    card = os.path.join(work, "sd.img")
    log(f"unpacking {args.image}")
    decompress(args.image, card)
    pad_to_power_of_two(card)
    offset = first_partition_offset(card)
    for name in ("u-boot.img", "fit.itb", "boot.scr", "BOOT.BIN"):
        mcopy(card, offset, name, os.path.join(work, name))
    dtb = os.path.join(work, "board.dtb")
    dtb_from_fit(os.path.join(work, "fit.itb"), dtb)
    uboot = os.path.join(work, "u-boot.bin")
    load, entry = uboot_from_img(os.path.join(work, "u-boot.img"), uboot)
    log(f"U-Boot: load 0x{load:x}, entry 0x{entry:x}")

    sockets = [os.path.join(work, f"uart{i}.sock") for i in (0, 1)]
    for s in sockets:
        if os.path.exists(s):
            os.unlink(s)
    cpus = 2
    cmd = [args.qemu, "-machine", "arm-generic-fdt-7series,linux=on", "-m", "512M", "-smp", str(cpus),
           "-display", "none", "-boot", "mode=5"]
    for addr, value in FSBL_REGISTER_WRITES:
        cmd += ["-device", f"loader,addr=0x{addr:x},data=0x{value:x},data-len=4"]
    cmd += ["-device", f"loader,addr=0x{SECONDARY_PARK_ADDRESS:x},data=0x{SECONDARY_PARK_CODE:x},data-len=8"]
    for cpu in range(1, cpus):
        cmd += ["-device", f"loader,addr=0x{SECONDARY_PARK_ADDRESS:x},cpu-num={cpu}"]
    cmd += ["-dtb", dtb,
            "-device", f"loader,file={uboot},addr=0x{load:x},force-raw=on",
            "-device", f"loader,addr=0x{entry:x},cpu-num=0",
            "-drive", f"if=sd,format=raw,file={card}",
            "-nic", "user"]
    for i, s in enumerate(sockets):
        cmd += ["-chardev", f"socket,id=uart{i},path={s},server=on,wait=off", "-serial", f"chardev:uart{i}"]
    log("qemu: " + " ".join(cmd))

    transcript = open(os.path.join(work, "console.log"), "w")
    qemu_log = open(os.path.join(work, "qemu.log"), "w")
    qemu = subprocess.Popen(cmd, stdout=qemu_log, stderr=subprocess.STDOUT)
    results = []
    error = check_overlay_marker(card)
    results.append(("overlay marker after the squashfs", error is None, error))
    log(f"{'PASS' if error is None else 'FAIL'}: overlay marker after the squashfs" + (f" ({error})" if error else ""))
    fpga_img = os.path.join(work, "fpga.img")
    try:
        mcopy(card, offset, "fpga.img", fpga_img)
    except subprocess.CalledProcessError:
        fpga_img = None
    if fpga_img is None:
        log("SKIP: fpga.img for NAND (no bitstream on the card)")
    else:
        error = check_fpga_image(fpga_img)
        results.append(("fpga.img for fpga loadmk", error is None, error))
        log(f"{'PASS' if error is None else 'FAIL'}: fpga.img for fpga loadmk" + (f" ({error})" if error else ""))
    error = check_nand_layout(dtb)
    results.append(("NAND layout in the DTB", error is None, error))
    log(f"{'PASS' if error is None else 'FAIL'}: NAND layout in the DTB" + (f" ({error})" if error else ""))
    try:
        con = Console(sockets, transcript)

        def step(name, pattern, timeout):
            m = con.wait_for(pattern, timeout)
            if qemu.poll() is not None:
                raise SystemExit(f"QEMU exited with {qemu.returncode}, see {work}/qemu.log")
            results.append((name, m is not None, None if m else f"no '{pattern}' on the console"))
            log(f"{'PASS' if m else 'FAIL'}: {name}")
            return m is not None

        ok = (step("U-Boot starts", r"U-Boot 20\d\d\.\d\d", 120)
              and step("boot.scr runs", r"Booting OpenWrt from the SD card", 120)
              and step("kernel starts", r"Linux version", 120)
              and step("OpenWrt init", r"Please press Enter to activate this console", args.timeout))
        con.booting = False
        for pause, before, after in con.pauses:
            log(f"console silent for {pause:.1f} s between:")
            print(f"    {ANSI_ESCAPE.sub('', before)[:120]}\n    {ANSI_ESCAPE.sub('', after)[:120]}")
        hangs = [p for p in con.pauses if p[0] >= CONSOLE_PAUSE_MAX]
        error = None
        if hangs:
            pause, _, after = max(hangs)
            error = f"console silent for {pause:.0f} s before '{ANSI_ESCAPE.sub('', after)[:60]}'"
        # Shell errors of the boot scripts (board_detect runs board.d in $(...))
        script_errors = re.findall(r"^\S*/(?:bin|sbin|etc)/\S+: line \d+: .*$", con.text(), re.M)
        script_errors += re.findall(r"^Cannot parse config file .*$|^Failed to find NVMEM device$", con.text(), re.M)
        if ok:
            results.append(("boot scripts without errors", not script_errors,
                            "; ".join(script_errors[:3]) or None))
        if ok:
            results.append((f"no console pauses of {CONSOLE_PAUSE_MAX:.0f} s or more", error is None, error))
        if ok:
            # procd may still be starting services: wait for a shell prompt.
            for _ in range(10):
                con.send("\n")
                if con.wait_for(re.escape(PROMPT), 10, max(0, len(con.text()) - 200)):
                    break
            time.sleep(5)
            con.run("true")
            for name, commands, func, timeout in CHECKS:
                out = ""
                try:
                    for command in commands:
                        out += con.run(command, timeout)
                    error = func(out)
                except TimeoutError as e:
                    error = str(e)
                skipped = error is not None and error.startswith(SKIP)
                results.append((name, error is None or skipped, error))
                status = "SKIP" if skipped else "PASS" if error is None else "FAIL"
                log(f"{status}: {name}" + (f" ({error})" if error else ""))
                if error is not None and not skipped:
                    for line in out.splitlines()[-20:]:
                        print("    | " + line)
    finally:
        qemu.kill()
        qemu.wait()
        transcript.close()
        qemu_log.close()

    failed = [r for r in results if not r[1]]
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    lines = ["| Check | Result |", "|---|---|"]
    lines += [f"| {n} | {('skip: ' + e[len(SKIP):]) if ok and e else 'pass' if ok else 'FAIL: ' + (e or '')} |"
              for n, ok, e in results]
    if summary:
        with open(summary, "a") as f:
            f.write("### QEMU boot test\n\n" + "\n".join(lines) + "\n")
    print("\n".join(lines))
    # Warnings and errors of the boot in the job log (artifacts may not be at hand)
    with open(os.path.join(work, "console.log"), errors="replace") as f:
        suspicious = [line.rstrip() for line in f
                      if re.search(r"warn|error|fail|unable|cannot|can't|invalid|timeout|\bbad\b", line, re.I)]
    log(f"{len(suspicious)} suspicious console lines:")
    for line in suspicious[:200]:
        print("    " + line)
    log(f"console log: {work}/console.log")
    if failed or not results:
        sys.exit(1)


if __name__ == "__main__":
    main()
