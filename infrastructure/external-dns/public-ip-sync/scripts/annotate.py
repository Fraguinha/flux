import datetime
import fnmatch
import http.client
import os
import random
import socket
import ssl
import subprocess
import time
import urllib.request

ANNOTATION = "public-ip-sync/public-ip"
TRACE_URL = "https://cloudflare.com/cdn-cgi/trace"


def log(message):
    stamp = datetime.datetime.now().astimezone().isoformat(timespec="seconds")
    print(f"{stamp} [annotator] {message}", flush=True)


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


def reconcile(node):
    ip = public_ip()
    if not fnmatch.fnmatchcase(ip, "*.*.*.*"):
        log(f"WARN could not resolve public IP (got: '{ip or '<empty>'}')")
        return
    result = kubectl("get", "node", node, "-o", f"jsonpath={{.metadata.annotations['{ANNOTATION}']}}")
    current = result.stdout.rstrip("\n") if result else ""
    if ip == current:
        return
    result = kubectl("annotate", "node", node, "--overwrite", f"{ANNOTATION}={ip}")
    if result and result.returncode == 0:
        log(f"public IP changed: {current or '<none>'} -> {ip}")
    else:
        log(f"WARN failed to annotate node with {ip}")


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
