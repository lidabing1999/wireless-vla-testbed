"""Configure N2/N3 host routes and limited Docker forwarding rules."""
import ipaddress
import json
import os
import socket
import subprocess
from pathlib import Path

from common import command, lock, output, status

CORE_ENDPOINTS = (("AMF", "sctp", "38412"), ("UPF", "udp", "2152"))


def sudo_required():
    if os.geteuid() != 0:
        raise ValueError("this command needs sudo on the target Linux host")


def links(interface):
    result = subprocess.run(["ip", "-j", "-d", "link", "show", "dev", interface],
                            capture_output=True, text=True)
    return json.loads(result.stdout) if result.returncode == 0 else []


def route(destination, source=None):
    args = ["ip", "-j", "-4", "route", "get", destination]
    if source:
        args.extend(("from", source))
    return json.loads(output(*args))[0]


def iptables(chain, rule, table="filter"):
    tool = ["iptables", "-w", "-t", table]
    if status(*tool, "-C", chain, *rule):
        command(*tool, "-I", chain, "1", *rule)


def apply(role, site):
    sudo_required()
    if site["topology"] == "single":
        try:
            socket.socket(socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_SCTP).close()
        except OSError:
            command("modprobe", "sctp")
        if not Path("/dev/net/tun").is_char_device():
            command("modprobe", "tun")
        verify_ran(site)
        return
    if "tunnel" in site:
        apply_ipip(role, site)
    else:
        apply_direct_routing(role, site)


def lan_interface(here, peer, bridge_subnet):
    entry = route(peer, source=here)
    interface = entry.get("dev")
    if not interface or entry.get("gateway") or entry.get("type") == "local":
        raise ValueError(f"{peer} must be directly reachable from {here} on the same LAN; "
                         "use lab network ipip for hosts separated by a router")
    links = json.loads(output("ip", "-j", "-4", "addr", "show", "dev", interface))
    addresses = [addr for link in links for addr in link.get("addr_info", []) if addr["local"] == here]
    if not addresses:
        raise ValueError(f"configure {here} on {interface}, the interface reaching {peer}")
    if any(ipaddress.IPv4Interface(f"{here}/{addr['prefixlen']}").network.overlaps(
            ipaddress.IPv4Network(bridge_subnet)) for addr in addresses):
        raise ValueError(f"bridge_subnet {bridge_subnet} overlaps the LAN on {interface}")
    return interface


def require_core_bridge(bridge):
    attached = links(bridge)
    if not attached or attached[0].get("linkinfo", {}).get("info_kind") != "bridge":
        raise ValueError("start the core Compose group before applying core network settings")
    command("iptables", "-w", "-S", "DOCKER-USER", stdout=subprocess.DEVNULL)


def apply_direct_routing(role, site):
    edge = role == "core"
    here, peer = (site["edge_ip"], site["ran_ip"]) if edge else (site["ran_ip"], site["edge_ip"])
    interface = lan_interface(here, peer, site["bridge_subnet"])
    with lock(Path("/run/lock/wireless-vla-direct-routing.lock")):
        if edge:
            require_core_bridge(site["bridge"])
            command("modprobe", "sctp")
            enable_forwarding(site, interface, peer)
        else:
            destinations = [site["addresses"][key] for key, _, _ in CORE_ENDPOINTS]
            for address in destinations:
                exact = json.loads(output("ip", "-j", "-4", "route", "show", "exact", f"{address}/32"))
                if any((entry.get("dev"), entry.get("gateway")) != (interface, peer) for entry in exact):
                    raise ValueError(f"{address}/32 has a conflicting route; expected via {peer} on {interface}")
            command("modprobe", "sctp")
            for address in destinations:
                command("ip", "-4", "route", "replace", f"{address}/32", "via", peer,
                        "dev", interface, "src", here)
            verify_ran(site)
    print(f"{role}: N2/N3 routing uses {interface} between {here} and {peer}.", flush=True)


