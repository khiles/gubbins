import os, sys, time, itertools
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
import lcdpet as p

# 1. every look stays inside the pill window
def visible(x,y):
    r=37; cx=min(max(x,39),120); return (x-cx)**2+(y-39.5)**2<=r*r
vis=[visible(i%160,i//160) for i in range(12800)]
bad={}
for mood in p.BODY:
    antics=[None,"yawn","ball","hiccup","think"] if mood=="chill" else [None]
    for antic,hat,girth in itertools.product(antics,[None,"santa","party"],[0,5]):
        for k in range(0,72):
            v=dict(mood=mood,caption="MY POOR PIPES!",antic=antic,hat=hat,girth=girth)
            b=p.render(v,k*.25,1900,940,88 if k%2 else 63,140)
            n=sum(1 for i in range(12800) if not vis[i] and b[2*i:2*i+2]!=p.BG)
            if n: bad[(mood,antic,hat,girth)]=max(n,bad.get((mood,antic,hat,girth),0))
assert not bad, "drawn outside the window: %r" % list(bad.items())[:5]
print("screen fit checks passed")

# 2. behaviour
cfg=dict(p.DEFAULTS); noon=time.struct_time((2026,11,27,12,0,0,4,331,0))
night=time.struct_time((2026,11,27,3,0,0,4,331,0)); dec=time.struct_time((2026,12,2,12,0,0,2,336,0))
def new(): return p.Brain(cfg,{},wall=1000)
def v(b,now=100,down=8,up=1,temp=60,ping=9,off=None,svc=(),lt=noon): return b.view(now,down,up,temp,ping,off,list(svc),lt)
b=new()
assert v(b)["mood"]=="chill" and v(b)["hat"] is None
assert v(b,lt=dec)["hat"]=="santa"
assert v(b,off=200)["mood"]=="ghost"
assert v(b,svc=["PROXMOX"])["caption"]=="PROXMOX DOWN!"
assert v(b,down=2000)["mood"]=="panic" and v(b,down=300)["mood"]=="busy"
assert v(b,ping=120)["mood"]=="queasy"
n=v(b,lt=night,down=2000); assert n["mood"]=="sleep" and n["dim"]==.35
assert v(b,lt=night,off=30)["mood"]=="ghost"
b=new(); v(b,now=0,down=0,up=0); assert v(b,now=20,down=0,up=0)["mood"]=="sleep"
b=new(); b.devices({"aa":"192.168.1.5"},0,1001); assert not b.active("stranger",1)
b.devices({"aa":"192.168.1.5","bb":"192.168.1.77"},0,1000+90000); assert v(b,now=1)["mood"]=="stranger"
assert v(b,now=6)["caption"]=="NEW: .77"
b=new(); b.record(500,0); assert not b.active("party",1); b.record(900,10); assert v(b,now=11)["mood"]=="party"
b=new(); b.eat(int(60e9),"d1"); assert b.girth()==3; b.eat(1,"d2"); assert b.girth()==0
b=new(); text=p.clean_text("kettle’s on, come and get it while hot"); b.fire("msg",0,p.msg_secs(text),text)
caps={v(b,now=i*.2)["caption"] for i in range(150)}; assert len(caps)>20 and all(len(c)<=14 for c in caps) and any("KETTLE'S" in c for c in caps)
assert p.parse_neigh("192.168.1.5 dev br0 lladdr AA:bb REACHABLE\n1.2.3.4 dev ppp0 lladdr cc STALE\n192.168.1.9 dev br0  FAILED\n")=={"aa:bb":"192.168.1.5"}
antics={v(new(),now=n*40+1)["caption"] for n in range(16)}; assert {"YAWN","BOING","HIC!"}<=antics and all(len(c)<=14 for c in antics)
for lines in list(p.LINES.values())+[p.EXISTENTIAL]:
    assert all(len(l)<=14 and set(l)<=set(p.FONT) for l in lines)
assert p.fmt_gone(83)=="GONE 1M 23S" and len(p.fmt_eaten(999e12))<=14
# service checks against local sockets
import socket, threading, http.server
class H(http.server.BaseHTTPRequestHandler):
    def do_GET(s): s.send_response(int(s.path[1:])); s.end_headers()
    def log_message(*a): pass
srv=http.server.HTTPServer(("127.0.0.1",0),H); port=srv.server_port
threading.Thread(target=srv.serve_forever,daemon=True).start()
u="http://127.0.0.1:%d/"%port
assert p.service_up({"check":"http","target":u+"200"}) and p.service_up({"check":"http","target":u+"403"})
assert not p.service_up({"check":"http","target":u+"500"})
assert p.service_up({"check":"tcp","target":"127.0.0.1:%d"%port}) and not p.service_up({"check":"tcp","target":"127.0.0.1:1"})
print("behaviour checks passed")

