#!/usr/bin/env python3
"""A Gubbins button on UniFi's Settings pages. Experimental.

Run on the gateway as root:
    python3 /data/lcdpet/menu/menu.py enable | disable | status

How it works: one extra file in UniFi's web server config forwards
/proxy/gubbins/ to a small service on a local socket, and adds one script tag
to UniFi's front page. No UniFi file is edited. Only a signed-in UniFi
administrator can change anything.
"""
import fcntl
import glob
import gzip
import hashlib
import http.server
import json
import math
import os
import re
import shutil
import socket
import socketserver
import ssl
import struct
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import zlib

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
HOME = os.path.dirname(HERE)  # where lcdpet.py and config.json live
sys.path.insert(0, HOME)
import lcdpet  # noqa: E402

env = os.environ.get
NGINX = env("GUBBINS_NGINX", "nginx")
NGINX_CONF = env("GUBBINS_NGINX_CONF", "/etc/nginx/nginx.conf")
LIVE = env("GUBBINS_HTTP_DIR", "/data/unifi-core/config/http")
SHARE = env("GUBBINS_SHARE_DIR", "/usr/share/unifi-core/http")
RUN = env("GUBBINS_RUN_DIR", "/run/gubbins-menu")
UNIFI = env("GUBBINS_UNIFI", "https://127.0.0.1")
UNITS = env("GUBBINS_UNIT_DIR", "/etc/systemd/system")
SYSTEMCTL = env("GUBBINS_SYSTEMCTL", "systemctl")
SOCKET_GROUP = env("GUBBINS_SOCKET_GROUP", "nginx")
FB = env("GUBBINS_FB", "/dev/fb0")
SETTLE = float(env("GUBBINS_SETTLE", "2"))  # nginx reloads take a moment

SOCKET = os.path.join(RUN, "ui.sock")
SNIPPET = os.path.join(LIVE, "shared-runnable-gubbins-menu.conf")
MARKER = "# gubbins-menu: managed file"
PREFIX = "/proxy/gubbins/"
TAG = '<script defer src="%sinject.js"></script>' % PREFIX
COOLDOWN = 3600
STATIC = {"/": ("panel.html", "text/html; charset=utf-8"),
          "/panel.js": ("panel.js", "text/javascript; charset=utf-8"),
          "/panel.css": ("panel.css", "text/css; charset=utf-8"),
          "/inject.js": ("inject.js", "text/javascript; charset=utf-8")}


def log(msg):
    print("gubbins-menu: %s" % msg, file=sys.stderr, flush=True)


def run(args, timeout=30):
    try:
        return subprocess.run(args, capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.SubprocessError) as e:
        return subprocess.CompletedProcess(args, 127, "", str(e))


def active(unit):
    return run([SYSTEMCTL, "is-active", "--quiet", unit]).returncode == 0


def read(path):
    try:
        with open(path, errors="replace") as f:
            return f.read()
    except OSError:
        return ""


# ---------------------------------------------------------------- web server

TOKEN = re.compile(r"""\s+|\#[^\n]*|("(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*')|([{};])|"""
                   r"""((?:\$\{\w+\}|\\.|[^\s{};"'])+)""")


def parse_nginx(text):
    """A list of (words, children). children is None for a simple directive."""
    stack, words, pos = [[]], [], 0
    while pos < len(text):
        m = TOKEN.match(text, pos)
        if not m:
            raise ValueError("can't read the web server config")
        pos = m.end()
        quoted, mark, word = m.groups()
        if quoted or word:
            words.append(quoted or word)
        elif mark == ";":
            stack[-1].append((words, None))
            words = []
        elif mark == "{":
            block = []
            stack[-1].append((words, block))
            stack.append(block)
            words = []
        elif mark == "}":
            if len(stack) == 1 or words:
                raise ValueError("unbalanced braces in the web server config")
            stack.pop()
    if len(stack) != 1 or words:
        raise ValueError("unfinished web server config")
    return stack[0]


