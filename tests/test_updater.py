import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import updater  # noqa: E402


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        f.write(text)


class UpdaterTest(unittest.TestCase):
    def test_versions(self):
        self.assertTrue(updater.is_newer("v1.4.0", "1.3.2"))
        self.assertTrue(updater.is_newer("v1.10.0", "1.9.9"))
        self.assertFalse(updater.is_newer("v1.3.2", "1.3.2"))
        self.assertFalse(updater.is_newer("v1.3.1", "1.3.2"))

    def test_notes_cover_every_version_since_the_installed_one(self):
        log = "# Changelog\nintro\n\n## 1.1.0 (d)\n- c\n\n## 1.0.4 (d)\n- b\n\n## 1.0.3 (d)\n- a\n"
        self.assertEqual(updater.changes(log, "1.0.3", "1.1.0"), "## 1.1.0 (d)\n- c\n\n## 1.0.4 (d)\n- b")
        self.assertEqual(updater.changes(log, "1.1.0", "1.1.0"), "")
        with tempfile.TemporaryDirectory() as d:
            here, updater.HERE = updater.HERE, d
            try:
                write(f"{d}/CHANGELOG.md", log)
                self.assertEqual(updater.whats_new("1.0.4")["notes"], "## 1.0.4 (d)\n- b")
                self.assertEqual(updater.whats_new("1.0.3")["notes"], "## 1.0.3 (d)\n- a")
            finally:
                updater.HERE = here

    def test_copy_keeps_settings_and_sign_ins(self):
        with tempfile.TemporaryDirectory() as src, tempfile.TemporaryDirectory() as dest:
            write(f"{src}/menubar.py", "new")
            write(f"{src}/docs/a.png", "img")
            write(f"{src}/config.json", "release default")
            write(f"{src}/.secrets/x", "release")
            write(f"{dest}/menubar.py", "old")
            write(f"{dest}/config.json", "mine")
            write(f"{dest}/.secrets/x", "mine")
            changed = updater.copy_release(src, dest)
            self.assertEqual(sorted(changed), ["docs/a.png", "menubar.py"])
            self.assertEqual(open(f"{dest}/menubar.py").read(), "new")
            self.assertEqual(open(f"{dest}/config.json").read(), "mine")
            self.assertEqual(open(f"{dest}/.secrets/x").read(), "mine")
            self.assertEqual(updater.copy_release(src, dest), [])

    def test_tells_once_per_version_when_automatic_installs_are_off(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(updater, "HERE", d), \
                mock.patch.object(updater, "LOG", f"{d}/logs/update.log"), \
                mock.patch.object(updater, "notify") as notify, mock.patch.object(updater, "install") as install, \
                mock.patch.object(updater, "latest", return_value="v1.3.0") as latest:
            write(f"{d}/version.py", '__version__ = "1.2.0"')
            write(f"{d}/config.json", '{"auto_update": false}')
            updater.main(["--auto"])
            updater.main(["--auto"])
            self.assertEqual(notify.call_count, 1)
            self.assertIn("1.3.0", notify.call_args[0][0])
            latest.return_value = "v1.3.1"
            updater.main(["--auto"])
            self.assertEqual(notify.call_count, 2)
            with open(f"{d}/update.json") as f:
                self.assertEqual(f.read(), '{"available": "1.3.1"}')
            install.assert_not_called()
            write(f"{d}/version.py", '__version__ = "1.3.1"')  # installed by hand
            updater.main(["--auto"])
            self.assertFalse(os.path.exists(f"{d}/update.json"))
            latest.return_value = "v1.4.0"
            write(f"{d}/config.json", "{}")                    # automatic installs back on
            updater.main(["--auto"])
            install.assert_called_once_with("v1.4.0")
            self.assertEqual(notify.call_count, 2)

    def test_waits_while_a_car_charges(self):
        with tempfile.TemporaryDirectory() as d:
            here, updater.HERE = updater.HERE, d
            try:
                write(f"{d}/status.json", '{"mode": "solar", "cars": []}')
                self.assertEqual(updater.busy(), "a car is charging")
                write(f"{d}/status.json", '{"mode": "idle", "cars": [{"charging": false}]}')
                self.assertIsNone(updater.busy())
            finally:
                updater.HERE = here


if __name__ == "__main__":
    unittest.main()
