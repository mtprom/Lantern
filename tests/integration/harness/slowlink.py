"""A slow or broken link between the phone and the TV: a TCP relay in front of the pairing server."""
import contextlib
import socket
import threading
import time


class SlowLink:
    """Requests pass at once and answers wait `delay` seconds. With `cut` set, answers are thrown away."""

    def __init__(self, host, port):
        self.target, self.delay, self.cut = (host, port), 0.0, False
        self._listener = socket.create_server(("127.0.0.1", 0))
        self.port = self._listener.getsockname()[1]
        threading.Thread(target=self._accept, daemon=True).start()

    def browser_args(self):
        return [f"--host-resolver-rules=MAP {self.target[0]}:{self.target[1]} 127.0.0.1:{self.port}"]

    def _accept(self):
        with contextlib.suppress(OSError):
            while True:
                client, _ = self._listener.accept()
                threading.Thread(target=self._relay, args=(client,), daemon=True).start()

    def _relay(self, client):
        # The server closes after each answer, so one answer is everything it sends.
        with client, contextlib.suppress(OSError), socket.create_connection(self.target, 5) as server:
            def forward():
                with contextlib.suppress(OSError):
                    while data := client.recv(65536):
                        server.sendall(data)
            threading.Thread(target=forward, daemon=True).start()
            answer = b""
            while data := server.recv(65536):
                answer += data
            time.sleep(self.delay)
            if not self.cut:
                client.sendall(answer)

    def close(self):
        self._listener.close()
