# btkvm — Deskflow-style keyboard/mouse sharing over Bluetooth + Wi-Fi

[![tests](https://github.com/S1L3-1337/Stupid-BTDeskflow/actions/workflows/tests.yml/badge.svg)](https://github.com/S1L3-1337/Stupid-BTDeskflow/actions/workflows/tests.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

Share one physical keyboard and mouse between two Linux machines by sending
input events over a Bluetooth RFCOMM link, optionally reinforced by a Wi-Fi TCP
link. The pointer can cross a configured screen edge, or control can be handed
over with a hotkey.

Ships with a **modern Qt desktop GUI** (PySide6) as well as a CLI. No app-level
video streaming, no third-party daemon, and no network setup required for
Bluetooth-only use: just evdev capture on one machine and uinput injection on
the other.

- **Works on Wayland and X11** (uses raw evdev key codes; no layout translation).
- **Redundant transport**: Bluetooth RFCOMM (default channel **12**) and Wi-Fi
  TCP (default port **24801**) can run simultaneously. Every input frame is
  sent over both carriers with a sequence number; the first copy wins and
  duplicate or stale copies are dropped. If one carrier drops, the session
  continues on the other; if all carriers drop, the GUI automatically
  reconnects them.
- **Link modes**: Bluetooth only, Bluetooth + Wi-Fi, or Wi-Fi only.
- **No app-layer encryption** — Bluetooth relies on BlueZ pairing and the
  Bluetooth link's own encryption. The Wi-Fi TCP port is unauthenticated and
  should only be enabled on a trusted LAN or a firewalled network.
- **Symmetric**: either machine can be the server (`serve` / **Wait for peer**).
- **Auto-reconnect**: each carrier is supervised continuously. If one carrier
  drops while the other is active, it is retried in the background and
  reattached without ending the session. If all carriers drop, the GUI starts
  the whole link again.
- **No machine-specific configuration files** — input devices are
  auto-detected, and addresses/ports are selected in the GUI/CLI.

> **Adapter note**: RFCOMM has been tested with a generic CSR clone USB dongle
> (`0a12:0001`). Some clones are unstable (USB reset loops, no PAN/BNEP
> support) — see Troubleshooting if a dongle misbehaves.

---

## Requirements (both machines)

- Linux with BlueZ (`bluetoothd`), `python3`, `python3-evdev`
- `python3-pyside6` (or PySide6 installed via pip) for the GUI
- Pair and **trust** both machines over Bluetooth (not needed for Wi-Fi only)
- Read access to `/dev/input/event*` and write access to `/dev/uinput` (udev
  rule below, or root for both commands)
- For **Bluetooth + Wi-Fi** or **Wi-Fi only**: both machines on a trusted
  network (or otherwise reachable), with TCP port **24801** (or your chosen
  port) allowed through the server/network firewall. No extra packages are
  needed for Wi-Fi. On Fedora with firewalld, for example:

  ```bash
  sudo firewall-cmd --add-port=24801/tcp --permanent
  sudo firewall-cmd --reload
  ```
- Optional: `bluez-tools` and `iproute2` only for the separate PAN trial script

Fedora install example:

```bash
sudo dnf install python3-evdev python3-pyside6 bluez bluez-tools iproute
```

On other distributions install the equivalent packages (`python3-evdev`,
PySide6, `bluez`) or run `python3 -m pip install -r requirements.txt` from the
repository.

### udev rule (lets the logged-in user use input/uinput without root)

```bash
sudo cp scripts/60-btkvm.rules /etc/udev/rules.d/
sudo udevadm control --reload-rules
sudo udevadm trigger --action=change
```

Then verify with:

```bash
python3 -m btkvm list
```

RFCOMM `serve` usually binds unprivileged on current kernels. If it fails with
`PermissionError`, run it with `sudo` or grant `CAP_NET_ADMIN`.

---

## Desktop GUI (recommended)

![btkvm setup screen](docs/gui-setup.png)

![btkvm active session](docs/gui-session.png)

### Install / launch

```bash
# from the repository root

# optional: per-user launcher (~/.local/bin/btkvm-gui), icon and app-menu entry
./scripts/install-gui.sh

btkvm-gui                 # or launch "btkvm" from the application menu
# or run straight from the checkout:
python3 -m btkvm gui
```

The GUI runs as your regular desktop user (do **not** run it with `sudo`).
`install-gui.sh` writes only to your home directory (`~/.local/bin`,
`~/.local/share/applications`, `~/.local/share/icons`). If the app-menu entry
doesn't appear immediately, run `kbuildsycoca6` or log out and back in.

### Using it

1. Open the GUI on **both** machines.
2. On one machine pick **Wait for peer**; on the other pick **Connect to peer**
   and select the paired computer from the list (computers are listed first;
   use **Refresh** after pairing a new machine).
3. Under **Screen layout**, choose where **this screen** sits relative to the
   other machine:
   - screen on the left → **Left**
   - screen on the right → **Right**
   - **Above** / **Below** for vertical stacks
   - **Off** for hotkey-only handover (`Ctrl+Alt+Q`)

   The shared edge is derived automatically (see the table below) and the
   diagram shows which monitor is local so it is hard to pick backwards.
4. Start the **Wait for peer** side first, then click **Connect & share** on
   the other side.
5. The session page shows who currently has control, live round-trip latency,
   the handover button, **Stop sharing**, and a log. Pressing `Ctrl+Alt+Q` or
   clicking the handover button hands control to the other machine or brings it
   back. With a **Screen layout** set, handover enters at the shared edge, so
   moving the pointer back across that edge returns control automatically —
   no extra click needed.
6. Open **☰ → Preferences** to override the detected keyboard/mouse, the
   RFCOMM channel (default 12; use another free channel if a channel is busy),
   this screen's resolution, **Edge resistance** (how deliberate an edge
   crossing has to be — see below), or the Wi-Fi link settings described
   below.
7. Role, placement, peer, device picks, edge resistance, channel, **Link
   mode**, **Wi-Fi peer**, **Wi-Fi port** and window geometry are saved with
   `QSettings` for next time.

### Bluetooth + Wi-Fi (Preferences)

Under **Preferences → Link mode**, choose:

- **Bluetooth only** — the default; uses RFCOMM only.
- **Bluetooth + Wi-Fi** — sends every input frame over both carriers at once
  for redundancy.
- **Wi-Fi only** — skips Bluetooth and uses TCP only.

For **Bluetooth + Wi-Fi** or **Wi-Fi only**:

- On the **Wait for peer** (server) side, leave **Wi-Fi peer** blank to listen
  on all interfaces, or enter a specific local bind address. This side also
  listens for Bluetooth when the mode includes it.
- On the **Connect to peer** (client) side, you can leave **Wi-Fi peer**
  blank when using **Bluetooth + Wi-Fi**: the server advertises its Wi-Fi
  address over the active Bluetooth link and the client attaches Wi-Fi
  automatically. Enter the server's Wi-Fi IP or hostname (for example
  `192.168.1.50`) only if you want to pin it or use **Wi-Fi only**. You can
  append `:PORT` there to override the port.
