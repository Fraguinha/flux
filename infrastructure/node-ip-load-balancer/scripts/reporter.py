import concurrent.futures
import datetime
import http.client
import ipaddress
import json
import os
import random
import socket
import ssl
import subprocess
import time
import urllib.request

ANNOTATION = "k3s.io/external-ip"
PROBES_ANNOTATION = "node-external-ip.fraguinha.com/probes"
LOAD_BALANCER_CLASS = os.environ["LOAD_BALANCER_CLASS"]
TRACE_URL = "https://cloudflare.com/cdn-cgi/trace"
PROBE_TIMEOUT = 5
PROBE_WORKERS = 8


def log(message):
    stamp = datetime.datetime.now().astimezone().isoformat(timespec="seconds")
    print(f"{stamp} [reporter] {message}", flush=True)


def connect_ipv4(host, port, timeout):
    error = OSError(f"no IPv4 address for {host}")
    for family, kind, proto, _, address in socket.getaddrinfo(host, port, socket.AF_INET, socket.SOCK_STREAM):
        sock = socket.socket(family, kind, proto)
        try:
            sock.settimeout(timeout)
            sock.connect(address)
            return sock
        except OSError as exc:
            sock.close()
            error = exc
    raise error


class IPv4HTTPSConnection(http.client.HTTPSConnection):
    def connect(self):
        sock = connect_ipv4(self.host, self.port, self.timeout)
        self.sock = ssl.create_default_context().wrap_socket(sock, server_hostname=self.host)


class IPv4HTTPSHandler(urllib.request.HTTPSHandler):
    def https_open(self, req):
        return self.do_open(IPv4HTTPSConnection, req)


class NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


OPENER = urllib.request.build_opener(IPv4HTTPSHandler, NoRedirectHandler)


def public_ip():
    try:
        with OPENER.open(TRACE_URL, timeout=10) as response:
            body = response.read().decode("utf-8", "replace")
    except Exception:
        return ""
    value = "".join(line[3:] for line in body.split("\n") if line.startswith("ip="))
    return "".join(value.split())


def global_ipv4(value):
    try:
        address = ipaddress.ip_address(value)
    except ValueError:
        return False
    return address.version == 4 and address.is_global


def kubectl(*args):
    try:
        return subprocess.run(
            ["kubectl", *args],
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            errors="replace",
        )
    except OSError:
        return None


def items(*args):
    result = kubectl("get", *args, "-o", "json")
    if not result or result.returncode != 0:
        return None
    return json.loads(result.stdout)["items"]


def probe_targets(nodes, services, own_ip):
    ports = sorted({
        port["port"]
        for service in services
        if service["spec"].get("type") == "LoadBalancer" and service["spec"].get("loadBalancerClass") == LOAD_BALANCER_CLASS
        for port in service["spec"].get("ports") or []
        if port.get("protocol", "TCP") == "TCP"
    })
    addresses = sorted({
        address["address"]
        for node in nodes
        for address in (node.get("status") or {}).get("addresses") or []
        if address.get("type") == "ExternalIP" and global_ipv4(address.get("address", "")) and address["address"] != own_ip
    }, key=ipaddress.ip_address)
    return [f"{address}:{port}" for address in addresses for port in ports]


def reachable(target):
    host, port = target.rsplit(":", 1)
    try:
        socket.create_connection((host, int(port)), timeout=PROBE_TIMEOUT).close()
        return True
    except OSError:
        return False


def previous_results(annotations):
    try:
        return json.loads(annotations.get(PROBES_ANNOTATION, "{}")).get("results") or {}
    except ValueError:
        return {}


def reconcile(node):
    ip = public_ip()
    if not global_ipv4(ip):
        log(f"WARN could not resolve public IP (got: '{ip or '<empty>'}')")
        return
    nodes = items("nodes")
    services = items("services", "--all-namespaces")
    if nodes is None or services is None:
        log("WARN could not read nodes or services")
        return
    own = next((item for item in nodes if item["metadata"]["name"] == node), None)
    if own is None:
        log("WARN could not find the node")
        return
    annotations = own["metadata"].get("annotations") or {}
    current = annotations.get(ANNOTATION, "")
    targets = probe_targets(nodes, services, ip)
    with concurrent.futures.ThreadPoolExecutor(PROBE_WORKERS) as pool:
        results = dict(zip(targets, pool.map(reachable, targets)))
    report = json.dumps({"source": ip, "at": int(time.time()), "results": results}, sort_keys=True, separators=(",", ":"))
    updates = [f"{PROBES_ANNOTATION}={report}"]
    if ip != current:
        updates.append(f"{ANNOTATION}={ip}")
    result = kubectl("annotate", "node", node, "--overwrite", *updates)
    if not result or result.returncode != 0:
        log(f"WARN failed to annotate node with {ip} and its probe results")
        return
    if ip != current:
        log(f"external IP changed: {current or '<none>'} -> {ip}")
    previous = previous_results(annotations)
    for target, ok in results.items():
        if previous.get(target) != ok:
            log(f"{target} {'reachable' if ok else 'unreachable'} from {ip}")


def main():
    node = os.environ["NODE_NAME"]
    interval = os.environ["INTERVAL"]
    delay = float(interval)
    log(f"started (node={node}, source=cloudflare/cdn-cgi/trace, interval={interval}s)")
    time.sleep(random.randrange(30))
    while True:
        try:
            reconcile(node)
        except Exception as exc:
            log(f"WARN iteration failed: {exc}")
        time.sleep(delay)


if __name__ == "__main__":
    main()
