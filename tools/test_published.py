"""The order of versions, and what may be published after what."""
import json
from pathlib import Path
import tempfile
import unittest

import catchers
import data_package
import published
import registry
import versions


def row(**more):
    return {"id": "a.shop", "version": "1.9.0", "packages": {"linux-x64": {"sha256": "a"}},
            "catchers": [{"id": "shop"}], "revision": 2, **more}


class Published(unittest.TestCase):
    def test_versions_are_in_the_order_pigit_has_them(self):
        text = (registry.ROOT / "contracts/v1/versions.txt").read_text()
        pairs = [line.split() for line in text.splitlines() if not line.startswith("#")]
        self.assertGreater(len(pairs), 8)
        for one, sign, other in pairs:
            with self.subTest(f"{one} {sign} {other}"):
                self.assertEqual(versions.key(one) < versions.key(other), sign == "<")
                self.assertEqual(versions.key(one) == versions.key(other), sign == "=")
                self.assertFalse(versions.key(other) < versions.key(one))

    def test_what_pigit_brings_by_itself_is_one_file_of_the_rows_that_are_listed(self):
        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder)
            shared = catchers.build(registry.read_package, set())
            driver = {"id": "pigit.postgres-driver", "version": "0.1.0", "catchers": [{"id": "psql"}]}
            data_package.bundle(catchers.OWNER, catchers.ROOT, [driver, shared], out)
            read = json.loads((out / "catchers/v1/bundle.json").read_bytes())
            self.assertEqual([one["id"] for one in read["sets"]], ["pigit.catchers", "pigit.postgres-driver"])
            self.assertEqual(read["sets"][0]["catchers"], shared["catchers"])
            self.assertEqual(read["sets"][0]["revision"], shared["revision"])
            self.assertEqual(read["sets"][1], {**driver, "revision": 0})
            with self.assertRaisesRegex(ValueError, "other entries"):
                data_package.bundle(catchers.OWNER, catchers.ROOT, [shared], out)

    def test_the_first_index_holds_what_the_last_release_that_reads_it_knows(self):
        rows = [{"id": "a", "uses": ["icon-themes"], "brings": {}}, {"id": "b", "uses": ["language-server"], "server": {}},
                {"id": "c", "uses": ["icon-themes", "tool-icons"]}, {"id": "d", "uses": ["catchers"], "revision": 1}]
        self.assertEqual(registry.first(rows), rows[:2])
        self.assertLessEqual(registry.FIRST, set(registry.GRANTS))

    def test_nothing_published_goes_back_or_changes_unsaid(self):
        def after(**more):
            return published.compare({"extensions": [row()]}, {"extensions": [row(**more)]})
        self.assertEqual(after(), [])
        self.assertEqual(after(version="1.10.0", packages={"any": {}}), [])
        self.assertEqual(after(catchers=[], revision=3), [])
        self.assertEqual(after(packages={"linux-x64": {"sha256": "a"}, "darwin-arm64": {"sha256": "b"}}), [])
        for more, why in [(dict(version="1.8.9"), "older"), (dict(revision=1), "less than"),
                          (dict(packages={"linux-x64": {"sha256": "b"}}), "another package"),
                          (dict(packages={"darwin-arm64": {"sha256": "b"}}), "another package"),
                          (dict(catchers=[]), "count `revision` up")]:
            with self.subTest(why):
                self.assertIn(why, "".join(after(**more)))
        two = {"extensions": [row(), row()]}
        self.assertIn("listed twice", published.compare(two, two)[0])
        self.assertEqual(published.gone({"extensions": [row()]}, {"extensions": []}), ["a.shop"])


if __name__ == "__main__":
    unittest.main()
