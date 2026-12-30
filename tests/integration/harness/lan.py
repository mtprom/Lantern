"""A private network for one test: a bridge on the host with the TV and any NAS in their own namespaces.

This keeps the add-on's network discovery away from the real network, lets servers use their standard
ports, and gives the TV a LAN address that a phone (a browser on the host side) can open.
Needs root, as in a container.
"""
import os
import shlex
import shutil
import subprocess
import tempfile
import time

BLOCK = "198.18"  # RFC 2544 test range, never routed on the internet


def unavailable():
    if os.geteuid() != 0:
        return "a private network needs root"
    missing = [t for t in ("ip", "unshare", "nsenter") if not shutil.which(t)]
    return f"not installed: {', '.join(missing)}" if missing else None


def _ip(*arguments, inside=None, check=True):
    """Run ip, optionally inside the network namespace of process id `inside`."""
    enter = ["nsenter", "-t", str(inside), "-n"] if inside else []
    return subprocess.run([*enter, "ip", *arguments], check=check, capture_output=True, text=True, timeout=10)


def _own_namespace(process):
    """Wait until process has left our network namespace."""
    own = os.readlink("/proc/self/ns/net")
    deadline = time.monotonic() + 5
    while os.readlink(f"/proc/{process.pid}/ns/net") == own:
        assert time.monotonic() < deadline, "no network namespace"
        time.sleep(0.01)


class Lan:
    def __init__(self):
        # The switch is a bridge in a namespace of its own. On the host, Docker's firewall rules would
        # drop traffic between two machines on it.
        self._switch = subprocess.Popen(
            ["unshare", "--net", "sleep", "infinity"], stdin=subprocess.DEVNULL)
        _own_namespace(self._switch)
        self._ports = 0
        # Name lookups fail at once instead of timing out: port 53 is closed on every test machine.
        with tempfile.NamedTemporaryFile("w", prefix="lantern-resolv-", delete=False) as resolv:
            resolv.write("nameserver 127.0.0.1\n")
        self._resolv = resolv.name
        self.names = {}  # host name: address, for machines started later
        self._switch_ip("link", "add", "br0", "type", "bridge")
        self._switch_ip("link", "set", "br0", "up")
        # Creating the host's port fails if another run holds the number, so it doubles as the lock.
        for attempt in range(250):
            self.number = (os.getpid() + attempt) % 250 + 1
            self.device = f"lantern{self.number}"
            made = _ip("link", "add", self.device, "type", "veth", "peer", "name", "host", "netns",
                       str(self._switch.pid), check=False)
            if made.returncode == 0:
                break
        else:
            self._switch.kill()
            raise RuntimeError(f"no free test network: {made.stderr}")
        self._switch_ip("link", "set", "host", "master", "br0", "up")
        self.gateway = self.add_address(1)
        _ip("link", "set", self.device, "up")
        # Nothing from the test network may be forwarded to the real one.
        with open(f"/proc/sys/net/ipv4/conf/{self.device}/forwarding", "w") as setting:
            setting.write("0")

    def _switch_ip(self, *arguments):
        _ip(*arguments, inside=self._switch.pid)

    def address(self, last):
        return f"{BLOCK}.{self.number}.{last}"

    def add_address(self, last):
        """Another address on the host side, so that several servers look like several machines."""
        _ip("addr", "add", f"{self.address(last)}/24", "dev", self.device)
        return self.address(last)

    def popen(self, last, command, isolate=False, **options):
        """Start command on a machine of its own with address `last`. Returns the Popen object.

        With isolate the command also gets private process ids, and dies as a whole.
        """
        hosts = "".join(f"echo {address} {name} >>/etc/hosts; " for name, address in self.names.items())
        if hosts:  # on a private copy
            hosts = "cp /etc/hosts /run/hosts; mount --bind /run/hosts /etc/hosts; " + hosts
        script = (f"mount --bind {self._resolv} /etc/resolv.conf; " + ("mount -t tmpfs none /run; " + hosts if hosts else "") +
                  "while ! ip link show eth0 >/dev/null 2>&1; do sleep 0.02; done; ip link set lo up; "
                  f"ip addr add {self.address(last)}/24 dev eth0; ip link set eth0 up; "
                  f"ip route add default via {self.gateway}; exec {shlex.join(map(str, command))}")
        flags = ["--pid", "--fork", "--kill-child"] if isolate else []
        process = subprocess.Popen(["unshare", "--net", "--mount", *flags, "sh", "-c", script], **options)
        _own_namespace(process)
        self._ports += 1
        port = f"port{self._ports}"
        # The same address keeps the same MAC, or a restarted machine is unreachable until ARP entries expire.
        self._switch_ip("link", "add", port, "type", "veth", "peer", "name", "eth0",
                        "address", f"02:00:00:00:{self.number:02x}:{last:02x}", "netns", str(process.pid))
        self._switch_ip("link", "set", port, "master", "br0", "up")
        return process

    def close(self):
        _ip("link", "del", self.device, check=False)
        self._switch.kill()
        self._switch.wait(10)
        os.unlink(self._resolv)