- **This machine's IPv4 address** is shown under the Wi-Fi fields in
  **Preferences**, and the server also logs the reachable address/port
  (`peer can use …`) when it starts.
- Keep **Wi-Fi port** at the default **24801** (or another free port), and use
  the **same Link mode and Wi-Fi port on both sides**.
- Allow inbound TCP **24801** (or your chosen port) through the server's
  firewall, and make sure both machines can reach each other on the LAN.

The client still needs the server's paired Bluetooth address when Bluetooth is
part of the mode. With **Wi-Fi only**, no Bluetooth pairing is needed.

While the other machine has control, both machines grab their local keyboard
and mouse so only one computer is driven. Because local input is grabbed, the
GUI button itself can't be clicked with the captured mouse — use `Ctrl+Alt+Q`
or (when a screen layout is set) move the pointer back across the shared edge
to return. With **Off** selected, `Ctrl+Alt+Q` is the return path.

The Bluetooth card shows Paired / Trusted / Connected state and offers a
**Reconnect Bluetooth** button. Peer scanning and Bluetooth status checks run
in the background so an unresponsive adapter doesn't freeze the window.

If one carrier drops mid-session while the other is still up, the session
continues over the remaining carrier; the session log reports the lost path.
If all carriers drop, the GUI automatically reconnects them: the status
switches to **Reconnecting…**, the client retries with a short backoff (up to
5 s), and the server keeps waiting for the peer. Both sides recreate their
virtual input devices and resume the session when the link is back. Keep both
apps open; **Stop sharing** cancels reconnecting and returns to the setup page.
Reconnect attempts are written to the session log. The **Link** pill shows the
active carriers (for example `Bluetooth + Wi-Fi`).

