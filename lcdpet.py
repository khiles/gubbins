#!/usr/bin/env python3
"""Gubbins: a network creature for the UCG-Fiber's 160x80 screen.

Pure standard library. Pauses udr-ui while running, resumes it on exit.
  python3 lcdpet.py                 live mode
  python3 lcdpet.py --demo          cycle through every look with fake numbers
  python3 lcdpet.py say HELLO       make the running Gubbins announce something
  echo "hi" | python3 lcdpet.py say -
  python3 lcdpet.py test ghost      fake an event: ghost alert stranger party santa night
"""
import argparse
import json
import os
import re
import signal
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request

W, H = 160, 80


def rgb(r, g, b):
    v = ((r & 0xF8) << 8) | ((g & 0xFC) << 3) | (b >> 3)
    return bytes((v & 0xFF, v >> 8))  # RGB565, little-endian


BG = rgb(8, 10, 18)
WHITE = rgb(255, 255, 255)
BLACK = rgb(0, 0, 0)
GREY = rgb(130, 140, 160)
DOWN = rgb(80, 220, 255)
UP = rgb(255, 130, 220)
SWEAT = rgb(120, 200, 255)

BODY = {
    "sleep": rgb(105, 100, 200),
    "chill": rgb(70, 210, 150),
    "busy": rgb(255, 180, 50),
    "panic": rgb(245, 70, 70),
    "queasy": rgb(165, 190, 60),
    "ghost": rgb(215, 225, 245),
    "alert": rgb(255, 120, 30),
    "stranger": rgb(190, 100, 235),
    "msg": rgb(60, 190, 255),
    "party": rgb(255, 105, 180),
}
RED = rgb(220, 30, 40)
GOLD = rgb(255, 220, 60)

# The case window is pill-shaped, so captions are 14 characters at most
LINES = {
    "sleep": ["DO NOT PING", "FIBRE DREAMS", "OFF SHIFT"],
    "chill": ["VIBING", "TOO QUIET...", "SNIFF SNIFF"],
    "busy": ["NOM NOM DATA", "BUSY, PAL", "WHO'S ON TV?"],
    "panic": ["TOO MUCH!!", "MY POOR PIPES!", "WHO DID THIS?!"],
    "queasy": ["LAG... URGH", "PING FEELS ODD", "BIT SEASICK"],
}
EXISTENTIAL = ["AM I A ROUTER?", "WHAT IS WIFI?", "PACKETS FEEL?", "WHY AM I HERE"]

DEFAULTS = {
    "quiet_mbps": 1.0,
    "busy_mbps": 100.0,
    "panic_mbps": 1000.0,
    "lag_ms": 80,
    "night_start": "22:00",
    "night_end": "07:00",
    "night_brightness": 0.35,
    "hat": "auto",
    "stranger_learn_hours": 24,
    "internet_hosts": ["1.1.1.1", "8.8.8.8"],
    "services": [],  # add your own in config.json (see config.example.json)
}
CMD_FILE = os.environ.get("GUBBINS_CMD", "/tmp/gubbins.cmd")

# 3x5 font: each glyph is five rows of three bits, written as five octal digits
FONT = {
    "A": "25755", "B": "65656", "C": "34443", "D": "65556", "E": "74647",
    "F": "74644", "G": "34553", "H": "55755", "I": "72227", "J": "11152",
    "K": "55655", "L": "44447", "M": "57755", "N": "65555", "O": "25552",
    "P": "65644", "Q": "25563", "R": "65655", "S": "34216", "T": "72222",
    "U": "55557", "V": "55552", "W": "55775", "X": "55255", "Y": "55222",
    "Z": "71247", "0": "75557", "1": "26227", "2": "61247", "3": "61216",
    "4": "55711", "5": "74616", "6": "34757", "7": "71222", "8": "75757",
    "9": "75716", ".": "00002", ",": "00024", ":": "02020", "!": "22202",
    "?": "61202", "'": "22000", "-": "00700", " ": "00000",
    "/": "11244", "+": "02720", "%": "51245", "#": "57575",
}


