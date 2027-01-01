"""What is published after what, what waits for a signature, and what one holds."""
import contextlib
import datetime
import io
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest import mock

import index_v2
import mirror
import publish
import sign

TODAY = datetime.date(2027, 1, 1)


def row(version="1.0.0", sha="a", **more):
    return {"id": "a.shop", "version": version, "packages": {"any": {"sha256": sha}}, **more}


def write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


class Publish(unittest.TestCase):
    def setUp(self):
        held = tempfile.TemporaryDirectory()
        self.addCleanup(held.cleanup)
        self.at = Path(held.name)
        self.count = 0
        quiet = contextlib.redirect_stdout(io.StringIO())
        quiet.__enter__()
        self.addCleanup(quiet.__exit__, None, None, None)

    def built(self, rows, files=(), withdrawn=()):
        self.count += 1
        at = self.at / f"built{self.count}"
        write(at / "index.json", json.dumps({"format": 1, "extensions": rows}))
        index = {"format": 2, "serial": 0, "extensions": rows, "withdrawn": list(withdrawn), "files": {}}
        write(at / index_v2.PLACE, index_v2.envelope(index))
        for name in files:
            write(at / name, name)
        return at

    def next(self, old, built, today=TODAY, keys=()):
        self.count += 1
        out = self.at / f"next{self.count}"
        return out, publish.prepare(old, built, out, today, keys)

    def key(self, name="key"):
        path = self.at / name
        index_v2.openssl("genpkey", "-algorithm", "ed25519", "-out", path)
        public = index_v2.public_of(path)
        return path, {sign.name_of(public): public}

    def test_an_index_counts_up_and_a_package_stays_for_twelve_months(self):
        one, _ = self.next(self.at / "none", self.built([row()], ["runs/v1/a.vsix", "index/a.txt", "v2/files/a.json"]))
        self.assertEqual(publish.live(one)["serial"], 1)
        same, _ = self.next(one, self.built([row()], ["runs/v1/a.vsix"]))
        self.assertEqual(publish.live(same)["serial"], 1)
        two, _ = self.next(same, self.built([row("1.1.0", "b")], ["runs/v1/b.vsix"]))
        self.assertEqual(publish.live(two)["serial"], 2)
        self.assertEqual(json.loads((two / "kept.json").read_text()), {"runs/v1/a.vsix": "2027-01-01", "v2/files/a.json": "2027-01-01"})
        self.assertTrue((two / "runs/v1/a.vsix").is_file())
        later = self.built([row("1.1.0", "b")], ["runs/v1/b.vsix"])
        year, _ = self.next(two, later, datetime.date(2028, 1, 1))
        self.assertTrue((year / "runs/v1/a.vsix").is_file())
        after, _ = self.next(year, later, datetime.date(2028, 1, 2))
        self.assertFalse((after / "runs/v1/a.vsix").exists())
        self.assertTrue((after / "runs/v1/b.vsix").is_file())
        out, wrong = self.next(two, self.built([row("1.0.9", "c")]))
        self.assertIn("older", wrong[0])
        self.assertFalse(out.exists())

    def test_with_a_key_the_new_index_waits_and_the_signed_one_stays(self):
        path, known = self.key()
        first, _ = self.next(self.at / "none", self.built([row()]))
        out, _ = self.next(first, self.built([row("1.1.0", "b")]), keys=known)
        self.assertEqual(publish.live(out)["extensions"][0]["version"], "1.0.0")
        staged, outer = index_v2.opened((out / index_v2.STAGED).read_bytes())
        self.assertEqual((staged["serial"], outer["signatures"]), (2, []))
        # signed by hand, pushed to the branch and read back
        remote = self.at / "remote.git"
        run = lambda *args, at=out: subprocess.run(["git", "-C", str(at), *args], check=True, stdout=subprocess.DEVNULL)
        run("init", "--quiet", "--initial-branch", "index")
        run("config", "user.name", "t")
        run("config", "user.email", "t@example.invalid")
        run("add", "--all")
        run("commit", "--quiet", "-m", "built")
        run("clone", "--quiet", "--bare", str(out), str(remote), at=self.at)
        who = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid", "GIT_COMMITTER_NAME": "t",
               "GIT_COMMITTER_EMAIL": "t@example.invalid"}
        with mock.patch.object(index_v2, "keys", lambda: known), mock.patch.dict("os.environ", who):
            self.assertEqual(sign.publish(path, False, lambda _: "no", str(remote)), 1)
            self.assertEqual(sign.publish(path, False, lambda _: "yes", str(remote)), 0)
            self.assertEqual(sign.publish(path, False, lambda _: "yes", str(remote)), 0, "nothing waits")
        run("clone", "--quiet", str(remote), str(self.at / "read"), at=self.at)
        index, outer = index_v2.opened((self.at / "read" / index_v2.PLACE).read_bytes())
        self.assertEqual(index["serial"], 2)
        self.assertTrue(index_v2.is_trusted(outer, known))
        self.assertFalse((self.at / "read" / index_v2.STAGED).exists())

    def test_a_signature_holds_for_one_text_and_one_key_and_a_second_key_can_be_added(self):
        path, known = self.key()
        other, others = self.key("other")
        _, outer = index_v2.opened(index_v2.envelope({"format": 2, "serial": 1, "extensions": []}))
        one = json.loads(sign.signed(outer, path, known))
        self.assertTrue(index_v2.is_trusted(one, known))
        self.assertFalse(index_v2.is_trusted(one, others))
        self.assertFalse(index_v2.is_trusted({**one, "index": one["index"] + " "}, known))
        with self.assertRaisesRegex(index_v2.Wrong, "would refuse"):
            sign.signed(outer, other, known)
        both = json.loads(sign.signed(one, other, {**known, **others}, one["signatures"]))
        self.assertTrue(index_v2.is_trusted(both, known) and index_v2.is_trusted(both, others))

    def test_what_is_withdrawn_is_listed_no_more_and_says_why(self):
        def read(text):
            path = self.at / "withdrawn.toml"
            write(path, text)
            return index_v2.withdrawn(path, [row()])
        good = '[[withdrawn]]\nid = "a.shop"\nversions = ["0.9.0"]\nwhy = "It fails."\nsince = 2027-01-01\n'
        self.assertEqual(read(good), [{"id": "a.shop", "versions": ["0.9.0"], "why": "It fails.", "since": "2027-01-01"}])
        for wrong, why in [(good.replace("0.9.0", "1.0.0"), "still listed"), (good.replace('versions = ["0.9.0"]\n', ""), "still listed"),
                           (good.replace('["0.9.0"]', "[]"), "plain words"), (good + good, "twice"),
                           (good.replace("why", "reason"), "says id")]:
            with self.subTest(why), self.assertRaisesRegex(index_v2.Wrong, why):
                read(wrong)
        index_v2.withdrawn(index_v2.ROOT / "withdrawn.toml", [])

    def test_only_what_may_be_passed_on_has_a_copy(self):
        theirs = {"any": {"url": "https://open-vsx.org/a", "sha256": "ab"}}
        ours = {"any": {"url": "https://github.com/pigitdev/extensions/a", "sha256": "ab"}}
        self.assertTrue(mirror.with_copies("MIT OR Apache-2.0", theirs)["any"]["mirror"].endswith("/ab.vsix"))
        self.assertEqual(mirror.with_copies("MIT", ours), ours)
        for licence in ["SEE LICENSE IN LICENSE", "GPL-3.0-only", "MIT AND GPL-3.0-only"]:
            self.assertEqual(mirror.with_copies(licence, theirs), theirs)

    def test_each_known_key_is_named_by_itself(self):
        for name, public in index_v2.keys().items():
            self.assertEqual((len(public), sign.name_of(public)), (32, name))


if __name__ == "__main__":
    unittest.main()
