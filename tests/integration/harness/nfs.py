"""An NFSv3 server (nfs-ganesha with its own portmapper) on a machine of its own in the test network."""
import shutil
import subprocess
from pathlib import Path

from .util import wait_until


def unavailable():
    missing = [tool for tool in ("ganesha.nfsd", "rpcbind") if not shutil.which(tool)]
    return f"not installed: {', '.join(missing)}" if missing else None


class GaneshaServer:
    def __init__(self, root, workdir, lan, last=30):
        self.work = Path(workdir)
        self.work.mkdir(parents=True)
        self.root, self.host = Path(root), lan.address(last)
        conf = self.work / "ganesha.conf"
        conf.write_text(f"""
NFS_CORE_PARAM {{ Protocols = 3; Enable_NLM = false; Enable_RQUOTA = false; }}
EXPORT {{
  Export_Id = 1; Path = {self.root}; Pseudo = /media; Protocols = 3; Transports = TCP, UDP;
  Access_Type = RO; Squash = All_Squash; SecType = sys; FSAL {{ Name = VFS; }}
}}
""")
        self.log = self.work / "ganesha.log"
        serve = ("mount --make-rprivate / && mount -t tmpfs none /run && mkdir -p /run/ganesha /run/rpcbind && "
                 f"rpcbind -w && exec ganesha.nfsd -F -f {conf} -L {self.log} -p /run/ganesha.pid")
        self._out = open(self.work / "stdout.log", "w")
        self._process = lan.popen(last, ["sh", "-c", serve], isolate=True, stdin=subprocess.DEVNULL,
                                  stdout=self._out, stderr=self._out)
        wait_until(self._exported, 20, "the NFS export", interval=0.2)

    def _exported(self):
        assert self._process.poll() is None, (self.work / "stdout.log").read_text()
        return self.log.exists() and "NFS SERVER INITIALIZED" in self.log.read_text()

    def url(self, path=""):
        return f"nfs://{self.host}{self.root}/{path}"

    def stop(self):
        self._process.kill()  # --kill-child ends everything in the namespace
        self._process.wait(10)
        self._out.close()
