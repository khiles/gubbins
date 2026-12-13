#!/usr/bin/env python3
"""Gubbins: a network creature for the UCG-Fiber's 160x80 screen.

Pure standard library. Pauses udr-ui while running, resumes it on exit.
  python3 lcdpet.py                 live mode
  python3 lcdpet.py --demo          cycle through every look with fake numbers
  python3 lcdpet.py say HELLO       make the running Gubbins announce something
  echo "hi" | python3 lcdpet.py say -
  python3 lcdpet.py test ghost      fake an event (run "test" alone for the list)
  python3 lcdpet.py test boot       replay the wake-up routine
  python3 lcdpet.py skin cat        change creature (run "skin" alone for the list)
  python3 lcdpet.py allow-key "ssh-ed25519 AAAA..."
                                    let one SSH key send messages and nothing else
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
    "report": rgb(120, 230, 215),
    "vpn": rgb(110, 140, 255),
    "newip": rgb(255, 215, 90),
    "shield": rgb(80, 200, 255),
    "exposed": rgb(240, 150, 90),
    "update": rgb(255, 160, 35),
    "fresh": rgb(90, 235, 140),
}
BROWN = rgb(165, 105, 55)
PUMPKIN = rgb(255, 135, 20)
CREAM = rgb(245, 232, 200)
SKIN_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "skins")
AUTH_KEYS = os.environ.get("GUBBINS_AUTH_KEYS", "/root/.ssh/authorized_keys")
TESTS = ("ghost", "alert", "stranger", "vpn", "shield", "shielddown", "newip", "report",
         "party", "santa", "halloween", "newyear", "birthday", "egg", "night",
         "boot", "update", "fresh")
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
    "night_screen_off": True,  # switch the backlight off while he sleeps
    "hat": "auto",
    "stranger_learn_hours": 24,
    "skin": "blob",
    "evolution": True,
    "occasions": True,
    "report_time": "21:00",
    "vpn_interfaces": ["wgsrv"],
    "vpn_client_interfaces": ["wgclt"],
    "internet_hosts": ["1.1.1.1", "8.8.8.8"],
    "update_commands": ["ubnt-upgrade", "ubnt-fwupdate", "fwupdate", "fwupdate.real"],
    "update_secs": 12,
    "services": [],  # add your own in config.json (see config.example.json)
}
REPORT_SECS = 60
WAKE_SECS = 18
FRESH_SECS = 30
PENDING_SECS = 6 * 3600  # how long an 'update ready' note lasts without being renewed
UPDATE_GONE_SECS = 60  # updater vanished without a reboot: take the screen back
UPDATE_MAX_SECS = 1800  # longer than this and it isn't really an update
SHELLS = ("sh", "bash", "dash", "ash", "python", "python3", "perl")
# ubnt-systool locks this with its process ID while updating, and keeps the stage
# in fwupdate.status.<pid> alongside
FW_LOCK = os.environ.get("GUBBINS_FWLOCK", "/var/run/fwupdate.pid")
STAGES = {"downloading": "DOWNLOADING", "checking": "CHECKING IT",
          "moving": "MOVING BOXES", "updater-extracting": "UNPACKING",
          "updater-top-running": "FLASHING...", "updater-bottom-running": "FLASHING...",
          "updating": "HERE WE GO"}
HATCH_SECS = 3600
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

    def triangle(self, pts, c):
        ys = [y for _, y in pts]
        for y in range(max(0, min(ys)), min(H - 1, max(ys)) + 1):
            xs = []
            for (x1, y1), (x2, y2) in zip(pts, pts[1:] + pts[:1]):
                if y1 != y2 and min(y1, y2) <= y <= max(y1, y2):
                    xs.append(x1 + (x2 - x1) * (y - y1) / (y2 - y1))
            if xs:
                self.rect(round(min(xs)), y, round(max(xs)) - round(min(xs)) + 1, 1, c)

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


# Skins are plain data, so a contributed creature can't run code on a router.
# Shapes are placed relative to the middle of the body.
BLOB = {
    "torso": "round",
    "behind": [
        ["ellipse", -16, 21, 8, 4, "body"], ["ellipse", 16, 21, 8, 4, "body"],
        ["ellipse", -20, -17, 6, 9, "body"], ["ellipse", 20, -17, 6, 9, "body"],
    ],
    "front": [],
}
NAMED = {"black": BLACK, "white": WHITE, "grey": GREY, "red": RED, "gold": GOLD,
         "blue": DOWN, "pink": UP}
SIZES = {"ellipse": 4, "rect": 4, "triangle": 6}


def colour(name, body):
    if name == "body":
        return body
    if name == "shade":
        v = body[0] | body[1] << 8
        return rgb((v >> 11) * 5, ((v >> 5) & 63) * 5 // 2, (v & 31) * 5)
    if name in NAMED:
        return NAMED[name]
    if isinstance(name, str) and re.fullmatch("#[0-9a-fA-F]{6}", name):
        return rgb(*bytes.fromhex(name[1:]))
    raise ValueError("unknown colour %r" % (name,))


def check_skin(data):
    """Return a tidy copy of a skin, or raise ValueError."""
    if not isinstance(data, dict) or data.get("torso", "round") not in ("round", "box"):
        raise ValueError("a skin needs torso 'round' or 'box'")
    skin = {"torso": data.get("torso", "round"), "outfit": data.get("outfit") is True}
    say = data.get("say", {})
    if not isinstance(say, dict) or len(say) > 100 or not all(
            type(new) is str and 0 < len(new) <= 14 and set(new) <= set(FONT)
            for new in say.values()):
        raise ValueError("say maps a caption to new text: up to 14 characters, capitals only")
    skin["say"] = say
    if "torso_colour" in data:  # a bodysuit, say, instead of the mood colour
        colour(data["torso_colour"], BLACK)
        skin["torso_colour"] = data["torso_colour"]
    for layer in ("behind", "mid", "front", "hold"):
        shapes = data.get(layer, [])
        if not isinstance(shapes, list) or len(shapes) > 40:
            raise ValueError("%s must be a list of at most 40 shapes" % layer)
        for shape in shapes:
            if (not isinstance(shape, list) or not shape or shape[0] not in SIZES
                    or len(shape) != SIZES[shape[0]] + 2):
                raise ValueError("bad shape %r" % (shape,))
            if not all(type(n) in (int, float) and -50 <= n <= 50 for n in shape[1:-1]):
                raise ValueError("numbers must be between -50 and 50: %r" % (shape,))
            colour(shape[-1], BLACK)
        skin[layer] = shapes
    return skin


def skin_names():
    try:
        found = [f[:-5] for f in os.listdir(SKIN_DIR) if f.endswith(".json")]
    except OSError:
        found = []
    return ["blob"] + sorted(n for n in found if n != "blob")


def load_skin(name):
    if name == "blob":
        return BLOB
    try:
        if not re.fullmatch("[a-z0-9_-]{1,24}", str(name)):
            raise ValueError("odd skin name")
        with open(os.path.join(SKIN_DIR, name + ".json")) as f:
            return check_skin(json.load(f))
    except (OSError, ValueError) as e:
        log("Can't use skin %r (%s), so here's the blob" % (name, e))
        return BLOB


def draw_shapes(cv, shapes, cx, cy, sx, sy, body):
    for shape in shapes:
        kind, n, c = shape[0], shape[1:-1], colour(shape[-1], body)
        if kind == "triangle":
            cv.triangle([(cx + round(n[i] * sx), cy + round(n[i + 1] * sy))
                         for i in (0, 2, 4)], c)
            continue
        x, y = cx + round(n[0] * sx), cy + round(n[1] * sy)
        w, h = max(1, round(n[2] * sx)), max(1, round(n[3] * sy))
        (cv.ellipse if kind == "ellipse" else cv.rect)(x, y, w, h, c)


def egg(cv, tick, progress, body):
    cx = 46 + (0, 0, 0, 0, -2, 2, -2, 2)[tick % 8]
    cv.ellipse(cx, 36, 20, 22, CREAM)
    cv.ellipse(cx, 29, 15, 20, CREAM)
    for x, y in ((-9, -14), (10, 8), (-12, 12)):
        cv.ellipse(cx + x, 33 + y, 3, 3, body)
    for i in range(int(3 + progress * 9)):
        cv.rect(cx - 18 + i * 3, 33 + (i % 2) * 4, 4, 2, BLACK)
    if progress > 0.5 or tick % 16 > 11:
        cv.rect(cx - 11, 23, 23, 9, BLACK)
        if tick % 11:
            for x in (-5, 5):
                cv.ellipse(cx + x, 27, 3, 3, WHITE)
                cv.rect(cx + x - 1, 26, 2, 3, BLACK)


def glasses(cv, lx, rx, ey):
    for x in (lx, rx):
        cv.rect(x - 9, ey - 9, 19, 2, GOLD)
        cv.rect(x - 9, ey + 8, 19, 2, GOLD)
        cv.rect(x - 9, ey - 9, 2, 19, GOLD)
        cv.rect(x + 8, ey - 9, 2, 19, GOLD)
    cv.rect(lx + 9, ey - 2, rx - lx - 17, 2, GOLD)


def shield(cv):
    """Held while an outgoing VPN tunnel is up."""
    cv.rect(5, 29, 15, 12, GOLD)
    cv.triangle([(5, 40), (19, 40), (12, 52)], GOLD)
    cv.rect(7, 31, 11, 10, DOWN)
    cv.triangle([(7, 40), (17, 40), (12, 49)], DOWN)
    cv.rect(11, 33, 3, 12, WHITE)
    cv.rect(8, 36, 9, 3, WHITE)


def shovel(cv, bob):
    """Held while somebody has tunnelled in."""
    for i in range(17):
        cv.rect(86 - i * 3 // 4, 25 + i + bob, 3, 2, BROWN)
    cv.rect(83, 23 + bob, 9, 3, BROWN)
    cv.rect(69, 41 + bob, 11, 6, GREY)
    cv.triangle([(69, 46 + bob), (79, 46 + bob), (74, 53 + bob)], GREY)


def mug(cv, tick):
    cv.rect(74, 41, 13, 13, WHITE)
    cv.rect(74, 41, 13, 3, BROWN)
    cv.rect(87, 43, 4, 2, WHITE)
    cv.rect(89, 45, 2, 5, WHITE)
    cv.rect(87, 50, 4, 2, WHITE)
    for n in range(2):
        for i in range(4):
            wobble = (tick // 2 + i + n) % 2 * 2
            cv.rect(76 + n * 6 + wobble, 37 - i * 3, 2, 2, GREY)


def spanner(cv, bob):
    cv.rect(10, 37 + bob, 5, 15, GREY)
    cv.ellipse(12, 32 + bob, 7, 7, GREY)
    cv.rect(10, 25 + bob, 5, 8, BLACK)


def cake(cv, tick):
    cv.rect(75, 52, 17, 2, GREY)
    cv.rect(77, 44, 13, 8, UP)
    cv.rect(77, 44, 13, 2, WHITE)
    cv.rect(83, 39, 1, 5, DOWN)
    cv.ellipse(83, 37 - tick % 2, 1, 2, GOLD)


def fireworks(cv, tick):
    rays = ((1, 0), (-1, 0), (0, 1), (0, -1), (1, 1), (-1, 1), (1, -1), (-1, -1))
    for n, (x, y) in enumerate(((80, 17), (78, 40), (17, 20))):
        r = (tick + n * 3) % 9
        c = (GOLD, UP, DOWN)[(n + tick // 9) % 3]
        for dx, dy in rays:
            reach = r if not (dx and dy) else r * 2 // 3
            cv.rect(x + dx * reach, y + dy * reach, 2, 2, c)


def hat(cv, kind, cx, top):
    if kind == "santa":
        for i in range(9):
            cv.rect(cx - 4 - i + (8 - i) // 2, top - 7 + i, 8 + i * 2, 1, RED)
        cv.rect(cx + 8, top - 6, 7, 3, RED)
        cv.ellipse(cx + 16, top - 2, 3, 3, WHITE)
        cv.rect(cx - 15, top + 1, 31, 4, WHITE)
    elif kind == "hardhat":
        for i in range(10):
            half = int(15 * (1 - ((9 - i) / 10) ** 2) ** 0.5)
            cv.rect(cx - half, top - 6 + i, half * 2 + 1, 1, GOLD)
        cv.rect(cx - 19, top + 3, 39, 3, GOLD)
        cv.rect(cx - 2, top - 6, 5, 9, WHITE)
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


def creature(cv, view, t, hot=False):
    mood, antic = view["mood"], view.get("antic")
    girth, hat_kind = view.get("girth", 0), view.get("hat")
    stage, occasion = view.get("stage", "adult"), view.get("occasion")
    skin = view.get("skin") or BLOB
    age = view.get("age_days", 0)
    stalk = occasion == "halloween"
    if skin.get("outfit"):  # dressed already: always grown up, no extra accessories
        stage, age, stalk = "adult", 0, False
        hat_kind = hat_kind if hat_kind == "hardhat" else None
    tick = int(t * 4)
    if mood == "ghost":
        ghost(cv, tick)
        return
    if stage == "egg":
        egg(cv, tick, view.get("hatch", 0), BODY[mood])
        if mood in ("alert", "panic") and tick % 4 < 3:
            cv.text(80, 14, "!", GOLD, 4)
        return
    cx, cy = 46, 33
    rx, ry = 26 + girth * 8 // 5, 22
    if mood == "sleep":
        breathe = (tick // 4) % 2
        ry -= 3 - breathe
        cy += 4 - breathe
    elif antic in ("stretch", "coffee"):
        if antic == "stretch":  # squash, then reach for the ceiling
            wide = tick % 6 < 3
            rx, ry = (rx + 8, ry - 4) if wide else (rx - 5, ry + 1)
            cy += 4 if wide else 0
    elif mood in ("chill", "queasy", "stranger", "report", "exposed"):
        cy += (tick // 3) % 2
        if antic == "hiccup":
            cx += 3 if tick % 5 == 0 else 0
    elif mood in ("busy", "msg", "vpn", "newip", "shield", "update", "fresh"):
        cy += tick % 2 * 2
    elif mood == "party":
        cy += tick % 2 * 3
    else:
        cx += (-3, 3)[tick % 2]

    sx = 1.0
    if stage == "baby":
        sx, rx, ry, cy = 0.8, int(rx * 0.8), ry - 4, cy + 3
    body = PUMPKIN if occasion == "halloween" else BODY[mood]
    sy = ry / 22
    draw_shapes(cv, skin["behind"], cx, cy, sx, sy, body)
    torso = colour(skin.get("torso_colour", "body"), body)
    if skin["torso"] == "box":
        for inset, drop in ((9, 1), (5, 4), (2, 8)):  # stepped corners
            cv.rect(cx - rx + inset, cy - ry + drop, (rx - inset) * 2 + 1, (ry - drop) * 2 + 1, torso)
    else:
        cv.ellipse(cx, cy, rx, ry, torso)
    if occasion == "halloween":
        for x in (-rx * 2 // 3, rx * 2 // 3):
            cv.rect(cx + x, cy - ry // 2, 2, ry, colour("shade", body))

    draw_shapes(cv, skin.get("mid", []), cx, cy, sx, sy, body)  # under the face
    lx, rxe, ey = cx - 12, cx + 12, cy - 5
    if antic == "peek":
        cv.rect(lx - 5, ey + 1, 11, 2, BLACK)
        cv.ellipse(rxe, ey, 6, 5, WHITE)
        cv.ellipse(rxe - 2 + (tick // 3) % 2 * 4, ey + 1, 3, 3, BLACK)
        cv.rect(cx - 4, cy + 10, 9, 2, BLACK)
        cv.text(80, 12, "?", GREY, 3)
    elif antic in ("stretch", "coffee"):
        for x in (lx, rxe):  # eyes squeezed happily shut
            cv.rect(x - 5, ey + 1, 3, 2, BLACK)
            cv.rect(x - 2, ey - 1, 5, 2, BLACK)
            cv.rect(x + 3, ey + 1, 3, 2, BLACK)
        if antic == "stretch":
            cv.ellipse(cx, cy + 10, 5, 4 + tick % 2, BLACK)
        else:
            cv.rect(cx - 6, cy + 10, 13, 2, BLACK)
            cv.rect(cx - 8, cy + 8, 3, 2, BLACK)
            cv.rect(cx + 6, cy + 8, 3, 2, BLACK)
    elif mood == "sleep":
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
    elif mood in ("chill", "queasy", "report", "exposed"):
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
        if mood in ("queasy", "exposed"):
            for i in range(-9, 9, 3):
                cv.rect(cx + i, cy + 9 + ((i // 3 + tick // 2) % 2) * 2, 4, 2, BLACK)
        else:
            cv.rect(cx - 6, cy + 10, 13, 2, BLACK)
            cv.rect(cx - 8, cy + 8, 3, 2, BLACK)
            cv.rect(cx + 6, cy + 8, 3, 2, BLACK)
    elif mood in ("busy", "update"):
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
    elif mood in ("msg", "party", "vpn", "newip", "shield", "fresh"):
        for x in (lx, rxe):
            cv.ellipse(x, ey, 6, 7, WHITE)
            cv.ellipse(x, ey + 1, 3, 4, BLACK)
        cv.ellipse(cx, cy + 10, 8, 3 + tick % 2 * 3, BLACK)
        if mood == "newip" and tick % 4 < 3:
            cv.text(82, 14, "!", WHITE, 4)
        if mood in ("party", "fresh"):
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

    draw_shapes(cv, skin["front"], cx, cy, sx, sy, body)
    hands_full = (view.get("shovel") or antic in ("ball", "coffee")
                  or (occasion == "birthday" and mood in ("chill", "sleep", "party")))
    if not hands_full:
        draw_shapes(cv, skin.get("hold", []), cx, cy, sx, sy, body)
    if mood == "report" or (age >= 30 and mood not in ("sleep", "panic", "alert")):
        glasses(cv, lx, rxe, ey)
    if age >= 14:
        y = cy + ry - 3
        cv.triangle([(cx, y), (cx - 8, y - 4), (cx - 8, y + 3)], RED)
        cv.triangle([(cx, y), (cx + 8, y - 4), (cx + 8, y + 3)], RED)
        cv.rect(cx - 1, y - 1, 3, 3, GOLD)

    if mood == "panic" or hot:
        drop = tick % 6 * 3
        drip = min(cx + rx + 5, 88)
        cv.ellipse(drip, cy - 14 + drop, 2, 3, SWEAT)
        cv.rect(drip, cy - 19 + drop, 1, 3, SWEAT)
    top = cy - ry
    if hat_kind:
        hat(cv, hat_kind, cx, top)
    elif stalk:
        cv.rect(cx - 2, top - 6, 4, 8, rgb(90, 140, 40))
        cv.ellipse(cx + 6, top - 3, 5, 2, rgb(90, 190, 60))
    elif age >= 100:
        cv.rect(cx - 10, top - 1, 21, 4, GOLD)
        for x in (-10, 0, 10):
            cv.triangle([(cx + x - 4, top - 1), (cx + x, top - 7), (cx + x + 4, top - 1)], GOLD)
    if antic == "coffee":
        mug(cv, tick)
    if mood == "update":
        spanner(cv, (0, 4)[tick // 2 % 2])
    if view.get("shield"):
        shield(cv)
    if view.get("shovel"):
        shovel(cv, (0, 2, 4, 2)[tick % 4] if mood == "vpn" else 0)
    elif occasion == "birthday" and mood in ("chill", "sleep", "party"):
        cake(cv, tick)
    if occasion == "newyear":
        fireworks(cv, tick)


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


class Backlight:
    """Switches the screen's backlight off while Gubbins sleeps. The original
    setting is written to a file first, so even a crash is put right at the next start."""

    def __init__(self, folder, real):
        self.dir = None
        self.keep = os.path.join(folder, "backlight.orig")
        self.off = False
        if not real:
            return
        try:
            names = sorted(os.listdir("/sys/class/backlight"))
            if names:
                self.dir = os.path.join("/sys/class/backlight", names[0])
        except OSError:
            pass
        self.restore()  # a crash may have left the screen off

    def _read(self, name):
        with open(os.path.join(self.dir, name)) as f:
            return f.read().strip()

    def _write(self, name, value):
        with open(os.path.join(self.dir, name), "w") as f:
            f.write(str(value))

    def restore(self):
        if not self.dir:
            return
        try:
            with open(self.keep) as f:
                level, power = f.read().split()
            self._write("bl_power", power)
            self._write("brightness", level)
            os.remove(self.keep)
        except (OSError, ValueError):
            pass
        self.off = False

    def set(self, off):
        if not self.dir or off == self.off:
            return
        try:
            if off:
                if not os.path.exists(self.keep):
                    with open(self.keep, "w") as f:
                        f.write("%s %s\n" % (self._read("brightness"), self._read("bl_power")))
                self._write("brightness", 0)
                self._write("bl_power", 1)
                self.off = True
            else:
                self.restore()
        except OSError as e:
            log("Can't switch the backlight: %s" % e)
            self.dir = None  # give up quietly, the dim screen still works


def render(view, t, down, up, temp, ping):
    cv = Canvas()
    mood = view["mood"]
    hot = temp is not None and temp >= 85
    creature(cv, view, t, hot)
    cv.text(94, 10, time.strftime("%H:%M"), WHITE)
    if view.get("bar"):
        label, done = view["bar"]
        cv.text(94, 23, label, BODY[mood])
        cv.rect(94, 36, 48, 10, GREY)
        cv.rect(95, 37, 46, 8, BG)
        if done is None:  # we don't know how far along it is, so don't pretend
            cv.rect(96 + int(t * 4) * 6 % 34, 38, 10, 6, BODY[mood])
        else:
            cv.rect(96, 38, int(44 * min(1, max(0, done))), 6, BODY[mood])
    else:
        cv.arrow(94, 22, DOWN)
        cv.text(102, 22, fmt_rate(down), DOWN)
        cv.arrow(94, 34, UP, up=True)
        cv.text(102, 34, fmt_rate(up), UP)
        if ping is not None and int(t // 4) % 2:
            cv.text(94, 46, "%dMS" % min(ping, 999), BODY["queasy"] if mood == "queasy" else GREY)
        elif temp is not None:
            cv.text(94, 46, "%.0fC" % temp, BODY["panic"] if hot else GREY)
    line = view["caption"]
    if mood != "msg":  # a skin can put things its own way, but not your messages
        line = (view.get("skin") or BLOB).get("say", {}).get(line, line)
    line = line[:14]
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


def processes():
    """(pid, argv) for everything running."""
    found = []
    for d in os.listdir("/proc"):
        if not d.isdigit():
            continue
        try:
            with open("/proc/%s/cmdline" % d, "rb") as f:
                raw = f.read()
        except OSError:
            continue
        if raw:
            found.append((int(d), raw.decode("utf-8", "replace").rstrip("\0").split("\0")))
    return found


def ui_pids(procs=None):
    procs = processes() if procs is None else procs
    return [pid for pid, argv in procs if os.path.basename(argv[0]) == "udr-ui"]


def signal_ui(sig, procs=None):
    for pid in ui_pids(procs):
        try:
            os.kill(pid, sig)
        except ProcessLookupError:
            pass


def log(msg):
    print(msg, flush=True)


def is_update(argv, commands):
    """Is this the firmware updater itself, not just something that mentions it?"""
    names = [os.path.basename(a) for a in argv[:3]] + ["", "", ""]
    if names[0] in SHELLS:
        names = names[1:]
    return names[0] in commands or (
        names[0] == "ubnt-systool" and names[1] == "fwupdate" and "fwupdate" in commands)


def update_status(lock=FW_LOCK):
    """(pid, stage) if the console says an update is under way, else None.

    Only ever reads: taking the lock to test it could upset a real update.
    """
    try:
        with open(lock) as f:
            pid = int(f.read(40).split()[0])
        if pid <= 0 or not os.path.exists("/proc/%d" % pid):
            return None  # left over from an earlier run
        with open(os.path.join(os.path.dirname(lock), "fwupdate.status.%d" % pid)) as f:
            stage = f.read(80).strip()
    except (OSError, ValueError, IndexError):
        return None
    if not stage or stage in ("failed", "invalid"):
        return None
    return pid, stage


class Updater:
    """Spots a firmware update, so Gubbins can say bye and get out of its way.

    step() returns None (carry on), "intro" (play the animation) or "away"
    (leave the screen to the stock UI).
    """

    def __init__(self, cfg, logfile=None, lock=FW_LOCK):
        self.lock = lock
        self.stage = None  # what the console says it's doing
        self.commands = [str(c) for c in cfg["update_commands"]]
        self.secs = min(60, max(0, float(cfg["update_secs"])))
        self.logfile = logfile
        self.noted = set()
        self.ignored = set()
        self.matched = set()
        self.first = self.since = self.last = None

    def record(self, line):
        if not self.logfile:
            return
        try:
            if not os.path.exists(self.logfile) or os.path.getsize(self.logfile) < 50000:
                with open(self.logfile, "a") as f:
                    f.write("%s %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), line))
        except OSError:
            pass

    def note(self, procs):
        """Keep a short record of firmware-ish commands, to check the detection."""
        for pid, argv in procs:
            line = " ".join(argv)[:200]
            if (line in self.noted or len(self.noted) >= 100
                    or not re.search("upgrad|fwupd|fwupgrade|firmware", line, re.I)):
                continue
            self.noted.add(line)
            self.record(line)

    def step(self, procs, now):
        self.note(procs)
        hits = {" ".join(argv) for pid, argv in procs if is_update(argv, self.commands)}
        status = update_status(self.lock) if self.commands else None
        stage = status[1] if status else None
        if status:
            hits.add("updater status, process %d" % status[0])
        if stage and stage != self.stage:
            self.record("stage: %s" % stage)
        self.stage = stage
        hits -= self.ignored
        if hits:
            self.matched |= hits
            self.last = now
            if self.first is None:
                self.first = now
            if self.since is None and now - self.first >= 3:  # not just a quick check
                self.since = now
                log("Firmware update spotted: %s" % sorted(hits)[0][:200])
        elif self.since is None:
            self.first, self.matched = None, set()
        if self.since is None:
            return None
        if now - self.last >= UPDATE_GONE_SECS:
            log("The updater has gone and we're still here. Carrying on.")
        elif now - self.since >= UPDATE_MAX_SECS:
            log("That's been running too long to be an update. Ignoring it.")
            self.ignored |= self.matched
        else:
            # nothing is being written yet while it downloads, so he can stay for that
            staying = now - self.since < self.secs or self.stage == "downloading"
            return "intro" if staying else "away"
        self.first = self.since = None
        self.matched = set()
        return None


def boot_id():
    try:
        with open("/proc/sys/kernel/random/boot_id") as f:
            return f.read().strip() or None
    except OSError:
        return None


def firmware():
    """The console's firmware version, such as 6.0.17, or None."""
    sources = [lambda: subprocess.run(["ubnt-device-info", "firmware"], capture_output=True,
                                      text=True, timeout=10).stdout,
               lambda: open("/usr/lib/version").read(200)]
    for read in sources:
        try:
            m = re.search(r"\d+\.\d+\.\d+", read())
        except (OSError, ValueError, subprocess.SubprocessError):
            continue
        if m:
            return m.group(0)
    return None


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


