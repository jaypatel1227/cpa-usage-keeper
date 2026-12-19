#!/usr/bin/env python3
"""Single-user CLIProxyAPI + Keeper on Arch. No root daemon or Docker required."""
import hashlib, http.cookiejar, json, os, platform, secrets, shutil, socket
import subprocess, sys, tarfile, tempfile, time, urllib.error, urllib.request
from collections import Counter
from pathlib import Path

ROOT = Path.home() / ".local/share/cpa-hub"
UNITS = Path.home() / ".config/systemd/user"
SERVICES = ("cpa-hub.service", "cpa-keeper.service")
PROXY, KEEPER = "http://127.0.0.1:18317", "http://127.0.0.1:18318"
MOUNTS = {8317: ("/v1/", PROXY + "/v1/"), 8318: ("/", KEEPER)}
RELEASES = {
    "cli-proxy-api": ("router-for-me/CLIProxyAPI", "v8.1.31", "CLIProxyAPI_8.1.31_linux_{}.tar.gz", {
        "x86_64": ("amd64", "bda7e6a0c1f706afeef2034e4493972c2422a53748c3d843543ec4ea4aca3bb6"),
        "aarch64": ("aarch64", "a7c829d109a723defd29961f2a5f372c625cacadb30eb68658f4656770993b23")}),
    "cpa-usage-keeper": ("Willxup/cpa-usage-keeper", "v2.2.3", "cpa-usage-keeper_v2.2.3_linux_{}.tar.gz", {
        "x86_64": ("amd64", "c1e802b261d2b3d6477ad82a825c4d17ebda3d456af52352115e1dcad1a57082"),
        "aarch64": ("arm64", "31fcfb5bf17e16aa2e6c397786f27ebc1f8927218b0c8f8803efd94aa757a731")})
}

def run(*args, capture=False):
    return subprocess.run(args, check=True, text=True,
                          stdout=subprocess.PIPE if capture else None).stdout

def require(ok, reason):
    if not ok:
        raise SystemExit(reason)

def write(path, data, mode=0o600):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        f.write(data.encode())
    os.chmod(f.name, mode)
    os.replace(f.name, path)

def unpack(archive, target, digest):
    with archive.open("rb") as f:
        h = hashlib.sha256()
        for block in iter(lambda: f.read(1024*1024), b""):
            h.update(block)
    require(h.hexdigest() == digest, "Release checksum mismatch for " + target.name)
    with tarfile.open(archive, "r:gz") as t:
        member, = [m for m in t if m.isfile() and Path(m.name).name == target.name]
        tmp = archive.parent / target.name
        with tmp.open("wb") as out:
            shutil.copyfileobj(t.extractfile(member), out)
        tmp.chmod(0o700)
        os.replace(tmp, target)

def binaries():
    arch = platform.machine()
    for name, (repo, tag, template, platforms) in RELEASES.items():
        require(arch in platforms, "Supported Linux architectures: x86_64 and aarch64")
        flavor, sha = platforms[arch]
        path = ROOT / "bin" / name
        marker = path.with_suffix(".release")
        if path.is_file() and marker.is_file() and marker.read_text() == sha:
            continue
        with tempfile.TemporaryDirectory(dir=path.parent) as temp:
            archive = Path(temp) / template.format(flavor)
            url = f"https://github.com/{repo}/releases/download/{tag}/{archive.name}"
            print("Downloading", repo, tag, flush=True)
            run("curl", "-q", "-fLsS", "--retry", "3", "--proto", "=https",
                "--proto-redir", "=https", "-o", archive, url)
            unpack(archive, path, sha)
            write(marker, sha)

def credentials():
    return json.loads((ROOT / "secrets.json").read_text())

