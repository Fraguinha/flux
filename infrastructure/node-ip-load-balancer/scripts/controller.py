import datetime
import ipaddress
import json
import os
import subprocess
import time

LOAD_BALANCER_CLASS = os.environ["LOAD_BALANCER_CLASS"]
PROBE_MAX_AGE = float(os.environ["PROBE_MAX_AGE"])
MIN_FAILING_SOURCES = 2
PROBES_ANNOTATION = "node-external-ip.fraguinha.com/probes"
SERVICE_NAME_LABEL = "kubernetes.io/service-name"


def log(message):
    stamp = datetime.datetime.now().astimezone().isoformat(timespec="seconds")
    print(f"{stamp} [controller] {message}", flush=True)


def kubectl(*args):
    return subprocess.run(["kubectl", *args], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, errors="replace")


def items(*args):
    result = kubectl("get", *args, "-o", "json")
    if result.returncode != 0:
        raise RuntimeError(result.stderr.strip())
    return json.loads(result.stdout)["items"]


def ready(node):
    conditions = (node.get("status") or {}).get("conditions") or []
    return any(c.get("type") == "Ready" and c.get("status") == "True" for c in conditions)


def external_ips(node):
    addresses = []
    for address in (node.get("status") or {}).get("addresses") or []:
        if address.get("type") != "ExternalIP":
            continue
        try:
            value = ipaddress.ip_address(address.get("address", ""))
        except ValueError:
            continue
        if value.is_global:
            addresses.append(value)
    return addresses


def endpoint_nodes(slices, namespace, name):
    hosts = set()
    for endpoint_slice in slices:
        metadata = endpoint_slice["metadata"]
        if metadata["namespace"] != namespace or (metadata.get("labels") or {}).get(SERVICE_NAME_LABEL) != name:
            continue
        for endpoint in endpoint_slice.get("endpoints") or []:
            if endpoint.get("nodeName") and (endpoint.get("conditions") or {}).get("ready"):
                hosts.add(endpoint["nodeName"])
    return hosts


def probe_reports(nodes):
    now = time.time()
    reports = []
    for node in nodes.values():
        raw = (node["metadata"].get("annotations") or {}).get(PROBES_ANNOTATION)
        if not raw:
            continue
        try:
            report = json.loads(raw)
        except ValueError:
            continue
        if now - report.get("at", 0) <= PROBE_MAX_AGE:
            reports.append(report)
    return reports


def unreachable(address, ports, reports):
    for port in ports:
        target = f"{address}:{port}"
        verdicts = {
            report["source"]: report["results"][target]
            for report in reports
            if report.get("source") != str(address) and target in (report.get("results") or {})
        }
        if len(verdicts) >= MIN_FAILING_SOURCES and not any(verdicts.values()):
            return True
    return False


def reconcile():
    services = [
        service for service in items("services", "--all-namespaces")
        if service["spec"].get("type") == "LoadBalancer" and service["spec"].get("loadBalancerClass") == LOAD_BALANCER_CLASS
    ]
    if not services:
        return
    nodes = {node["metadata"]["name"]: node for node in items("nodes")}
    slices = items("endpointslices.discovery.k8s.io", "--all-namespaces", "-l", SERVICE_NAME_LABEL)
    reports = probe_reports(nodes)
    for service in services:
        namespace, name = service["metadata"]["namespace"], service["metadata"]["name"]
        ports = sorted({port["port"] for port in service["spec"].get("ports") or [] if port.get("protocol", "TCP") == "TCP"})
        candidates = {
            address
            for host in endpoint_nodes(slices, namespace, name)
            if host in nodes and ready(nodes[host])
            for address in external_ips(nodes[host])
        }
        if not candidates:
            log(f"WARN {namespace}/{name}: no Ready node with an external IP serves it; leaving status unchanged")
            continue
        dropped = {address for address in candidates if unreachable(address, ports, reports)}
        addresses = candidates - dropped
        if not addresses:
            log(f"WARN {namespace}/{name}: every external IP failed its reachability probes; leaving status unchanged")
            continue
        ips = [str(address) for address in sorted(addresses, key=lambda address: (address.version, address))]
        desired = [{"ip": ip, "ipMode": "Proxy"} for ip in ips]
        if ((service.get("status") or {}).get("loadBalancer") or {}).get("ingress") == desired:
            continue
        patch = json.dumps({"status": {"loadBalancer": {"ingress": desired}}})
        result = kubectl("patch", "service", name, "-n", namespace, "--subresource=status", "--type=merge", "-p", patch)
        if result.returncode != 0:
            log(f"WARN {namespace}/{name}: status update failed: {result.stderr.strip()}")
        elif dropped:
            unreachable_ips = ", ".join(str(address) for address in sorted(dropped, key=lambda address: (address.version, address)))
            log(f"{namespace}/{name}: {', '.join(ips)} (unreachable from other networks: {unreachable_ips})")
        else:
            log(f"{namespace}/{name}: {', '.join(ips)}")


def main():
    interval = float(os.environ["INTERVAL"])
    log(f"started (class={LOAD_BALANCER_CLASS}, interval={os.environ['INTERVAL']}s, probe max age={os.environ['PROBE_MAX_AGE']}s)")
    while True:
        try:
            reconcile()
        except Exception as exc:
            log(f"WARN iteration failed: {exc}")
        time.sleep(interval)


if __name__ == "__main__":
    main()