def portal_directives(text):
    """What UniFi applies when it serves its front page, so ours can match."""
    blocks = [kids for words, kids in parse_nginx(text)
              if words == ["location", "/"] and kids is not None]
    if len(blocks) != 1:
        raise ValueError("UniFi's front page rule isn't where expected")
    keep, found_index = [], False
    for words, kids in blocks[0]:
        if kids is None:
            if words and words[0] not in ("try_files", "index", "expires", "gzip_static"):
                keep.append(words)
        elif words[:1] != ["location"]:
            raise ValueError("UniFi's front page rule has an unfamiliar %r block" % words[:1])
        elif words[1:] in (["/index.html"], ["=", "/index.html"]):
            found_index = True
            for inner, more in kids:
                if more is not None:
                    raise ValueError("UniFi's index rule has an unfamiliar block")
                if inner and inner[0] not in ("expires", "gzip_static"):
                    keep.append(inner)
    if not found_index:
        raise ValueError("UniFi's index rule isn't where expected")
    return keep


def portal_root(directives):
    roots = [w[1] for w in directives if w[0] == "root" and len(w) == 2]
    if len(roots) != 1:
        raise ValueError("can't tell where UniFi keeps its front page")
    return roots[0].strip("\"'")


def render(directives):
    mirrored = "".join("    %s;\n" % " ".join(w) for w in directives)
    return """%(marker)s
# Safe to delete. To remove properly: python3 %(script)s disable

location ^~ %(prefix)s {
    include %(share)s/security.conf;

    proxy_pass http://unix:%(socket)s:/;
    proxy_set_header Host $host;
    proxy_connect_timeout 5s;
    proxy_read_timeout 30s;
    client_max_body_size 16k;
}

# UniFi's front page, served as UniFi serves it, plus one script tag
location = /index.html {
%(mirrored)s    expires -1;

    sub_filter_once on;
    sub_filter '</head>' '%(tag)s</head>';
}
""" % {"marker": MARKER, "script": os.path.join(HERE, "menu.py"), "prefix": PREFIX,
       "share": SHARE, "socket": SOCKET, "mirrored": mirrored, "tag": TAG}


def ours(path=None):
    return read(path or SNIPPET).startswith(MARKER)


def preflight(need_backend=True):
    """Return the config we'd install, or raise ValueError saying why not."""
    if shutil.which(NGINX) is None:
        raise ValueError("nginx not found")
    for unit in ("nginx", "unifi-core"):
        if not active(unit):
            raise ValueError("%s isn't running" % unit)
    if not os.path.isdir(LIVE):
        raise ValueError("%s is missing" % LIVE)
    if "include %s/site-*.conf;" % LIVE not in read(NGINX_CONF):
        raise ValueError("nginx.conf isn't laid out as expected")
    defaults = read(os.path.join(SHARE, "shared-server-defaults.conf"))
    if "include %s/shared-runnable-*.conf;" % LIVE not in defaults:
        raise ValueError("UniFi no longer loads add-on web rules")
    if not os.path.exists(os.path.join(LIVE, "site-local-ip.conf")):
        raise ValueError("the console isn't set up yet")
    if glob.glob(os.path.join(LIVE, "site-setup*.conf")):
        raise ValueError("the console is in setup mode")
    if not os.path.exists(os.path.join(SHARE, "security.conf")):
        raise ValueError("security.conf is missing")
    directives = portal_directives(read(os.path.join(SHARE, "shared-post-setup-server.conf")))
    page = read(os.path.join(portal_root(directives), "index.html"))
    if page.count("</head>") != 1 or 'id="portal-root"' not in page:
        raise ValueError("UniFi's front page looks different")
    clash = re.compile(r"location\s+=\s*/index\.html|%s" % re.escape(PREFIX))
    for folder in (SHARE, LIVE):
        for path in glob.glob(os.path.join(folder, "*.conf")):
            if os.path.abspath(path) != os.path.abspath(SNIPPET) and clash.search(read(path)):
                raise ValueError("something else already uses that spot: %s" % path)
    if os.path.exists(SNIPPET) and not ours():
        raise ValueError("%s exists and isn't ours" % SNIPPET)
    if need_backend and not backend_ok():
        raise ValueError("the menu service isn't answering")
    return render(directives)


