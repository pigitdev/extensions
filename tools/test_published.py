"""The order of versions, and what may be published after what."""
import unittest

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
