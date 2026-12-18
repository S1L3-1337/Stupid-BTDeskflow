import socket
import threading
import time
import unittest
from unittest import mock

from btkvm import cli, link, proto, session, transport


def _free_port():
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]
    finally:
        sock.close()


def _expected_frame(frame):
    return proto.FrameParser().feed(frame)[0]


def _close_link(rt):
    """Close a RedundantTransport and ensure its sockets are released."""
    if rt is None:
        return
    try:
        rt.close()
    except Exception:
        pass
    for path in getattr(rt, "_paths", ()):
        try:
            path.transport.sock.close()
        except Exception:
            pass


class TestParseWifiHost(unittest.TestCase):
    def test_empty_returns_default_port(self):
        self.assertEqual(cli._parse_wifi_host(""), ("", 24801))
        self.assertEqual(cli._parse_wifi_host("   "), ("", 24801))
        self.assertEqual(cli._parse_wifi_host("", default_port=1234),
                         ("", 1234))

    def test_port_only_uses_loopback_any_host(self):
        self.assertEqual(cli._parse_wifi_host("24801"), ("", 24801))
        self.assertEqual(cli._parse_wifi_host("25000"), ("", 25000))

    def test_host_without_port_uses_default(self):
        self.assertEqual(cli._parse_wifi_host("192.168.1.5"),
                         ("192.168.1.5", 24801))
        self.assertEqual(
            cli._parse_wifi_host("192.168.1.5", default_port=25000),
            ("192.168.1.5", 25000),
        )

    def test_host_and_port(self):
        self.assertEqual(cli._parse_wifi_host("192.168.1.5:25000"),
                         ("192.168.1.5", 25000))

    def test_bracketed_ipv6(self):
        self.assertEqual(cli._parse_wifi_host("[fe80::1]:24801"),
                         ("fe80::1", 24801))
        self.assertEqual(cli._parse_wifi_host("[fe80::1]"),
                         ("fe80::1", 24801))
        self.assertEqual(
            cli._parse_wifi_host("[fe80::1]", default_port=25000),
            ("fe80::1", 25000),
        )
        self.assertEqual(cli._parse_wifi_host("[fe80::1]:25000"),
                         ("fe80::1", 25000))

    def test_strips_surrounding_whitespace(self):
        self.assertEqual(cli._parse_wifi_host(" 192.168.1.5:25000 "),
                         ("192.168.1.5", 25000))
        self.assertEqual(cli._parse_wifi_host(" 24801 "), ("", 24801))

    def test_invalid_inputs_raise_value_error(self):
        for bad in ("[fe80::1", "[fe80::1]:abc", "[fe80::1]:",
                    "[fe80::1]junk", "fe80::1", "host:abc", "host:0",
                    "host:99999", "99999", "0"):
            with self.subTest(bad):
                with self.assertRaises(ValueError):
                    cli._parse_wifi_host(bad)