def backend_ok():
    try:
        with socket.socket(socket.AF_UNIX) as s:
            s.settimeout(5)
            s.connect(SOCKET)
            s.sendall(b"GET /healthz HTTP/1.0\r\n\r\n")
            reply = b""
            while chunk := s.recv(1024):
                reply += chunk
        return reply.startswith(b"HTTP/1.0 200") and reply.endswith(b"ok\n")
    except OSError:
        return False


def nginx_test(conf=None):
    r = run([NGINX, "-t", "-q", "-c", conf or NGINX_CONF])
    if r.returncode:
        lines = [x for x in r.stderr.splitlines() if "emerg" in x or "error" in x]
        log("nginx rejected the config: %s" % " / ".join(lines[:3]))
    return r.returncode == 0


def reload_nginx():
    return nginx_test() and run([NGINX, "-c", NGINX_CONF, "-s", "reload"]).returncode == 0


def sandbox_test(content):
    """nginx -t on a copy of the config with ours added, before touching anything."""
    box = tempfile.mkdtemp(prefix="gubbins-nginx.")
    try:
        copies = {LIVE: os.path.join(box, "http"), SHARE: os.path.join(box, "share")}
        files = {NGINX_CONF: os.path.join(box, "nginx.conf")}
        for src, dst in copies.items():
            os.mkdir(dst)
            for path in glob.glob(os.path.join(src, "*.conf")):
                files[path] = os.path.join(dst, os.path.basename(path))
        files[SNIPPET] = os.path.join(copies[LIVE], os.path.basename(SNIPPET))
        for src, dst in files.items():
            text = content if src == SNIPPET else read(src)
            for old, new in copies.items():
                text = text.replace(old + "/", new + "/")
            with open(dst, "w") as f:
                f.write(text)
        return nginx_test(files[NGINX_CONF])
    finally:
        shutil.rmtree(box, ignore_errors=True)


def fetch(path, packed=False):
    """(status, body) from the gateway's own web server; status 0 if no answer."""
    class Stay(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *a):
            return None

    context = ssl.create_default_context()  # only ever talks to this machine
    context.check_hostname, context.verify_mode = False, ssl.CERT_NONE
    opener = urllib.request.build_opener(
        urllib.request.ProxyHandler({}), urllib.request.HTTPSHandler(context=context), Stay)
    req = urllib.request.Request(UNIFI + path,
                                 headers={"Accept-Encoding": "gzip"} if packed else {})
    try:
        try:
            reply = opener.open(req, timeout=8)
        except urllib.error.HTTPError as e:
            reply = e
        with reply:
            body = reply.read(1 << 20)
            if reply.headers.get("Content-Encoding") == "gzip":
                body = gzip.decompress(body)
            return reply.status if hasattr(reply, "status") else reply.code, body
    except Exception:
        return 0, b""


WATCHED = ("/", "/api/ping", "/api/users/self", "/proxy/network/", "/network/default/dashboard")


def statuses():
    return tuple(fetch(p)[0] for p in WATCHED)


def baseline():
    """UniFi's replies before we change anything, once they hold still."""
    last = statuses()
    for _ in range(5):
        time.sleep(SETTLE)
        now = statuses()
        if now == last:
            if any(s == 0 or s >= 500 for s in now):
                raise ValueError("UniFi's web page isn't healthy right now: %s" % (now,))
            return now
        last = now
    raise ValueError("UniFi's web page replies keep changing")


def verify(before):
    """Raise ValueError unless UniFi still behaves and our additions work."""
    why = ""
    for _ in range(4):
        time.sleep(SETTLE)
        now = statuses()
        _, page = fetch("/", packed=True)
        if now != before:
            why = "UniFi's replies changed from %s to %s" % (before, now)
        elif TAG.encode() not in page or b'id="portal-root"' not in page:
            why = "the front page isn't being served as expected"
        elif fetch(PREFIX + "healthz") != (200, b"ok\n"):
            why = "the menu isn't reachable through the web server"
        elif fetch(PREFIX + "api/status")[0] != 401:
            why = "the menu didn't turn away a visitor who isn't signed in"
        else:
            return
    raise ValueError(why)


class Lock:
    def __enter__(self):
        os.makedirs(RUN, mode=0o755, exist_ok=True)
        self.f = open(os.path.join(RUN, "patch.lock"), "w")
        fcntl.flock(self.f, fcntl.LOCK_EX)

    def __exit__(self, *_):
        self.f.close()