def configure():
    keyfile = ROOT / "secrets.json"
    cfg, env = ROOT / "config.yaml", ROOT / "keeper.env"
    if not keyfile.exists():
        require(not cfg.exists() and not env.exists(), "Missing secrets.json. Restore it before continuing.")
        write(keyfile, json.dumps({k: secrets.token_hex(32) for k in ("client", "management", "password")}))
    keys = credentials()
    if not cfg.exists():
        write(cfg, f"""config-version: 8
server:
  host: "127.0.0.1"
  port: 18317
  trusted-proxies: ["127.0.0.1", "::1"]
management:
  allow-remote: false
  secret-key: "{keys['management']}"
  disable-control-panel: true
access:
  api-keys: ["{keys['client']}"]
oauth:
  auth-dir: {json.dumps(str(ROOT / "auth"))}
routing:
  strategy: round-robin
  session-affinity: true
  session-affinity-ttl: 1h
observability:
  logs:
    request-log: false
  usage:
    usage-statistics-enabled: true
    redis-usage-queue-retention-seconds: 3600
""")
    if not env.exists():
        zone = str(Path("/etc/localtime").resolve()).partition("/zoneinfo/")[2] or "UTC"
        write(env, f"""CPA_BASE_URL={PROXY}
TZ={zone}
CPA_MANAGEMENT_KEY={keys['management']}
APP_HOST=127.0.0.1
APP_PORT=18318
WORK_DIR=./data
AUTH_ENABLED=true
LOGIN_PASSWORD={keys['password']}
HIDE_API_KEY_PLAINTEXT=true
CPA_REQUEST_LOG_ACCESS_ENABLED=false
RANKING_ENABLED=false
TRUSTED_PROXY_CIDRS=127.0.0.1/32
BACKUP_ENABLED=true
""")

def unit(cmd, extra="", after_start=""):
    return f"""# Managed by cpa-hub
[Unit]
Description=Personal {cmd.split()[0]}
{extra}
[Service]
WorkingDirectory=%h/.local/share/cpa-hub
ExecStart="%h/.local/share/cpa-hub/bin/{cmd.split()[0]}" {cmd.split(' ', 1)[1]}
{after_start}
Restart=on-failure
RestartSec=5
UMask=0077
NoNewPrivileges=yes
[Install]
WantedBy=default.target
"""

def install():
    require(sys.platform == "linux" and os.geteuid() != 0, "Run as your normal Linux user.")
    run("systemctl", "--user", "show", "--property=Version", capture=True)
    for name, port in zip(SERVICES, (18317, 18318)):
        file = UNITS / name
        require(not file.is_symlink() and (not file.exists() or file.read_text().startswith("# Managed by cpa-hub\n")),
                "Refusing to replace " + str(file))
        if not file.exists():
            with socket.socket() as sock:
                sock.bind(("127.0.0.1", port))
    for path in (ROOT, ROOT/"auth", ROOT/"bin", ROOT/"data", UNITS):
        path.mkdir(mode=0o700, parents=True, exist_ok=True)
    ROOT.chmod(0o700)
    binaries()
    configure()
    write(ROOT/"hub.py", Path(__file__).read_text(), 0o700)
    # A 401 also means the proxy is listening. Wait before Keeper's first sync.
    wait = ("ExecStartPost=/usr/bin/curl -q -sS --noproxy '*' --retry-connrefused "
            "--retry 10 --retry-delay 1 --max-time 3 -o /dev/null " + PROXY + "/v1/models")
    write(UNITS/SERVICES[0], unit("cli-proxy-api -config config.yaml", after_start=wait))
    write(UNITS/SERVICES[1], unit("cpa-usage-keeper --env keeper.env", "After=cpa-hub.service"))
    run("systemctl", "--user", "daemon-reload")
    run("systemctl", "--user", "enable", "--now", *SERVICES)
    if run("loginctl", "show-user", str(os.getuid()), "-p", "Linger", "--value", capture=True).strip() != "yes":
        print('For boot and logout persistence run: sudo loginctl enable-linger "$USER"')
    check()

class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None

