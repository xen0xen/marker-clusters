"""Access control for the web UI.

- Connections are accepted only from this PC, private networks (home LAN) and Tailscale.
- Optional password. A device that enters it once gets a long-lived cookie and is remembered
  (listed in Settings, where it can be signed out). This PC itself (localhost) never needs it,
  so a forgotten password can always be changed or removed from the PC.

Stored in cache/auth.json: the password as a salted PBKDF2 hash, and each device as a hash of
its cookie (the cookie itself is never stored).
"""
import hashlib
import hmac
import ipaddress
import json
import os
import re
import secrets
import threading
import time
from pathlib import Path

COOKIE = "mc_dev"
COOKIE_AGE = 400 * 86400          # browsers cap cookies at about 400 days
PBKDF2_ITER = 200_000
MIN_LEN = 6
# This PC, home networks (private and link-local) and Tailscale (100.64.0.0/10, and its IPv6 range inside fc00::/7)
ALLOWED = [ipaddress.ip_network(n) for n in (
    "127.0.0.0/8", "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "169.254.0.0/16", "100.64.0.0/10",
    "::1/128", "fc00::/7", "fe80::/10")]


def _ip(addr):
    try:
        ip = ipaddress.ip_address(addr.split("%")[0])
    except ValueError:
        return None
    if ip.version == 6 and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    return ip


def is_local(addr):
    ip = _ip(addr)
    return bool(ip and ip.is_loopback)


def source_ok(addr):
    """This PC, private / link-local networks, and Tailscale"""
    ip = _ip(addr)
    if not ip:
        return False
    return any(ip.version == n.version and ip in n for n in ALLOWED)


def pc_host(header):
    """The name or address a browser used for this PC (its Host header, without the port), ready for a link, or None:
    only private / Tailscale addresses, plain PC names, .local and .ts.net names. Not localhost, and not another
    domain name (a reverse proxy: other ports need not answer there)"""
    h = re.sub(r":\d*$", "", (header or "").strip().lower())
    if h.startswith("[") and h.endswith("]"):
        ip = _ip(h[1:-1])
        return h if ip and ip.version == 6 and not ip.is_loopback and source_ok(h[1:-1]) else None
    if _ip(h):
        return h if ":" not in h and source_ok(h) and not is_local(h) else None
    if not re.fullmatch(r"[a-z0-9]([a-z0-9.-]*[a-z0-9])?", h) or h == "localhost" or h.replace(".", "").isdigit():
        return None
    return h if "." not in h or h.endswith((".local", ".ts.net")) else None


def device_name(ua):
    """A readable guess from the User-Agent"""
    ua = ua or ""
    dev = ("iPhone" if "iPhone" in ua else "iPad" if "iPad" in ua else "Android" if "Android" in ua
           else "Mac" if "Macintosh" in ua else "Windows" if "Windows" in ua else "Linux" if "Linux" in ua else "Device")
    if dev in ("iPhone", "iPad"):
        app = ("Chrome" if "CriOS" in ua else "Firefox" if "FxiOS" in ua else "Edge" if "EdgiOS" in ua
               else "Safari" if "Safari/" in ua else "Home screen app")
    else:
        app = ("Edge" if "Edg/" in ua else "Chrome" if "Chrome/" in ua else "Firefox" if "Firefox/" in ua
               else "Safari" if "Safari/" in ua else "")
    return f"{dev} {app}".strip()


def _now():
    return time.strftime("%Y-%m-%d %H:%M")


class Auth:
    def __init__(self, root: Path):
        self.f = Path(root) / "auth.json"
        self.lock = threading.Lock()
        self.fails = {}     # ip -> [count, locked until]
        try:
            self.data = json.loads(self.f.read_text(encoding="utf-8"))
        except Exception:
            self.data = {}
        self.data.setdefault("password", None)
        self.data.setdefault("devices", {})
        self._dirty_at = 0

    # ── storage ──
    def _save(self):
        self.f.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.f.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.data, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, self.f)

    @property
    def enabled(self):
        return bool(self.data.get("password"))

    # ── password ──
    @staticmethod
    def _hash(pw, salt, it):
        return hashlib.pbkdf2_hmac("sha256", pw.encode("utf-8"), bytes.fromhex(salt), it).hex()

    def check_password(self, pw):
        p = self.data.get("password")
        if not p or not isinstance(pw, str):
            return False
        return hmac.compare_digest(self._hash(pw, p["salt"], p["iter"]), p["hash"])

    def set_password(self, pw):
        """Sets or changes the password. Every remembered device is signed out."""
        salt = secrets.token_hex(16)
        with self.lock:
            self.data["password"] = {"salt": salt, "iter": PBKDF2_ITER, "hash": self._hash(pw, salt, PBKDF2_ITER), "set": _now()}
            self.data["devices"] = {}
            self._save()

    def clear_password(self):
        with self.lock:
            self.data["password"] = None
            self.data["devices"] = {}
            self._save()

    # ── failed attempts (per address) ──
    def wait_left(self, ip):
        f = self.fails.get(ip)
        return max(0, int(f[1] - time.time() + 0.999)) if f else 0

    def failed(self, ip):
        f = self.fails.setdefault(ip, [0, 0])
        f[0] += 1
        if f[0] >= 5:   # 30 s, 60 s, 120 s … up to 15 min
            f[1] = time.time() + min(900, 30 * 2 ** (f[0] - 5))
        time.sleep(0.5)

    def succeeded(self, ip):
        self.fails.pop(ip, None)

    # ── devices ──
    @staticmethod
    def _key(token):
        return hashlib.sha256(token.encode()).hexdigest()

    def add_device(self, name, ua, ip):
        token = secrets.token_urlsafe(32)
        with self.lock:
            self.data["devices"][self._key(token)] = {
                "name": (name or device_name(ua))[:60], "ua": (ua or "")[:200],
                "ip": ip, "added": _now(), "seen": _now()}
            self._save()
        return token

    def device(self, token, ip=None):
        """The device id for a cookie, or None. Updates 'last seen' (written at most every few minutes)."""
        if not token:
            return None
        k = self._key(token)
        d = self.data["devices"].get(k)
        if not d:
            return None
        d["seen"] = _now()
        if ip:
            d["ip"] = ip
        if time.time() - self._dirty_at > 300:
            self._dirty_at = time.time()
            with self.lock:
                self._save()
        return k[:16]

    def revoke(self, dev_id):
        with self.lock:
            for k in list(self.data["devices"]):
                if k[:16] == dev_id:
                    del self.data["devices"][k]
            self._save()

    def rename(self, dev_id, name):
        with self.lock:
            for k, d in self.data["devices"].items():
                if k[:16] == dev_id:
                    d["name"] = (name or "").strip()[:60] or d["name"]
            self._save()

    def status(self, this_id, local):
        p = self.data.get("password") or {}
        devs = [{"id": k[:16], **{x: d.get(x) for x in ("name", "ip", "added", "seen")}, "this": k[:16] == this_id}
                for k, d in self.data["devices"].items()]
        devs.sort(key=lambda d: d["seen"] or "", reverse=True)
        return {"enabled": self.enabled, "set": p.get("set"), "local": local, "devices": devs, "min_len": MIN_LEN}
