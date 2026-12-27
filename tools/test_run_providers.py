import json
from pathlib import Path
import tempfile
import unittest

import registry
import run_providers as providers


class RunProviders(unittest.TestCase):
    def test_shared_contract(self):
        for case in json.loads((registry.ROOT / "contracts/v1/run-detectors.json").read_bytes()):
            with self.subTest(case=case):
                try:
                    providers.validate(case["manifest"].encode(), "example.tasks")
                    accepted = True
                except (ValueError, TypeError, KeyError):
                    accepted = False
                self.assertEqual(case["valid"], accepted)

    def test_native_adapters_are_reserved_for_their_owner(self):
        manifest = json.loads((providers.ROOT / "jvm.json").read_bytes())
        with self.assertRaises(ValueError):
            providers.validate(json.dumps(manifest).encode(), "example.jvm")
        rule = manifest["pigit"]["runDetectors"][0]
        for files in [{"gradle_build": ["../build.gradle"]}, {"unknown": ["file"]}, {"maven": []}]:
            broken = rule["reader"]["files"] | files
            changed = rule | {"reader": {"kind": "native", "files": broken}}
            raw = json.dumps({"pigit": {"runDetectors": [changed]}}).encode()
            with self.assertRaises(ValueError):
                providers.validate(raw, "pigit.run-jvm")

    def test_staging_is_reproducible_and_only_defaults_ship(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            index = providers.build(registry.read_package, set(), root)
            out = root / "runs/v1"
            before = {p.name: p.read_bytes() for p in out.iterdir()}
            providers.build(registry.read_package, set(), root)
            self.assertEqual(before, {p.name: p.read_bytes() for p in out.iterdir()})
            pinned = json.loads(before["providers.lock.json"])
            self.assertEqual(len(pinned), 18)
            self.assertEqual({row["id"] for row in index} - {row["id"] for row in pinned},
                             {"pigit.run-turbo", "pigit.run-mise"})
            with self.assertRaises(ValueError):
                providers.build(registry.read_package, {"pigit.run-node"})


if __name__ == "__main__":
    unittest.main()
