import json
import os
import re
import sys
import unicodedata
import urllib.error
import urllib.request

SEERR_URL = os.environ["SEERR_URL"]
SEERR_API_KEY = os.environ["SEERR_API_KEY"]
ARRS = (
    {
        "name": "Radarr",
        "type": "movie",
        "url": os.environ["RADARR_URL"],
        "key": os.environ["RADARR_API_KEY"],
        "resource": "movie",
        "identity": "tmdbId",
        "queue_filter": "movieIds",
    },
    {
        "name": "Sonarr",
        "type": "tv",
        "url": os.environ["SONARR_URL"],
        "key": os.environ["SONARR_API_KEY"],
        "resource": "series",
        "identity": "tvdbId",
        "queue_filter": "seriesIds",
    },
)
DECLINED = 3
REQUESTER_TAG = re.compile(r"^\d+-")
PAGE_SIZE = 100


def call(method, url, key, body=None):
    request = urllib.request.Request(
        url,
        method=method,
        data=None if body is None else json.dumps(body).encode(),
        headers={"X-Api-Key": key, "Content-Type": "application/json"},
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        content = response.read()
    return json.loads(content) if content else None


def wanted_requests():
    found = []
    while True:
        page = call("GET", f"{SEERR_URL}/api/v1/request?take={PAGE_SIZE}&skip={len(found)}", SEERR_API_KEY)
        found += page["results"]
        if not page["results"] or len(found) >= page["pageInfo"]["results"]:
            return [request for request in found if request["status"] != DECLINED and not request["is4k"]]


def sanitize(name):
    name = unicodedata.normalize("NFD", name)
    name = "".join(character for character in name if not unicodedata.combining(character))
    name = re.sub(r"[^a-z0-9-]", "", re.sub(r"\s+", "-", name), flags=re.IGNORECASE)
    return re.sub(r"-+", "-", name).strip("-").lower()


def requester_tag(api, tags, user):
    prefix = f"{user['id']}-"
    for tag in tags:
        if tag["label"].startswith(prefix):
            return tag["id"]
    tag = api("POST", "/tag", {"label": prefix + (sanitize(user.get("displayName") or "") or "seerr")})
    tags.append(tag)
    return tag["id"]


def queued_downloads(api, filter_name, title_id):
    rows = []
    while True:
        page = api("GET", f"/queue?{filter_name}={title_id}&pageSize={PAGE_SIZE}&page={len(rows) // PAGE_SIZE + 1}")
        rows += page["records"]
        if not page["records"] or len(rows) >= page["totalRecords"]:
            break
    downloads = {}
    for row in rows:
        downloads.setdefault((row.get("downloadId") or "").lower() or row["id"], row["id"])
    return list(downloads.values())


def is_monitored(arr, title):
    return title["monitored"] or (arr["type"] == "tv" and any(season["monitored"] for season in title["seasons"]))


def reconcile(arr, requests):
    def api(method, path, body=None):
        return call(method, f"{arr['url']}/api/v3{path}", arr["key"], body)

    mine = [
        request
        for request in requests
        if request["type"] == arr["type"] and (request["media"].get(arr["identity"]) or request["media"].get("externalServiceId") is not None)
    ]
    identities = {request["media"][arr["identity"]]: request for request in mine if request["media"].get(arr["identity"])}
    service_ids = {request["media"]["externalServiceId"]: request for request in mine if request["media"].get("externalServiceId") is not None}
    tags = api("GET", "/tag")
    requester_tags = {tag["id"] for tag in tags if REQUESTER_TAG.match(tag["label"])}

    for title in api("GET", f"/{arr['resource']}"):
        request = identities.get(title.get(arr["identity"])) or service_ids.get(title["id"])
        owned = requester_tags.intersection(title["tags"])
        if request is not None:
            if not owned:
                tag = requester_tag(api, tags, request["requestedBy"])
                requester_tags.add(tag)
                api("PUT", f"/{arr['resource']}/{title['id']}", {**title, "tags": [*title["tags"], tag]})
                print(f"{arr['name']} {title['title']} tagged as requested in Seerr", flush=True)
            continue
        if not owned:
            continue
        if is_monitored(arr, title):
            title["monitored"] = False
            for season in title.get("seasons", ()):
                season["monitored"] = False
            api("PUT", f"/{arr['resource']}/{title['id']}", title)
            print(f"{arr['name']} {title['title']} unmonitored after its Seerr request was removed", flush=True)
        downloads = queued_downloads(api, arr["queue_filter"], title["id"])
        if downloads:
            api("DELETE", "/queue/bulk?removeFromClient=true&blocklist=false&skipRedownload=true", {"ids": downloads})
            print(f"{arr['name']} {title['title']}: removed {len(downloads)} downloads and their partial files", flush=True)


failed = False
try:
    requests = wanted_requests()
except urllib.error.URLError as error:
    sys.exit(f"Seerr requests unavailable: {error}")
for arr in ARRS:
    try:
        reconcile(arr, requests)
    except urllib.error.URLError as error:
        print(f"{arr['name']} cancellation cleanup failed: {error}", file=sys.stderr, flush=True)
        failed = True
sys.exit(1 if failed else 0)