Closing the window or pressing **Stop sharing** closes the link and removes the
virtual input devices from the other machine.

### Tray, themes, autostart and layout extras

- **System tray:** btkvm lives in the tray while sharing. Closing the window
  hides it (the session keeps running); the tray menu and hamburger menu can
  Show, Start/Stop sharing, open Preferences or Quit. Minimizing also hides to
  the tray when enabled. On narrow windows the sidebar (Session, Link status,
  Quick tips) scrolls sideways instead of being cut off.
- **Hamburger menu (☰):** the header button has Show, Start/Stop, Preferences
  and Quit.
- **Preferences:** devices, channel, screen, edge
  resistance, link/Bluetooth + Wi-Fi settings, theme, tray behaviour and
  autostart.
- **Theme:** Dark and Light are available in Preferences → Appearance and
  apply immediately.
- **Start at login:** in Preferences → General, enable autostart to create
  `~/.config/autostart/btkvm.desktop`; btkvm then starts hidden in the tray.
  You can also pass `gui --hidden` manually.
- **Drag to rearrange:** on the setup page, drag either monitor in the
  two-computer diagram to choose Left/Right/Above/Below/Off instead of using
  only the buttons.
- **Active machine:** during a session the diagram highlights the machine
  whose screen the keyboard & mouse are currently driving (a glowing monitor
  with “ACTIVE”), and both GUIs agree. When you stop driving the other
  machine, control returns to this machine on both displays. The **Link
  status** card shows the same and has **Reconnect Bluetooth** and
  **Reconnect Wi-Fi** buttons for retrying either carrier manually.

For documentation/CI you can render the window without a display:

```bash
QT_QPA_PLATFORM=offscreen python3 -m btkvm gui --screenshot /tmp/btkvm.png
```

---

## Pairing (one-time)

Both machines need Bluetooth enabled and each machine must pair, trust and
connect to the other's Bluetooth adapter address. Names in angle brackets are
placeholders — use the addresses shown by `bluetoothctl list` / `bluetoothctl
devices`.

On the machine you will run `serve` on, make it discoverable and allow
pairing:

```bash
bluetoothctl power on
bluetoothctl discoverable on
# keep a no-PIN pairing agent open in another terminal during initial pairing:
bluetoothctl --agent NoInputNoOutput
```

On the other machine, scan and pair with the server's Bluetooth address:

```bash
bluetoothctl power on
bluetoothctl scan on
bluetoothctl pair <SERVER_BT_MAC>
bluetoothctl trust <SERVER_BT_MAC>
bluetoothctl connect <SERVER_BT_MAC>
bluetoothctl info <SERVER_BT_MAC> | grep -E 'Paired|Trusted|Connected'
```

Then pair/trust back in the other direction if your system requires it (both
sides should show `Paired: yes` and `Trusted: yes` for the peer). To check the
link at any time:

```bash
bluetoothctl info <PEER_BT_MAC> | grep -E 'Paired|Trusted|Connected'
```

