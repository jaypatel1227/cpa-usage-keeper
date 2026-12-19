"""Offline tests for the installer. Run with python3 -B -m unittest."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import hub

class TestHub(unittest.TestCase):
    def test_preserves_local_files(self):
        with tempfile.TemporaryDirectory() as d, patch.object(hub, "ROOT", Path(d)):
            hub.configure()
            keys = hub.credentials()
            self.assertEqual(len(set(keys.values())), 3)
            for path in Path(d).iterdir():
                self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            cfg = Path(d) / "config.yaml"
            cfg.write_text("local changes")
            hub.configure()
            self.assertEqual(hub.credentials(), keys)
            self.assertEqual(cfg.read_text(), "local changes")

    def test_bad_digest_fails_closed(self):
        with tempfile.TemporaryDirectory() as d:
            archive, target = Path(d)/"archive", Path(d)/"binary"
            archive.write_bytes(b"bad")
            with self.assertRaises(SystemExit):
                hub.unpack(archive, target, "0"*64)
            self.assertFalse(target.exists())

    @patch("hub.run")
    def test_serve_changes(self, run):
        host = "node.test.ts.net"
        conf = {"TCP": {"443": {"HTTPS": True}}, "Web": {}}
        run.return_value = json.dumps(conf)
        self.assertEqual(len(hub.plan(host, True)), 2)
        for port, (mount, target) in hub.MOUNTS.items():
            conf["TCP"][str(port)] = {"HTTPS": True}
            conf["Web"][host+":"+str(port)] = {"Handlers": {mount: {"Proxy": target}}}
        run.return_value = json.dumps(conf)
        self.assertEqual(hub.plan(host, True), [])
        self.assertEqual([item[0] for item in hub.plan(host, False)], [8317,8318])
        for change in ({"AllowFunnel": {host+":8318": True}}, {"Web": {}},
                       {"Foreground": {"busy":{"TCP":{"8317":{"HTTPS": True}}}}}):
            run.return_value = json.dumps({**conf, **change})
            for enable in (True, False):
                with self.assertRaises(SystemExit):
                    hub.plan(host, enable)

    @patch("hub.run")
    def test_serve_commands(self, run):
        run.side_effect = [json.dumps({"BackendState":"Running","Self":{"DNSName":"box.test.ts.net."}}),
                           "{}", "", ""]
        with patch("hub.urls"):
            hub.serve(True)
        self.assertEqual(run.call_args_list[-2].args, ("sudo", "tailscale", "serve", "--bg",
            "--https=8317", "--set-path=/v1/", "http://127.0.0.1:18317/v1/"))
        self.assertEqual(run.call_args_list[-1].args, ("sudo", "tailscale", "serve", "--bg",
            "--https=8318", "http://127.0.0.1:18318"))

    def test_accounts_redacts_identity_and_respects_status(self):
        records = [{"provider": "codex", "status":"active", "email":"private@example.org"},
                   {"type":"xai", "status":"active", "unavailable":True},
                   {"provider":"devin", "status":"active", "disabled":True}]
        with tempfile.TemporaryDirectory() as d, patch.object(hub, "ROOT", Path(d)):
            hub.configure()
            with patch("hub.request", return_value=json.dumps({"files":records})), patch("builtins.print") as out:
                self.assertEqual(hub.accounts(), {("codex","active"):1, ("xai","unavailable"):1, ("devin","disabled"):1})
                self.assertNotIn("private@example.org", str(out.call_args_list))

    @patch("builtins.print")
    @patch("hub.time.sleep")
    @patch("builtins.input", side_effect=["y","n"])
    @patch("hub.login")
    @patch("hub.accounts", side_effect=[{("codex","unavailable"):1},{("codex","unavailable"):1,("xai","active"):1}])
    def test_connect_skips_existing_and_honors_decline(self, accounts, login, prompt, sleep, out):
        hub.connect()
        login.assert_called_once_with("xai")
        self.assertEqual(accounts.call_count, 2)
        self.assertEqual(prompt.call_count, 2)

    @patch("hub.subprocess.run")
    def test_login_uses_runtime_not_repo(self, run):
        with tempfile.TemporaryDirectory() as d, patch.object(hub, "ROOT", Path(d)):
            root = Path(d)
            (root/"bin").mkdir()
            (root/"bin/cli-proxy-api").touch()
            (root/"config.yaml").touch()
            for name, flag in [("codex","-codex-device-login"),("grok","-xai-login"),("claude","-claude-login")]:
                with patch("sys.argv", ["deploy/arch/hub.py", name]):
                    hub.main()
                run.assert_called_with([root/"bin/cli-proxy-api", "-config", "config.yaml", flag, "-no-browser"], cwd=root, check=True)
