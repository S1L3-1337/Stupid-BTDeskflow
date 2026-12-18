"""Command line: `btkvm list | gui | serve | connect`."""
from __future__ import annotations

import argparse
import sys
import threading

from . import __version__, proto, transport
from .edge import DEFAULT_EDGE_DELAY_MS, DEFAULT_EDGE_PUSH
from .link import (DEFAULT_WIFI_PORT, LinkConfig, LinkError, LinkManager,
                   parse_wifi_address)
from .screen import detect_screen, parse_size
from .session import handshake, make_info


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="btkvm",
        description="Share a keyboard and mouse between Linux machines over "
                    "Bluetooth RFCOMM and/or Wi-Fi TCP (evdev/uinput, Wayland).",
    )
    p.add_argument("-V", "--version", action="version", version=f"btkvm {__version__}")
    sub = p.add_subparsers(dest="cmd", required=True)

    sub.add_parser("list", help="list input devices and how they were classified")

    gp = sub.add_parser("gui", help="open the desktop GUI")
    gp.add_argument("--screenshot", metavar="PATH",
                    help="render the window to PATH and exit (testing)")
    gp.add_argument("--hidden", action="store_true",
                    help="start hidden in the system tray (used by autostart)")

    def add_common(sp: argparse.ArgumentParser) -> None:
        sp.add_argument("--channel", type=int, default=12,
                        choices=range(1, 31), metavar="1-30",
                        help="RFCOMM channel 1-30 (default: 12)")
        sp.add_argument("--edge", choices=("left", "right", "top", "bottom"),
                        help="local screen edge that hands control to the other "
                             "machine (default: hotkey only)")
        sp.add_argument("--edge-delay-ms", type=int,
                        default=DEFAULT_EDGE_DELAY_MS, metavar="MS",
                        help="hold time past the edge before switching "
                             f"(default: {DEFAULT_EDGE_DELAY_MS}; 0 disables)")
        sp.add_argument("--edge-push", type=int,
                        default=DEFAULT_EDGE_PUSH, metavar="N",
                        help="pointer pressure past the edge before switching "
                             f"(default: {DEFAULT_EDGE_PUSH}; 0 disables)")
        sp.add_argument("--screen", metavar="WxH",
                        help="local screen size (auto-detected if omitted)")
        sp.add_argument("--keyboard", metavar="PATH",
                        help="evdev keyboard path (auto-detected if omitted)")
        sp.add_argument("--mouse", metavar="PATH",
                        help="evdev mouse path (auto-detected if omitted)")
        sp.add_argument("--tcp", metavar="HOST:PORT",
                        help="use TCP instead of RFCOMM (testing only), "
                             "e.g. 127.0.0.1:24801")
        sp.add_argument("-q", "--quiet", action="store_true",
                        help="only print state changes")

    sp = sub.add_parser("serve", help="wait for the other machine (start this one first)")
    add_common(sp)
    sp.add_argument("--wifi-listen", metavar="[HOST:]PORT",
                    help="also listen for Wi-Fi TCP carriers "
                         f"(default port {DEFAULT_WIFI_PORT})")
    sp.add_argument("--wifi-only", action="store_true",
                    help="use Wi-Fi only (no Bluetooth RFCOMM)")

    cp = sub.add_parser("connect", help="connect to the machine running `serve`")
    cp.add_argument("peer", nargs="?",
                    help="Bluetooth MAC of the server machine (not needed with "
                         "--tcp or --wifi-only)")
    add_common(cp)
    cp.add_argument("--wifi", metavar="HOST[:PORT]",
                    help="also connect over Wi-Fi TCP (default port "
                         f"{DEFAULT_WIFI_PORT})")
    cp.add_argument("--wifi-only", action="store_true",
                    help="use Wi-Fi only (no Bluetooth RFCOMM)")
    return p


def _info(screen: tuple[int, int], edge: str | None) -> dict:
    return make_info(screen, edge)


def cmd_list() -> int:
    try:
        from .input_linux import list_devices
    except ImportError:
        print("btkvm: python3-evdev is required: sudo dnf install python3-evdev",
              file=sys.stderr)
        return 2
    rows = list(list_devices())
    if not rows:
        print("no input devices found (check permissions on /dev/input/event*)")
        return 0
    print(f"{'PATH':22} {'KIND':10} NAME")
    for path, name, kind in rows:
        print(f"{path:22} {kind:10} {name}")
    print("\nPass --keyboard PATH / --mouse PATH to `serve`/`connect` if the pick is wrong.")
    return 0


