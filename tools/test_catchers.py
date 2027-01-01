import copy
import io
import json
from pathlib import Path
import tempfile
import unittest
import zipfile

import catchers
import registry

ENTRY = """id = "example.shop"
version = "1.0.0"
summary = "A database."
uses = [{uses}]
{more}
[[catchers]]
id = "shop"
kind = "{kind}"
{body}
[package.any]
url = "https://example.invalid/shop.vsix"
sha256 = "{digest}"
size = 1
"""
DATABASE = 'begins = [["shopsql"]]\nrows = "tabs"\ntakes = ["-c"]\nmeans = { "-c" = "statement" }'
SHELL = 'shell = { variable = "SHOP_START", files = { a = "" } }'


def entry(folder, uses='"catchers"', kind="database", body=DATABASE, more="", digest="0" * 64):
    path = Path(folder) / "example.shop.toml"
    path.write_text(ENTRY.format(uses=uses, kind=kind, body=body, more=more, digest=digest))
    return registry.read_entry(path)


class Catchers(unittest.TestCase):
    def test_shared_contract(self):
        for case in json.loads((registry.ROOT / "contracts/v1/catchers.json").read_bytes()):
            with self.subTest(case["why"]):
                try:
                    catchers.check(copy.deepcopy(case["catcher"]))
                    accepted = True
                except catchers.Wrong:
                    accepted = False
                self.assertEqual(case["valid"], accepted)

    def test_an_entry_says_that_it_has_them_and_that_it_brings_a_shells_files(self):
        with tempfile.TemporaryDirectory() as folder:
            self.assertEqual(entry(folder)["catchers"][0]["id"], "shop")
            shell = dict(kind="shell", body=SHELL)
            entry(folder, uses='"catchers", "shell-start"', **shell)
            for wrong in [
                dict(uses='"tools"'),
                dict(uses='"catchers", "shell-start"'),
                dict(uses='"catchers"', **shell),
                dict(uses='"catchers", "shell-start", "tools"', **shell),
                dict(body='begins = [["bash"]]\nrows = "tabs"'),
            ]:
                with self.subTest(wrong), self.assertRaises(registry.Refused):
                    entry(folder, **wrong)

    def test_a_driver_with_a_catcher_is_still_listed_for_a_pigit_that_knows_none(self):
        manifest = {"publisher": "example", "name": "shop", "version": "1.0.0", "license": "MIT"}
        data = io.BytesIO()
        with zipfile.ZipFile(data, "w") as archive:
            archive.writestr("extension/package.json", json.dumps(manifest))
            archive.writestr("extension/driver/shop", "#!")
        data = data.getvalue()
        driver = '[driver]\nid = "shop"\nname = "Shop"\nprogram = "driver/shop"\nformat = 1\n'
        with tempfile.TemporaryDirectory() as folder:
            digest = registry.hashlib.sha256(data).hexdigest()
            read = entry(folder, uses='"database-driver", "catchers"', more=driver, digest=digest)
            row, _ = registry.read_package(read, data, "any")
            self.assertEqual(row["uses"], ["database-driver", "catchers"])
            self.assertEqual(row["catchers"][0]["id"], "shop")

    def test_those_of_programs_without_an_extension_are_one_extension_and_build_the_same(self):
        with tempfile.TemporaryDirectory() as folder:
            row = catchers.build(registry.read_package, set(), Path(folder))
            self.assertEqual(row, catchers.build(registry.read_package, set()))
            self.assertEqual(row["uses"], ["catchers", "shell-start"])
            named = {one["id"] for one in row["catchers"]}
            self.assertLessEqual({"sqlite3", "curl", "ssh", "zsh", "libtest"}, named)
            package = row["packages"]["any"]
            built = (Path(folder) / "catchers/v1" / f"{package['sha256']}.vsix").read_bytes()
            self.assertEqual(len(built), package["size"])
            with self.assertRaises(ValueError):
                catchers.build(registry.read_package, {catchers.OWNER})

    def test_two_about_one_program_are_refused(self):
        one = {"id": "a", "kind": "database", "begins": [["psql"]], "rows": "psql"}
        with self.assertRaises(catchers.Wrong):
            catchers.read([one, {**one, "id": "b"}])
        tests = {"id": "a", "kind": "tests", "begins": [["cargo", "test"]]}
        catchers.read([tests, {**tests, "id": "b", "begins": [["cargo", "mutants"]]}])


if __name__ == "__main__":
    unittest.main()