def fmt_calm(secs):
    for size, word in ((86400, "DAY"), (3600, "HOUR"), (60, "MIN")):
        if secs >= size or word == "MIN":
            n = min(int(max(0, secs) // size), 9999)
            return "%d %s%s CALM" % (n, word, "" if n == 1 or word == "MIN" else "S")


def wan_ip(iface):
    try:
        out = subprocess.run(["ip", "-4", "-o", "addr", "show", "dev", str(iface)],
                             capture_output=True, text=True, timeout=3).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    m = re.search(r"\binet ([0-9.]+)", out)
    return m.group(1) if m else None


def parse_wg(text, prefixes, now, window=600):
    """Peers on a VPN server interface with a recent WireGuard handshake."""
    peers = set()
    for line in text.splitlines():
        p = line.split()
        if (len(p) == 3 and p[0].startswith(tuple(prefixes)) and p[2].isdigit()
                and 0 < int(p[2]) and now - int(p[2]) < window):
            peers.add((p[0], p[1]))
    return peers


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
        self.peers = None
        self.arrivals = 0
        self.tunnel = None

    def start(self):
        for fn in (self.internet, self.services, self.devices, self.vpn):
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

    def vpn(self):
        inward = self.cfg["vpn_interfaces"]
        outward = self.cfg["vpn_client_interfaces"]
        if not inward and not outward:
            return 3600
        try:
            r = subprocess.run(["wg", "show", "all", "latest-handshakes"],
                               capture_output=True, text=True, timeout=5)
        except FileNotFoundError:
            return 3600
        if r.returncode:
            return 60
        now = time.time()
        self.arrived(parse_wg(r.stdout, inward, now))
        # a live tunnel shakes hands every couple of minutes while traffic flows
        self.tunnel = bool(parse_wg(r.stdout, outward, now, 300))
        return 10

    def arrived(self, peers):
        if self.peers is not None:  # whoever is already connected isn't news
            for iface, key in peers - self.peers:
                log("VPN visitor on %s: %s..." % (iface, key[:8]))
                self.arrivals += 1
        self.peers = peers


class Brain:
    """Turns what is happening into what Gubbins should look like."""

    def __init__(self, cfg, state, wall=None):
        self.cfg, self.state = cfg, state
        self.state.setdefault("known", {})
        self.state.setdefault("first_run", wall or time.time())
        self.state.setdefault("record", 0)
        self.state.setdefault("day", "")
        self.state.setdefault("eaten", 0)
        self.state.setdefault("peak", 0)
        self.state.setdefault("outages", 0)
        self.state.setdefault("calm_since", wall or time.time())
        self.state.setdefault("reported", "")
        self.state.setdefault("wan_ip", None)
        self.was_offline = False
        self.was_down = set()
        self.skin = load_skin(cfg["skin"])
        self.updating = None  # seconds into a firmware update
        self.update_stage = None
        self.shielded = None  # outgoing tunnel up?
        self.digging = False  # anyone tunnelled in?
        self.events = {}  # name -> (expiry, detail)
        self.pending = (0, [])  # (expiry, names of things with an update waiting)
        self.quiet_since = None
        self.last_party = -1e9

    def fire(self, name, now, secs=30, detail=None):
        self.events[name] = (now + secs, detail)

    def set_pending(self, names, now):
        self.pending = (now + PENDING_SECS, names[:3]) if names else (0, [])

    def waiting(self, now):
        return self.pending[1] if now < self.pending[0] else []

    def active(self, name, now):
        e = self.events.get(name)
        return e if e and now < e[0] else None

    def booted(self, boot, version, now):
        """Compare with last time. A new boot ID means the gateway restarted."""
        old_boot, old_version = self.state.get("boot_id"), self.state.get("firmware")
        updated = bool(version and old_version and version != old_version)
        if updated or (boot and old_boot and boot != old_boot):
            self.fire("wake", now, WAKE_SECS)
        if updated:
            log("Firmware went from %s to %s" % (old_version, version))
            self.fire("fresh", now, WAKE_SECS + FRESH_SECS, version)
        if boot:
            self.state["boot_id"] = boot
        if version:
            self.state["firmware"] = version

    def roll(self, day):
        if day != self.state["day"]:
            self.state.update(day=day, eaten=0, peak=0, outages=0)

    def eat(self, nbytes, day):
        self.roll(day)
        self.state["eaten"] += nbytes

    def girth(self):
        gb = self.state["eaten"] / 1e9
        return sum(gb >= step for step in (5, 20, 50, 100, 200))

    def tunnel(self, up, now):
        if up is None:  # not checked yet
            return
        if self.shielded is not None and up != self.shielded:
            self.events.pop("shield" if not up else "shielddown", None)
            self.fire("shield" if up else "shielddown", now, 20)
        self.shielded = up

    def new_ip(self, ip, now):
        if not ip or ip == self.state["wan_ip"]:
            return
        if self.state["wan_ip"]:
            log("Public address changed to %s" % ip)
            self.fire("newip", now, 40, ip)
        self.state["wan_ip"] = ip

    def trouble(self, offline, services_down, wall):
        """Outages and failing services reset the calm streak."""
        down = set(services_down)
        if offline and not self.was_offline:
            self.state["outages"] += 1
        if offline or down - self.was_down:
            self.state["calm_since"] = wall
        self.was_offline, self.was_down = offline, down

    def report(self, now, lt):
        try:
            h, m = str(self.cfg["report_time"]).split(":")
            due = int(h) * 60 + int(m)
        except ValueError:
            return
        today = time.strftime("%Y-%m-%d", lt)
        if 0 <= lt.tm_hour * 60 + lt.tm_min - due < 30 and self.state["reported"] != today:
            self.state["reported"] = today
            self.fire("report", now, REPORT_SECS)
            self.fire("bed", now, REPORT_SECS + 600)

    def occasion(self, now, lt):
        for name in ("birthday", "halloween", "newyear"):
            if self.active(name, now):
                return name
        if not self.cfg["occasions"]:
            return None
        day = (lt.tm_mon, lt.tm_mday)
        if (day == (12, 31) and lt.tm_hour >= 18) or day == (1, 1):
            return "newyear"
        born = time.localtime(self.state["first_run"])
        if day == (born.tm_mon, born.tm_mday):
            return "birthday"
        if day == (10, 31):
            return "halloween"
        return None

    def record(self, down, now):
        self.state["peak"] = max(self.state["peak"], down)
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
        wall = time.mktime(lt)
        self.roll(time.strftime("%Y-%m-%d", lt))
        self.trouble(offline_for is not None, services_down, wall)
        if offline_for is None:
            self.report(now, lt)
        occasion = self.occasion(now, lt)
        midnight = occasion == "newyear" and (lt.tm_mon, lt.tm_hour) == (1, 0) and lt.tm_min < 15
        night = (self.is_night(time.strftime("%H:%M", lt)) and not midnight
                 ) or bool(self.active("night", now))
        load = down + up
        if load >= cfg["quiet_mbps"]:
            self.quiet_since = None
        elif self.quiet_since is None:
            self.quiet_since = now

        kind = cfg["hat"]
        if kind == "auto":
            kind = "santa" if lt.tm_mon == 12 else None
            if occasion == "birthday":
                kind = "party"
            elif occasion in ("newyear", "halloween"):
                kind = None
        if kind == "none":
            kind = None
        if self.active("santa", now):
            kind = "santa"

        age = max(0, wall - self.state["first_run"])
        stage, hatch = "adult", 0
        if cfg["evolution"]:
            if age < HATCH_SECS:
                stage, hatch, kind = "egg", age / HATCH_SECS, None
            elif age < 7 * 86400:
                stage = "baby"
        if self.active("egg", now):
            stage, hatch, kind = "egg", 1 - (self.events["egg"][0] - now) / 20, None
        if self.skin.get("outfit"):
            stage = "adult"
        v = {"girth": self.girth(), "hat": kind, "stage": stage, "hatch": hatch,
             "age_days": age / 86400 if cfg["evolution"] else 0, "skin": self.skin,
             "occasion": occasion, "dim": cfg["night_brightness"] if night else None,
             "shield": bool(self.shielded or self.active("shield", now))
             and not self.active("shielddown", now),
             "shovel": bool(self.digging or self.active("vpn", now))}
        slot = int(now // 6)
        calm = fmt_calm(wall - self.state["calm_since"])

        def pick(mood, caption=None):
            v["mood"] = mood
            v["caption"] = caption or LINES[mood][int(now // 8) % len(LINES[mood])]
            return v

        wake = self.active("wake", now)
        message = self.active("msg", now)
        stranger = self.active("stranger", now)
        newip = self.active("newip", now)
        report = self.active("report", now)
        def quiet_kit():  # nothing held or worn while he's busy with these
            v.update(shield=False, shovel=False, hat=None, occasion=None)

        fake_update = self.active("update", now)
        if self.updating is not None or fake_update:
            secs = max(1.0, min(60.0, float(cfg["update_secs"])))
            done = self.updating
            if done is None:
                done = secs - (fake_update[0] - now)
            pages = ["UPDATE TIME!", "HOLD MY CABLE", "DON'T UNPLUG!", "SEE YOU SOON"]
            fw_stage = None if self.updating is None else self.update_stage
            caption = pages[max(0, min(int(done * 4 / secs), 3))]
            if fw_stage == "downloading":
                waits = ("DOWNLOADING", "HOLD MY CABLE", "DOWNLOADING", "DON'T UNPLUG!")
                caption = pages[0] if done < 3 else waits[int(done // 3 - 1) % 4]
            elif fw_stage in STAGES and caption == pages[1]:
                caption = STAGES[fw_stage]
            quiet_kit()
            v.update(bar=("UPDATE", None), dim=None,
                     hat="hardhat" if stage != "egg" else None)
            return pick("update", caption)
        if offline_for is not None or self.active("ghost", now):
            secs = offline_for if offline_for is not None else 83
            return pick("ghost", "NO INTERNET" if slot % 2 else fmt_gone(secs))
        if wake:
            done = WAKE_SECS - (wake[0] - now)
            for until, mood, caption, antic in (
                    (4, "sleep", "ZZZ...", None), (6.5, "sleep", "WHA...?", "peek"),
                    (9, "chill", "YAAAWN", "yawn"), (12, "chill", "STREEETCH", "stretch"),
                    (15, "chill", "COFFEE FIRST", "coffee"),
                    (WAKE_SECS + 1, "party", "I'M BACK!", None)):
                if done < until:
                    break
            quiet_kit()
            v.update(antic=antic, bar=("BOOT", done / (WAKE_SECS - 2)))
            if done < 3:  # lights come up gently
                level = (.25, .5, .75)[max(0, int(done))]
                v["dim"] = min(level, v["dim"] or 1)
            return pick(mood, caption)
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
        if self.active("vpn", now):
            return pick("vpn", "WELCOME IN?" if slot % 2 else "VPN VISITOR")
        if self.active("shielddown", now):
            return pick("exposed", "SHIELD DOWN")
        if self.active("shield", now):
            return pick("shield", "SHIELDS UP!")
        if newip:
            tail = "ENDS ." + ".".join(str(newip[1]).split(".")[-2:])
            return pick("newip", tail if slot % 2 else "NEW ADDRESS!")
        fresh = self.active("fresh", now)
        if fresh:
            number = "NOW ON %s" % fresh[1]
            return pick("fresh", number if slot % 2 else "NEW FIRMWARE!")
        if report:
            n = self.state["outages"]
            pages = ["TODAY'S REPORT", fmt_eaten(self.state["eaten"]),
                     "PEAK %s DOWN" % fmt_rate(self.state["peak"]),
                     "%d OUTAGE%s" % (min(n, 999), "" if n == 1 else "S") if n else "NO OUTAGES",
                     calm, "BEDTIME"]
            done = REPORT_SECS - (report[0] - now)
            return pick("report", pages[min(int(done * len(pages) / REPORT_SECS), len(pages) - 1)])
        if self.active("party", now):
            v["hat"] = "party" if stage != "egg" else None
            best = self.state["record"]
            return pick("party", "%s DOWN!" % fmt_rate(best) if best and slot % 2 == 0
                        else "NEW RECORD!")
        if self.active("bed", now):
            return pick("sleep", "NIGHT NIGHT")
        if night:
            return pick("sleep")
        if temp is not None and temp >= 85:
            return pick("panic", "I'M ROASTING")
        if load >= cfg["panic_mbps"]:
            return pick("panic")
        if ping is not None and ping >= cfg["lag_ms"]:
            return pick("queasy")
        eaten = fmt_eaten(self.state["eaten"])
        greeting = {"birthday": "HAPPY B-DAY!", "newyear": "HAPPY NEW YEAR",
                    "halloween": "BOO!"}.get(occasion)
        if load >= cfg["busy_mbps"]:
            pick("busy")
            if int(now // 8) % 4 == 3:
                v["caption"] = eaten
            return v
        sleepy = self.quiet_since is not None and now - self.quiet_since >= 15
        pick("sleep" if sleepy else "chill")
        page = int(now // 8) % 6
        if greeting and page % 2 == 0:
            v["caption"] = greeting
        elif stage == "egg":
            v["caption"] = "HATCHING..."
        elif page == 5 and self.waiting(now):
            names = self.waiting(now)
            v["caption"] = names[int(now // 48) % len(names)]
        elif page == 1:
            v["caption"] = calm
        elif page == 3:
            v["caption"] = eaten
        elif not sleepy and now % 40 < 6:  # a little something every 40 seconds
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


def allow_key(line):
    """Authorise an SSH key that can run the message command and nothing else."""
    m = re.fullmatch(r"\s*(ssh-ed25519|ssh-rsa|ecdsa-sha2-nistp\d+) ([A-Za-z0-9+/]{40,}={0,3})"
                     r"(?: [^\r\n]*)?\s*", line)
    if not m:
        sys.exit("That doesn't look like a single public key line.")
    kind, key = m.groups()
    try:
        with open(AUTH_KEYS) as f:
            existing = f.read()
    except FileNotFoundError:
        existing = ""
    if key in existing:
        sys.exit("That key is already in %s. Check that line is restricted." % AUTH_KEYS)
    entry = 'restrict,command="/usr/bin/python3 %s say -" %s %s gubbins-messages\n' % (
        os.path.abspath(__file__), kind, key)
    os.makedirs(os.path.dirname(AUTH_KEYS), mode=0o700, exist_ok=True)
    with open(AUTH_KEYS, "a") as f:
        f.write(("\n" if existing and not existing.endswith("\n") else "") + entry)
    os.chmod(AUTH_KEYS, 0o600)
    print("Added. That key can now send messages only.")


def send_command(words, folder):
    if words[0] == "say":
        text = sys.stdin.read(2000) if words[1:] == ["-"] else " ".join(words[1:])
        cmd = {"event": "msg", "text": clean_text(text)}
        if not cmd["text"]:
            sys.exit("Nothing to say.")
    elif words[0] == "test" and len(words) == 2 and words[1] in TESTS:
        cmd = {"event": words[1]}
    elif words[0] == "skin" and len(words) == 2 and words[1] in skin_names():
        path = os.path.join(folder, "config.json")
        cfg = load_json(path, DEFAULTS)
        if load_skin(words[1]) is BLOB and words[1] != "blob":
            sys.exit("Skin not changed.")
        cfg["skin"] = words[1]
        save_json(path, cfg)
        cmd = {"event": "skin", "name": words[1]}
    elif words[0] == "skin":
        sys.exit("Skins: " + ", ".join(skin_names()))
    elif words[0] == "allow-key" and len(words) > 1:
        return allow_key(" ".join(words[1:]))
    else:
        sys.exit("Use: say TEXT | skin NAME | allow-key KEY | test " + "|".join(TESTS))
    save_json(CMD_FILE, cmd)
    print("Sent.")


def reload_config(brain, folder):
    """Pick up a changed config.json without restarting (the menu does this)."""
    saved = load_json(os.path.join(folder, "config.json"), {})
    if saved:  # an unreadable file leaves things as they were
        brain.cfg.update(dict(DEFAULTS, **saved))
        brain.skin = load_skin(brain.cfg["skin"])


def read_command(brain, now, folder=None):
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
    elif name == "skin":
        brain.skin = load_skin(cmd.get("name"))
    elif name == "config" and folder:
        reload_config(brain, folder)
    elif name == "stranger":
        brain.fire(name, now, 20, "192.168.1.42")
    elif name == "newip":
        brain.fire(name, now, 20, "203.0.113.42")
    elif name == "report":
        brain.fire(name, now, REPORT_SECS)
    elif name == "boot":
        brain.fire("wake", now, WAKE_SECS)
    elif name == "update":
        brain.fire(name, now, max(1.0, min(60.0, float(brain.cfg["update_secs"]))))
    elif name == "fresh":
        brain.fire(name, now, 20, brain.state.get("firmware") or "9.9.9")
    elif name == "pending":  # the menu page saw an update waiting in UniFi
        names = cmd.get("names")
        names = names if isinstance(names, list) else []
        brain.set_pending([clean_text(str(n))[:14] for n in names if clean_text(str(n))], now)
    elif name in TESTS:
        brain.fire(name, now, 20)


def main():
    here = os.path.dirname(os.path.abspath(__file__))
    ap = argparse.ArgumentParser()
    ap.add_argument("command", nargs="*", help="say TEXT | skin NAME | test EVENT")
    ap.add_argument("--demo", action="store_true", help="cycle looks with fake data")
    ap.add_argument("--iface", help="WAN interface (auto-detected by default)")
    ap.add_argument("--dir", default=here, help="where config.json and state.json live")
    ap.add_argument("--fb", default="/dev/fb0")
    args = ap.parse_args()
    if args.command:
        return send_command(args.command, args.dir)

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
    visitors = 0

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
    updater = Updater(cfg, os.path.join(args.dir, "update.log"))
    away = False  # screen handed to the stock UI during an update
    light = Backlight(args.dir, real and not args.demo)
    phase = None
    try:
        if not args.demo:
            brain.booted(boot_id(), firmware(), time.monotonic())
            save_json(state_path, state)  # so a power cut can't replay the wake-up
        while True:
            now = time.monotonic()
            if now - last_check >= 2:
                procs = processes()
                phase = None if args.demo else updater.step(procs, now)
                if phase == "away" and not away:
                    away = True
                    os.pwrite(fd, original, 0)
                    save_json(state_path, state)
                    log("Handing the screen back for the update")
                elif away and phase != "away":
                    away = False
                    original = os.pread(fd, W * H * 2, 0)
                if real:  # STOP also catches udr-ui if it restarts
                    signal_ui(signal.SIGCONT if away else signal.SIGSTOP, procs)
                temp = cpu_temp()
                last_check = now
            read_command(brain, now, args.dir)
            brain.updating = now - updater.since if phase == "intro" else None
            brain.update_stage = updater.stage
            if args.demo:
                view, down, up, ping = demo_view(now - start)
                view.setdefault("skin", brain.skin)
            else:
                if not args.iface and now - last_route >= 10:
                    new = wan_iface()  # follow a failover or PPPoE reconnect
                    if new and new != iface and not new.startswith("wg"):
                        iface, last = new, counters(new)
                    if not str(iface).startswith("wg"):
                        brain.new_ip(wan_ip(iface), now)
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
                    brain.tunnel(probes.tunnel, now)
                    brain.digging = bool(probes.peers)
                    if probes.arrivals > visitors:
                        visitors = probes.arrivals
                        brain.fire("vpn", now, 30)
                ping = probes.ping
                since = probes.failed_since
                # offline only if pings keep failing and nothing much is arriving
                offline = now - since if since and probes.fails >= 3 and down < 1 else None
                view = brain.view(now, down, up, temp, ping, offline,
                                  probes.down, time.localtime())
                if now - last_save >= 300:  # gentle on the internal storage
                    save_json(state_path, state)
                    last_save = now
            if not away:
                os.pwrite(fd, render(view, now - start, down, up, temp, ping), 0)
            light.set(not away and brain.cfg["night_screen_off"] and view.get("mood") == "sleep"
                      and bool(view.get("dim")))
            time.sleep(0.25)
    except KeyboardInterrupt:
        pass
    finally:
        for s in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
            signal.signal(s, signal.SIG_IGN)
        try:
            if not away:  # mid-update, the screen is the stock UI's business
                os.pwrite(fd, original, 0)
        finally:
            light.restore()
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
    ("report", "NO OUTAGES", {}), ("vpn", "VPN VISITOR", {"shovel": True}),
    ("shield", "SHIELDS UP!", {"shield": True}), ("exposed", "SHIELD DOWN", {}), ("newip", "NEW ADDRESS!", {}),
    ("chill", "HATCHING...", {"stage": "egg", "hatch": 0.8}),
    ("chill", "HAPPY B-DAY!", {"stage": "baby", "occasion": "birthday", "hat": "party"}),
    ("chill", "BOO!", {"occasion": "halloween"}),
    ("chill", "HAPPY NEW YEAR", {"occasion": "newyear"}),
    ("chill", "12 DAYS CALM", {"age_days": 120}),
    ("chill", "240GB EATEN", {"girth": 5}), ("sleep", "OFF SHIFT", {"dim": 0.25}),
    ("sleep", "WHA...?", {"antic": "peek", "bar": ("BOOT", .3)}),
    ("chill", "STREEETCH", {"antic": "stretch", "bar": ("BOOT", .6)}),
    ("chill", "COFFEE FIRST", {"antic": "coffee", "bar": ("BOOT", .85)}),
    ("update", "DON'T UNPLUG!", {"hat": "hardhat", "bar": ("UPDATE", None)}),
    ("fresh", "NEW FIRMWARE!", {}),
]


def demo_view(t):
    mood, caption, extra = DEMO[int(t // 5) % len(DEMO)]
    down, up = {"sleep": (0.2, 0.0), "busy": (420, 60), "panic": (4200, 910),
                "ghost": (0.0, 0.0)}.get(mood, (8, 1.2))
    ping = None if mood == "ghost" else 140 if mood == "queasy" else 9
    return dict(extra, mood=mood, caption=caption), down, up, ping


if __name__ == "__main__":
    main()