class Canvas:
    def __init__(self):
        self.buf = bytearray(BG * (W * H))

    def rect(self, x, y, w, h, c):
        x0, x1 = max(0, x), min(W, x + w)
        if x1 <= x0:
            return
        row = c * (x1 - x0)
        for yy in range(max(0, y), min(H, y + h)):
            i = (yy * W + x0) * 2
            self.buf[i:i + len(row)] = row

    def ellipse(self, cx, cy, rx, ry, c):
        for dy in range(-ry, ry + 1):
            half = int(rx * (1 - (dy / (ry + 0.5)) ** 2) ** 0.5)
            self.rect(cx - half, cy + dy, half * 2 + 1, 1, c)

    def arrow(self, x, y, c, up=False):
        # 6x10: a two pixel shaft and a solid triangular head
        parts = [(2, 0, 2, 5), (0, 5, 6, 2), (1, 7, 4, 2), (2, 9, 2, 1)]
        for dx, dy, w, h in parts:
            self.rect(x + dx, y + (10 - dy - h if up else dy), w, h, c)

    def text(self, x, y, s, c, scale=2):
        for ch in s:
            for row, bits in enumerate(FONT.get(ch, FONT[" "])):
                for col in range(3):
                    if int(bits) & (4 >> col):
                        self.rect(x + col * scale, y + row * scale, scale, scale, c)
            x += 4 * scale


