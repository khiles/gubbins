import itertools
import json
import os
import socket
import sys
import tempfile
import threading
import time
import http.server

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.dont_write_bytecode = True
sys.path.insert(0, ROOT)
import lcdpet as p

p.log = lambda msg: None


# 1. every look, with every skin, stays inside the pill-shaped window
def visible(x, y):
    cx = min(max(x, 39), 120)
    return (x - cx) ** 2 + (y - 39.5) ** 2 <= 37 * 37


hidden = [i for i in range(12800) if not visible(i % 160, i // 160)]


def check_fit(view, frames):
    for k in frames:
        b = p.render(view, k * .25, 1900, 940, 88 if k % 2 else 63, 140)
        assert all(b[2 * i:2 * i + 2] == p.BG for i in hidden), (
            "outside the window: %r frame %d" % ({a: b for a, b in view.items() if a != "skin"}, k))


assert p.skin_names() == ["blob", "cat", "frog", "robot"]
for name in p.skin_names():
    skin = p.load_skin(name)
    assert name == "blob" or skin is not p.BLOB, "%s failed to load" % name
    # each mood, in every stage and size
    for mood, stage, girth in itertools.product(p.BODY, ["adult", "baby"], [0, 5]):
        antics = [None, "yawn", "ball", "hiccup"] if mood == "chill" else [None]
        for antic in antics:
            check_fit(dict(mood=mood, caption="MY POOR PIPES!", skin=skin, stage=stage,
                           girth=girth, antic=antic), range(0, 36))
    # dressing up
    for hat, occasion, age, girth in itertools.product(
            [None, "santa", "party"], [None, "birthday", "halloween", "newyear"],
            [0, 120], [0, 5]):
        for mood, stage in itertools.product(["chill", "sleep", "panic", "party"], ["adult", "baby"]):
            check_fit(dict(mood=mood, caption="HAPPY NEW YEAR", skin=skin, stage=stage, hat=hat,
                           occasion=occasion, age_days=age, girth=girth), range(0, 20, 3))
# holding the VPN kit
for name, mood, stage, girth in itertools.product(p.skin_names(), p.BODY, ["adult", "baby"], [0, 5]):
    check_fit(dict(mood=mood, caption="SHIELDS UP!", skin=p.load_skin(name), stage=stage,
                   girth=girth, shield=True, shovel=True), range(0, 8))
for mood in p.BODY:
    if mood != "ghost":
        for hatch in (0, .6, 1):
            check_fit(dict(mood=mood, caption="HATCHING...", stage="egg", hatch=hatch), range(36))
print("screen fit checks passed")

# 2. behaviour
cfg = dict(p.DEFAULTS)


def at(y, mo, d, h=12, mi=0):
    return time.localtime(time.mktime((y, mo, d, h, mi, 0, 0, 0, -1)))


noon, night, dec = at(2026, 11, 27), at(2026, 11, 27, 3), at(2026, 12, 2)
BORN = time.mktime((2026, 6, 15, 12, 0, 0, 0, 0, -1))


def new(born=BORN, **over):
    return p.Brain(dict(cfg, **over), {}, wall=born)


def v(b, now=100, down=8, up=1, temp=60, ping=9, off=None, svc=(), lt=noon):
    return b.view(now, down, up, temp, ping, off, list(svc), lt)


b = new()
assert v(b)["mood"] == "chill" and v(b)["hat"] is None
assert v(b, lt=dec)["hat"] == "santa"
assert v(b, off=200)["mood"] == "ghost"
assert v(b, svc=["PROXMOX"])["caption"] == "PROXMOX DOWN!"
assert v(b, down=2000)["mood"] == "panic" and v(b, down=300)["mood"] == "busy"
assert v(b, ping=120)["mood"] == "queasy"
n = v(b, lt=night, down=2000)
assert n["mood"] == "sleep" and n["dim"] == cfg["night_brightness"]
assert v(b, lt=night, off=30)["mood"] == "ghost"
b = new()
v(b, now=0, down=0, up=0)
assert v(b, now=20, down=0, up=0)["mood"] == "sleep"

b = new()
b.devices({"aa": "192.168.1.5"}, 0, BORN + 1)
assert not b.active("stranger", 1)
b.devices({"aa": "192.168.1.5", "bb": "192.168.1.77"}, 0, BORN + 90000)
assert v(b, now=1)["mood"] == "stranger" and v(b, now=6)["caption"] == "NEW: .77"
b = new()
b.eat(0, "2026-11-27")
b.record(500, 0)
assert not b.active("party", 1)
b.record(900, 10)
assert v(b, now=11)["mood"] == "party" and b.state["peak"] == 900
b = new()
b.eat(int(60e9), "d1")
assert b.girth() == 3
b.eat(1, "d2")
assert b.girth() == 0

# streak and outages
b = new()
v(b, lt=at(2026, 11, 20))
v(b, off=30, lt=at(2026, 11, 20, 13))
v(b, off=60, lt=at(2026, 11, 20, 13, 1))
assert b.state["outages"] == 1
v(b, lt=at(2026, 11, 20, 14))
assert b.state["calm_since"] == time.mktime(at(2026, 11, 20, 13, 1))
v(b, svc=["NAS"], lt=at(2026, 11, 20, 15))
v(b, svc=["NAS"], lt=at(2026, 11, 20, 16))
assert b.state["calm_since"] == time.mktime(at(2026, 11, 20, 15))
b.fire("ghost", 100)
v(b, lt=at(2026, 11, 20, 17))
assert b.state["outages"] == 1, "a fake outage mustn't count"
assert p.fmt_calm(12 * 86400) == "12 DAYS CALM" and p.fmt_calm(3600) == "1 HOUR CALM"
assert p.fmt_calm(5) == "0 MIN CALM" and len(p.fmt_calm(1e12)) <= 14

# daily report, once, then bed
b = new()
assert v(b, lt=at(2026, 11, 27, 20, 59))["mood"] == "chill"
due = at(2026, 11, 27, 21, 0)
pages = [v(b, now=200 + i, lt=due)["caption"] for i in range(60)]
assert pages[0] == "TODAY'S REPORT" and "NO OUTAGES" in pages and pages[-1] == "BEDTIME"
assert all(len(c) <= 14 for c in pages)
assert v(b, now=300, lt=due)["caption"] == "NIGHT NIGHT"
assert v(b, now=2000, lt=due)["mood"] == "chill"
assert v(new(), lt=at(2026, 11, 27, 21, 45))["mood"] == "chill", "too late for a report"
assert v(new(report_time=""), lt=due)["mood"] == "chill"

# address and VPN
b = new()
b.new_ip("203.0.113.5", 0)
assert not b.active("newip", 1)
b.new_ip(None, 2)
b.new_ip("203.0.113.5", 3)
assert not b.active("newip", 4)
b.new_ip("198.51.100.200", 5)
assert v(b, now=6)["caption"] == "ENDS .100.200"
now = 10000
text = "wgsrv1 KEYA %d\nwgsrv1 KEYB 0\nwgclt1 KEYC %d\nwgsrv1 KEYD %d\n" % (now - 30, now, now - 900)
assert p.parse_wg(text, ["wgsrv"], now) == {("wgsrv1", "KEYA")}
probes = p.Probes(cfg)
probes.arrived({("wgsrv1", "A")})
assert probes.arrivals == 0
probes.arrived({("wgsrv1", "A"), ("wgsrv1", "B")})
probes.arrived({("wgsrv1", "A"), ("wgsrv1", "B")})
assert probes.arrivals == 1

# shield for the outgoing tunnel, shovel for incoming visitors
b = new()
b.tunnel(None, 0)
b.tunnel(True, 1)
assert v(b, now=2)["shield"] and v(b, now=2)["mood"] == "chill", "no fuss at startup"
b.tunnel(False, 10)
x = v(b, now=11)
assert x["caption"] == "SHIELD DOWN" and not x["shield"]
b.tunnel(True, 15)
x = v(b, now=16)
assert x["caption"] == "SHIELDS UP!" and x["shield"]
assert v(b, now=100)["shield"] and v(b, now=100)["mood"] == "chill"
assert not v(b, now=100)["shovel"]
b.digging = True
assert v(b, now=101)["shovel"]
sample = "wgclt1 KEY %d\n" % (now - 3)
probes = p.Probes(cfg)
assert p.parse_wg(sample, cfg["vpn_client_interfaces"], now, 300)
assert not p.parse_wg(sample, cfg["vpn_interfaces"], now)
assert not p.parse_wg("wgclt1 KEY %d\n" % (now - 301), ["wgclt"], now, 300)

# growing up and occasions
b = new()
assert v(b, lt=at(2026, 6, 15, 12, 30))["stage"] == "egg"
assert v(b, lt=at(2026, 6, 16))["stage"] == "baby"
assert v(b, lt=at(2026, 6, 30))["stage"] == "adult"
assert v(new(evolution=False), lt=at(2026, 6, 15, 12, 30))["stage"] == "adult"
assert v(b, lt=at(2027, 6, 15))["occasion"] == "birthday"
assert v(b, lt=at(2026, 10, 31))["occasion"] == "halloween"
assert v(b, lt=at(2026, 12, 31, 19))["occasion"] == "newyear"
assert v(b, lt=at(2027, 1, 1, 0, 5))["dim"] is None
assert v(b, lt=at(2027, 1, 1, 0, 30))["dim"] is not None
assert v(new(occasions=False), lt=at(2026, 10, 31))["occasion"] is None
seen = {v(new(), now=i * 8, lt=at(2026, 10, 31))["caption"] for i in range(6)}
assert "BOO!" in seen

# messages
b = new()
text = p.clean_text("kettle’s on, come and get it while hot")
b.fire("msg", 0, p.msg_secs(text), text)
caps = {v(b, now=i * .2)["caption"] for i in range(150)}
assert len(caps) > 20 and all(len(c) <= 14 for c in caps) and any("KETTLE'S" in c for c in caps)
assert p.parse_neigh("192.168.1.5 dev br0 lladdr AA:bb REACHABLE\n"
                     "1.2.3.4 dev ppp0 lladdr cc STALE\n192.168.1.9 dev br0  FAILED\n"
                     ) == {"aa:bb": "192.168.1.5"}
antics = {v(new(), now=n * 40 + 1)["caption"] for n in range(48)}
assert {"YAWN", "BOING", "HIC!"} <= antics and all(len(c) <= 14 for c in antics)
for lines in list(p.LINES.values()) + [p.EXISTENTIAL]:
    assert all(len(l) <= 14 and set(l) <= set(p.FONT) for l in lines)
assert p.fmt_gone(83) == "GONE 1M 23S" and len(p.fmt_eaten(999e12)) <= 14

# skins are validated
for bad in ({"torso": "star"}, {"front": [["exec", 1]]}, {"front": [["rect", 1, 2, 999, 4, "red"]]},
            {"front": [["rect", 1, 2, 3, 4, "plaid"]]}, {"front": "x"}, [],
            {"front": [["rect", 0, 0, 1, 1, "red"]] * 41}):
    try:
        p.check_skin(bad)
    except ValueError:
        continue
    raise AssertionError("accepted %r" % (bad,))
assert p.load_skin("../../etc/passwd") is p.BLOB and p.load_skin("nope") is p.BLOB

# restricted SSH keys
with tempfile.TemporaryDirectory() as tmp:
    p.AUTH_KEYS = os.path.join(tmp, ".ssh", "authorized_keys")
    key = "ssh-ed25519 " + "A" * 68
    for bad in ("", "hello", key + "\nssh-ed25519 " + "B" * 68, 'command="sh" ' + key,
                "\x1b[200~" + key):
        try:
            p.allow_key(bad)
        except SystemExit:
            continue
        raise AssertionError("accepted %r" % bad)
    sys.stdout, real = open(os.devnull, "w"), sys.stdout
    p.allow_key(key + " me@box")
    sys.stdout = real
    line = open(p.AUTH_KEYS).read()
    assert line.startswith('restrict,command="/usr/bin/python3 ') and line.count("\n") == 1
    assert line.endswith(" say -\" %s gubbins-messages\n" % key)
    assert os.stat(p.AUTH_KEYS).st_mode & 0o777 == 0o600
    try:
        p.allow_key(key)
        raise AssertionError("added the same key twice")
    except SystemExit:
        pass

json.load(open(os.path.join(ROOT, "config.example.json")))


# service checks against local sockets
class Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(int(self.path[1:]))
        self.end_headers()

    def log_message(self, *args):
        pass


server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
port = server.server_port
threading.Thread(target=server.serve_forever, daemon=True).start()
url = "http://127.0.0.1:%d/" % port
assert p.service_up({"check": "http", "target": url + "200"})
assert p.service_up({"check": "http", "target": url + "403"})
assert not p.service_up({"check": "http", "target": url + "500"})
assert p.service_up({"check": "tcp", "target": "127.0.0.1:%d" % port})
assert not p.service_up({"check": "tcp", "target": "127.0.0.1:1"})
print("behaviour checks passed")
