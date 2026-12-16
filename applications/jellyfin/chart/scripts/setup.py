import hashlib
import http.cookiejar
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

JELLYFIN_URL = os.environ["JELLYFIN_URL"]
JELLYFIN_SERVER_NAME = os.environ["JELLYFIN_SERVER_NAME"]
JELLYFIN_PUBLIC_URL = os.environ["JELLYFIN_PUBLIC_URL"]
JELLYFIN_KNOWN_PROXIES = os.environ["JELLYFIN_KNOWN_PROXIES"].split(",")
SEERR_URL = os.environ["SEERR_URL"]
SEERR_PUBLIC_URL = os.environ["SEERR_PUBLIC_URL"]
SONARR_URL = os.environ["SONARR_URL"]
SONARR_PUBLIC_URL = os.environ["SONARR_PUBLIC_URL"]
RADARR_URL = os.environ["RADARR_URL"]
RADARR_PUBLIC_URL = os.environ["RADARR_PUBLIC_URL"]
PROWLARR_URL = os.environ["PROWLARR_URL"]
QBITTORRENT_URL = os.environ["QBITTORRENT_URL"]
BAZARR_URL = os.environ["BAZARR_URL"]
RADARR_QUALITY_PROFILE = os.environ["RADARR_QUALITY_PROFILE"]
SONARR_QUALITY_PROFILE = os.environ["SONARR_QUALITY_PROFILE"]
JELLYFIN_ADMIN_USERNAME = os.environ["JELLYFIN_ADMIN_USERNAME"]
JELLYFIN_ADMIN_PASSWORD = os.environ["JELLYFIN_ADMIN_PASSWORD"]
SEERR_API_KEY = os.environ["SEERR_API_KEY"]
SONARR_API_KEY = os.environ["SONARR_API_KEY"]
RADARR_API_KEY = os.environ["RADARR_API_KEY"]
PROWLARR_API_KEY = os.environ["PROWLARR_API_KEY"]
BAZARR_API_KEY = os.environ["BAZARR_API_KEY"]
ARR_USERNAME = os.environ["ARR_USERNAME"]
ARR_PASSWORD = os.environ["ARR_PASSWORD"]
SECRETS = (JELLYFIN_ADMIN_PASSWORD, SEERR_API_KEY, SONARR_API_KEY, RADARR_API_KEY, PROWLARR_API_KEY, BAZARR_API_KEY, ARR_PASSWORD)
MOVIES_PATH = "/data/media/movies"
TV_PATH = "/data/media/tv"
TORRENTS_PATH = "/data/torrents"
MOVIES_CATEGORY = "movies"
TV_CATEGORY = "tv"
MEDIA_DIRECTORIES = (MOVIES_PATH, TV_PATH, f"{TORRENTS_PATH}/{MOVIES_CATEGORY}", f"{TORRENTS_PATH}/{TV_CATEGORY}")
MOONBASE_ID = "8c5d0e914f2a4b6d9e3f1a7c8d9e0f2b"
MOONBASE_REPOSITORY = "https://raw.githubusercontent.com/Moonfin-Client/Plugin/refs/heads/master/manifest.json"
CLIENT = 'MediaBrowser Client="Setup", Device="Kubernetes", DeviceId="jellyfin-setup", Version="1.0.0"'
SEERR_JELLYFIN = 2
SEERR_NOT_CONFIGURED = 4
SEERR_REQUEST = 32
SEERR_AUTO_APPROVE = 128
WAIT_SECONDS = 1200
OPENER = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))


def call(method, url, body=None, headers=None, form=False, allowed=()):
    if body is None:
        data = None
    elif form:
        data = urllib.parse.urlencode(body, doseq=True).encode()
    else:
        data = json.dumps(body).encode()
    request = urllib.request.Request(
        url,
        method=method,
        data=data,
        headers={"Content-Type": "application/x-www-form-urlencoded" if form else "application/json", **(headers or {})},
    )
    try:
        with OPENER.open(request, timeout=60) as response:
            payload = response.read()
    except urllib.error.HTTPError as error:
        if error.code in allowed:
            return None
        raise
    if not payload:
        return None
    try:
        return json.loads(payload)
    except ValueError:
        return payload.decode()


def servarr(base, api_key, version):
    return lambda method, path, body=None: call(method, f"{base}/api/{version}{path}", body, {"X-Api-Key": api_key})


