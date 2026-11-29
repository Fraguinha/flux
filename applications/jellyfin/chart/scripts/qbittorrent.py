import base64
import hashlib
import hmac
import os
import re
import secrets

CONFIG = "/config/qBittorrent/qBittorrent.conf"
ITERATIONS = 100000
PASSWORD_KEY = "Password_PBKDF2"
PASSWORD_PATTERN = re.compile(r'"?@ByteArray\(([A-Za-z0-9+/=]+):([A-Za-z0-9+/=]+)\)"?')
USERNAME = os.environ["ARR_USERNAME"]
PASSWORD = os.environ["ARR_PASSWORD"].encode()
SERVER_DOMAINS = os.environ["QBT_SERVER_DOMAINS"]
LISTEN_PORT = os.environ["QBT_LISTEN_PORT"]


def section_bounds(lines, section):
    header = f"[{section}]"
    if header not in lines:
        return None
    start = lines.index(header) + 1
    end = next((index for index in range(start, len(lines)) if lines[index].startswith("[")), len(lines))
    return start, end


def read_value(lines, section, key):
    bounds = section_bounds(lines, section)
    if bounds is None:
        return None
    for line in lines[bounds[0]:bounds[1]]:
        name, _, value = line.partition("=")
        if name == key:
            return value
    return None


def write_values(lines, section, values):
    if section_bounds(lines, section) is None:
        if lines and lines[-1]:
            lines.append("")
        lines.append(f"[{section}]")
    start, end = section_bounds(lines, section)
    pending = dict(values)
    for index in range(start, end):
        name = lines[index].partition("=")[0]
        if name in pending:
            lines[index] = f"{name}={pending.pop(name)}"
    while end > start and not lines[end - 1]:
        end -= 1
    lines[end:end] = [f"{name}={value}" for name, value in pending.items()]


def password_matches(stored):
    match = PASSWORD_PATTERN.fullmatch(stored or "")
    if match is None:
        return False
    salt, expected = (base64.b64decode(part) for part in match.groups())
    return hmac.compare_digest(hashlib.pbkdf2_hmac("sha512", PASSWORD, salt, ITERATIONS, len(expected)), expected)


def password_hash():
    salt = secrets.token_bytes(16)
    key = hashlib.pbkdf2_hmac("sha512", PASSWORD, salt, ITERATIONS, 64)
    return f'"@ByteArray({base64.b64encode(salt).decode()}:{base64.b64encode(key).decode()})"'


def main():
    try:
        with open(CONFIG) as file:
            original = file.read()
    except FileNotFoundError:
        original = ""
    lines = original.splitlines()
    stored = read_value(lines, "WebUI", PASSWORD_KEY)
    write_values(lines, "BitTorrent", {"Session\\Port": LISTEN_PORT})
    write_values(lines, "LegalNotice", {"Accepted": "true"})
    write_values(lines, "Network", {"PortForwardingEnabled": "true"})
    write_values(lines, "WebUI", {
        "Username": USERNAME,
        PASSWORD_KEY: stored if password_matches(stored) else password_hash(),
        "LocalHostAuth": "true",
        "AuthSubnetWhitelistEnabled": "false",
        "HostHeaderValidation": "true",
        "ServerDomains": f'"{SERVER_DOMAINS}"',
        "CSRFProtection": "true",
        "ClickjackingProtection": "true",
    })
    content = "\n".join(lines) + "\n"
    if content == original:
        print("qBittorrent WebUI settings already seeded", flush=True)
        return
    os.makedirs(os.path.dirname(CONFIG), exist_ok=True)
    temporary = CONFIG + ".tmp"
    with os.fdopen(os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as file:
        file.write(content)
    os.replace(temporary, CONFIG)
    print(f"qBittorrent WebUI settings seeded for {USERNAME}", flush=True)


main()
