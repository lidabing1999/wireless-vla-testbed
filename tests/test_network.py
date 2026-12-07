import json
import subprocess
import sys
import tempfile
import unittest
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import call, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lab"))

from common import load_site
from network import apply_direct_routing, enable_forwarding, lan_interface


class NetworkTest(unittest.TestCase):
    def setUp(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "site.json"
            data = dict(topology="dual", ran_ip="192.0.2.10", edge_ip="192.0.2.20",
                        imsi="001010000000001", k="ab" * 16, opc="cd" * 16,
                        db_password="a" * 16, db_root_password="b" * 16)
            path.write_text(json.dumps(data))
            self.site = load_site(path)
            path.write_text(json.dumps(data | {"tunnel": "old-n2n3", "tunnel_subnet": "172.31.249.0/30"}))
            self.legacy_site = load_site(path)

    def test_gnb_binds_to_lan_for_new_sites_and_tunnel_for_legacy_sites(self):
        self.assertNotIn("tunnel_subnet", self.site)
        self.assertEqual(self.site["ran_bind"], "192.0.2.10")
        self.assertEqual(self.legacy_site["ran_bind"], "172.31.249.2")

    def test_init_and_enable_ipip_from_cli_without_replacing_subscriptions(self):
        with tempfile.TemporaryDirectory() as directory:
            for flags in ([], ["--ipip"]):
                with self.subTest(flags=flags):
                    path = Path(directory) / ("ipip.json" if flags else "lan.json")
                    cli = [str(ROOT / "bin/lab"), "--site", str(path)]
                    subprocess.run([*cli, "init", "--topology", "dual", "--ran-ip", "192.0.2.10",
                                    "--edge-ip", "198.51.100.20", *flags], check=True, capture_output=True)
                    original = json.loads(path.read_text())
                    self.assertEqual("tunnel" in original, bool(flags))

                    subprocess.run([*cli, "network", "ipip"], check=True, capture_output=True)
                    updated = json.loads(path.read_text())
                    self.assertEqual({key: updated[key] for key in original}, original)
                    self.assertEqual(load_site(path)["ran_bind"], "172.31.250.2")
                    self.assertEqual(path.stat().st_mode & 0o777, 0o600)

    def test_lan_lookup_rejects_routed_peer_and_bridge_overlap(self):
        with patch("network.route", return_value={"dev": "eth0", "gateway": "192.0.2.1"}):
            with self.assertRaisesRegex(ValueError, "same LAN"):
                lan_interface("192.0.2.10", "192.0.2.20", "10.1.0.0/26")
        links = [{"addr_info": [{"local": "192.0.2.10", "prefixlen": 24}]}]
        with patch("network.route", return_value={"dev": "eth0"}), \
                patch("network.output", return_value=json.dumps(links)):
            with self.assertRaisesRegex(ValueError, "overlaps the LAN"):
                lan_interface("192.0.2.10", "192.0.2.20", "192.0.2.128/26")
            self.assertEqual(lan_interface("192.0.2.10", "192.0.2.20", "10.1.0.0/26"), "eth0")

    def test_ran_adds_only_amf_and_upf_host_routes_via_core(self):
        with patch("network.lan_interface", return_value="eth0"), patch("network.lock", return_value=nullcontext()), \
                patch("network.output", return_value="[]"), patch("network.verify_ran") as verify, \
                patch("network.command") as command:
            apply_direct_routing("ran", self.site)
        self.assertEqual(command.call_args_list, [call("modprobe", "sctp"), *[
            call("ip", "-4", "route", "replace", f"{self.site['addresses'][key]}/32", "via", "192.0.2.20",
                 "dev", "eth0", "src", "192.0.2.10") for key in ("AMF", "UPF")]])
        verify.assert_called_once_with(self.site)

    def test_forwarding_is_limited_to_ran_and_core_endpoints(self):
        with patch("network.output", return_value="1"), patch("network.status", return_value=0), \
                patch("network.iptables") as iptables:
            enable_forwarding(self.site, "eth0", "192.0.2.10")
        self.assertEqual(iptables.call_count, 8)
        bridge = self.site["bridge"]
        for key, protocol, port in (("AMF", "sctp", "38412"), ("UPF", "udp", "2152")):
            target = self.site["addresses"][key]
            interface_rule = ["-s", "192.0.2.10", "-d", target, "-p", protocol, "--dport", port, "-j", "ACCEPT"]
            iptables.assert_any_call("PREROUTING", ["-i", "eth0", *interface_rule], table="raw")
            iptables.assert_any_call("DOCKER-USER", ["-i", "eth0", "-o", bridge, *interface_rule])
            iptables.assert_any_call("POSTROUTING", ["-o", "eth0", "-s", target, "-d", "192.0.2.10",
                                                       "-p", protocol, "--sport", port, "-j", "ACCEPT"], table="nat")


if __name__ == "__main__":
    unittest.main()
