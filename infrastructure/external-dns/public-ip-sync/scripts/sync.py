import datetime
import json
import string
import subprocess
import sys

ANNOTATION = "public-ip-sync/public-ip"
KEY_TABLE = str.maketrans(string.ascii_lowercase + ".-", string.ascii_uppercase + "__")


def log(message):
    stamp = datetime.datetime.now().astimezone().isoformat(timespec="seconds")
    print(f"{stamp} [sync] {message}", flush=True)


def nodes():
    try:
        result = subprocess.run(
            ["kubectl", "get", "nodes", "-o", "json"],
            stdout=subprocess.PIPE,
            text=True,
            errors="replace",
        )
    except OSError as exc:
        print(exc, file=sys.stderr, flush=True)
        return []
    if result.returncode != 0:
        return []
    try:
        items = json.loads(result.stdout).get("items") or []
    except ValueError:
        return []
    rows = []
    for item in items:
        metadata = item.get("metadata") or {}
        conditions = (item.get("status") or {}).get("conditions") or []
        rows.append((
            metadata.get("name", ""),
            (metadata.get("annotations") or {}).get(ANNOTATION, ""),
            "".join(c.get("status", "") for c in conditions if c.get("type") == "Ready"),
        ))
    return rows


def main():
    data = {}
    duplicate = None
    ready_ips = []
    for name, ip, ready in nodes():
        if not ip:
            continue
        key = "PUBLIC_IP_" + name.translate(KEY_TABLE)
        if key in data and duplicate is None:
            duplicate = key
        data[key] = ip
        if ready == "True":
            ready_ips.append(ip)

    if not ready_ips:
        log("no Ready node public IPs found; leaving ConfigMap unchanged")
        return 0

    public_ips = ",".join(sorted(set(",".join(ready_ips).split(","))))
    log(f"collected {len(ready_ips)} Ready node IP(s); PUBLIC_IPS={public_ips}")

    if duplicate is not None:
        log(f"WARN apply failed: duplicate key {duplicate}")
        return 1

    manifest = {
        "apiVersion": "v1",
        "kind": "ConfigMap",
        "metadata": {"name": "external-dns-targets", "namespace": "flux-system"},
        "data": {"PUBLIC_IPS": public_ips, **data},
    }
    try:
        result = subprocess.run(
            ["kubectl", "apply", "--server-side", "--force-conflicts", "--field-manager=public-ip-sync", "-f", "-"],
            input=json.dumps(manifest),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            errors="replace",
        )
    except OSError as exc:
        log(f"WARN apply failed: {exc}")
        return 1
    output = result.stdout.rstrip("\n")
    if result.returncode != 0:
        log(f"WARN apply failed: {output}")
        return 1
    log(output)
    return 0


if __name__ == "__main__":
    sys.exit(main())
