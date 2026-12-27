"""Regression tests use fake accounts, a temporary database and no network."""
import sqlite3
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import login_helper
import widget_account as accounts


class AccountTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.db = Path(folder.name) / "test data.sqlite"
        self.config = SimpleNamespace(mode="not_configured", region="ru", database_path=self.db)
        self.mock("load_config", self.config)
        self.default = self.mock("load_mi_fitness_token", (None, None))
        self.secret = self.mock("load_api_key_secret", "test-only")

    def mock(self, name, result):
        p = patch.object(accounts, name, return_value=result)
        self.addCleanup(p.stop)
        return p.start()

    def add(self, uid="a", region="cn", key="sample", used=1, revoked=0, label="qr-login"):
        db = sqlite3.connect(self.db)
        try:
            db.execute("CREATE TABLE IF NOT EXISTS api_keys "
                       "(user_id, region, key, last_used_at, revoked, label, created_at)")
            db.execute("INSERT INTO api_keys VALUES (?,?,?,?,?,?,1)",
                       (uid, region, key, used, revoked, label))
            db.commit()
        finally:
            db.close()

    def test_missing_database_is_not_created(self):
        self.assertFalse(login_helper.logged_in())
        self.assertFalse(self.db.exists())

    def test_qr_account_and_region(self):
        self.add()
        self.assertEqual(accounts.widget_account(), accounts.Account("a", "test-only", "cn"))
        self.assertTrue(login_helper.logged_in())
        self.assertNotIn("test-only", repr(accounts.widget_account()))

    def test_default_account_takes_priority(self):
        self.add()
        self.default.return_value = ("default", "example")
        self.assertEqual(accounts.widget_account(), accounts.Account("default", "example", "ru"))
        self.secret.assert_not_called()

    def test_incomplete_default_does_not_switch(self):
        self.add()
        self.default.return_value = ("default", None)
        self.assertIsNone(accounts.widget_account())
        self.default.return_value = (None, None)
        self.config.mode = "mi_fitness_cloud"
        self.assertIsNone(accounts.widget_account())

    def test_unused_revoked_or_manual_keys_are_ignored(self):
        self.add(used=None)
        self.add(revoked=1)
        self.add(label="manual")
        self.assertIsNone(accounts.widget_account())
        self.secret.assert_not_called()

    def test_same_account_rescan_uses_last_active_key(self):
        self.add()
        self.add(key="second", used=2)
        self.assertTrue(login_helper.logged_in())
        self.secret.assert_called_once_with("second")

    def test_ambiguous_accounts_are_not_selected(self):
        self.add()
        self.add(uid="b")
        with self.assertRaises(accounts.MultipleAccounts):
            accounts.widget_account()
        self.assertFalse(login_helper.logged_in())
        self.secret.assert_not_called()

    def test_missing_keyring_item(self):
        self.add()
        self.secret.return_value = None
        self.assertFalse(login_helper.logged_in())

    def test_install_skips_login_when_signed_in(self):
        self.add()
        with patch("sys.argv", ["login_helper.py", "--if-needed"]), patch("subprocess.Popen") as spawn:
            login_helper.main()
            spawn.assert_not_called()


class DashboardTests(unittest.TestCase):
    def test_opens_only_after_ready_and_stops_after_login(self):
        server = SimpleNamespace(poll=lambda: None)
        with patch.object(login_helper, "dashboard_ready", side_effect=[False, True]), \
                patch.object(login_helper, "logged_in", return_value=True), \
                patch("time.sleep"), patch("webbrowser.open", return_value=True) as browser:
            login_helper.wait_for_login(server, False)
            browser.assert_called_once_with("http://127.0.0.1:8322/#access")

    def test_no_browser_when_dashboard_exits(self):
        server = SimpleNamespace(poll=lambda: 1)
        with patch("webbrowser.open") as browser, self.assertRaises(RuntimeError):
            login_helper.wait_for_login(server, False)
        browser.assert_not_called()


if __name__ == "__main__":
    unittest.main()
