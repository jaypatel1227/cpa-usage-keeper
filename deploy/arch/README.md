# Personal CLIProxyAPI hub on Arch Linux

Run the gateway and Usage Keeper as two native systemd user services on a single Arch host. Keeper stores request metadata and token history in SQLite. This baseline keeps one-hour session affinity, standard round-robin selection and no extra scheduler. It needs no Docker, external Redis or database server.

## First start

Use your normal login on the target machine. You need curl, Python 3, systemd, sudo, and a recent Tailscale client already signed in with MagicDNS and HTTPS available. If packages are missing, install them on your updated Arch system with `sudo pacman -S --needed python curl git tailscale`. If needed, start `tailscaled` and run `sudo tailscale up`. Check tailnet policy for ports 8317 and 8318. Limit access to trusted personal devices, especially for the dashboard. No Funnel or public listener is needed.

```bash
mkdir -p ~/Projects
cd ~/Projects
git clone --depth 1 https://github.com/jaypatel1227/cpa-usage-keeper.git
cd cpa-usage-keeper/deploy/arch
sudo loginctl enable-linger "$USER"
python3 hub.py up
```

Linger keeps user services running after logout and on boot. The installer first starts loopback services, checks authentication, then uses sudo to configure two [Tailscale Serve](https://tailscale.com/docs/reference/tailscale-cli/serve) routes. Follow any HTTPS enablement prompt. It checks both ports for conflicting rules before changing either. If the second step fails, fix the reported issue and rerun `python3 hub.py up`. Existing secrets, configuration, logins and usage history persist. Use `install` instead of `up` for local-only setup, then `serve` to add the two routes later.

| Service | Local address | Tailnet via HTTPS |
|---|---|---|
| CLIProxyAPI | 127.0.0.1:18317 | port 8317, /v1/ only |
| Keeper | 127.0.0.1:18318 | port 8318, / |

The management API stays local. The [Usage Keeper dashboard](https://github.com/Willxup/cpa-usage-keeper/tree/v2.2.3) has administrator privileges. The proxy control panel is disabled. Keeper's separate link back to the CPA panel is therefore unused.

## Connect an account and verify

For an existing installation, run the helper from the Keeper checkout on the Arch host. Your CLIProxyAPI checkout can stay alongside it in ~/Projects. The helper uses the running installation in ~/.local/share/cpa-hub, so no reinstall or restart is needed.

```bash
cd ~/Projects/cpa-usage-keeper
git pull --ff-only
python3 deploy/arch/hub.py accounts
python3 deploy/arch/hub.py connect
```

The first command after the pull lists provider and status counts without emails or tokens. The second offers Codex, Grok Build (xAI) and Devin in turn, skipping existing providers even during cooldowns. Decline any you do not want. Complete device authorization for Codex and Grok in your browser. Paste the Devin authorization code only into its terminal prompt. To add another account or renew an existing one, use `python3 deploy/arch/hub.py codex`, `grok` or `devin` individually. Run `accounts` again to confirm.

For dashboard access and health checks, the original installed copy still works.

```bash
cd ~/.local/share/cpa-hub
python3 hub.py urls
python3 hub.py password
python3 hub.py check
python3 hub.py check-tailnet
```

Use the password at the Keeper URL. Use only accounts and clients permitted by your provider. For a headless Claude login, forward local port 54545 to the host's loopback port 54545 via SSH before running `python3 hub.py claude`. Alternatively, configure an upstream API key locally in config.yaml per the [v8 schema](https://github.com/router-for-me/CLIProxyAPI/blob/v8.1.31/config.example.yaml). Never put provider secrets in a Git checkout.

Zero models before connecting a provider is expected. The checks exercise unauthenticated rejection, authenticated model listing, dashboard load, login and collector status. The tailnet check also expects management paths to be absent. If the host cannot connect to its own Serve address, verify from a second device. Check TLS setup and policy if access fails. Neither check spends model tokens.

## First real request from T3 Code

Run `python3 hub.py client` privately on the host for the client key. Use that key for inference. Keep it separate from both the Keeper password and the management secret. On the machine running the Codex provider, add this to a separate Codex home or merge with existing config.toml. Keep top-level settings before tables. Replace the sample URL with the API base printed by `urls`.

```toml
model_provider = "home_hub"

[model_providers.home_hub]
name = "Home hub"
base_url = "https://HOST.TAILNET.ts.net:8317/v1"
wire_api = "responses"
env_key = "CPA_CLIENT_KEY"
requires_openai_auth = false
supports_websockets = true
```

Set CPA_CLIENT_KEY securely in the environment that launches Codex. To test in a Bash shell without changing normal sign-in, save this TOML to ~/.codex-hub/config.toml and run the following in the same shell.

```bash
read -rsp 'Hub client key: ' CPA_CLIENT_KEY
echo
export CPA_CLIENT_KEY
CODEX_HOME="$HOME/.codex-hub" codex
```

Choose a returned model and ask for a one-word reply. This uses real quota. Verify the request in Keeper's request history after a few seconds. A models lookup alone is not an inference event. Use **Use existing CLI** in T3 Code and make the same config and environment available to its provider process. Adding a T3 usage source alone will not route prompts. This setup deliberately omits remote management and T3's optional admin-key hub integration. [Codex provider configuration](https://developers.openai.com/codex/config-advanced/) · [T3 usage docs](https://github.com/pingdotgg/t3code/blob/main/docs/user/usage.md)

## Operations

```bash
cd ~/.local/share/cpa-hub
systemctl --user status cpa-hub cpa-keeper
journalctl --user -u cpa-hub -u cpa-keeper -n 40 --no-pager
systemctl --user restart cpa-hub cpa-keeper
```

The private directory holds config.yaml, keeper.env, secrets.json, auth/, binaries and data/. Keeper retains SQLite backups there. Treat the entire directory as sensitive. Stop both services before making a filesystem copy. Do not publish raw logs or backup files.

To remove the two matching Serve routes and stop the services while retaining history and credentials, run the following. Do not reset all of Serve. Linger is a user-wide setting and can be left enabled.

```bash
cd ~/.local/share/cpa-hub
python3 hub.py unserve
systemctl --user disable --now cpa-keeper cpa-hub
```

## Source and tests

The installer pins checksummed upstream [CLIProxyAPI v8.1.31](https://github.com/router-for-me/CLIProxyAPI/releases/tag/v8.1.31) and [Keeper v2.2.3](https://github.com/Willxup/cpa-usage-keeper/releases/tag/v2.2.3) Linux releases for x86_64 and aarch64. This runs stock releases. Local source edits need a rebuild and binary replacement. The matching proxy source is on [main](https://github.com/jaypatel1227/CLIProxyAPI/tree/main). Run `python3 -B -m unittest -v` in deploy/arch for offline installer tests.