sonarr = servarr(SONARR_URL, SONARR_API_KEY, "v3")
radarr = servarr(RADARR_URL, RADARR_API_KEY, "v3")
prowlarr = servarr(PROWLARR_URL, PROWLARR_API_KEY, "v1")


def seerr(method, path, body=None, authenticated=True):
    return call(method, f"{SEERR_URL}/api/v1{path}", body, {"X-Api-Key": SEERR_API_KEY} if authenticated else {})


def jellyfin(method, path, body=None, token=None, allowed=()):
    authorization = CLIENT if token is None else f'{CLIENT}, Token="{token}"'
    return call(method, JELLYFIN_URL + path, body, {"Authorization": authorization}, allowed=allowed)


def qbittorrent(path, body=None):
    return call("GET" if body is None else "POST", f"{QBITTORRENT_URL}/api/v2{path}", body, form=True)


def redact(text):
    for secret in SECRETS:
        text = text.replace(secret, "***")
    return text


def wait_until(description, check):
    deadline = time.monotonic() + WAIT_SECONDS
    while True:
        try:
            if check():
                return
            reason = "not ready"
        except OSError as error:
            reason = error
        if time.monotonic() >= deadline:
            sys.exit(f"Timed out waiting for {description}: {reason}")
        print(f"Waiting for {description}: {reason}", flush=True)
        time.sleep(5)


def qbittorrent_listening():
    try:
        qbittorrent("/app/version")
    except urllib.error.HTTPError as error:
        return error.code == 403
    return True


def bazarr(method, path, body=None):
    return call(method, f"{BAZARR_URL}/api{path}", body, {"X-API-KEY": BAZARR_API_KEY}, form=True)


def create_media_directories():
    for path in MEDIA_DIRECTORIES:
        Path(path).mkdir(mode=0o775, parents=True, exist_ok=True)
    for library in (MOVIES_PATH, TV_PATH):
        Path(library, ".media-root").touch(exist_ok=True)


def complete_wizard():
    if jellyfin("GET", "/System/Info/Public")["StartupWizardCompleted"]:
        return
    jellyfin(
        "POST",
        "/Startup/Configuration",
        {"ServerName": JELLYFIN_SERVER_NAME, "UICulture": "en-US", "MetadataCountryCode": "PT", "PreferredMetadataLanguage": "en"},
    )
    jellyfin("GET", "/Startup/User")
    jellyfin("POST", "/Startup/User", {"Name": JELLYFIN_ADMIN_USERNAME, "Password": JELLYFIN_ADMIN_PASSWORD}, allowed=(403,))
    jellyfin("POST", "/Startup/RemoteAccess", {"EnableRemoteAccess": True})
    jellyfin("POST", "/Startup/Complete")
    print(f"Jellyfin startup wizard completed with admin {JELLYFIN_ADMIN_USERNAME}", flush=True)


def configure_server_name(token):
    configuration = jellyfin("GET", "/System/Configuration", token=token)
    if configuration.get("ServerName") != JELLYFIN_SERVER_NAME:
        configuration["ServerName"] = JELLYFIN_SERVER_NAME
        jellyfin("POST", "/System/Configuration", configuration, token=token)
        print(f"Jellyfin server name set to {JELLYFIN_SERVER_NAME}", flush=True)


def moonbase_statuses(token):
    return [
        plugin["Status"]
        for plugin in jellyfin("GET", "/Plugins", token=token)
        if plugin["Id"].replace("-", "") == MOONBASE_ID
    ]


def install_moonbase(token):
    repositories = jellyfin("GET", "/Repositories", token=token)
    if all(repository["Url"] != MOONBASE_REPOSITORY for repository in repositories):
        repository = {"Name": "Moonbase", "Url": MOONBASE_REPOSITORY, "Enabled": True}
        jellyfin("POST", "/Repositories", [*repositories, repository], token=token)

    statuses = moonbase_statuses(token)
    if "Active" in statuses:
        return
    if not statuses:
        query = urllib.parse.urlencode({"assemblyGuid": MOONBASE_ID, "repositoryUrl": MOONBASE_REPOSITORY})
        jellyfin("POST", f"/Packages/Installed/Moonbase?{query}", token=token)
        print("Moonbase installed", flush=True)

    jellyfin("POST", "/System/Restart", token=token)
    wait_until("Moonbase to load", lambda: "Active" in moonbase_statuses(token))


