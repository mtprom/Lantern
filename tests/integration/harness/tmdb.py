"""A film database at api.themoviedb.org on the test network, with a certificate of its own authority.

The product is not told about any of it: the name resolves through the hosts file of the TV's namespace, and the system variable
SSL_CERT_FILE makes Python trust the test authority. The connection is ordinary, verified TLS.
"""
import json
import ssl
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

HOST = "api.themoviedb.org"
FILM = {"id": 45745, "title": "Sintel", "original_title": "Sintel", "release_date": "2010-09-30", "poster_path": None, "backdrop_path": None,
        "popularity": 9, "overview": "From the test database.", "tagline": "", "production_companies": [], "genres": [{"name": "Fantasy"}],
        "production_countries": [], "belongs_to_collection": None, "runtime": 15, "vote_average": 7.5, "vote_count": 10}
SHOW = {"id": 777, "name": "Some Show", "original_name": "Some Show", "first_air_date": "2012-03-04", "overview": "A test show.",
        "seasons": [{"season_number": 1, "name": "Season 1"}]}
EPISODE = {"id": 7771, "episode_number": 1, "season_number": 1, "name": "The Real Name", "overview": "", "air_date": "2012-03-04"}


def _answer(path, query):
    if path == "/3/configuration":
        return {"images": {"secure_base_url": "https://image.invalid/", "base_url": "https://image.invalid/"}}
    if path == "/3/search/movie":
        found = [FILM] if "sintel" in query["query"][0].lower() and query.get("year", ["2010"]) == ["2010"] else []
        return {"results": [dict(f) for f in found], "total_pages": 1, "page": 1}
    if path == "/3/search/tv":
        return {"results": [SHOW] if query["query"][0].lower() == "some show" else []}
    if path == f"/3/movie/{FILM['id']}":
        return FILM
    if path == f"/3/tv/{SHOW['id']}":
        return {**SHOW, "season/1": {"episodes": [EPISODE]}}
    if path == f"/3/tv/{SHOW['id']}/season/1":
        return {"episodes": [EPISODE]}
    return None


class FakeTmdb:
    def __init__(self, address, folder):
        self.requests = []  # (path, query)
        self.authority = folder / "authority.pem"
        self._certificates(folder)
        owner = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                parts = urlsplit(self.path)
                query = parse_qs(parts.query)
                owner.requests.append((parts.path, query))
                answer = _answer(parts.path, query)
                body = json.dumps(answer or {"status_message": "not found"}).encode()
                self.send_response(200 if answer else 404)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        class Server(ThreadingHTTPServer):
            daemon_threads = True

            def handle_error(self, request, client_address):
                pass
        self._httpd = Server((address, 443), Handler)
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(folder / "server.pem", folder / "server.key")
        self._httpd.socket = context.wrap_socket(self._httpd.socket, server_side=True, do_handshake_on_connect=False)
        threading.Thread(target=self._httpd.serve_forever, args=(0.05,), daemon=True).start()

    @staticmethod
    def _certificates(folder):
        def openssl(*arguments):
            subprocess.run(["openssl", *arguments], cwd=folder, check=True, capture_output=True, timeout=30)
        new = ["req", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1", "-nodes", "-days", "2"]
        openssl(*new, "-x509", "-subj", "/CN=Lantern test authority", "-addext", "keyUsage=critical,keyCertSign,cRLSign", "-keyout", "authority.key", "-out", "authority.pem")
        (folder / "names").write_text(f"subjectAltName=DNS:{HOST}\nsubjectKeyIdentifier=hash\nauthorityKeyIdentifier=keyid\n")
        openssl(*[a for a in new if a not in ("-days", "2")], "-subj", f"/CN={HOST}", "-keyout", "server.key", "-out", "server.csr")
        openssl("x509", "-req", "-in", "server.csr", "-CA", "authority.pem", "-CAkey", "authority.key", "-CAcreateserial", "-days", "2",
                "-extfile", "names", "-out", "server.pem")

    def stop(self):
        self._httpd.shutdown()
        self._httpd.server_close()