def drop(reload=True):
    """Remove our web server file, if it's there."""
    try:
        os.remove(SNIPPET + ".new")
    except OSError:
        pass
    if os.path.exists(SNIPPET) and ours():
        os.remove(SNIPPET)
        log("removed the web server addition")
        if reload:
            reload_nginx()


def apply(force=False):
    """Install or refresh the web server addition. Returns True if it's in place."""
    with Lock():
        try:
            wanted = preflight()
        except ValueError as e:
            log("not adding the button: %s" % e)
            drop()
            return False
        stamp = os.path.join(RUN, "validated")
        if read(SNIPPET) == wanted:
            seen = fingerprint()
            if read(stamp) == seen:
                return True  # nothing has changed, so don't keep testing
            if nginx_test():
                write(stamp, seen)
                return True
            drop()
            return False
        failed = os.path.join(RUN, "failed")
        try:
            recent = time.time() - os.path.getmtime(failed) < COOLDOWN
        except OSError:
            recent = False
        if recent and not force and not ours():
            return False
        drop()  # an older version of ours: start from stock
        try:
            if not nginx_test():
                raise ValueError("UniFi's own config doesn't pass nginx -t right now")
            before = baseline()
        except ValueError as e:  # not our doing, so just try again next time
            log("not adding the button yet: %s" % e)
            return False
        try:
            if not sandbox_test(wanted):
                raise ValueError("the web server rejected the addition in a dry run")
            write(SNIPPET + ".new", wanted)  # doesn't match *.conf until renamed
            os.replace(SNIPPET + ".new", SNIPPET)
            if not reload_nginx():
                raise ValueError("the web server wouldn't reload")
            verify(before)
        except (ValueError, OSError) as e:
            log("backed out: %s" % e)
            drop()
            write(failed, str(e))
            return False
        try:
            os.remove(failed)
        except OSError:
            pass
        write(stamp, fingerprint())
        log("button added")
        return True


def write(path, text):
    with open(path, "w") as f:
        f.write(text)


def fingerprint():
    h = hashlib.sha256()
    for path in [NGINX_CONF] + sorted(glob.glob(os.path.join(SHARE, "*.conf"))
                                      + glob.glob(os.path.join(LIVE, "*.conf"))):
        h.update(read(path).encode())
    return h.hexdigest()


# ---------------------------------------------------------------- the service