def proxy_settings_applied():
    headers = {"X-Forwarded-Proto": "https", "X-Forwarded-Host": "proxy.check"}
    config = call("GET", f"{JELLYFIN_URL}/Moonfin/Web/config.json", headers=headers)
    return (config.get("defaultServerUrl") or "").startswith("https://")


def configure_known_proxies(token):
    network = jellyfin("GET", "/System/Configuration/network", token=token)
    if network.get("KnownProxies") == JELLYFIN_KNOWN_PROXIES:
        return
    network["KnownProxies"] = JELLYFIN_KNOWN_PROXIES
    jellyfin("POST", "/System/Configuration/network", network, token=token)
    print(f"Jellyfin trusts forwarded headers from {', '.join(JELLYFIN_KNOWN_PROXIES)}", flush=True)
    jellyfin("POST", "/System/Restart", token=token)
    wait_until("Jellyfin to apply its proxy settings", proxy_settings_applied)


def connect_seerr():
    wait_until("Seerr", lambda: seerr("GET", "/settings/public", authenticated=False))
    if seerr("GET", "/settings/public", authenticated=False)["mediaServerType"] == SEERR_NOT_CONFIGURED:
        address = urllib.parse.urlsplit(JELLYFIN_URL)
        seerr(
            "POST",
            "/auth/jellyfin",
            {
                "username": JELLYFIN_ADMIN_USERNAME,
                "password": JELLYFIN_ADMIN_PASSWORD,
                "hostname": address.hostname,
                "port": address.port,
                "useSsl": False,
                "urlBase": "",
                "serverType": SEERR_JELLYFIN,
            },
            authenticated=False,
        )
        print("Seerr connected to Jellyfin", flush=True)
    seerr("POST", "/settings/jellyfin", {"externalHostname": JELLYFIN_PUBLIC_URL})
    seerr("POST", "/settings/main", {"applicationUrl": SEERR_PUBLIC_URL})
    seerr("POST", "/settings/initialize")


def configure_moonbase(token):
    path = f"/Plugins/{MOONBASE_ID}/Configuration"
    settings = {"EnableSettingsSync": True, "SeerrEnabled": True, "SeerrUrl": SEERR_URL}
    configuration = jellyfin("GET", path, token=token)
    if any(configuration.get(key) != value for key, value in settings.items()):
        configuration.update(settings)
        jellyfin("POST", path, configuration, token=token)
        print("Moonbase sync and Seerr integration enabled", flush=True)


def wait_for_dependencies():
    wait_until("Sonarr", lambda: sonarr("GET", "/system/status"))
    wait_until("Radarr", lambda: radarr("GET", "/system/status"))
    wait_until("Prowlarr", lambda: prowlarr("GET", "/system/status"))
    wait_until("qBittorrent", qbittorrent_listening)
    wait_until("Bazarr", lambda: bazarr("GET", "/system/status"))


def configure_bazarr():
    requested = ("en", "pt")
    profile_name = "English + Portuguese"
    config = bazarr("GET", "/system/settings")
    settings = config["general"]
    profiles = bazarr("GET", "/system/languages/profiles")
    languages = bazarr("GET", "/system/languages")
    enabled = {language["code2"] for language in languages if language["enabled"]}
    form = {}
    if config["auth"]["password"] != hashlib.md5(ARR_PASSWORD.encode()).hexdigest():
        form["settings-auth-password"] = ARR_PASSWORD
    if not enabled.issuperset(requested):
        form["languages-enabled"] = sorted(enabled.union(requested))

    profile = next((profile for profile in profiles if profile["name"] == profile_name), None)
    if profile is None:
        profile = {
            "profileId": max((profile["profileId"] for profile in profiles), default=0) + 1,
            "name": profile_name,
            "items": [
                {"id": index, "language": code, "hi": "False", "forced": "False",
                 "audio_exclude": "False", "audio_only_include": "False"}
                for index, code in enumerate(requested, 1)
            ],
            "cutoff": None,
            "mustContain": [],
            "mustNotContain": [],
            "originalFormat": False,
            "tag": None,
        }
        form["languages-profiles"] = json.dumps([*profiles, profile])

    profile_id = profile["profileId"]
    for kind in ("serie", "movie"):
        enabled_key = f"{kind}_default_enabled"
        profile_key = f"{kind}_default_profile"
        if not settings[enabled_key] or str(settings[profile_key]) != str(profile_id):
            form[f"settings-general-{enabled_key}"] = "true"
            form[f"settings-general-{profile_key}"] = profile_id

    if form:
        bazarr("POST", "/system/settings", form)
        print(f"Bazarr settings updated: {', '.join(sorted(key for key in form if key != 'settings-auth-password'))}", flush=True)


