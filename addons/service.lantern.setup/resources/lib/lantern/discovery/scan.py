"""Find open TCP ports on the local /24 with a bounded number of connection attempts at a time."""
import errno
import ipaddress
import selectors
import socket
import time


def neighbours(address):
    """The other addresses of the /24 around ours. Python cannot read the real mask portably; /24 is the home default."""
    ip = ipaddress.ip_address(address)
    if ip.version != 4 or ip.is_global or ip.is_loopback:
        return []
    net = ipaddress.ip_network(address + "/24", strict=False)
    hosts = [str(h) for h in net.hosts() if h != ip]
    return hosts


def open_ports(targets, timeout=0.7, limit=64, stop=lambda: False):
    """Yield (host, port) for each target that accepts a connection."""
    todo = iter(targets)
    waiting = {}
    selector = selectors.DefaultSelector()
    more = True
    try:
        while (more or waiting) and not stop():
            while more and len(waiting) < limit:
                target = next(todo, None)
                if target is None:
                    more = False
                    break
                sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                sock.setblocking(False)
                code = sock.connect_ex(target)
                if code in (0, errno.EINPROGRESS, errno.EWOULDBLOCK):
                    selector.register(sock, selectors.EVENT_WRITE)
                    waiting[sock] = (target, time.monotonic() + timeout)
                else:
                    sock.close()
            for key, _ in selector.select(0.05):
                sock = key.fileobj
                target, _ = waiting.pop(sock)
                good = sock.getsockopt(socket.SOL_SOCKET, socket.SO_ERROR) == 0
                selector.unregister(sock)
                sock.close()
                if good:
                    yield target
            now = time.monotonic()
            for sock in [s for s, (_, end) in waiting.items() if end < now]:
                del waiting[sock]
                selector.unregister(sock)
                sock.close()
    finally:
        for sock in waiting:
            sock.close()
        selector.close()
