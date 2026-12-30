"""A private smbd on the test network. Every path it writes is inside its own work directory."""
import shutil
import socket
import subprocess
from pathlib import Path

from .util import wait_until

SMBD = shutil.which("smbd") or "/usr/sbin/smbd"


def available():
    return Path(SMBD).exists() and shutil.which("smbpasswd") is not None


class SambaServer:
    def __init__(self, root, workdir, host, username=None, password=None):
        """Without a user name the share is open to guests."""
        self.host = host
        work = Path(workdir)
        work.mkdir(parents=True)
        # smbd needs a unix account; map the test login to the existing "nobody".
        (work / "users.map").write_text(f"nobody = {username}\n" if username else "")
        dirs = "\n".join(f"{key} = {work}" for key in (
            "private dir", "lock directory", "state directory", "cache directory", "pid directory",
            "ncalrpc dir", "usershare path"))
        self.conf = work / "smb.conf"
        self.conf.write_text(f"""[global]
{dirs}
usershare max shares = 0
smb ports = 445
interfaces = {host}/24
bind interfaces only = yes
disable netbios = yes
server role = standalone server
passdb backend = tdbsam:{work}/passdb.tdb
username map = {work}/users.map
map to guest = {'never' if username else 'bad user'}
load printers = no
printcap name = /dev/null
log file = {work}/smbd.log
log level = 1 auth_audit:3
[media]
path = {root}
read only = yes
guest ok = {'no' if username else 'yes'}
force user = root
""")
        if username:
            subprocess.run(["smbpasswd", "-c", str(self.conf), "-s", "-a", "nobody"], check=True,
                           input=f"{password}\n{password}\n", text=True, capture_output=True, timeout=20)
        self._out = open(work / "stdout.log", "w")
        self._process = subprocess.Popen(
            [SMBD, "--foreground", "--no-process-group", "-s", str(self.conf)],
            stdin=subprocess.DEVNULL, stdout=self._out, stderr=self._out,
            start_new_session=True)  # smbd signals its whole process group when it stops

        def ready():
            assert self._process.poll() is None, (work / "stdout.log").read_text()
            socket.create_connection((host, 445), 1).close()
            return True

        wait_until(ready, 15, "smbd to listen", ignore=(OSError,))

    def url(self, path=""):
        return f"smb://{self.host}/media/{path}"

    def stop(self):
        self._process.terminate()
        self._process.wait(10)
        self._out.close()
        # Its RPC helpers are separate daemons that outlive it. The path of the configuration is ours alone.
        subprocess.run(["pkill", "-f", f"configfile={self.conf} "], check=False)