def request(url, key=None, status=200, client=None, body=None):
    opener = client or urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
    headers = {"Authorization":"Bearer " + key} if key else {}
    if body is not None:
        headers["Content-Type"] = "application/json"
        headers["X-CPA-Usage-Keeper-Request"] = "fetch"
        body = json.dumps(body).encode()
    try:
        with opener.open(urllib.request.Request(url, headers=headers, data=body), timeout=5) as r:
            code, raw = r.status, r.read()
    except urllib.error.HTTPError as e:
        code, raw = e.code, b""
    if code != status:
        raise RuntimeError(f"{url} returned {code}, expected {status}")
    return raw

def check(proxy=PROXY, keeper=KEEPER):
    keys = credentials()
    for n in range(45):
        try:
            request(keeper+"/readyz")
            request(proxy+"/v1/models", status=401)
            models = json.loads(request(proxy+"/v1/models", keys["client"]))["data"]
            break
        except (OSError, RuntimeError):
            if n == 44:
                raise
            time.sleep(1)
    if proxy == PROXY:
        request(proxy+"/v8/management/config/config-version", keys["management"])
    else:
        for version in ("v0", "v8"):
            request(proxy+"/"+version+"/management/config/config-version", status=404)
    request(keeper+"/api/v1/status", status=401)
    require(b"<html" in request(keeper+"/").lower(), "Dashboard HTML missing")
    session = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect(),
        urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
    request(keeper+"/api/v1/auth/login", client=session, body={"password":keys["password"]}, status=204)
    status = json.loads(request(keeper+"/api/v1/status", client=session))
    request(keeper+"/api/v1/auth/logout", client=session, body={}, status=204)
    require(status.get("running"), "Keeper collector not running. Check cpa-keeper.service logs.")
    print(f"OK: {proxy}/v1/models ({len(models)} models), client authentication, Keeper login and collector.")
    if not models:
        print("No models yet. Connect a provider, then run check again.")

def tailhost():
    state = json.loads(run("tailscale", "status", "--json", capture=True))
    require(state.get("BackendState") == "Running", "Start tailscaled and sign in first.")
    host = state["Self"]["DNSName"].rstrip(".")
    require(host.endswith(".ts.net"), "Enable MagicDNS and HTTPS on this tailnet.")
    return host

def plan(host, enable):
    current = json.loads(run("tailscale", "serve", "status", "--json", capture=True)) or {}
    changes = []
    for port, (mount, upstream) in MOUNTS.items():
        name = f"{host}:{port}"
        web = current.get("Web") or {}
        handlers = web.get(name, {}).get("Handlers", {})
        inuse = str(port) in (current.get("TCP") or {}) or any(s.endswith(f":{port}") for s in web)
        ours = (handlers == {mount: {"Proxy": upstream}} and
                (current.get("TCP") or {}).get(str(port), {}).get("HTTPS") is True)
        for temp in (current.get("Foreground") or {}).values():
            require(str(port) not in (temp.get("TCP") or {}), f"Port {port} in foreground use.")
        require(not (current.get("AllowFunnel") or {}).get(name), f"Funnel already configured on {port}. Stopping.")
        require(not inuse or ours, f"Port {port} already has a different Serve rule. Nothing changed.")
        if bool(inuse) != enable:
            changes.append((port, mount, upstream))
    return changes

def serve(enable):
    host = tailhost()
    for port, mount, upstream in plan(host, enable):
        cmd = ["sudo", "tailscale", "serve", "--bg", f"--https={port}"]
        if mount != "/":
            cmd.append("--set-path="+mount)
        run(*cmd, upstream if enable else "off")
    if enable:
        urls(host)

def urls(host):
    print(f"Keeper     https://{host}:8318/\nAPI base   https://{host}:8317/v1")
    print("Retrieve separately with: python3 hub.py password  or  python3 hub.py client")

LOGINS = {
    "codex": ("Codex", "-codex-device-login"),
    "xai": ("Grok Build (xAI)", "-xai-login"),
    "devin": ("Devin", "-devin-login"),
    "claude": ("Claude", "-claude-login"),
}

