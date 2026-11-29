import json
import os
import socket
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

ENDPOINT = os.environ["GARAGE_ADMIN_ENDPOINT"]
TOKEN = os.environ["GARAGE_ADMIN_TOKEN"]
NAME = os.environ["KEY_NAME"]
ACCESS_KEY = os.environ["S3_ACCESS_KEY"]
SECRET_KEY = os.environ["S3_SECRET_KEY"]
WAIT_SECONDS = 120


def wait_reachable():
    endpoint = urllib.parse.urlsplit(ENDPOINT)
    address = (endpoint.hostname, endpoint.port or {"http": 80, "https": 443}[endpoint.scheme])
    deadline = time.monotonic() + WAIT_SECONDS
    while True:
        try:
            socket.create_connection(address, timeout=5).close()
            return
        except OSError as error:
            if time.monotonic() >= deadline:
                sys.exit(f"Garage admin API at {address[0]}:{address[1]} unreachable: {error}")
            print(f"Waiting for the Garage admin API at {address[0]}:{address[1]}: {error}", flush=True)
            time.sleep(2)


def admin(method, path, body=None):
    request = urllib.request.Request(
        ENDPOINT + path,
        method=method,
        data=None if body is None else json.dumps(body).encode(),
        headers={"Authorization": f"Bearer {TOKEN}", "Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return json.load(response)
    except urllib.error.HTTPError as error:
        if error.code == 404:
            return None
        sys.exit(f"{method} {path} failed with {error.code}: {error.read().decode()}")


wait_reachable()
key_id = urllib.parse.quote(ACCESS_KEY)
key = admin("GET", f"/v2/GetKeyInfo?id={key_id}&showSecretKey=true")
if key is None:
    admin("POST", "/v2/ImportKey", {"accessKeyId": ACCESS_KEY, "secretAccessKey": SECRET_KEY, "name": NAME})
elif key["secretAccessKey"] != SECRET_KEY:
    sys.exit(f"Key {ACCESS_KEY} exists with a different secret")
admin("POST", f"/v2/UpdateKey?id={key_id}", {"name": NAME, "allow": {"createBucket": True}})
print(f"Key {NAME} ({ACCESS_KEY}) {'present' if key else 'imported'}, bucket creation allowed")