If `Connected: no`, reconnect with `bluetoothctl connect <PEER_BT_MAC>` (or
use the GUI's **Reconnect Bluetooth** button).

---

## Running from the CLI

Start `serve` first, then `connect` from the other machine.

```bash
# Machine A (server / waiting side)
python3 -m btkvm serve

# Machine B (client) — use Machine A's Bluetooth adapter address
python3 -m btkvm connect <SERVER_BT_MAC>
```

Both print their screen size and the peer's. Until you hand over control, the
local machine keeps working normally and the link stays idle.

### Bluetooth + Wi-Fi redundant transport

Add Wi-Fi alongside Bluetooth with `serve --wifi-listen [HOST:]PORT` on the
waiting side and `connect --wifi HOST[:PORT]` on the client. The default Wi-Fi
port is **24801**; use the same mode and port on both machines and allow TCP
24801 (or the chosen port) through the server's firewall. The `serve` output
prints the reachable Wi-Fi address/port, so you can copy that IP into the
client's `--wifi` value.

```bash
# Machine A (server): Bluetooth RFCOMM channel 12 + Wi-Fi on all interfaces
python3 -m btkvm serve --wifi-listen 24801

# Machine B (client): Bluetooth to A's MAC + Wi-Fi to A's IP/host
python3 -m btkvm connect <SERVER_BT_MAC> --wifi <SERVER_WIFI_IP>

# Custom Wi-Fi bind address and port (e.g. 192.168.1.50)
python3 -m btkvm serve --wifi-listen 192.168.1.50:25000
python3 -m btkvm connect <SERVER_BT_MAC> --wifi 192.168.1.50:25000

# Wi-Fi only (no Bluetooth): server listens on 24801 on all interfaces by default
python3 -m btkvm serve --wifi-only
python3 -m btkvm connect --wifi-only --wifi <SERVER_WIFI_IP>
```

`--wifi-only` disables Bluetooth RFCOMM. A Wi-Fi-only `connect` requires
`--wifi HOST[:PORT]`; a Bluetooth-only `serve` needs no Wi-Fi flags. If one
carrier cannot connect, the session still starts on the other and the missing
carrier is retried in the background. When both connect, every input frame is
sent over both with sequence numbers, the first copy wins, and duplicate/stale
copies are dropped. A carrier lost during the session is reattached the same
way while the other carrier keeps working.

### Handing control over

- **Hotkey / handover button:** press **Ctrl+Alt+Q** (or click the handover
  button in the GUI) while you have control to hand it to the other machine,
  and again to take it back. When a screen edge is configured, a hotkey/button
  handover also enters at the shared edge, so moving the pointer back across
  that edge returns control automatically.
- **Screen edge:** start both with the edge facing the other machine:
  `--edge right` on the left-hand machine and `--edge left` on the right-hand
  machine (or `--edge bottom` / `--edge top` for vertical layouts). Push the
  pointer firmly past that edge to switch control; push back past the opposite
  edge of the remote screen to return.

### Edge resistance (avoid accidental switches)

Screen-edge switching is guarded so that brushing a scrollbar, dock, or window
button at the border does not grab the other machine. By default the pointer
must be pushed at least **60 raw pointer counts** past the edge **and** stay
there for **140 ms**. Backing inside the screen or reducing the push cancels a
pending switch; continuing to press against the edge builds pressure.

In the GUI, choose **Preferences → Screen & edge**:

| Preset | Push | Hold | Feel |
|---|---|---|---|
| **Light touch** | 30 counts | 80 ms | quick, still rejects tiny nicks |
| **Balanced** (default) | 60 counts | 140 ms | everyday use |
| **Firm push** | 110 counts | 240 ms | fewest accidents near borders |
| **Instant** | 0 | 0 | old immediate switching |

The CLI exposes the same knobs directly:

```bash
# firmer than default: 100 counts and 220 ms
python3 -m btkvm serve --edge right --edge-push 100 --edge-delay-ms 220
python3 -m btkvm connect <SERVER_BT_MAC> --edge left --edge-push 100 --edge-delay-ms 220
```

Set either `--edge-push 0` or `--edge-delay-ms 0` to disable that check, or set
both to `0` for instant switching. The handover button / `Ctrl+Alt+Q` works at
any time regardless of edge resistance.

The GUI's **Screen layout** choice maps to the CLI edge as follows:

| This screen is… | GUI choice | CLI edge |
|---|---|---|
| Left of the other screen | Left | `--edge right` |
| Right of the other screen | Right | `--edge left` |
| Above the other screen | Above | `--edge bottom` |
| Below the other screen | Below | `--edge top` |
| Anywhere (hotkey only) | Off | no `--edge` |

When a machine has control, its physical keyboard/mouse are grabbed (local
input is suppressed) and the other machine injects events through its virtual
keyboard/mouse. Keys still held down are released when control changes, and
the virtual devices disappear when either side exits.

### Useful options

```
--edge {left,right,top,bottom}   local edge that hands control over (default: hotkey only)
--edge-delay-ms MS              hold time past the edge before switching (default: 140; 0 disables)
--edge-push N                   pointer pressure past the edge before switching (default: 60; 0 disables)
--screen WxH                    local screen size (default: auto-detect)
--keyboard PATH                 physical keyboard evdev path
--mouse PATH                    physical mouse/pointer evdev path
--channel N                     RFCOMM channel (default: 12; try another free channel if busy)
--wifi-listen [HOST:]PORT       serve: also listen for Wi-Fi TCP (default port 24801, all interfaces)
--wifi HOST[:PORT]              connect: also connect over Wi-Fi TCP (default port 24801)
--wifi-only                     use Wi-Fi only, no Bluetooth RFCOMM (connect still needs --wifi)
--tcp HOST:PORT                 single-path TCP instead of the Bluetooth/Wi-Fi link (loopback testing only)
-q / --quiet                    only print state changes
```

`python3 -m btkvm list` shows all devices and how they were classified
(keyboard / mouse / other). If auto-detection picks the wrong one (e.g. a
touchpad instead of a mouse), pass `--keyboard /dev/input/eventX --mouse
/dev/input/eventY`.

### Example (left machine on the other's right, side by side)

Give each machine the edge that faces the other machine:

```bash
# left machine: start the listener
python3 -m btkvm serve --screen 1920x1080 --edge right

# right machine: connect to the left machine; moving off its left edge hands control over
python3 -m btkvm connect <LEFT_MACHINE_BT_MAC> --screen 2560x1440 --edge left
```

In the GUI, the equivalent setup is **Left** on the left-hand machine and
**Right** on the right-hand machine. Resolutions above are examples; omit
`--screen` to auto-detect, or set them in the GUI's **Preferences**.

---

## Security

There is still **no app-layer encryption or authentication**. Bluetooth traffic
relies on BlueZ pairing/trust and the Bluetooth link's own encryption. The
Wi-Fi TCP carrier is plain, unauthenticated TCP: only enable **Bluetooth +
Wi-Fi** or **Wi-Fi only** on a trusted LAN or a firewalled network, and restrict
the port (default **24801**) to the peer machine where possible. Do not expose
the Wi-Fi port to untrusted networks. The `--tcp` testing option is likewise
unauthenticated and intended for loopback/trusted testing only.

---

## Testing without Bluetooth (TCP)

`--tcp` remains the single-path loopback test option (separate from the
redundant `--wifi` / `--wifi-only` link):

```bash
# terminal 1
python3 -m btkvm serve --tcp 127.0.0.1:24801 --screen 1920x1080

# terminal 2
python3 -m btkvm connect --tcp 127.0.0.1:24801 --screen 1360x768
```

Unit tests (including redundant-transport tests in `tests/test_transport.py`
and multi-carrier link tests in `tests/test_link.py`):

```bash
python3 -m unittest discover -s tests -v
```

The GUI and RFCOMM path can also be exercised headlessly with dummy
evdev/uinput devices; the offscreen GUI harness covers connecting, hotkey and
button handover, key/button/relative-mouse relay, edge crossing, Stop, and
cleanup of virtual devices.

---

## Optional: Deskflow over Bluetooth PAN (`scripts/pan-test.sh`)

This was the original trial path: bring up a BNEP/PAN link and let stock
Deskflow talk over it. It requires Bluetooth PAN support in the adapter
firmware and `bt-network` from `bluez-tools`.

```bash
# server side
sudo ./scripts/pan-test.sh server
# client side (server BT MAC is printed by the server command)
sudo ./scripts/pan-test.sh client <SERVER_BT_MAC>
./scripts/pan-test.sh status
sudo ./scripts/pan-test.sh down
```

Some adapters/firmware report `Network service is not supported by this
device`; in that case use the RFCOMM tool above instead. On hardware that
supports PAN, the script creates `bnep0` (`10.55.0.2` talking to `10.55.0.1`);
point Deskflow's client at `10.55.0.1` while Deskflow's server listens on TCP
24800.

---

## Latency expectations

Bluetooth Classic RFCOMM + evdev/uinput is roughly **3–15 ms** of transport and
injection latency (plus 4 ms pointer coalescing in this tool). A healthy 5 GHz
Wi-Fi link is often **1–5 ms**, so Bluetooth is not automatically faster — but
it does not depend on Wi-Fi airtime, roaming, or router load, and tends to be
more consistent when Wi-Fi is congested. Mouse pointer smoothness over RFCOMM
is limited mostly by the 4 ms flush interval and headset/audio contention on
the same radio, not by throughput. Typical RFCOMM round-trip times shown by
the GUI are around 10–20 ms. With **Bluetooth + Wi-Fi** enabled, the first
arriving copy of each frame is used, so latency tracks the faster healthy
carrier while the other provides redundancy.

---

## Troubleshooting

**GUI shows `ModuleNotFoundError: No module named 'PySide6'`**
Install the Qt bindings (e.g. `sudo dnf install python3-pyside6` or
`pip install PySide6`).

**App-menu entry or `btkvm-gui` missing after running the installer**
Run `./scripts/install-gui.sh` as your normal user (not with `sudo`), make sure
`~/.local/bin` is on your `PATH`, then run `kbuildsycoca6` or log out/in.

**GUI shows `Bluetooth · <peer> not connected`**
Use **Reconnect Bluetooth**, or from a terminal:
`bluetoothctl connect <PEER_BT_MAC>`. The session can only start once BlueZ
shows the peer as paired, trusted and connected.

**GUI error: `That RFCOMM channel is already in use`**
Another RFCOMM service (or a stale btkvm instance) is already bound to that
channel. Open **Preferences** and pick another channel (e.g. 14), and
use the same channel on both machines. Some BlueZ profiles and adapters occupy
specific channels, so prefer 12, 14 or 15.

**GUI error: `Cannot bind the RFCOMM channel (permission denied)`**
Binding RFCOMM needs `CAP_NET_ADMIN` on some kernels. Run the server in a
terminal instead: `sudo python3 -m btkvm serve …`, or grant the capability,
and connect from the other machine's GUI/CLI.

**GUI/CLI error: `Could not connect on RFCOMM channel N` / `connect failed`**
Start `Wait for peer` (or `btkvm serve`) on the other machine *first*, use the
same channel on both sides, and check `bluetoothctl info <PEER_BT_MAC>` shows
`Paired`, `Trusted` and `Connected: yes`. Waiting for the RFCOMM page to time
out and retrying once usually recovers from a transient adapter error.

**Wi-Fi carrier cannot connect / `Could not reach the other computer` / timeout**
Start **Wait for peer** (`serve`) on the other machine first. Use the same
**Link mode** and **Wi-Fi port** on both sides. On the client, **Wi-Fi peer** /
`--wifi` must be the server's Wi-Fi IP or hostname (for example
`192.168.1.50`), not `127.0.0.1` unless both apps run on the same machine. On
the server, leave **Wi-Fi peer** blank (or pass just a port to
`--wifi-listen`, e.g. `--wifi-listen 24801`, or bind to `0.0.0.0`) to listen
on all interfaces. Allow inbound TCP 24801 (or your chosen
port) on the server firewall and check that the LAN/router does not block
client-to-server traffic.