def accounts():
    """Show just provider and status counts. Keep all identifiers on the host."""
    require((ROOT / "secrets.json").is_file(),
            f"No hub found at {ROOT}. Run this on the Arch host as the user who installed it.")
    data = json.loads(request(PROXY+"/v8/management/credentials", credentials()["management"]))
    require("files" in data, "Unexpected credentials response.")
    counts = Counter()
    for row in data["files"] or []:
        provider = (row.get("provider") or row.get("type") or "unknown").lower()
        state = (row.get("status") or "unknown").lower()
        if row.get("disabled"):
            state = "disabled"
        elif row.get("unavailable"):
            state = "unavailable"
        counts[provider, state] += 1
    print("Hub accounts" if counts else "No hub accounts connected yet.")
    for (provider, state), count in sorted(counts.items()):
        name = LOGINS.get(provider, (provider,))[0]
        print(f"  {count}  {name}  ({state})" if (name+state).isprintable() else "  Unknown entry")
    return counts

def login(provider):
    import termios
    require((ROOT/"bin/cli-proxy-api").is_file() and (ROOT/"config.yaml").is_file(),
            f"Missing hub files in {ROOT}. Run this on the Arch host as the installer user.")
    attrs = None
    if provider == "devin":
        require(sys.stdin.isatty(), "Use an interactive terminal for Devin.")
        print("Paste the browser authorization code only at the Devin prompt. Input is hidden.", flush=True)
        attrs = termios.tcgetattr(sys.stdin)
        hidden = attrs.copy()
        hidden[3] &= ~termios.ECHO
        termios.tcsetattr(sys.stdin, termios.TCSADRAIN, hidden)
    try:
        subprocess.run([ROOT/"bin/cli-proxy-api", "-config", "config.yaml",
                        LOGINS[provider][1], "-no-browser"], cwd=ROOT, check=True)
    finally:
        if attrs is not None:
            termios.tcsetattr(sys.stdin, termios.TCSADRAIN, attrs)
            print()

def connect():
    current = accounts()
    for provider in ("codex", "xai", "devin"):
        name = LOGINS[provider][0]
        if any(key == provider for key, _ in current):
            print(f"{name} already configured. Skipping. To sign in again, use hub.py {provider}.")
            continue
        if input(f"Connect {name}? [y/N] ").strip().lower() not in ("y", "yes"):
            continue
        try:
            login(provider)
        except subprocess.CalledProcessError:
            print(f"{name} login failed. You can retry it separately.")
            continue
        time.sleep(2)
        current = accounts()
        if not any(key == provider for key, _ in current):
            print(f"No {name} entry yet. Recheck accounts before retrying.")

def main():
    os.umask(0o077)
    arg = sys.argv[1] if len(sys.argv) == 2 else ""
    if arg in ("install", "up"):
        install()
        if arg == "up":
            serve(True)
    elif arg in ("serve","unserve"):
        serve(arg == "serve")
    elif arg == "urls":
        urls(tailhost())
    elif arg == "check":
        check()
    elif arg == "check-tailnet":
        host = tailhost()
        require(not plan(host, True), "Missing Serve routes. Run up first.")
        check(f"https://{host}:8317", f"https://{host}:8318")
    elif arg in ("client", "password"):
        print(credentials()[arg])
    elif arg == "accounts":
        accounts()
    elif arg == "connect":
        connect()
    elif arg in LOGINS or arg == "grok":
        login("xai" if arg == "grok" else arg)
    else:
        sys.exit("Usage: python3 hub.py up|install|serve|unserve|check|check-tailnet|urls|client|password|accounts|connect|codex|grok|xai|devin|claude")

if __name__ == "__main__":
    try:
        main()
    except (OSError, subprocess.CalledProcessError, RuntimeError, ValueError) as e:
        sys.exit(f"{e}\nInspect: journalctl --user -u cpa-hub -u cpa-keeper -n 40 --no-pager")