def hat(cv, kind, cx, top):
    if kind == "santa":
        for i in range(9):
            cv.rect(cx - 4 - i + (8 - i) // 2, top - 7 + i, 8 + i * 2, 1, RED)
        cv.rect(cx + 8, top - 6, 7, 3, RED)
        cv.ellipse(cx + 16, top - 2, 3, 3, WHITE)
        cv.rect(cx - 15, top + 1, 31, 4, WHITE)
    elif kind == "party":
        for i in range(10):
            cv.rect(cx - i * 3 // 4, top - 6 + i, i * 3 // 2 + 1, 1,
                    GOLD if (i // 3) % 2 else DOWN)
        cv.ellipse(cx, top - 5, 2, 2, UP)


def ghost(cv, tick):
    cx, cy = 46, 31 + (0, 1, 2, 3, 3, 2, 1, 0)[tick % 8]
    c = BODY["ghost"]
    cv.ellipse(cx, cy, 24, 20, c)
    cv.rect(cx - 24, cy, 49, 17, c)
    for n in range(4):
        cv.ellipse(cx - 18 + n * 12, cy + 17 + (tick // 2 + n) % 2 * 2, 6, 4, c)
    for x in (cx - 10, cx + 10):
        for i in range(-4, 5):
            cv.rect(x + i, cy - 4 + i, 2, 2, BLACK)
            cv.rect(x + i, cy - 4 - i, 2, 2, BLACK)
    cv.ellipse(cx, cy + 9, 4, 5, BLACK)


def creature(cv, mood, t, hot=False, girth=0, antic=None, hat_kind=None):
    tick = int(t * 4)
    if mood == "ghost":
        ghost(cv, tick)
        return
    cx, cy = 46, 33
    rx, ry = 26 + girth * 8 // 5, 22
    if mood == "sleep":
        breathe = (tick // 4) % 2
        ry -= 3 - breathe
        cy += 4 - breathe
    elif mood in ("chill", "queasy", "stranger"):
        cy += (tick // 3) % 2
        if antic == "hiccup":
            cx += 3 if tick % 5 == 0 else 0
    elif mood in ("busy", "msg"):
        cy += tick % 2 * 2
    elif mood == "party":
        cy += tick % 2 * 3
    else:
        cx += (-3, 3)[tick % 2]

    body = BODY[mood]
    # feet, ears, body
    cv.ellipse(cx - 16, cy + ry - 1, 8, 4, body)
    cv.ellipse(cx + 16, cy + ry - 1, 8, 4, body)
    cv.ellipse(cx - 20, cy - ry + 5, 6, 9, body)
    cv.ellipse(cx + 20, cy - ry + 5, 6, 9, body)
    cv.ellipse(cx, cy, rx, ry, body)

    lx, rxe, ey = cx - 12, cx + 12, cy - 5
    if mood == "sleep":
        for x in (lx, rxe):
            cv.rect(x - 5, ey + 1, 11, 2, BLACK)
        cv.ellipse(cx, cy + 9, 2 + (tick // 4) % 2, 2, BLACK)
        for n in range(3):
            step = (tick // 2 + n * 3) % 9
            cv.text(74 + step, 32 - step * 3, "Z", GREY, 1 + step // 5)
    elif mood == "chill" and antic == "yawn":
        for x in (lx, rxe):
            cv.rect(x - 5, ey, 11, 2, BLACK)
        cv.ellipse(cx, cy + 9, 7, 8, BLACK)
    elif mood in ("chill", "queasy"):
        blink = tick % 17 == 0
        look = (0, 0, -2, 0, 2, 0)[(tick // 8) % 6]
        if antic == "ball":
            bounce = (0, 4, 10, 18, 26, 18, 10, 4)[tick % 8]
            look = 2
            cv.ellipse(84, 48 - bounce, 4, 4, GOLD)
        for x in (lx, rxe):
            if blink:
                cv.rect(x - 5, ey, 11, 2, BLACK)
            else:
                cv.ellipse(x, ey, 6, 7, WHITE)
                cv.ellipse(x + look, ey + 1, 3, 4, BLACK)
                cv.rect(x + look - 1, ey - 1, 2, 2, WHITE)
        if mood == "queasy":
            for i in range(-9, 9, 3):
                cv.rect(cx + i, cy + 9 + ((i // 3 + tick // 2) % 2) * 2, 4, 2, BLACK)
        else:
            cv.rect(cx - 6, cy + 10, 13, 2, BLACK)
            cv.rect(cx - 8, cy + 8, 3, 2, BLACK)
            cv.rect(cx + 6, cy + 8, 3, 2, BLACK)
    elif mood == "busy":
        look = (-3, 0, 3, 0)[tick % 4]
        for x in (lx, rxe):
            cv.ellipse(x, ey, 7, 6, WHITE)
            cv.ellipse(x + look, ey, 3, 3, BLACK)
            cv.rect(x - 6, ey - 10, 13, 2, BLACK)
        cv.ellipse(cx, cy + 10, 7, 2 + tick % 2 * 2, BLACK)
    elif mood == "stranger":
        look = -3 if (tick // 6) % 2 else 3
        for x in (lx, rxe):
            cv.ellipse(x, ey, 7, 4, WHITE)
            cv.ellipse(x + look, ey, 2, 3, BLACK)
            cv.rect(x - 7, ey - 7, 15, 3, BLACK)
        cv.rect(cx - 5, cy + 10, 11, 2, BLACK)
        cv.text(80, 10, "?", WHITE, 3)
    elif mood in ("msg", "party"):
        for x in (lx, rxe):
            cv.ellipse(x, ey, 6, 7, WHITE)
            cv.ellipse(x, ey + 1, 3, 4, BLACK)
        cv.ellipse(cx, cy + 10, 8, 3 + tick % 2 * 3, BLACK)
        if mood == "party":
            for n in range(9):
                cv.rect(74 + (n * 7) % 16, 8 + (tick * 3 + n * 11) % 44, 2, 2,
                        (GOLD, DOWN, WHITE)[n % 3])
    else:  # panic, alert
        for i, x in enumerate((lx, rxe)):
            cv.ellipse(x, ey - 1, 9, 10, WHITE)
            cv.ellipse(x + (tick % 3 - 1), ey - 1, 2, 2, BLACK)
            if mood == "alert":
                for k in range(7):
                    step = k // 2 if i == 0 else 3 - k // 2
                    cv.rect(x - 7 + k * 2, ey - 15 + step, 3, 2, BLACK)
        cv.ellipse(cx, cy + 12, 8, 7, BLACK)
        if mood == "alert" and tick % 4 < 3:
            cv.text(82, 14, "!", GOLD, 4)

    if mood == "panic" or hot:
        drop = tick % 6 * 3
        sx = min(cx + rx + 5, 88)
        cv.ellipse(sx, cy - 14 + drop, 2, 3, SWEAT)
        cv.rect(sx, cy - 19 + drop, 1, 3, SWEAT)
    if hat_kind:
        hat(cv, hat_kind, cx, cy - ry)


def fmt_rate(mbps):
    if mbps >= 999.5:
        return "%.1fG" % (mbps / 1000)
    if mbps >= 9.95:
        return "%.0fM" % mbps
    return "%.1fM" % mbps


def fmt_eaten(n):
    gb = n / 1e9
    if gb >= 999.5:
        return "%.2fTB EATEN" % (gb / 1000)
    if gb >= 1:
        return "%.1fGB EATEN" % gb
    return "%.0fMB EATEN" % (n / 1e6)


def fmt_gone(secs):
    secs = int(secs)
    if secs >= 3600:
        return "GONE %dH %02dM" % (min(secs // 3600, 99), secs % 3600 // 60)
    return "GONE %dM %02dS" % (secs // 60, secs % 60)


_dim = {}


def dim(buf, level):
    table = _dim.get(level)
    if table is None:
        table = _dim[level] = {}
    out = []
    for i in range(0, len(buf), 2):
        px = buf[i] | buf[i + 1] << 8
        new = table.get(px)
        if new is None:
            r, g, b = (px >> 11) * 8, ((px >> 5) & 63) * 4, (px & 31) * 8
            new = table[px] = rgb(int(r * level), int(g * level), int(b * level))
        out.append(new)
    return b"".join(out)


def render(view, t, down, up, temp, ping):
    cv = Canvas()
    mood = view["mood"]
    hot = temp is not None and temp >= 85
    creature(cv, mood, t, hot, view.get("girth", 0), view.get("antic"), view.get("hat"))
    cv.text(94, 10, time.strftime("%H:%M"), WHITE)
    cv.arrow(94, 22, DOWN)
    cv.text(102, 22, fmt_rate(down), DOWN)
    cv.arrow(94, 34, UP, up=True)
    cv.text(102, 34, fmt_rate(up), UP)
    if ping is not None and int(t // 4) % 2:
        cv.text(94, 46, "%dMS" % min(ping, 999), BODY["queasy"] if mood == "queasy" else GREY)
    elif temp is not None:
        cv.text(94, 46, "%.0fC" % temp, BODY["panic"] if hot else GREY)
    line = view["caption"][:14]
    cv.text((W - (len(line) * 8 - 2)) // 2, 61, line, BODY[mood])
    if view.get("dim"):
        return dim(cv.buf, view["dim"])
    return bytes(cv.buf)


def wan_iface():
    try:
        out = subprocess.run(["ip", "-o", "route", "get", "1.1.1.1"],
                             capture_output=True, text=True, timeout=3).stdout.split()
        return out[out.index("dev") + 1]
    except (OSError, ValueError, IndexError, subprocess.SubprocessError):
        return None


def counters(iface):
    try:
        base = "/sys/class/net/%s/statistics/" % iface
        with open(base + "rx_bytes") as r, open(base + "tx_bytes") as s:
            return int(r.read()), int(s.read())
    except (OSError, ValueError):
        return None


def cpu_temp():
    temps = []
    root = "/sys/class/thermal"
    try:
        zones = os.listdir(root)
    except OSError:
        return None
    for z in zones:
        try:
            with open("%s/%s/temp" % (root, z)) as f:
                v = int(f.read())
        except (OSError, ValueError):
            continue
        v = v / 1000 if v > 1000 else v
        if 0 < v < 130:
            temps.append(v)
    return max(temps) if temps else None


def ui_pids():
    found = []
    for d in os.listdir("/proc"):
        if not d.isdigit():
            continue
        try:
            with open("/proc/%s/cmdline" % d, "rb") as f:
                exe = f.read().split(b"\0")[0]
        except OSError:
            continue
        if os.path.basename(exe) == b"udr-ui":
            found.append(int(d))
    return found


def signal_ui(sig):
    for pid in ui_pids():
        try:
            os.kill(pid, sig)
        except ProcessLookupError:
            pass


def log(msg):
    print(msg, flush=True)


def load_json(path, fallback):
    try:
        with open(path) as f:
            data = json.load(f)
        if isinstance(data, dict):
            return data
        log("Ignoring %s: not a JSON object" % path)
    except FileNotFoundError:
        pass
    except (OSError, ValueError) as e:
        log("Ignoring %s: %s" % (path, e))
    return dict(fallback)


def save_json(path, data):
    try:
        with open(path + ".tmp", "w") as f:
            json.dump(data, f, indent=2)
        os.replace(path + ".tmp", path)
    except OSError as e:
        log("Couldn't save %s: %s" % (path, e))


def ping_ms(host):
    try:
        r = subprocess.run(["ping", "-c", "1", "-W", "2", host],
                           capture_output=True, text=True, timeout=4)
    except (OSError, subprocess.SubprocessError):
        return None
    if r.returncode:
        return None
    m = re.search(r"time[=<]([\d.]+)", r.stdout)
    return round(float(m.group(1))) if m else None


def service_up(svc):
    kind, target = svc["check"], svc["target"]
    try:
        if kind == "ping":
            return ping_ms(target) is not None
        if kind == "tcp":
            host, port = target.rsplit(":", 1)
            socket.create_connection((host, int(port)), timeout=4).close()
            return True
        req = urllib.request.Request(target, headers={"User-Agent": "Gubbins/1.0"})
        urllib.request.urlopen(req, timeout=8).close()
        return True
    except urllib.error.HTTPError as e:
        return e.code < 500  # a refusal still means something is answering
    except Exception:
        return False


def parse_neigh(text):
    """MAC -> IP for devices on the LAN bridges."""
    found = {}
    for line in text.splitlines():
        p = line.split()
        if "lladdr" in p and "dev" in p and p[p.index("dev") + 1].startswith("br"):
            if p[-1] not in ("FAILED", "INCOMPLETE"):
                found[p[p.index("lladdr") + 1].lower()] = p[0]
    return found


def neighbours():
    try:
        out = subprocess.run(["ip", "-4", "neigh", "show"], capture_output=True,
                             text=True, timeout=3).stdout
    except (OSError, subprocess.SubprocessError):
        return {}
    return parse_neigh(out)


class Probes:
    """Slow network checks, kept off the animation loop."""

    def __init__(self, cfg):
        self.cfg = cfg
        self.ping = None
        self.fails = 0
        self.failed_since = None
        self.down = []
        self.seen = {}

    def start(self):
        for fn in (self.internet, self.services, self.devices):
            threading.Thread(target=self.forever, args=(fn,), daemon=True).start()

    def forever(self, fn):
        while True:
            try:
                pause = fn()
            except Exception as e:  # a bad config entry mustn't kill the checks
                log("Check failed: %r" % e)
                pause = 60
            time.sleep(pause)

    def internet(self):
        started = time.monotonic()
        result = None
        for host in self.cfg["internet_hosts"]:
            result = ping_ms(host)
            if result is not None:
                break
        self.ping = result
        if result is None:
            self.failed_since = self.failed_since or started
            self.fails += 1
        else:
            self.fails, self.failed_since = 0, None
        return 5

    def services(self):
        counts = getattr(self, "counts", {})
        self.counts = counts
        down = []
        for svc in self.cfg["services"]:
            name = str(svc["name"]).upper()
            if svc["check"] == "http" and self.fails:
                counts[name] = 0  # no internet, so a public site proves nothing
                continue
            counts[name] = 0 if service_up(svc) else counts.get(name, 0) + 1
            if counts[name] >= 2:  # two misses in a row before shouting
                down.append(name)
        if down != self.down:
            log("Services down: %s" % (", ".join(down) or "none"))
        self.down = down
        return 30

    def devices(self):
        self.seen = neighbours()
        return 15


class Brain:
    """Turns what is happening into what Gubbins should look like."""

    def __init__(self, cfg, state, wall=None):
        self.cfg, self.state = cfg, state
        self.state.setdefault("known", {})
        self.state.setdefault("first_run", wall or time.time())
        self.state.setdefault("record", 0)
        self.state.setdefault("day", "")
        self.state.setdefault("eaten", 0)
        self.events = {}  # name -> (expiry, detail)
        self.quiet_since = None
        self.last_party = -1e9

    def fire(self, name, now, secs=30, detail=None):
        self.events[name] = (now + secs, detail)

    def active(self, name, now):
        e = self.events.get(name)
        return e if e and now < e[0] else None

    def eat(self, nbytes, day):
        if day != self.state["day"]:
            self.state["day"], self.state["eaten"] = day, 0
        self.state["eaten"] += nbytes

    def girth(self):
        gb = self.state["eaten"] / 1e9
        return sum(gb >= step for step in (5, 20, 50, 100, 200))

    def record(self, down, now):
        old = self.state["record"]
        if down < 100 or down <= old * 1.05:
            return
        self.state["record"] = down
        if old and now - self.last_party > 120:
            self.last_party = now
            self.fire("party", now, 45)

    def devices(self, seen, now, wall):
        learning = wall - self.state["first_run"] < self.cfg["stranger_learn_hours"] * 3600
        for mac, ip in seen.items():
            if mac in self.state["known"]:
                continue
            self.state["known"][mac] = ip
            if not learning:
                log("New device: %s %s" % (ip, mac))
                self.fire("stranger", now, 30, ip)

    def is_night(self, hhmm):
        a, b = self.cfg["night_start"], self.cfg["night_end"]
        if a == b:
            return False
        return a <= hhmm < b if a < b else hhmm >= a or hhmm < b

    def view(self, now, down, up, temp, ping, offline_for, services_down, lt):
        cfg = self.cfg
        night = self.is_night(time.strftime("%H:%M", lt)) or bool(self.active("night", now))
        load = down + up
        if load >= cfg["quiet_mbps"]:
            self.quiet_since = None
        elif self.quiet_since is None:
            self.quiet_since = now

        kind = cfg["hat"]
        if kind == "auto":
            kind = "santa" if lt.tm_mon == 12 else None
        if kind == "none":
            kind = None
        if self.active("santa", now):
            kind = "santa"
        v = {"girth": self.girth(), "hat": kind,
             "dim": cfg["night_brightness"] if night else None}
        slot = int(now // 6)

        def pick(mood, caption=None):
            v["mood"] = mood
            v["caption"] = caption or LINES[mood][int(now // 8) % len(LINES[mood])]
            return v

        message = self.active("msg", now)
        stranger = self.active("stranger", now)
        if offline_for is not None or self.active("ghost", now):
            secs = offline_for if offline_for is not None else 83
            return pick("ghost", "NO INTERNET" if slot % 2 else fmt_gone(secs))
        if message:
            text = message[1]
            if len(text) > 14:
                loop = " " * 6 + text + " " * 6
                start = int(max(0, now - (message[0] - msg_secs(text))) * 5) % (len(loop) - 13)
                text = loop[start:start + 14]
            return pick("msg", text or " ")
        fake = self.active("alert", now)
        if fake or services_down:
            names = services_down or ["TEST"]
            return pick("alert", names[slot % len(names)][:8] + " DOWN!")
        if stranger:
            tail = "NEW: ." + str(stranger[1]).rsplit(".", 1)[-1]
            return pick("stranger", tail if slot % 2 else "WHO'S THIS?")
        if self.active("party", now):
            v["hat"] = "party"
            best = self.state["record"]
            return pick("party", "%s DOWN!" % fmt_rate(best) if best and slot % 2 == 0
                        else "NEW RECORD!")
        if night:
            return pick("sleep")
        if temp is not None and temp >= 85:
            return pick("panic", "I'M ROASTING")
        if load >= cfg["panic_mbps"]:
            return pick("panic")
        if ping is not None and ping >= cfg["lag_ms"]:
            return pick("queasy")
        eaten = fmt_eaten(self.state["eaten"])
        if load >= cfg["busy_mbps"]:
            pick("busy")
            if int(now // 8) % 4 == 3:
                v["caption"] = eaten
            return v
        if self.quiet_since is not None and now - self.quiet_since >= 15:
            return pick("sleep")
        pick("chill")
        if int(now // 8) % 4 == 3:
            v["caption"] = eaten
        if now % 40 < 6:  # a little something every 40 seconds
            n = int(now // 40)
            v["antic"] = ("yawn", "ball", "hiccup", "think")[n % 4]
            v["caption"] = {"yawn": "YAWN", "ball": "BOING", "hiccup": "HIC!",
                            "think": EXISTENTIAL[n // 4 % len(EXISTENTIAL)]}[v["antic"]]
        return v


def clean_text(text):
    text = text.replace("’", "'").replace("‘", "'").upper()
    text = " ".join(text.split())
    return "".join(c if c in FONT else " " for c in text)[:160].strip()


def msg_secs(text):
    return max(30, (len(text) + 12) / 5 * 2)  # long ones scroll through twice


def send_command(words):
    if words[0] == "say":
        text = sys.stdin.read() if words[1:] == ["-"] else " ".join(words[1:])
        cmd = {"event": "msg", "text": clean_text(text)}
        if not cmd["text"]:
            sys.exit("Nothing to say.")
    elif words[0] == "test" and len(words) == 2 and words[1] in (
            "ghost", "alert", "stranger", "party", "santa", "night"):
        cmd = {"event": words[1]}
    else:
        sys.exit("Use: say TEXT, or test ghost|alert|stranger|party|santa|night")
    save_json(CMD_FILE, cmd)
    print("Sent.")


def read_command(brain, now):
    if not os.path.exists(CMD_FILE):
        return
    cmd = load_json(CMD_FILE, {})
    try:
        os.remove(CMD_FILE)
    except OSError:
        return
    name = cmd.get("event")
    if name == "msg":
        text = clean_text(str(cmd.get("text", "")))
        brain.fire("msg", now, msg_secs(text), text)
    elif name in ("ghost", "alert", "party", "santa", "night"):
        brain.fire(name, now, 20)
    elif name == "stranger":
        brain.fire(name, now, 20, "192.168.1.42")


def main():
    here = os.path.dirname(os.path.abspath(__file__))
    ap = argparse.ArgumentParser()
    ap.add_argument("command", nargs="*", help="say TEXT | test EVENT")
    ap.add_argument("--demo", action="store_true", help="cycle looks with fake data")
    ap.add_argument("--iface", help="WAN interface (auto-detected by default)")
    ap.add_argument("--dir", default=here, help="where config.json and state.json live")
    ap.add_argument("--fb", default="/dev/fb0")
    args = ap.parse_args()
    if args.command:
        return send_command(args.command)

    real = args.fb == "/dev/fb0"
    if real:
        with open("/sys/class/graphics/fb0/virtual_size") as f:
            if f.read().strip() != "160,80":
                sys.exit("Unexpected screen size, not drawing.")

    cfg_path = os.path.join(args.dir, "config.json")
    state_path = os.path.join(args.dir, "state.json")
    if not os.path.exists(cfg_path):
        save_json(cfg_path, DEFAULTS)
    cfg = dict(DEFAULTS, **load_json(cfg_path, {}))
    state = {} if args.demo else load_json(state_path, {})
    brain = Brain(cfg, state)
    probes = Probes(cfg)

    if real and not ui_pids():
        log("Warning: udr-ui isn't running, so the stock UI may differ on this firmware.")

    iface = args.iface or wan_iface()
    fd = os.open(args.fb, os.O_RDWR)
    original = os.pread(fd, W * H * 2, 0)

    def bail(*_):
        raise KeyboardInterrupt

    for s in (signal.SIGTERM, signal.SIGHUP):
        signal.signal(s, bail)

    if not args.demo:
        probes.start()
        log("Watching %s. Ctrl+C to stop." % iface)

    down = up = 0.0
    last = counters(iface)
    start = last_sample = last_route = last_save = time.monotonic()
    last_check = -1e9
    temp = None
    try:
        while True:
            now = time.monotonic()
            if now - last_check >= 2:
                if real:
                    signal_ui(signal.SIGSTOP)  # also catches udr-ui if it restarts
                temp = cpu_temp()
                last_check = now
            read_command(brain, now)
            if args.demo:
                view, down, up, ping = demo_view(now - start)
            else:
                if not args.iface and now - last_route >= 10:
                    new = wan_iface()  # follow a failover or PPPoE reconnect
                    if new and new != iface:
                        iface, last = new, counters(new)
                    last_route = now
                if now - last_sample >= 1:
                    cur = counters(iface)
                    down = up = 0.0
                    if cur and last:
                        rx, tx = max(0, cur[0] - last[0]), max(0, cur[1] - last[1])
                        scale = 8 / 1e6 / (now - last_sample)
                        down, up = rx * scale, tx * scale
                        brain.eat(rx + tx, time.strftime("%Y-%m-%d"))
                        brain.record(down, now)
                    last, last_sample = cur, now
                    brain.devices(probes.seen, now, time.time())
                ping = probes.ping
                since = probes.failed_since
                # offline only if pings keep failing and nothing much is arriving
                offline = now - since if since and probes.fails >= 3 and down < 1 else None
                view = brain.view(now, down, up, temp, ping, offline,
                                  probes.down, time.localtime())
                if now - last_save >= 300:  # gentle on the internal storage
                    save_json(state_path, state)
                    last_save = now
            os.pwrite(fd, render(view, now - start, down, up, temp, ping), 0)
            time.sleep(0.25)
    except KeyboardInterrupt:
        pass
    finally:
        for s in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
            signal.signal(s, signal.SIG_IGN)
        try:
            os.pwrite(fd, original, 0)
        finally:
            if real:
                signal_ui(signal.SIGCONT)
            os.close(fd)
            if not args.demo:
                save_json(state_path, state)


DEMO = [
    ("sleep", "FIBRE DREAMS", {}), ("chill", "VIBING", {}),
    ("chill", "BOING", {"antic": "ball"}), ("busy", "NOM NOM DATA", {}),
    ("panic", "MY POOR PIPES!", {}), ("queasy", "LAG... URGH", {}),
    ("ghost", "NO INTERNET", {}), ("alert", "NAS DOWN!", {}),
    ("stranger", "WHO'S THIS?", {}), ("msg", "KETTLE'S ON", {}),
    ("party", "NEW RECORD!", {"hat": "party"}), ("chill", "HO HO HO", {"hat": "santa"}),
    ("chill", "240GB EATEN", {"girth": 5}), ("sleep", "OFF SHIFT", {"dim": 0.25}),
]


def demo_view(t):
    mood, caption, extra = DEMO[int(t // 5) % len(DEMO)]
    down, up = {"sleep": (0.2, 0.0), "busy": (420, 60), "panic": (4200, 910),
                "ghost": (0.0, 0.0)}.get(mood, (8, 1.2))
    ping = None if mood == "ghost" else 140 if mood == "queasy" else 9
    return dict(extra, mood=mood, caption=caption), down, up, ping


if __name__ == "__main__":
    main()
