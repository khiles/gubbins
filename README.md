# Gubbins 🐾

A small creature who lives on the front screen of your **UniFi Cloud Gateway Fiber** and has feelings about your bandwidth.

![Gubbins in his various moods](docs/gubbins.gif)

*Simulated render of the 160×80 screen.*

## Read this first

- Unofficial. Not made or endorsed by Ubiquiti.
- It needs root over SSH. Ubiquiti's login notice says CLI changes outside normal use **void your warranty**.
- It freezes the stock screen process (`udr-ui`) while running, so stock screen features pause too.
- Developed on one Cloud Gateway Fiber running firmware **v6.0.17**. Other models and versions are untested.
- Your risk, your router. Back up your console first.

## What he does

| Mood or trick | When |
|---|---|
| Dozes | The network has been quiet for a bit |
| Vibes, yawns, hiccups, chases a ball | Light traffic |
| Concentrates | 100 Mbps or more |
| Panics | 1000 Mbps or more, or the box hits 85°C |
| Feels queasy | Ping of 80 ms or more |
| Turns into a ghost | The internet is down, with a timer |
| Shouts | A service you listed stops answering |
| Gets suspicious | A new device joins (after a 24 hour learning period) |
| Gets rounder | The more data he eats each day |
| Wears hats | Santa in December, party hat on a new download record |
| Dims | 22:00 to 07:00 |
| Announces messages | You tell him to |

The screen also shows the time, download and upload speeds, temperature and ping.

## Install

Enable SSH (**Settings → Control Plane → Console → SSH**), log in to the gateway as `root`, then:

```sh
curl -fsSL https://raw.githubusercontent.com/khiles/gubbins/main/install.sh -o /tmp/gubbins-install.sh
less /tmp/gubbins-install.sh   # read it before you run it
sh /tmp/gubbins-install.sh
```

He needs only the Python already on the gateway, and appears after about a minute.

## Configure

Settings live in `/data/lcdpet/config.json`, created on first run. [`config.example.json`](config.example.json) shows the options, including services to watch:

| Check | Target looks like | Counts as up when |
|---|---|---|
| `ping` | `192.168.1.10` | It replies |
| `tcp` | `192.168.1.20:8006` | The port accepts a connection |
| `http` | `https://example.com` | It answers with a status below 500 |

Keep service names to 8 characters. Restart after editing: `systemctl restart gubbins`

`hat` can be `auto`, `santa`, `party` or `none`.

## Talk to him

On the gateway:

```sh
python3 /data/lcdpet/lcdpet.py say KETTLE IS ON
python3 /data/lcdpet/lcdpet.py test ghost   # or alert, stranger, party, santa, night
```

From another machine:

```sh
echo "DINNER'S READY" | ssh root@YOUR_GATEWAY 'python3 /data/lcdpet/lcdpet.py say -'
```

## When things go sideways

```sh
journalctl -u gubbins -n 30 --no-pager
```

- **Screen stuck:** `pkill -CONT -x udr-ui`, or reboot.
- **Want the stock screen back for now:** `systemctl stop gubbins`
- **After a firmware update:** he may be gone. Run the installer again.

## Uninstall

```sh
curl -fsSL https://raw.githubusercontent.com/khiles/gubbins/main/uninstall.sh | sh
```

This also deletes your settings in `/data/lcdpet`.

## Hacking on him

Preview without touching a real screen:

```sh
truncate -s 25600 fake.fb
python3 lcdpet.py --demo --fb fake.fb
python3 tests/test_gubbins.py
```

`fake.fb` holds one raw RGB565 frame, 160×80. The case window is pill-shaped, and the tests check that nothing draws outside it.

## Licence

MIT
