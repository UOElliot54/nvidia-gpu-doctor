"""Synthetic sysfs and command fixtures."""

import json
from pathlib import Path

from gpu_doctor.probe import Probe, Result

GPU = "0000:01:00.0"
PORT = "0000:00:01.1"


class Machine(Probe):
    def __init__(self, root, version="26.04"):
        super().__init__(root=root)
        self.replies = {}
        self.release = "7.0.0-48-generic"
        self.put("/etc/os-release", f'ID=ubuntu\nVERSION_ID="{version}"\n')
        self.put("/proc/sys/kernel/osrelease", self.release)
        self.put("/proc/sys/kernel/tainted", "0")
        self.put("/proc/modules", "")
        self.put("/boot/vmlinuz-" + self.release, "")
        self.put("/sys/class/dmi/id/board_name", "B850M-C")
        self.put("/sys/class/dmi/id/product_name", "example")
        self.put("/lib/modules/" + self.release + "/build/Makefile", "")
        self.reply("virtualization", "none", code=1)
        self.reply("secure_boot", "SecureBoot disabled\nPlatform is in Setup Mode")
        self.reply("kernel_current", "Linux version\n")
        self.reply("kernel_previous", "", code=1, stderr="No journal boot found.")
        self.reply("apt_check")
        self.reply("apt_holds")
        self.reply("apt_names")
        self.reply("dpkg", "nvidia-headless-580-open\tinstalled\t580.196.07-0ubuntu1\n")
        self.reply("modprobe_config")
        self.reply("modprobe_preview", "insmod /lib/modules/current/nvidia.ko")
        self.reply("modinfo", "license: Dual MIT/GPL\nversion: 580.196.07\nvermagic: " + self.release + " SMP\n")
        self.reply("nvidia_smi", "", code=1, stderr="No devices were found")
        self.device(PORT, "0x1022", "0x14db", "0x060400", "pcieport")

    def reply(self, key, stdout="", code=0, stderr="", status=None):
        self.replies[key] = (status or ("failed" if code else "ok"), code, stdout, stderr)

    def put(self, path, content):
        file = self.path(path)
        file.parent.mkdir(exist_ok=True, parents=True)
        file.write_text(content)

    def device(self, address, vendor, device, pci_class, driver=None, ancestors=()):
        target = "/sys/devices/pci0000:00/" + "/".join([*ancestors, address])
        self.put(target + "/vendor", vendor)
        self.put(target + "/device", device)
        self.put(target + "/class", pci_class)
        self.put(target + "/boot_vga", "0")
        link = self.path(f"/sys/bus/pci/devices/{address}")
        link.parent.mkdir(parents=True, exist_ok=True)
        link.symlink_to(self.path(target))
        if driver:
            self.path(target + "/driver").symlink_to(self.path("/sys/bus/pci/drivers/" + driver))
        return target

    def gpu(self, driver="nvidia", address=GPU, device="0x2d04", visible=True, name="NVIDIA GeForce RTX 5060 Ti"):
        self.device(address, "0x10de", device, "0x030000", driver, [PORT])
        if visible:
            line = f"0, 00000000:{address.split(':', 1)[1]}, {name}, 580.196.07, 16384, GPU-12345678-1234-abcd-1234-123456789abc"
            existing = self.replies["nvidia_smi"]
            self.reply("nvidia_smi", existing[2] + "\n" + line if existing[0] == "ok" else line)
        if driver == "nvidia":
            self.put("/proc/modules", "nvidia 18000 0 - Live 0x0\n")
            self.put("/sys/module/nvidia/version", "580.196.07")

    def run(self, key, argv, description, timeout=12, live=False, stdin=None):
        values = self.replies.get(key, ("missing", None, "", "Command is unavailable."))
        result = Result(list(argv), *values)
        self.results[key] = result.record()
        return result

    def original_case(self):
        fixture = json.loads((Path(__file__).parent / "fixtures/rtx5060ti-missing.json").read_text())
        for address, dev in fixture["pci"].items():
            if address != PORT:
                self.device(address, *dev)
        self.put("/proc/cpuinfo", "model name : " + fixture["hardware"]["cpu"])
        self.put("/proc/meminfo", "MemTotal: " + fixture["hardware"]["memory_kib"])
        self.put("/sys/class/dmi/id/board_vendor", fixture["hardware"]["board_vendor"])
        self.put("/sys/class/dmi/id/bios_version", fixture["hardware"]["bios_version"])
        self.put("/boot/vmlinuz-" + fixture["alternative_kernel"], "")
        self.reply("dkms", fixture["dkms"])
        self.reply("modinfo", fixture["modinfo"])
        self.reply("kernel_current", fixture["current_kernel_log"])
        self.reply("nvidia_smi", code=1, stderr=fixture["smi_stderr"])
        self.reply("repair_0", code=1, stderr=fixture["modprobe_stderr"])
        return fixture