**Only one carrier is working (link shows Bluetooth or Wi-Fi alone)**
The session is designed to continue on whichever carrier is healthy and keeps
retrying the missing one in the background. Check the session log for the
lost/failed path. Verify both sides use the same mode and Wi-Fi port, the server
is listening on the expected address/port, TCP 24801 is allowed by the
firewall, and Bluetooth shows paired/trusted/connected. Fix the failing side's
host/port/firewall or Bluetooth pairing; the working path alone explains why
the session still runs. If the second carrier cannot be reattached, both
carriers are only retried from scratch once the last one drops.

**Wi-Fi port busy (`Address already in use`) or cannot bind**
Another btkvm instance (or another service) is already using TCP 24801. Stop
the stale instance, or pick a different free port in **Preferences →
Wi-Fi port** / `--wifi-listen` on the server and pass the same port on the
client (`--wifi HOST:PORT`). Ports below 1024 need root/CAP_NET_BIND_SERVICE;
prefer 24801 or another high port.

**GUI is connected but no keyboard/mouse arrives on the remote machine**
Open **Preferences** and choose the correct physical keyboard and mouse
explicitly (see `python3 -m btkvm list`). Also make sure the session is in the
state that should receive input: the sender's status should say it is
controlling the other machine (click the handover button or press
`Ctrl+Alt+Q` to give it control).