class Refuse(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


SESSIONS = {}  # hash of cookie -> (expiry, name)
CONFIG_LOCK = threading.Lock()


def session_token(cookies):
    for part in str(cookies or "").split(";"):
        name, _, value = part.strip().partition("=")
        if name.lower() == "token" and re.fullmatch(r"[A-Za-z0-9._~+/=-]{1,4096}", value):
            return name, value
    return None


def admin_name(user):
    """The user's name if UniFi says they're an administrator, else None."""
    if isinstance(user, dict) and "data" in user and not (
            user.get("username") or user.get("role") or user.get("isOwner")):
        data = user["data"]
        user = data[0] if isinstance(data, list) and data else data
    if not isinstance(user, dict):
        return None
    perms = user.get("permissions")
    network = perms.get("network.management") if isinstance(perms, dict) else None
    if (user.get("isOwner") is True or user.get("isSuperAdmin") is True
            or str(user.get("role", "")).lower() in ("owner", "admin")
            or "admin" in [str(p).lower() for p in network or []]):
        return str(user.get("username") or user.get("first_name") or "admin")[:60]
    return None


def signed_in(cookies):
    """Ask UniFi who this is. Only administrators get through."""
    token = session_token(cookies)
    if not token:
        raise Refuse(401, "Sign in to UniFi first.")
    key = hashlib.sha256(token[1].encode()).hexdigest()
    hit = SESSIONS.get(key)
    if hit and time.monotonic() < hit[0]:
        return hit[1]
    context = ssl.create_default_context()  # UniFi's own certificate, on this machine
    context.check_hostname, context.verify_mode = False, ssl.CERT_NONE
    opener = urllib.request.build_opener(
        urllib.request.ProxyHandler({}), urllib.request.HTTPSHandler(context=context))
    req = urllib.request.Request(UNIFI + "/api/users/self",
                                 headers={"Cookie": "%s=%s" % token, "Accept": "application/json"})
    try:
        with opener.open(req, timeout=6) as r:
            user = json.loads(r.read(1 << 20))
    except urllib.error.HTTPError as e:
        if e.code in (401, 403):
            raise Refuse(401, "Sign in to UniFi first.")
        raise Refuse(503, "UniFi couldn't check your sign-in (%d)." % e.code)
    except (OSError, ValueError):
        raise Refuse(503, "UniFi couldn't check your sign-in just now.")
    name = admin_name(user)
    if name is None:
        # field names only, never values: enough to fix the check if UniFi changes
        log("signed-in user not recognised as an administrator; fields: %s"
            % sorted(user if isinstance(user, dict) else []))
        raise Refuse(403, "Only a UniFi administrator can manage Gubbins.")
    if len(SESSIONS) > 100:
        SESSIONS.clear()
    SESSIONS[key] = (time.monotonic() + 15, name)
    return name


def config_path():
    return os.path.join(HOME, "config.json")


def load_config():
    """The user's settings as written; refuses to guess at a broken file."""
    try:
        with open(config_path()) as f:
            data = json.load(f)
    except FileNotFoundError:
        return {}
    except (OSError, ValueError):
        data = None
    if not isinstance(data, dict):
        raise Refuse(409, "config.json has a typo in it. Fix that first, so nothing gets lost.")
    return data


def change_config(changes):
    with CONFIG_LOCK:
        cfg = load_config() or dict(lcdpet.DEFAULTS)
        cfg.update(changes)
        tmp = config_path() + ".menu.tmp"
        with open(tmp, "w") as f:
            json.dump(cfg, f, indent=2)
        os.replace(tmp, config_path())
        tell({"event": "config"})


def tell(cmd):
    lcdpet.save_json(lcdpet.CMD_FILE, cmd)


def clock(value, blank=False):
    if blank and value == "":
        return value
    if isinstance(value, str) and re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", value):
        return value
    raise Refuse(400, "Times look like 22:00.")


def number(low, high):
    def check(value):
        if type(value) in (int, float) and math.isfinite(value) and low <= value <= high:
            return value
        raise Refuse(400, "Numbers there run from %g to %g." % (low, high))
    return check


def flag(value):
    if type(value) is bool:
        return value
    raise Refuse(400, "That one is on or off.")


def hat(value):
    if value in ("auto", "none", "santa", "party"):
        return value
    raise Refuse(400, "No such hat.")


SETTINGS = {
    "night_start": clock, "night_end": clock, "night_brightness": number(0.05, 1),
    "report_time": lambda v: clock(v, blank=True), "hat": hat,
    "evolution": flag, "occasions": flag, "night_screen_off": flag,
    "quiet_mbps": number(0, 100000), "busy_mbps": number(0.1, 100000),
    "panic_mbps": number(0.1, 100000), "lag_ms": number(1, 10000),
}
APP_UPDATES = {"network": "NETWORK UPDATE", "protect": "PROTECT UPDATE",
               "access": "ACCESS UPDATE", "talk": "TALK UPDATE",
               "connect": "CONNECT UPDATE", "innerspace": "SPACE UPDATE"}
HOST = r"[A-Za-z0-9]([A-Za-z0-9.-]{0,251}[A-Za-z0-9])?"


def check_services(items):
    if not isinstance(items, list) or len(items) > 12:
        raise Refuse(400, "Twelve services at most.")
    tidy, names = [], set()
    for item in items:
        if not isinstance(item, dict):
            raise Refuse(400, "That service list is muddled.")
        name = lcdpet.clean_text(str(item.get("name", "")))
        kind, target = item.get("check"), str(item.get("target", "")).strip()
        if not 0 < len(name) <= 14 or name in names:
            raise Refuse(400, "Each service needs its own short name.")
        good = False
        if kind == "ping":
            good = bool(re.fullmatch(HOST, target) or (
                ":" in target and re.fullmatch(r"[0-9A-Fa-f][0-9A-Fa-f:]{1,44}", target)))
        elif kind == "tcp":
            m = re.fullmatch(HOST + r":(\d{1,5})", target)
            good = bool(m) and 0 < int(m.group(m.lastindex)) < 65536
        elif kind == "http":
            if re.fullmatch(r"https?://[^\s]{1,500}", target):
                try:
                    good = bool(urllib.parse.urlsplit(target).hostname)
                except ValueError:
                    pass
        if not good:
            raise Refuse(400, "%s: that target doesn't suit a %s check." % (
                name, kind if kind in ("ping", "tcp", "http") else "known"))
        names.add(name)
        tidy.append({"name": name, "check": kind, "target": target})
    return tidy


def status(user):
    problem = None
    try:
        saved = load_config()
    except Refuse as e:
        saved, problem = {}, str(e)
    cfg = dict(lcdpet.DEFAULTS, **saved)
    unit = run([SYSTEMCTL, "is-active", "gubbins"]).stdout.strip()
    return {"user": user, "running": active("gubbins"), "problem": problem,
            "starting": unit in ("activating", "reloading"),
            "skin": cfg["skin"], "skins": lcdpet.skin_names(), "tests": list(lcdpet.TESTS),
            "settings": {k: cfg[k] for k in SETTINGS},
            "services": [s for s in cfg["services"] if isinstance(s, dict)]
            if isinstance(cfg["services"], list) else []}


def act(route, data):
    """Carry out one change and return a line to show the user."""
    if route == "say":
        text = lcdpet.clean_text(str(data.get("text", "")))
        if not text:
            raise Refuse(400, "Nothing to say. Letters, numbers and simple punctuation only.")
        if not active("gubbins"):
            raise Refuse(409, "He isn't on the screen right now.")
        tell({"event": "msg", "text": text})
        return "Told him."
    if route == "test":
        if data.get("name") not in lcdpet.TESTS:
            raise Refuse(400, "He doesn't know that one.")
        if not active("gubbins"):
            raise Refuse(409, "He isn't on the screen right now.")
        tell({"event": data["name"]})
        return "Watch the screen."
    if route == "skin":
        name = data.get("name")
        if name not in lcdpet.skin_names() or (
                name != "blob" and lcdpet.load_skin(name) is lcdpet.BLOB):
            raise Refuse(400, "That skin won't load.")
        change_config({"skin": name})
        return "New look on the way."
    if route == "settings":
        if not data or set(data) - set(SETTINGS):
            raise Refuse(400, "Unknown setting.")
        change_config({k: SETTINGS[k](v) for k, v in data.items()})
        return "Saved."
    if route == "services":
        change_config({"services": check_services(data.get("services"))})
        return "Saved. He checks every 30 seconds."
    if route == "pending":  # the UniFi page saw updates waiting
        apps = data.get("apps", [])
        if (set(data) - {"firmware", "apps"} or type(data.get("firmware", False)) is not bool
                or not isinstance(apps, list) or len(apps) > 6
                or any(a not in APP_UPDATES for a in apps)):
            raise Refuse(400, "That update note is muddled.")
        names = (["FIRMWARE READY"] if data.get("firmware") else []) + [
            APP_UPDATES[a] for a in dict.fromkeys(apps)]
        if active("gubbins"):  # nobody's listening otherwise, and it'd replay later
            tell({"event": "pending", "names": names})
        return "Noted."
    if route == "power":
        words = {"start": "He's on his way. Give him a minute.",
                 "stop": "Normal screen coming back.",
                 "restart": "Restarting. Back in about a minute."}
        verb = data.get("action")
        if verb not in words:
            raise Refuse(400, "Start, stop or restart.")
        if run([SYSTEMCTL, verb, "--no-block", "gubbins"]).returncode:
            raise Refuse(500, "The gateway wouldn't do that.")
        return words[verb]
    raise Refuse(404, "Nothing here.")


def png(width, height, frame):
    """A PNG from the screen's 16-bit pixels."""
    rows = bytearray()
    for y in range(height):
        rows.append(0)
        for (v,) in struct.iter_unpack("<H", frame[y * width * 2:(y + 1) * width * 2]):
            rows += bytes(((v >> 11) * 255 // 31, ((v >> 5) & 63) * 255 // 63,
                           (v & 31) * 255 // 31))

    def chunk(kind, body):
        return (struct.pack(">I", len(body)) + kind + body
                + struct.pack(">I", zlib.crc32(kind + body)))

    return (b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(bytes(rows), 6)) + chunk(b"IEND", b""))


def screen():
    try:
        with open(FB, "rb") as f:
            frame = f.read(lcdpet.W * lcdpet.H * 2)
    except OSError:
        raise Refuse(503, "Can't see the screen.")
    if len(frame) != lcdpet.W * lcdpet.H * 2:
        raise Refuse(503, "Can't see the screen.")
    return png(lcdpet.W, lcdpet.H, frame)


def portrait(name):
    if name not in lcdpet.skin_names():
        raise Refuse(404, "No such skin.")
    view = {"mood": "chill", "caption": name.upper()[:14], "skin": lcdpet.load_skin(name),
            "stage": "adult"}
    return png(lcdpet.W, lcdpet.H, lcdpet.render(view, 1, 8.0, 1.2, None, None))


class Handler(http.server.BaseHTTPRequestHandler):
    timeout = 15
    server_version = "gubbins"
    sys_version = ""

    def log_message(self, *args):
        pass  # no request logs: they'd wear the storage for nothing

    def reply(self, status, body, kind="application/json"):
        if isinstance(body, dict):
            body = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Security-Policy",
                         "default-src 'self'; frame-ancestors 'self'; base-uri 'none'; "
                         "form-action 'none'")
        self.end_headers()
        self.wfile.write(body)

    def handle_safely(self, work):
        try:
            work(urllib.parse.urlsplit(self.path))
        except Refuse as e:
            self.reply(e.status, {"error": str(e)})
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            pass
        except Exception as e:
            log("request failed: %r" % e)
            self.reply(500, {"error": "Something broke. See: journalctl -u gubbins-menu"})

    def do_GET(self):
        self.handle_safely(self.get)

    def do_POST(self):
        self.handle_safely(self.post)

    def get(self, url):
        if url.path == "/healthz":
            return self.reply(200, b"ok\n", "text/plain")
        if url.path in STATIC:
            name, kind = STATIC[url.path]
            with open(os.path.join(HERE, name), "rb") as f:
                return self.reply(200, f.read(), kind)
        if not url.path.startswith("/api/"):
            raise Refuse(404, "Nothing here.")
        user = signed_in(self.headers.get("Cookie"))
        if url.path == "/api/status":
            return self.reply(200, status(user))
        if url.path == "/api/screen.png":
            return self.reply(200, screen(), "image/png")
        if url.path == "/api/skin.png":
            name = urllib.parse.parse_qs(url.query).get("name", [""])[0]
            return self.reply(200, portrait(name), "image/png")
        raise Refuse(404, "Nothing here.")

    def post(self, url):
        try:
            length = int(self.headers.get("Content-Length", ""))
        except ValueError:
            raise Refuse(411, "No length.")
        if not 0 <= length <= 16384:
            raise Refuse(413, "Too big.")
        raw = self.rfile.read(length)
        signed_in(self.headers.get("Cookie"))
        # Another website must not be able to use your sign-in: browsers won't let
        # it send this header, and they say where a request really came from.
        origin = self.headers.get("Origin")
        host = (self.headers.get("Host") or "").lower().strip("[]")
        if (self.headers.get("X-Gubbins") != "1"
                or self.headers.get_content_type() != "application/json"
                or self.headers.get("Sec-Fetch-Site", "same-origin") != "same-origin"
                or (origin is not None
                    and (urllib.parse.urlsplit(origin).hostname or "") != host)):
            raise Refuse(403, "That didn't come from the Gubbins menu.")
        try:
            data = json.loads(raw)
        except ValueError:
            data = None
        if not isinstance(data, dict):
            raise Refuse(400, "Garbled request.")
        if not url.path.startswith("/api/"):
            raise Refuse(404, "Nothing here.")
        self.reply(200, {"message": act(url.path[5:], data)})


class Server(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    daemon_threads = True


def make_server():
    os.makedirs(RUN, mode=0o755, exist_ok=True)
    try:
        os.remove(SOCKET)
    except FileNotFoundError:
        pass
    old = os.umask(0o177)
    try:
        server = Server(SOCKET, Handler)
    finally:
        os.umask(old)
    if SOCKET_GROUP:  # the web server may connect, other users may not
        import grp
        os.chown(SOCKET, -1, grp.getgrnam(SOCKET_GROUP).gr_gid)
    os.chmod(SOCKET, 0o660)
    return server


# ---------------------------------------------------------------- on and off

def units():
    me = "/usr/bin/python3 %s" % os.path.join(HERE, "menu.py")
    return {
        "gubbins-menu.service": """[Unit]
Description=Gubbins menu service
After=network.target

[Service]
ExecStart=%s serve
Restart=always
RestartSec=10
Nice=10
NoNewPrivileges=yes

[Install]
WantedBy=multi-user.target
""" % me,
        "gubbins-menu-guard.service": """[Unit]
Description=Start every boot with UniFi's stock web config
Before=nginx.service unifi-core.service
RequiresMountsFor=%s

[Service]
Type=oneshot
ExecStart=%s clean

[Install]
WantedBy=multi-user.target
""" % (HERE, me),
        "gubbins-menu-hook.service": """[Unit]
Description=Keep the Gubbins button in UniFi's web page

[Service]
Type=oneshot
ExecStart=%s apply
""" % me,
        "gubbins-menu-hook.timer": """[Unit]
Description=Check the Gubbins button every couple of minutes

[Timer]
OnBootSec=3min
OnUnitInactiveSec=2min
AccuracySec=15s

[Install]
WantedBy=timers.target
""",
    }


def enable():
    try:
        preflight(need_backend=False)
    except ValueError as e:
        sys.exit("Not turned on, nothing changed: %s" % e)
    for name, text in units().items():
        write(os.path.join(UNITS, name), text)
    run([SYSTEMCTL, "daemon-reload"])
    run([SYSTEMCTL, "enable", "gubbins-menu.service", "gubbins-menu-guard.service"])
    run([SYSTEMCTL, "restart", "gubbins-menu.service"])
    for _ in range(40):
        if backend_ok():
            break
        time.sleep(0.5)
    if not apply(force=True):
        disable(quiet=True)
        sys.exit("Not turned on. The reason is above, and UniFi is as it was.")
    run([SYSTEMCTL, "enable", "gubbins-menu-hook.timer"])
    run([SYSTEMCTL, "restart", "gubbins-menu-hook.timer"])
    print("Menu is on. Refresh UniFi and open Settings: look for the Gubbins button.")
    print("Direct address: https://YOUR_GATEWAY%s" % PREFIX)
    print("Turn it off:    python3 %s disable" % os.path.join(HERE, "menu.py"))


def disable(quiet=False):
    names = list(units())
    run([SYSTEMCTL, "disable", "--now", "gubbins-menu-hook.timer"])
    run([SYSTEMCTL, "stop", "gubbins-menu-hook.service"])
    with Lock():
        drop()
    run([SYSTEMCTL, "disable", "--now", "gubbins-menu.service"])
    run([SYSTEMCTL, "disable", "gubbins-menu-guard.service"])
    for name in names:
        try:
            os.remove(os.path.join(UNITS, name))
        except FileNotFoundError:
            pass
    run([SYSTEMCTL, "daemon-reload"])
    if not quiet:
        print("Menu is off and UniFi's web page is back to stock.")


def report():
    print("button installed: %s" % ("yes" if ours() else "no"))
    print("menu service:     %s" % ("answering" if backend_ok() else "not answering"))
    try:
        preflight(need_backend=False)
        print("web page layout:  recognised")
    except ValueError as e:
        print("web page layout:  %s" % e)
    failed = read(os.path.join(RUN, "failed"))
    if failed:
        print("last failure:     %s" % failed)


def main(argv):
    command = argv[0] if len(argv) == 1 else ""
    if command == "serve":
        make_server().serve_forever()
    elif command == "apply":
        apply()
    elif command == "clean":
        drop(reload=False)
    elif command == "enable":
        enable()
    elif command == "disable":
        disable()
    elif command == "status":
        report()
    else:
        sys.exit("Use: menu.py enable | disable | status")


if __name__ == "__main__":
    main(sys.argv[1:])