def _prepare(args):
    screen = parse_size(args.screen) if args.screen else detect_screen()
    if not screen:
        print("btkvm: could not detect screen size; assuming 1920x1080 "
              "(pass --screen WxH to fix)", file=sys.stderr)
        screen = (1920, 1080)
    try:
        from .input_linux import InputSetupError, pick_devices
        kbd, mouse = pick_devices(args.keyboard, args.mouse)
    except ImportError:
        print("btkvm: python3-evdev is required: sudo dnf install python3-evdev",
              file=sys.stderr)
        sys.exit(2)
    except InputSetupError as ex:
        print(f"btkvm: {ex}", file=sys.stderr)
        sys.exit(2)
    return screen, kbd, mouse


def _split_hostport(s: str) -> tuple[str, int]:
    host, _, port = s.rpartition(":")
    if not host or not port.isdigit():
        raise SystemExit(f"bad --tcp address {s!r}, want HOST:PORT")
    return host, int(port)


def _handshake(t: transport.Transport, info: dict, is_server: bool) -> dict:
    return handshake(t, info, is_server)


def _run_node(sock, info: dict, *, is_server: bool, args, kbd: str, mouse: str) -> int:
    t = transport.Transport(sock)
    try:
        peer = _handshake(t, info, is_server)
    except (proto.ProtocolError, transport.TransportClosed, OSError) as ex:
        print(f"btkvm: handshake failed: {ex}", file=sys.stderr)
        t.close()
        return 1
    if not args.quiet:
        print(f"btkvm: connected to {peer.get('name', 'peer')} "
              f"({peer['w']}x{peer['h']})", flush=True)

    from .input_linux import InputSetupError, LocalInput, VirtualInput
    try:
        virtual = VirtualInput()
    except Exception as ex:
        print(f"btkvm: cannot create uinput device: {ex}\n"
              "       /dev/uinput must be writable by this user (see README)",
              file=sys.stderr)
        t.close()
        return 1
    try:
        local = LocalInput(kbd, mouse)
    except InputSetupError as ex:
        print(f"btkvm: {ex}", file=sys.stderr)
        virtual.close()
        t.close()
        return 1

    from .node import Node
    node = Node(
        t, info, peer, virtual, local, edge=args.edge,
        edge_delay_ms=args.edge_delay_ms, edge_push=args.edge_push,
        quiet=args.quiet,
    )
    try:
        node.run()
    except KeyboardInterrupt:
        pass
    finally:
        node.close()
    return 0


def _parse_wifi_host(value: str,
                     default_port: int = DEFAULT_WIFI_PORT) -> tuple[str, int]:
    return parse_wifi_address(value, default_port)


def _print_link_error(ex: Exception) -> int:
    print(f"btkvm: {ex}", file=sys.stderr)
    return 1