**Pointer switches screens accidentally near an edge**
Raise **Preferences → Screen & edge** to **Firm push** (or pass a
larger `--edge-push` / `--edge-delay-ms` on both machines). Default switching
requires a 60-count push past the edge held for 140 ms, so a brief brush
against a scrollbar or dock should not switch. Make sure the Screen layout /
`--edge` faces the other machine (see above).

**Pointer crosses the wrong edge (or never crosses)**
In the GUI, the **Screen layout** choice describes where **this** screen is
relative to the peer: if the right-hand machine is on the right, choose
**Right** on it and **Left** on the left-hand machine. In the CLI use the table
above (`--edge left` on the right-hand machine, `--edge right` on the
left-hand one). If crossing feels too hard, lower **Edge resistance** (or
`--edge-push` / `--edge-delay-ms`); **Instant** restores immediate switching.

**`connect failed: [Errno 16] Device or resource busy`**
That RFCOMM channel is already bound locally. Use `--channel 14` (or another
free channel) on both sides.

**Mouse pointer doesn't appear or move on the receiving machine**
Check the virtual mouse classification while a session is running:

```bash
ev=$(for f in /sys/class/input/event*/device/name; do
  [ "$(cat "$f" 2>/dev/null)" = "btkvm virtual mouse" ] &&
    echo /dev/input/$(basename "$(dirname "$(dirname "$f")")")
done | head -1)
udevadm info "$ev" | grep ID_INPUT
libinput list-devices | grep -A6 "btkvm virtual mouse"
```

