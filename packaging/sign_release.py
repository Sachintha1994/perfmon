"""Sign PerfMon installers with Ed25519 so the in-app updater can verify them.

The private key never goes into the repository or onto GitHub. By default it lives in
%USERPROFILE%\\.perfmon-signing\\release.key (override with PERFMON_SIGNING_KEY). Back it up
offline (USB stick, password manager): without it you can't publish updates that existing
installs will accept, and anyone who has it can.

  python packaging\\sign_release.py keygen          # once: create the key, print the public key
  python packaging\\sign_release.py sign FILE.exe   # writes FILE.exe.sig (base64)
  python packaging\\sign_release.py sign-build      # signs installer\\PerfMon-Setup-<version>.exe (build.bat)
  python packaging\\sign_release.py verify FILE.exe # checks FILE.exe.sig against server.py's key
"""
import base64
import os
import re
import sys
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey

KEY = Path(os.environ.get("PERFMON_SIGNING_KEY") or Path.home() / ".perfmon-signing" / "release.key")
SERVER = Path(__file__).resolve().parent.parent / "server.py"


def public_hex(priv):
    return priv.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw).hex()


def load_key():
    if not KEY.is_file():
        sys.exit(f"No signing key at {KEY}. Run: python packaging\\sign_release.py keygen")
    return serialization.load_pem_private_key(KEY.read_bytes(), password=None)


def keygen():
    if KEY.exists():
        sys.exit(f"{KEY} already exists. Refusing to overwrite it: installs trust its public key.")
    KEY.parent.mkdir(parents=True, exist_ok=True)
    priv = Ed25519PrivateKey.generate()
    pem = priv.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                             serialization.NoEncryption())
    fd = os.open(KEY, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(pem)
    if os.name == "nt":  # only the current user may read it
        import subprocess
        subprocess.run(["icacls", str(KEY), "/inheritance:r", "/grant:r", f"{os.environ['USERNAME']}:F"],
                       capture_output=True)
    print(f"Private key: {KEY}\nBack this file up somewhere offline. Never commit or upload it.")
    print(f"Public key (goes in server.py as UPDATE_PUBLIC_KEY):\n{public_hex(priv)}")


def sign(path):
    priv = load_key()
    data = Path(path).read_bytes()
    sig = priv.sign(data)
    Path(path + ".sig").write_text(base64.b64encode(sig).decode() + "\n", encoding="ascii")
    configured = re.search(r'UPDATE_PUBLIC_KEY = "([0-9a-f]{64})"', SERVER.read_text(encoding="utf-8"))
    if not configured or configured.group(1) != public_hex(priv):
        sys.exit("ERROR: this key doesn't match UPDATE_PUBLIC_KEY in server.py; installs would reject the update.")
    print(f"Signed {path} -> {path}.sig")


def verify(path):
    pub = re.search(r'UPDATE_PUBLIC_KEY = "([0-9a-f]{64})"', SERVER.read_text(encoding="utf-8")).group(1)
    sig = base64.b64decode(Path(path + ".sig").read_text(encoding="ascii"))
    Ed25519PublicKey.from_public_bytes(bytes.fromhex(pub)).verify(sig, Path(path).read_bytes())
    print(f"OK: {path} is signed by the key in server.py")


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd == "keygen":
        keygen()
    elif cmd == "sign-build":  # the installer build.bat just made, by the version in PerfMon.iss
        iss = (SERVER.parent / "packaging" / "PerfMon.iss").read_text(encoding="utf-8")
        ver = re.search(r'#define AppVersion "([^"]+)"', iss).group(1)
        sign(str(SERVER.parent / "installer" / f"PerfMon-Setup-{ver}.exe"))
    elif cmd in ("sign", "verify") and len(sys.argv) == 3:
        (sign if cmd == "sign" else verify)(sys.argv[2])
    else:
        sys.exit(__doc__)