class TestLinkManager(unittest.TestCase):
    def _open_pair(self, server_cfg, client_cfg, timeout=8.0):
        cancel_server = threading.Event()
        cancel_client = threading.Event()
        server_mgr = link.LinkManager(
            server_cfg, session.make_info((1920, 1080), "right"),
            cancel_server)
        client_mgr = link.LinkManager(
            client_cfg, session.make_info((1280, 720), "left"),
            cancel_client)

        server_result = {}
        client_result = {}

        def run_server():
            try:
                server_result["value"] = server_mgr.open()
            except BaseException as ex:
                server_result["error"] = ex

        def run_client():
            try:
                client_result["value"] = client_mgr.open()
            except BaseException as ex:
                client_result["error"] = ex

        server_thread = threading.Thread(
            target=run_server, daemon=True, name="test-link-server")
        client_thread = threading.Thread(
            target=run_client, daemon=True, name="test-link-client")

        def cleanup():
            cancel_server.set()
            cancel_client.set()
            for result in (server_result, client_result):
                value = result.get("value")
                if value is not None:
                    _close_link(value[0])
            server_mgr.close()
            client_mgr.close()
            server_thread.join(timeout=1.0)
            client_thread.join(timeout=1.0)

        self.addCleanup(cleanup)

        expected_listeners = len(server_mgr.path_labels)
        server_thread.start()
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            with server_mgr._lock:
                ready = len(server_mgr.listeners) >= expected_listeners
            if ready or not server_thread.is_alive():
                break
            time.sleep(0.01)

        client_thread.start()
        server_thread.join(timeout=max(0.0, deadline - time.monotonic()))
        client_thread.join(timeout=max(0.0, deadline - time.monotonic()))
        if server_thread.is_alive() or client_thread.is_alive():
            cleanup()
            self.fail(
                "LinkManager.open did not finish in time: "
                f"server_alive={server_thread.is_alive()}, "
                f"client_alive={client_thread.is_alive()}")
        if "error" in server_result:
            raise server_result["error"]
        if "error" in client_result:
            raise client_result["error"]
        return (server_result["value"], client_result["value"],
                server_mgr, client_mgr)

    def test_wifi_only_end_to_end_loopback(self):
        port = _free_port()
        server_cfg = link.LinkConfig(
            role="serve", use_bt=False, use_wifi=True,
            wifi_host="127.0.0.1", wifi_port=port)
        client_cfg = link.LinkConfig(
            role="connect", use_bt=False, use_wifi=True,
            wifi_host="127.0.0.1", wifi_port=port)

        (server_link, server_peer, server_labels), \
            (client_link, client_peer, client_labels), \
            _, _ = self._open_pair(server_cfg, client_cfg)

        self.assertEqual(server_labels, ["Wi-Fi"])
        self.assertEqual(client_labels, ["Wi-Fi"])
        self.assertEqual(server_link.live_labels(), ["Wi-Fi"])
        self.assertEqual(client_link.live_labels(), ["Wi-Fi"])

        self.assertEqual(server_peer["magic"], proto.MAGIC)
        self.assertEqual(
            (server_peer["w"], server_peer["h"], server_peer["edge"]),
            (1280, 720, "left"))
        self.assertEqual(server_peer["paths"], ["Wi-Fi"])

        self.assertEqual(client_peer["magic"], proto.MAGIC)
        self.assertEqual(
            (client_peer["w"], client_peer["h"], client_peer["edge"]),
            (1920, 1080, "right"))
        self.assertEqual(client_peer["paths"], ["Wi-Fi"])

        raw = proto.key(30, 1)
        client_link.send_frame(raw)
        self.assertEqual(
            server_link.recv_frame(timeout=2.0), _expected_frame(raw))
        self.assertIsNone(server_link.recv_frame(timeout=0.2))

        # The link works in the other direction too.
        reply = proto.key(31, 0)
        server_link.send_frame(reply)
        self.assertEqual(
            client_link.recv_frame(timeout=2.0), _expected_frame(reply))

        _close_link(server_link)
        _close_link(client_link)


    def test_lost_carrier_is_reattached_automatically(self):
        wifi_port = _free_port()
        bt_port = {}

        def fake_listen_rfcomm(channel=12):
            srv = transport.listen_tcp("127.0.0.1", 0)
            bt_port["port"] = srv.getsockname()[1]
            return srv

        def fake_connect_rfcomm(mac, channel=12, timeout=20.0, cancel=None):
            port = bt_port.get("port")
            if port is None:
                raise OSError("Bluetooth test listener is not ready")
            return transport.connect_tcp(
                "127.0.0.1", port, timeout=timeout, cancel=cancel)

        server_cfg = link.LinkConfig(
            role="serve", use_bt=True, use_wifi=True,
            wifi_host="127.0.0.1", wifi_port=wifi_port)
        client_cfg = link.LinkConfig(
            role="connect", use_bt=True, use_wifi=True,
            bt_mac="00:11:22:33:44:55", wifi_host="127.0.0.1",
            wifi_port=wifi_port)

        with mock.patch.object(
                transport, "listen_rfcomm", side_effect=fake_listen_rfcomm), \
                mock.patch.object(
                    transport, "connect_rfcomm",
                    side_effect=fake_connect_rfcomm):
            (server_link, _, server_labels), \
                (client_link, _, client_labels), \
                _, _ = self._open_pair(server_cfg, client_cfg)
            self.assertEqual(server_labels, ["Bluetooth", "Wi-Fi"])
            self.assertEqual(client_labels, ["Bluetooth", "Wi-Fi"])

            for path in client_link._paths:
                if path.label == "Wi-Fi":
                    path.transport.close()

            deadline = time.monotonic() + 10.0
            while time.monotonic() < deadline:
                if (server_link.live_labels() == ["Bluetooth", "Wi-Fi"]
                        and client_link.live_labels()
                        == ["Bluetooth", "Wi-Fi"]):
                    break
                time.sleep(0.1)
            self.assertEqual(server_link.live_labels(),
                             ["Bluetooth", "Wi-Fi"])
            self.assertEqual(client_link.live_labels(),
                             ["Bluetooth", "Wi-Fi"])

            frame = proto.key(30, 1)
            client_link.send_frame(frame)
            self.assertEqual(
                server_link.recv_frame(timeout=2.0), _expected_frame(frame))
            _close_link(server_link)
            _close_link(client_link)


    def test_missing_wifi_target_is_discovered_from_peer(self):
        wifi_port = _free_port()
        bt_port = {}

        def fake_listen_rfcomm(channel=12):
            srv = transport.listen_tcp("127.0.0.1", 0)
            bt_port["port"] = srv.getsockname()[1]
            return srv

        def fake_connect_rfcomm(mac, channel=12, timeout=20.0, cancel=None):
            port = bt_port.get("port")
            if port is None:
                raise OSError("Bluetooth test listener is not ready")
            return transport.connect_tcp(
                "127.0.0.1", port, timeout=timeout, cancel=cancel)

        server_cfg = link.LinkConfig(
            role="serve", use_bt=True, use_wifi=True,
            wifi_host="127.0.0.1", wifi_port=wifi_port)
        client_cfg = link.LinkConfig(
            role="connect", use_bt=True, use_wifi=True,
            bt_mac="00:11:22:33:44:55", wifi_host="",
            wifi_port=wifi_port)

        with mock.patch.object(
                transport, "listen_rfcomm", side_effect=fake_listen_rfcomm), \
                mock.patch.object(
                    transport, "connect_rfcomm",
                    side_effect=fake_connect_rfcomm):
            (server_link, _, _), (client_link, _, _), _, _ = self._open_pair(
                server_cfg, client_cfg)
            deadline = time.monotonic() + 10.0
            while time.monotonic() < deadline:
                if (server_link.live_labels() == ["Bluetooth", "Wi-Fi"]
                        and client_link.live_labels()
                        == ["Bluetooth", "Wi-Fi"]):
                    break
                time.sleep(0.1)
            self.assertEqual(server_link.live_labels(),
                             ["Bluetooth", "Wi-Fi"])
            self.assertEqual(client_link.live_labels(),
                             ["Bluetooth", "Wi-Fi"])
            _close_link(server_link)
            _close_link(client_link)

    def test_two_carriers_labels_and_deduplicated_delivery(self):
        wifi_port = _free_port()
        bt_port = {}

        def fake_listen_rfcomm(channel=12):
            srv = transport.listen_tcp("127.0.0.1", 0)
            bt_port["port"] = srv.getsockname()[1]
            return srv

        def fake_connect_rfcomm(mac, channel=12, timeout=20.0, cancel=None):
            port = bt_port.get("port")
            if port is None:
                raise OSError("Bluetooth test listener is not ready")
            return transport.connect_tcp(
                "127.0.0.1", port, timeout=timeout, cancel=cancel)

        server_cfg = link.LinkConfig(
            role="serve", use_bt=True, use_wifi=True,
            wifi_host="127.0.0.1", wifi_port=wifi_port)
        client_cfg = link.LinkConfig(
            role="connect", use_bt=True, use_wifi=True,
            bt_mac="00:11:22:33:44:55", wifi_host="127.0.0.1",
            wifi_port=wifi_port)

        with mock.patch.object(
                transport, "listen_rfcomm", side_effect=fake_listen_rfcomm), \
                mock.patch.object(
                    transport, "connect_rfcomm",
                    side_effect=fake_connect_rfcomm):
            (server_link, server_peer, server_labels), \
                (client_link, client_peer, client_labels), \
                _, _ = self._open_pair(server_cfg, client_cfg)

        self.assertEqual(server_labels, ["Bluetooth", "Wi-Fi"])
        self.assertEqual(client_labels, ["Bluetooth", "Wi-Fi"])
        self.assertEqual(server_link.live_labels(), ["Bluetooth", "Wi-Fi"])
        self.assertEqual(client_link.live_labels(), ["Bluetooth", "Wi-Fi"])
        self.assertEqual(server_peer["paths"], ["Bluetooth", "Wi-Fi"])
        self.assertEqual(client_peer["paths"], ["Bluetooth", "Wi-Fi"])

        frames = [proto.key(30, 1), proto.move(4, -3)]
        for frame in frames:
            client_link.send_frame(frame)
        for frame in frames:
            self.assertEqual(
                server_link.recv_frame(timeout=2.0), _expected_frame(frame))
        # Copies arriving over the second carrier must be suppressed.
        self.assertIsNone(server_link.recv_frame(timeout=0.25))

        reply = proto.btn(272, 1)
        server_link.send_frame(reply)
        self.assertEqual(
            client_link.recv_frame(timeout=2.0), _expected_frame(reply))
        self.assertIsNone(client_link.recv_frame(timeout=0.25))

        _close_link(server_link)
        _close_link(client_link)


if __name__ == "__main__":
    unittest.main()