It must say `ID_INPUT_MOUSE=1` and `Capabilities: pointer`. If it only says
`ID_INPUT_JOYSTICK=1`, the mouse advertised gamepad/joystick buttons; current
`VirtualInput` only advertises `BTN_MOUSE`..`BTN_TASK`, so make sure both ends
are running this version and restart the session so the uinput device is
recreated. An old still-running `serve` keeps its old tagged device alive
until restarted.

**`connect failed: [Errno 103] Software caused connection abort` or timeout**
The adapter isn't answering pages, or the two machines aren't actually
connected. Check `bluetoothctl info <PEER_BT_MAC>` shows `Connected: yes`. If
one side is stale, disconnect/reconnect, or restart BlueZ on both sides:

```bash
sudo systemctl restart bluetooth
sleep 2
rfkill unblock bluetooth
bluetoothctl power on
bluetoothctl connect <PEER_BT_MAC>
```

**CSR clone dongle keeps resetting (`br-connection-page-timeout`, `hci0: CSR:
Local version failed`, USB reset loop)**
Check with:

```bash
sudo journalctl -k --since "1 min ago" | grep -iE 'hci0|usb|CSR'
```

The kernel detects `Unbranded CSR clone` and applies workarounds. If it loops
on `command 0x1001 tx timeout` / `CSR: Local version failed` / `Resetting usb
device`, the dongle is wedged or underpowered: unplug/replug it (or move it off
a hub), wait for `CSR: after forbid` in the journal, then
`bluetoothctl power on` and reconnect. It helps to stop active connection
attempts and let the resets stop before retrying. If it remains unstable, use
a genuine adapter (or a built-in one).