def ensure_login(api, app):
    host = api("GET", "/config/host")
    if host["username"]:
        return
    host.update(
        {
            "username": ARR_USERNAME,
            "password": ARR_PASSWORD,
            "passwordConfirmation": ARR_PASSWORD,
            "authenticationMethod": "forms",
            "authenticationRequired": "enabled",
        }
    )
    api("PUT", f"/config/host/{host['id']}", host)
    print(f"{app} login {ARR_USERNAME} created", flush=True)


def configure_qbittorrent():
    qbittorrent("/auth/login", {"username": ARR_USERNAME, "password": ARR_PASSWORD})
    preferences = qbittorrent("/app/preferences")
    wanted = {
        "save_path": TORRENTS_PATH,
        "auto_tmm_enabled": True,
        "queueing_enabled": True,
        "max_active_downloads": 12,
        "max_active_torrents": 14,
        "dont_count_slow_torrents": True,
        "max_ratio_enabled": True,
        "max_ratio": 0.0,
        "max_ratio_act": 0,
        "share_limits_mode": "MatchAny",
    }
    if any(preferences.get(key) != value for key, value in wanted.items()):
        qbittorrent("/app/setPreferences", {"json": json.dumps(wanted)})
        print(f"qBittorrent allows {wanted['max_active_downloads']} active downloads, excluding slow torrents, and stops completed torrents", flush=True)
    categories = qbittorrent("/torrents/categories")
    for category in (MOVIES_CATEGORY, TV_CATEGORY):
        if category not in categories:
            qbittorrent("/torrents/createCategory", {"category": category, "savePath": f"{TORRENTS_PATH}/{category}"})
            print(f"qBittorrent category {category} created", flush=True)


def library_with(folders, path):
    return next((folder for folder in folders if path in (location.rstrip("/") for location in folder["Locations"])), None)


def configure_libraries(token):
    libraries = []
    for name, collection, path in (("Movies", "movies", MOVIES_PATH), ("Shows", "tvshows", TV_PATH)):
        folders = jellyfin("GET", "/Library/VirtualFolders", token=token)
        folder = library_with(folders, path)
        if folder is None:
            if any(folder["Name"] == name for folder in folders):
                jellyfin("POST", "/Library/VirtualFolders/Paths?refreshLibrary=true", {"Name": name, "Path": path}, token)
                print(f"Jellyfin library {name} now includes {path}", flush=True)
            else:
                query = urllib.parse.urlencode({"name": name, "collectionType": collection, "paths": path, "refreshLibrary": "true"})
                options = {"LibraryOptions": {"EnableRealtimeMonitor": True}}
                jellyfin("POST", f"/Library/VirtualFolders?{query}", options, token)
                print(f"Jellyfin library {name} added for {path}", flush=True)
            folder = library_with(jellyfin("GET", "/Library/VirtualFolders", token=token), path)
        libraries.append(folder["ItemId"].replace("-", "").lower())
    return libraries