def _run_link(args, info: dict, screen: tuple[int, int],
              kbd: str, mouse: str) -> int:
    if args.wifi_only:
        use_bt, use_wifi = False, True
        if args.role == "connect" and not getattr(args, "wifi", ""):
            print("btkvm: --wifi-only needs --wifi HOST[:PORT]", file=sys.stderr)
            return 2
    else:
        use_bt = True
        use_wifi = bool(getattr(args, "wifi", "")) or bool(
            getattr(args, "wifi_listen", ""))
    wifi_host = getattr(args, "wifi", "") or getattr(args, "wifi_listen", "")
    try:
        wifi_host, wifi_port = _parse_wifi_host(wifi_host)
    except ValueError as ex:
        print(f"btkvm: bad Wi-Fi address: {ex}", file=sys.stderr)
        return 2
    link_cfg = LinkConfig(
        role=args.role,
        bt_mac=getattr(args, "peer", "") or "",
        bt_channel=args.channel,
        use_bt=use_bt,
        use_wifi=use_wifi,
        wifi_host=wifi_host,
        wifi_port=wifi_port,
    )
    if args.role == "connect" and use_wifi and not wifi_host:
        print("btkvm: --wifi needs HOST[:PORT]", file=sys.stderr)
        return 2
    if args.role == "connect" and use_bt and not args.peer:
        print("btkvm: peer Bluetooth MAC is required (or use --wifi-only)",
              file=sys.stderr)
        return 2

    cancel = threading.Event()
    manager = LinkManager(
        link_cfg, info, cancel,
        on_log=lambda msg: None if args.quiet else print(
            f"btkvm: {msg}", flush=True),
    )
    try:
        if args.role == "serve":
            print("btkvm: waiting for peer ... (Ctrl+C to quit)", flush=True)
        else:
            print(f"btkvm: connecting to {args.peer or wifi_host} ...", flush=True)
        trans, peer, labels = manager.open()
    except KeyboardInterrupt:
        cancel.set()
        manager.close()
        return 130
    except Exception as ex:
        manager.close()
        return _print_link_error(ex)
    try:
        if not args.quiet:
            print(f"btkvm: connected to {peer.get('name', 'peer')} "
                  f"({peer['w']}x{peer['h']}) via {' + '.join(labels)}",
                  flush=True)

        from .input_linux import InputSetupError, LocalInput, VirtualInput
        from .node import Node
        try:
            virtual = VirtualInput()
        except Exception as ex:
            print(f"btkvm: cannot create uinput device: {ex}\n"
                  "       /dev/uinput must be writable by this user (see README)",
                  file=sys.stderr)
            trans.close()
            return 1
        try:
            local = LocalInput(kbd, mouse)
        except InputSetupError as ex:
            print(f"btkvm: {ex}", file=sys.stderr)
            virtual.close()
            trans.close()
            return 1
        node = Node(
            trans, info, peer, virtual, local, edge=args.edge,
            edge_delay_ms=args.edge_delay_ms, edge_push=args.edge_push,
            quiet=args.quiet,
        )
        try:
            node.run()
        except KeyboardInterrupt:
            pass
        finally:
            node.close()
        return 0
    finally:
        manager.close()


def cmd_serve(args) -> int:
    screen, kbd, mouse = _prepare(args)
    info = _info(screen, args.edge)
    if args.tcp:
        if args.wifi_only or getattr(args, "wifi_listen", None):
            print("btkvm: --tcp is single-path; do not combine it with "
                  "--wifi-listen or --wifi-only", file=sys.stderr)
            return 2
        try:
            host, port = _split_hostport(args.tcp)
            srv = transport.listen_tcp(host, port)
            where = f"TCP {host}:{port}"
        except Exception as ex:
            print(f"btkvm: cannot listen: {ex}", file=sys.stderr)
            return 1
        print(f"btkvm: waiting for peer on {where} ... (Ctrl+C to quit)", flush=True)
        try:
            conn, _addr = srv.accept()
        except KeyboardInterrupt:
            srv.close()
            return 130
        srv.close()
        return _run_node(conn, info, is_server=True, args=args, kbd=kbd, mouse=mouse)
    args.role = "serve"
    return _run_link(args, info, screen, kbd, mouse)


def cmd_connect(args) -> int:
    screen, kbd, mouse = _prepare(args)
    info = _info(screen, args.edge)
    if args.tcp:
        if args.wifi_only or getattr(args, "wifi", None):
            print("btkvm: --tcp is single-path; do not combine it with "
                  "--wifi or --wifi-only", file=sys.stderr)
            return 2
        try:
            host, port = _split_hostport(args.tcp)
            sock = transport.connect_tcp(host, port)
        except OSError as ex:
            print(f"btkvm: connect failed: {ex}", file=sys.stderr)
            return 1
        return _run_node(sock, info, is_server=False, args=args, kbd=kbd, mouse=mouse)
    args.role = "connect"
    return _run_link(args, info, screen, kbd, mouse)


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.cmd == "list":
        return cmd_list()
    if args.cmd == "gui":
        from . import gui
        gui_argv = ["btkvm-gui"]
        if args.screenshot:
            gui_argv += ["--screenshot", args.screenshot]
        if getattr(args, "hidden", False):
            gui_argv += ["--hidden"]
        return gui.main(gui_argv)
    if args.cmd == "serve":
        return cmd_serve(args)
    if args.cmd == "connect":
        return cmd_connect(args)
    return 2