**PAN test fails with `Network service is not supported by this device`**
The adapter/firmware doesn't expose BNEP/PAN. Use the RFCOMM tool instead; it
doesn't depend on SDP/PAN.

**`bind RFCOMM channel needs root or CAP_NET_ADMIN`**
Run `serve` with `sudo`, or start `serve` on the machine where you can use
`sudo` and `connect` from the other.

**`python3-evdev is required`**
Install the evdev bindings (e.g. `sudo dnf install python3-evdev` or
`pip install evdev`).

**`could not find a keyboard/mouse device` or `list` shows unreadable**
Install the udev rule (or run as root), and check `python3 -m btkvm list`.
Pass `--keyboard`/`--mouse` explicitly if needed, or pick them in the GUI's
**Preferences**.

**Screen size wrong / `could not detect screen size`**
Pass `--screen WxH` (or set **This screen** in the GUI's **Advanced
settings**). Detection supports KDE (`kscreen-doctor`), wlroots
(`wlr-randr`), Hyprland, Sway, and X11/XWayland (`xrandr`); other Wayland
compositors can use the manual override or set `BTKVM_SCREEN=WxH`.

**Pointer floats off-screen or edge doesn't switch**
Check `--edge` (or the GUI's **Screen layout**) matches the physical layout,
and that both sides reported the right screen sizes in their startup lines.
The edge tracker uses the configured sizes; a wrong size makes the remote
cursor hit the wrong boundary.

**Keys stuck after switching**
The node releases forwarded keys on handover; if a session is killed with
`SIGKILL`, injected keys may stay logically pressed until you tap them or
restart the session. Use Ctrl+C / close the process normally (or use the
GUI's **Stop sharing** button).

---

## Layout

```
btkvm/
  proto.py        length-prefixed frame protocol (HELLO, ACQUIRE, KEY, ...)
  transport.py    RFCOMM and TCP framing transports + redundant multi-path transport
  link.py         opens Bluetooth and/or Wi-Fi carriers and combines them into one link
  edge.py         EdgeTracker / RemoteCursor edge handover math
  node.py         symmetric node state machine, hotkey, pointer coalescing
  session.py      shared handshake / info helpers used by CLI and GUI
  input_linux.py  evdev device picking, grab, uinput injection
  screen.py       best-effort screen size detection
  cli.py          `btkvm list | gui | serve | connect`
  gui.py          PySide6 desktop app (dark dashboard UI)
assets/
  btkvm.svg       app icon
docs/
  gui-setup.png   GUI screenshot: setup page
  gui-session.png GUI screenshot: active session
scripts/
  60-btkvm.rules  udev rule for /dev/input/event* and /dev/uinput
  btkvm-gui       run the GUI from a source checkout
  install-gui.sh  per-user launcher, icon and .desktop entry
  pan-test.sh     optional Bluetooth PAN trial script for Deskflow
tests/
  test_proto.py, test_transport.py, test_link.py, test_edge.py, test_input.py, test_node.py, test_session.py
```