def ensure_seerr_server(kind, name, url, api_key, root, public_url, quality_profile, extra):
    address = urllib.parse.urlsplit(url)
    servers = seerr("GET", f"/settings/{kind}")
    server = next(
        (server for server in servers if server["hostname"] == address.hostname and server["port"] == address.port and not server["is4k"]),
        None,
    )
    profiles = servarr(url, api_key, "v3")("GET", "/qualityprofile")
    profile = next((profile for profile in profiles if profile["name"] == quality_profile), None)
    if profile is None:
        sys.exit(f"{name} has no quality profile named {quality_profile}")
    defaults = {"activeProfileId": profile["id"], "activeProfileName": profile["name"], "isDefault": True, "tagRequests": True}
    if server is not None:
        if any(server.get(key) != value for key, value in defaults.items()):
            config = {key: value for key, value in server.items() if key != "id"}
            seerr("PUT", f"/settings/{kind}/{server['id']}", {**config, **defaults})
            print(f"Seerr {name} default profile set to {quality_profile}", flush=True)
        return
    connection = {"hostname": address.hostname, "port": address.port, "apiKey": api_key, "useSsl": False, "baseUrl": ""}
    details = seerr("POST", f"/settings/{kind}/test", connection)
    directory = next((folder["path"] for folder in details["rootFolders"] if folder["path"].rstrip("/") == root), None)
    if directory is None:
        sys.exit(f"{name} has no root folder {root}")
    seerr(
        "POST",
        f"/settings/{kind}",
        {
            **connection,
            "name": name,
            **defaults,
            "activeDirectory": directory,
            "tags": [],
            "is4k": False,
            "externalUrl": public_url,
            "syncEnabled": True,
            "preventSearch": False,
            **extra,
        },
    )
    print(f"Seerr {name} server added with profile {profile['name']} and root folder {directory}", flush=True)


def seerr_ready():
    settings = seerr("GET", "/settings/public", authenticated=False)
    return settings["initialized"] and settings["mediaServerType"] == SEERR_JELLYFIN


def has_root_folder(url, api_key, root):
    return any(folder["path"].rstrip("/") == root for folder in servarr(url, api_key, "v3")("GET", "/rootfolder"))


def configure_seerr(libraries):
    wait_until("Seerr Jellyfin setup", seerr_ready)
    wait_until("Configarr to add the Radarr root folder", lambda: has_root_folder(RADARR_URL, RADARR_API_KEY, MOVIES_PATH))
    wait_until("Configarr to add the Sonarr root folder", lambda: has_root_folder(SONARR_URL, SONARR_API_KEY, TV_PATH))
    ensure_seerr_server(
        "radarr", "Radarr", RADARR_URL, RADARR_API_KEY, MOVIES_PATH, RADARR_PUBLIC_URL,
        RADARR_QUALITY_PROFILE, {"minimumAvailability": "released"},
    )
    ensure_seerr_server(
        "sonarr",
        "Sonarr",
        SONARR_URL,
        SONARR_API_KEY,
        TV_PATH,
        SONARR_PUBLIC_URL,
        SONARR_QUALITY_PROFILE,
        {"seriesType": "standard", "animeSeriesType": "anime", "enableSeasonFolders": True, "monitorNewItems": "all", "animeTags": []},
    )
    permissions = seerr("GET", "/settings/main")["defaultPermissions"]
    if permissions | SEERR_REQUEST | SEERR_AUTO_APPROVE != permissions:
        seerr("POST", "/settings/main", {"defaultPermissions": permissions | SEERR_REQUEST | SEERR_AUTO_APPROVE})
        print("Seerr default permissions now include request and auto-approve", flush=True)
    synced = {library["id"]: library for library in seerr("POST", "/settings/jellyfin/library/sync")}
    missing = [library for library in libraries if library not in synced]
    if missing:
        sys.exit(f"Seerr did not discover Jellyfin libraries {missing}")
    for library in libraries:
        if not synced[library]["enabled"]:
            seerr("PUT", f"/settings/jellyfin/library/{library}", {"enabled": True})
            print(f"Seerr library {synced[library]['name']} enabled", flush=True)
    seerr("POST", "/settings/jobs/jellyfin-full-scan/run")


try:
    create_media_directories()
    wait_until("Jellyfin", lambda: jellyfin("GET", "/System/Info/Public"))
    complete_wizard()
    token = jellyfin(
        "POST", "/Users/AuthenticateByName", {"Username": JELLYFIN_ADMIN_USERNAME, "Pw": JELLYFIN_ADMIN_PASSWORD}
    )["AccessToken"]
    configure_server_name(token)
    install_moonbase(token)
    configure_known_proxies(token)
    connect_seerr()
    configure_moonbase(token)
    wait_for_dependencies()
    ensure_login(sonarr, "Sonarr")
    ensure_login(radarr, "Radarr")
    ensure_login(prowlarr, "Prowlarr")
    configure_qbittorrent()
    configure_bazarr()
    configure_seerr(configure_libraries(token))
except urllib.error.HTTPError as error:
    sys.exit(redact(f"{error.url} failed with {error.code}: {error.read().decode()}"))
