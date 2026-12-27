# btkvm — share one keyboard and mouse between two Linux machines

[![tests](https://github.com/S1L3-1337/Stupid-BTDeskflow/actions/workflows/tests.yml/badge.svg)](https://github.com/S1L3-1337/Stupid-BTDeskflow/actions/workflows/tests.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

One physical keyboard and mouse, two computers. btkvm grabs input events on one
machine and injects them into the other, so it works on Wayland (and X11) with
no screen streaming, no daemon, and no Wi-Fi configuration if you stay on
Bluetooth.

Move the pointer off the edge of your screen to switch machines, or press
`Ctrl+Alt+Q`. There's a Qt GUI with a system tray, and a CLI if you prefer.

By default it talks over Bluetooth RFCOMM (channel 12). You can also send every
event over Wi-Fi at the same time (TCP, port 24801): both copies go out, the
first one to arrive is used, and a dropped link just keeps running on the other
one.

## Requirements

- Linux with BlueZ, `python3`, `python3-evdev`
- `python3-pyside6` for the GUI (or `pip install PySide6`)
- Both machines paired and trusted over Bluetooth (not needed for Wi-Fi only)
- Read access to `/dev/input/event*` and write access to `/dev/uinput`

Fedora:

```bash
sudo dnf install python3-evdev python3-pyside6 bluez
```

Other distros: install the equivalent packages, or from the repo run
`python3 -m pip install -r requirements.txt`.

### udev rule (so you don't need root)

```bash
sudo cp scripts/60-btkvm.rules /etc/udev/rules.d/
sudo udevadm control --reload-rules
sudo udevadm trigger --action=change
python3 -m btkvm list     # should list your devices without errors
```

If you're on Bluetooth only and `serve` complains it can't bind the RFCOMM
channel, run it with `sudo` or grant `CAP_NET_ADMIN` — on most kernels it
binds fine without either.

If you use Wi-Fi, open the port on the waiting machine:

```bash
sudo firewall-cmd --add-port=24801/tcp --permanent
sudo firewall-cmd --reload
```

## Installing the GUI

From the repo root:

```bash
./scripts/install-gui.sh     # optional: launcher, icon, app-menu entry
btkvm-gui                    # or run "btkvm" from the menu
# or straight from the checkout:
python3 -m btkvm gui
```

Run it as your normal user, not with `sudo` — the installer only writes to your
home directory. If the menu entry doesn't show up right away, run
`kbuildsycoca6` or log out and back in.

## Using it

1. Open the GUI on both machines.
2. Pick **Wait for peer** on one, **Connect to peer** on the other, and select
   the paired computer from the list (computers are listed first; hit Refresh
   if you just paired it).
3. Under **Screen layout**, say where this screen sits relative to the other
   one: Left, Right, Above, Below, or Off for hotkey-only. You can also drag
   either monitor in the diagram to the side you want — the buttons work too.
4. Start the waiting side first, then **Connect & share** on the other.
5. The session page shows who has the keyboard & mouse, the round-trip
   latency, a handover button, **Stop sharing**, and a log (with Copy/Clear).
   `Ctrl+Alt+Q` hands control over and back. With a screen layout set, moving
   back across the shared edge also returns control.

The two-computer diagram glows the machine whose screen the keyboard & mouse
are currently driving, and both machines agree on it. During a session the
diagram keeps the active side marked even when you're idle.

### Preferences (☰ menu)

Everything lives in the Preferences window: keyboard/mouse devices, RFCOMM
channel, this screen's resolution, edge resistance, link mode, Wi-Fi settings,
theme, tray behaviour and autostart. Your choices are remembered.

Things worth knowing in there:

- **Link mode** — Bluetooth only (default), Bluetooth + Wi-Fi, or Wi-Fi only.
- **Edge resistance** — how deliberate an edge crossing has to be (see below).
- **Start with the desktop session** — creates
  `~/.config/autostart/btkvm.desktop`, launching btkvm hidden in the tray.
- **Start sharing automatically on launch** — skip the click after login.
- **Copy IP** — puts this machine's address on the clipboard, handy for
  entering it on the other side.

## Bluetooth + Wi-Fi

Pick **Bluetooth + Wi-Fi** in Preferences → Link mode on both machines, same
Wi-Fi port (24801) on both.

- Waiting side: leave **Wi-Fi peer** blank to listen on all interfaces.
- Connecting side: you can leave it blank too — the server advertises its
  address over Bluetooth and the client attaches Wi-Fi by itself. Type an IP
  only if you want to pin it, or if you're using Wi-Fi only (no Bluetooth to
  learn from).

Every event goes over both carriers. If one drops mid-session, the other keeps
working and the missing one is retried in the background; if both drop, the
whole link reconnects on its own. The Link status card shows the live carriers
and has **Reconnect Bluetooth** / **Reconnect Wi-Fi** buttons for a manual
retry.

The server prints its reachable address when it starts (`peer can use …`).

## Tray, themes, and other niceties

- Closing the window hides it to the tray while the session keeps running.
  The tray menu and the ☰ menu have Show, Start/Stop, Preferences and Quit.
  The tray icon follows the link state (grey idle, amber connecting, green
  active, red error), and only one window runs at a time — launching the app
  again just brings the existing one forward.
- Dark and Light themes in Preferences → Appearance, applied immediately.
- `gui --hidden` starts minimized to the tray (that's what autostart uses).
- The session log can be copied or cleared with the buttons above it.
- Tray notifications tell you when a session starts, drops, or stops.

For docs or CI you can render the window headlessly:

```bash
QT_QPA_PLATFORM=offscreen python3 -m btkvm gui --screenshot /tmp/btkvm.png
```

## Pairing (once)

Each machine needs to pair, trust, and connect to the other's adapter. Use the
addresses `bluetoothctl devices` shows; the ones in angle brackets below are
just placeholders.

On the machine that will run `serve`:

```bash
bluetoothctl power on
bluetoothctl discoverable on
bluetoothctl --agent NoInputNoOutput     # keep this open while pairing
```

On the other machine:

```bash
bluetoothctl power on
bluetoothctl scan on
bluetoothctl pair <SERVER_BT_MAC>
bluetoothctl trust <SERVER_BT_MAC>
bluetoothctl connect <SERVER_BT_MAC>
```

Pair back in the other direction if your system wants it — both sides should
show `Paired: yes` and `Trusted: yes`. To check or fix the link later:

```bash
bluetoothctl info <PEER_BT_MAC> | grep -E 'Paired|Trusted|Connected'
bluetoothctl connect <PEER_BT_MAC>    # or the Reconnect Bluetooth button
```

## CLI

Start `serve` first, then `connect` from the other machine.

```bash
python3 -m btkvm serve                          # waiting side
python3 -m btkvm connect <SERVER_BT_MAC>        # other side
```

Add Wi-Fi alongside Bluetooth with `serve --wifi-listen 24801` and
`connect --wifi <SERVER_WIFI_IP>`. For Wi-Fi only, use `--wifi-only` on both
and `--wifi <SERVER_WIFI_IP>` on the client.

Handing control over:

- `Ctrl+Alt+Q` (or the GUI button) hands over and takes back.
- `--edge right` / `--edge left` / `--edge bottom` / `--edge top` makes the
  pointer switch when pushed off that edge; use the edge that faces the other
  machine. Omit it for hotkey-only.

| This screen is… | GUI choice | CLI edge |
|---|---|---|
| Left of the other | Left | `--edge right` |
| Right of the other | Right | `--edge left` |
| Above the other | Above | `--edge bottom` |
| Below the other | Below | `--edge top` |
| Anywhere (hotkey only) | Off | no `--edge` |

Edge switching needs a deliberate push so brushing a scrollbar doesn't grab
the other machine: by default the pointer must go 60 counts past the edge and
stay there 140 ms. Tune it in Preferences → Screen & edge (Light touch /
Balanced / Firm push / Instant) or on the CLI with `--edge-push` and
`--edge-delay-ms` (set either to 0 to disable that check).

Other useful options:

```
--screen WxH                    this screen's size (auto-detected if omitted)
--keyboard PATH / --mouse PATH   pick devices explicitly (see btkvm list)
--channel N                      RFCOMM channel, default 12; try 14 or 15 if busy
--edge {left,right,top,bottom}   switch when the pointer leaves that edge
--edge-delay-ms MS / --edge-push N   edge resistance (140 / 60 by default)
--wifi-listen [HOST:]PORT        serve: also listen for Wi-Fi (24801)
--wifi HOST[:PORT]               connect: also connect over Wi-Fi
--wifi-only                      skip Bluetooth
--tcp HOST:PORT                  single-path TCP, for loopback testing
-q, --quiet                      only print state changes
```

`python3 -m btkvm list` shows your devices and how they were classified. If
auto-detection picks the wrong one (a touchpad instead of a mouse, say), pass
`--keyboard` / `--mouse` explicitly.

## Testing without Bluetooth

Two terminals on one machine:

```bash
python3 -m btkvm serve --tcp 127.0.0.1:24801 --screen 1920x1080
python3 -m btkvm connect --tcp 127.0.0.1:24801 --screen 1360x768
```

Unit tests:

```bash
python3 -m unittest discover -s tests -v
```

## Security

There's no app-level encryption or authentication. Bluetooth traffic relies on
BlueZ pairing and the link's own encryption. The Wi-Fi carrier is plain,
unauthenticated TCP, so only turn it on on a trusted or firewalled network and
keep the port (24801) away from untrusted machines. The `--tcp` testing option
is the same story.

## Latency

Bluetooth RFCOMM with evdev/uinput lands around 3–15 ms of transport plus a
4 ms pointer flush; the GUI's RTT numbers are typically 10–20 ms. With both
carriers on, whichever copy arrives first is used, so you get the faster of the
two while the other provides backup. A headset on the same Bluetooth radio is
what makes the pointer feel sluggish — that's the main reason Wi-Fi is worth
turning on.

## Troubleshooting

**`ModuleNotFoundError: No module named 'PySide6'`** — install the Qt bindings
(`sudo dnf install python3-pyside6` or `pip install PySide6`).

**No menu entry / `btkvm-gui` missing** — run `./scripts/install-gui.sh` as your
normal user, make sure `~/.local/bin` is on your `PATH`, then `kbuildsycoca6`
or log out/in.

**Peer shows as not connected** — use **Reconnect Bluetooth**, or
`bluetoothctl connect <PEER_BT_MAC>`. The session needs `Connected: yes`.

**Channel already in use** — another btkvm (or another service) has it. Pick a
different channel in Preferences on both machines; 12, 14 and 15 usually work.

**Couldn't connect / timeout** — start the waiting side first, use the same
channel and Wi-Fi port on both sides, and check the firewall. A transient
adapter error often clears itself on a second try.

**Only one carrier is up** — that's fine, the session keeps running and the
missing one is retried. Check the log for which path failed, then fix that
side's address/port/firewall or Bluetooth pairing.

**No keyboard/mouse on the other machine** — pick the devices explicitly in
Preferences (see `btkvm list`), and make sure the status says the other machine
has the keyboard & mouse (press `Ctrl+Alt+Q` to hand it over).

**The pointer switches screens by accident** — raise Edge resistance to **Firm
push**, or lower it to **Instant** if it feels too stiff.

**The pointer crosses the wrong edge (or never crosses)** — the Screen layout
describes where *this* screen is: the machine on the right picks Right, the
one on the left picks Left. Also check both sides reported the right screen
sizes in the log.

**Keys stuck after switching** — normally released on handover; a `SIGKILL`ed
session can leave one pressed until you tap it. Stop the session normally
instead.

**The virtual mouse isn't recognized** — while a session runs:

```bash
udevadm info /dev/input/eventX | grep ID_INPUT     # X = the btkvm virtual mouse
libinput list-devices | grep -A6 "btkvm virtual mouse"
```

It should say `ID_INPUT_MOUSE=1`. If it says joystick instead, both ends are
probably running different versions — update and restart the session.

**Bluetooth adapter keeps resetting (CSR clone dongles)** — usually
underpowered or wedged. Unplug/replug it (or move it off a hub), wait for the
journal to settle, then `bluetoothctl power on` and reconnect. Genuine adapters
don't have this problem.

**`python3-evdev is required`** — `sudo dnf install python3-evdev` or
`pip install evdev`.

**Screen size wrong** — set it manually in Preferences, or pass `--screen WxH`.
Detection covers KDE, wlroots (`wlr-randr`), Hyprland, Sway and X11/XWayland;
other compositors can set `BTKVM_SCREEN=WxH`.

## Layout

```
btkvm/
  proto.py        wire protocol (length-prefixed frames)
  transport.py    RFCOMM/TCP framing + the redundant multi-path transport
  link.py         opens the Bluetooth/Wi-Fi carriers and combines them
  edge.py         edge-handover math (push + hold resistance)
  node.py         state machine, hotkey, pointer coalescing
  session.py      handshake helpers shared by CLI and GUI
  input_linux.py  evdev capture, grabbing, uinput injection
  screen.py       screen-size detection
  cli.py          btkvm list | gui | serve | connect
  gui.py          the Qt app
scripts/          launcher, udev rule, installer (plus an optional
                  Bluetooth PAN trial that needs bluez-tools)
tests/            unit tests
docs/             screenshots
```

## License

MIT — see [LICENSE](LICENSE).
