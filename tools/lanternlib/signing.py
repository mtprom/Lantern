"""APK signing. Release keys come from the environment, otherwise a throwaway key is generated."""

import os
import re
import secrets
from pathlib import Path

from .config import ROOT, LanternError, cache_dir, run

DEBUG_DN = "CN=Lantern throwaway debug key"
# SHA-256 of the public release certificate. Anyone can check a download against it.
RELEASE_CERT = ROOT / "distro/release/signing-certificate.sha256"


def _release_key(store):
    store = Path(store).resolve()
    if not store.is_file():
        raise LanternError(f"LANTERN_KEYSTORE: no such file: {store}")
    if store.is_relative_to(ROOT.resolve()):
        raise LanternError("LANTERN_KEYSTORE is inside the repository, move it out")
    password, file = (os.environ.get(f"LANTERN_KEYSTORE_PASSWORD{end}") for end in ("", "_FILE"))
    if not password and file:
        password = Path(file).read_text("utf-8").strip()
    if not password:
        raise LanternError("LANTERN_KEYSTORE is set, but neither LANTERN_KEYSTORE_PASSWORD nor "
                           "LANTERN_KEYSTORE_PASSWORD_FILE is")
    return store, os.environ.get("LANTERN_KEY_ALIAS", "release"), password


def kind(digest, certificates, release=None):
    """"release", "debug" or "unknown" for a verified signer."""
    if release is None:
        release = RELEASE_CERT.read_text("ascii").split()[0] if RELEASE_CERT.exists() else ""
    if DEBUG_DN in certificates or "CN=Android Debug" in certificates:
        return "debug"
    return "release" if release and digest == release else "unknown"


def key():
    """(keystore path, alias, password). The password never appears on a command line."""
    store = os.environ.get("LANTERN_KEYSTORE")
    if store:
        return _release_key(store)
    store, secret = cache_dir() / "debug.p12", cache_dir() / "debug.pass"
    if not store.exists() or not secret.exists():
        store.unlink(missing_ok=True)
        password = secrets.token_urlsafe(24)
        handle = os.open(secret, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(handle, "w") as out:
            out.write(password)
        run(["keytool", "-genkeypair", "-keystore", store, "-storetype", "PKCS12", "-alias",
             "debug", "-keyalg", "RSA", "-keysize", "2048", "-validity", "3650", "-dname",
             DEBUG_DN, "-storepass:env", "LANTERN_PASS"],
            env={**os.environ, "LANTERN_PASS": password})
        os.chmod(store, 0o600)
    return store, "debug", secret.read_text()


def sign(sdk, unsigned, out):
    store, alias, password = key()
    run([sdk.tool("apksigner"), "sign", "--ks", store, "--ks-key-alias", alias,
         "--ks-pass", "env:LANTERN_PASS", "--min-sdk-version", "24",
         "--v1-signing-enabled", "false", "--v2-signing-enabled", "true",
         "--v3-signing-enabled", "true", "--v4-signing-enabled", "false",
         "--out", out, unsigned], env={**os.environ, "LANTERN_PASS": password})


def signer(sdk, apk):
    """SHA-256 of the signing certificate, after full verification."""
    text = run([sdk.tool("apksigner"), "verify", "--print-certs", apk])
    found = re.findall(r"certificate SHA-256 digest: ([0-9a-f]{64})", text)
    if len(set(found)) != 1:
        raise LanternError(f"{apk}: expected exactly one signer, found {len(set(found))}")
    return found[0]