def apply_ipip(role, site):
    interface = site["tunnel"]
    edge = role == "core"
    here, peer = (site["edge_ip"], site["ran_ip"]) if edge else (site["ran_ip"], site["edge_ip"])
    inside = site["core_tunnel"] if edge else site["ran_tunnel"]
    bridge = site["bridge"]
    destinations = [site["addresses"][key] for key, _, _ in CORE_ENDPOINTS]
    with lock(Path(f"/run/lock/{interface}.lock")):
        if edge:
            require_core_bridge(bridge)
        else:
            for address in destinations:
                exact = json.loads(output("ip", "-j", "-4", "route", "show", "exact", f"{address}/32"))
                if any(entry.get("dev") != interface and
                       (entry.get("gateway"), entry.get("prefsrc")) != (peer, here) for entry in exact):
                    raise ValueError(f"{address}/32 already uses a different interface")
        command("ip", "-4", "route", "get", peer, "from", here, stdout=subprocess.DEVNULL)
        command("modprobe", "ipip")
        command("modprobe", "sctp")
        existing = links(interface)
        if existing:
            info = existing[0].get("linkinfo", {})
            data = info.get("info_data", {})
            if info.get("info_kind") != "ipip" or (data.get("local"), data.get("remote")) != (here, peer):
                raise ValueError(f"{interface} already exists with different tunnel settings")
            assigned = json.loads(output("ip", "-j", "-4", "addr", "show", "dev", interface))
            addresses = [(a["local"], a["prefixlen"]) for a in assigned[0].get("addr_info", [])]
            if addresses and addresses != [(inside, 30)]:
                raise ValueError(f"{interface} already has different IPv4 addresses")
        else:
            command("ip", "tunnel", "add", interface, "mode", "ipip", "local", here,
                    "remote", peer, "ttl", "64")
        command("ip", "addr", "replace", f"{inside}/30", "dev", interface)
        command("ip", "link", "set", "dev", interface, "mtu", "1400", "up")
        iptables("INPUT", ["-p", "4", "-s", peer, "-d", here, "-j", "ACCEPT"])
        if edge:
            enable_forwarding(site, interface, site["ran_tunnel"])
        else:
            for address in destinations:
                command("ip", "route", "replace", f"{address}/32", "via", site["core_tunnel"],
                        "dev", interface, "src", inside)
            verify_ran(site)
        print(f"{role}: {interface} {inside}/30 is up.", flush=True)


def enable_forwarding(site, interface, peer):
    if output("sysctl", "-n", "net.ipv4.ip_forward") != "1":
        command("sysctl", "-w", "net.ipv4.ip_forward=1")
    bridge = site["bridge"]
    for key, proto, port in CORE_ENDPOINTS:
        target = site["addresses"][key]
        # Docker's bridge rule can drop direct container traffic before DOCKER-USER.
        if status("iptables", "-w", "-t", "raw", "-C", "PREROUTING", "-d", target,
                  "!", "-i", bridge, "-j", "DROP") == 0:
            iptables("PREROUTING", ["-i", interface, "-s", peer, "-d", target,
                                    "-p", proto, "--dport", port, "-j", "ACCEPT"], table="raw")
        iptables("DOCKER-USER", ["-i", interface, "-o", bridge, "-s", peer, "-d", target,
                                 "-p", proto, "--dport", port, "-j", "ACCEPT"])
        reply = ["-o", interface, "-s", target, "-d", peer, "-p", proto, "--sport", port]
        iptables("DOCKER-USER", ["-i", bridge, *reply, "-j", "ACCEPT"])
        # Preserve the advertised AMF and UPF addresses on packets toward the gNB.
        iptables("POSTROUTING", [*reply, "-j", "ACCEPT"], table="nat")


def verify_ran(site):
    if site["topology"] == "single":
        device, gateway = site["bridge"], None
    elif "tunnel" in site:
        device, gateway = site["tunnel"], site["core_tunnel"]
    else:
        device = lan_interface(site["ran_ip"], site["edge_ip"], site["bridge_subnet"])
        gateway = site["edge_ip"]
    for key, _, _ in CORE_ENDPOINTS:
        entry = route(site["addresses"][key])
        if (entry.get("dev"), entry.get("gateway"), entry.get("prefsrc")) != (device, gateway, site["ran_bind"]):
            if site["topology"] == "single":
                raise ValueError(f"{key} is not reachable on {device}; start the local core")
            raise ValueError(f"{key} is not routed through {device}; run lab network ran")
