#!/usr/bin/env python3
"""Tests of the servers this repository builds. They build and fetch nothing:
`python3 tools/test_servers.py`."""

import json
import pathlib
import sys
import tempfile
import tomllib
import unittest
import zipfile

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import drivers  # noqa: E402
import pack_server  # noqa: E402
import registry  # noqa: E402

SERVERS = pack_server.ROOT / "servers"
DRIVERS = pack_server.ROOT / "drivers"


class Servers(unittest.TestCase):
    def test_a_package_is_what_its_entry_says(self):
        for folder in SERVERS.iterdir():
            manifest = json.loads((folder / "package.json").read_text())
            self.assertEqual(f"{manifest['publisher']}.{manifest['name']}", folder.name)
            upstream = tomllib.loads((folder / "upstream.toml").read_text())
            self.assertRegex(upstream["commit"], "^[0-9a-f]{40}$")
            path = registry.ENTRIES / f"{folder.name}.toml"
            # the entry comes once there is a package to pin, and pins the one that
            # was released last
            if not path.exists():
                continue
            entry = registry.read_entry(path)
            self.assertEqual(entry["server"]["program"], f"server/{manifest['name']}")

    def test_a_drivers_package_is_what_its_source_and_its_entry_say(self):
        for made in DRIVERS.glob("*/package.json"):
            folder = made.parent
            manifest = json.loads(made.read_text())
            self.assertEqual(f"{manifest['publisher']}.{manifest['name']}", folder.name)
            made = tomllib.loads((folder / "Cargo.toml").read_text())
            self.assertEqual(made["package"]["version"], manifest["version"])
            self.assertEqual(made["bin"][0]["name"], manifest["name"])
            # what PiGit is told of the database, as it is released or as it will be
            path = registry.ENTRIES / f"{folder.name}.toml"
            said = tomllib.loads((path if path.exists() else folder / "entry.toml").read_text())
            self.assertEqual(said["id"], folder.name)
            driver = registry.read_driver(said["driver"])
            self.assertEqual(driver["program"], f"driver/{manifest['name']}")
            self.assertEqual((folder / "icon.svg").is_file(), driver.get("icon") == "driver/icon.svg")
            self.assertFalse(path.exists() and (folder / "entry.toml").exists(), "it is said once")

    def test_a_tag_is_of_one_driver_and_a_change_of_those_it_touches(self):
        there = {"pigit.a-driver": "0.1.0", "pigit.b-driver": "0.2.0"}
        self.assertEqual(drivers.tagged("refs/tags/driver-pigit.b-driver-0.2.0", there), ["pigit.b-driver"])
        for other in ("driver-pigit.b-driver-0.1.0", "driver-pigit.c-driver-0.1.0", "driver-pigit.b-driver"):
            with self.assertRaises(SystemExit, msg=other):
                drivers.tagged(f"refs/tags/{other}", there)
        self.assertEqual(drivers.changed(["drivers/pigit.a-driver/src/run.rs", "README.md"], there), ["pigit.a-driver"])
        self.assertEqual(drivers.changed(["drivers/shared/src/run.rs"], there), list(there))
        self.assertEqual(drivers.changed(["docs/database-drivers.md"], there), [])
        # each of those that are here can be released as it is
        for name, version in drivers.versions().items():
            self.assertEqual(drivers.tagged(f"refs/tags/driver-{name}-{version}", drivers.versions()), [name])

    def test_the_same_files_give_the_same_package(self):
        with tempfile.TemporaryDirectory() as folder:
            folder = pathlib.Path(folder)
            (folder / "notices" / "a").mkdir(parents=True)
            (folder / "notices" / "a" / "LICENSE").write_text("free")
            (folder / "sqls").write_bytes(b"a program")
            made = []
            for name in ("one.vsix", "two.vsix"):
                source = SERVERS / "pigit.sqls"
                pack_server.pack(source, folder / "sqls", folder / "notices", folder / name)
                made.append((folder / name).read_bytes())
            self.assertEqual(*made)
            with zipfile.ZipFile(folder / "one.vsix") as archive:
                names = archive.namelist()
                mode = archive.getinfo("extension/server/sqls").external_attr >> 16
            self.assertEqual(
                names,
                ["extension/LICENSES/a/LICENSE", "extension/package.json", "extension/server/sqls"],
            )
            self.assertEqual(mode, 0o100755)


if __name__ == "__main__":
    unittest.main()
