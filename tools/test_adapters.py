import copy
import json
from pathlib import Path
import tempfile
import unittest

import adapters
import registry

ENTRY = """id = "example.shop"
version = "1.0.0"
summary = "An operator."
uses = [{uses}]

[[adapters]]
id = "shop"
kind = "resource"
object = "Shop"
plural = "shops"
title = "Shops"
group = "{group}"
{more}
[package.any]
url = "https://example.invalid/shop.vsix"
sha256 = "{digest}"
size = 1
"""


def entry(folder, uses='"adapters"', group="shop.example", more=""):
    path = Path(folder) / "example.shop.toml"
    path.write_text(ENTRY.format(uses=uses, group=group, more=more, digest="0" * 64))
    return registry.read_entry(path)


class Adapters(unittest.TestCase):
    def test_shared_contract(self):
        for case in json.loads((registry.ROOT / "contracts/v1/adapters.json").read_bytes()):
            with self.subTest(case["why"]):
                try:
                    adapters.check(copy.deepcopy(case["adapter"]))
                    accepted = True
                except adapters.Wrong:
                    accepted = False
                self.assertEqual(case["valid"], accepted)

    def test_an_entry_says_that_it_has_them(self):
        with tempfile.TemporaryDirectory() as folder:
            self.assertEqual(entry(folder)["adapters"][0]["id"], "shop")
            for wrong in [dict(uses='"tools"'), dict(uses='"adapters", "catchers"'), dict(group="apps"),
                          dict(more='shows = ["/data/key"]')]:
                with self.subTest(wrong), self.assertRaises(registry.Refused):
                    entry(folder, **wrong)

    def test_an_entry_of_more_is_still_listed_for_a_pigit_that_knows_none(self):
        for uses, listed in [
            (["adapters"], ["adapters"]),
            (["database-driver", "adapters", "catchers"], ["database-driver"]),
            (["catchers", "adapters"], ["catchers"]),
            (["catchers", "shell-start"], ["catchers", "shell-start"]),
        ]:
            self.assertEqual(registry.listed_uses(uses), listed)

    def test_those_pigit_has_are_one_extension_and_build_the_same(self):
        with tempfile.TemporaryDirectory() as folder:
            row = adapters.build(registry.read_package, set(), Path(folder))
            self.assertEqual(row, adapters.build(registry.read_package, set()))
            self.assertEqual(row["uses"], ["adapters"])
            named = {one["id"] for one in row["adapters"]}
            self.assertLessEqual({"docker", "podman", "certificate", "postgres"}, named)
            package = row["packages"]["any"]
            built = (Path(folder) / "adapters/v1" / f"{package['sha256']}.vsix").read_bytes()
            self.assertEqual(len(built), package["size"])
            with self.assertRaises(ValueError):
                adapters.build(registry.read_package, {adapters.OWNER})

    def test_two_about_one_thing_are_refused(self):
        one = {"id": "a", "kind": "image", "name": "A", "images": ["shop/a"], "port": 80}
        with self.assertRaises(adapters.Wrong):
            adapters.read([one, {**one, "id": "b"}])
        adapters.read([one, {**one, "id": "b", "images": ["shop/b"]}])


if __name__ == "__main__":
    unittest.main()
