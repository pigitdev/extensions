"""Exercise the language channel without downloading packages."""

from copy import deepcopy
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
import tomllib
import unittest
import zipfile

import languages as lang


class LanguagePacks(unittest.TestCase):
    def setUp(self):
        self.row = tomllib.loads((lang.ROOT / "languages/pigit.go.toml").read_text())
        name = self.row["package"]["any"]["sha256"] + ".vsix"
        self.files = lang.read_archive((lang.ROOT / "artifacts" / name).read_bytes())
        self.manifest = lang.decode(self.files["package.json"])

    def test_archive_matches_the_source_and_rebuilds_byte_for_byte(self):
        lang.review(self.row, self.manifest, self.files)
        rebuilt = lang.archive(dict(reversed(self.files.items())))
        self.assertEqual(lang.digest(rebuilt), self.row["package"]["any"]["sha256"])

    def test_both_runs_publish_the_same_index_and_bytes(self):
        with TemporaryDirectory() as tmp:
            for name in ("one", "two"):
                lang.stage(Path(tmp) / name)
            one, two = Path(tmp) / "one", Path(tmp) / "two"
            for p in one.rglob("*"):
                if p.is_file():
                    self.assertEqual(p.read_bytes(), (two / p.relative_to(one)).read_bytes())

    def test_a_rebuild_removes_only_withdrawn_archives_after_checking_the_release(self):
        with TemporaryDirectory() as tmp:
            out = Path(tmp)
            packages = out / "languages/v1/packages"
            old = lang.digest(b"old") + ".vsix"
            lang.publish_files(out, {old: b"old"}, b"old index")
            with self.assertRaises(ValueError):
                lang.stage(out, legacy={"pigit.go"})
            self.assertEqual((packages / old).read_bytes(), b"old")
            self.assertEqual((packages.parent / "index.json").read_bytes(), b"old index")
            rows = lang.stage(out)
            self.assertEqual({p.stem for p in packages.iterdir()},
                             {pin["sha256"] for e in rows["extensions"] for pin in e["package"].values()})

    def test_a_rebuild_never_follows_a_link_or_deletes_an_unknown_file(self):
        with TemporaryDirectory() as tmp:
            out = Path(tmp)
            packages = out / "languages/v1/packages"
            packages.mkdir(parents=True)
            keep = packages / "keep"
            keep.write_bytes(b"unrelated")
            with self.assertRaisesRegex(ValueError, "unexpected file"):
                lang.publish_files(out, {}, b"index")
            self.assertEqual(keep.read_bytes(), b"unrelated")
            other = out / "other"
            other.mkdir()
            (other / "languages").symlink_to(packages, target_is_directory=True)
            with self.assertRaisesRegex(ValueError, "linked output"):
                lang.publish_files(other, {}, b"index")
            self.assertFalse((packages / "v1").exists())

    def test_a_grant_and_its_requested_tool_must_agree(self):
        self.row["servers"].clear()
        del self.row["servers"]
        with self.assertRaisesRegex(ValueError, "tools differ"):
            lang.review(self.row, self.manifest, self.files)

    def test_unreviewed_effects_and_wrong_languages_are_refused(self):
        for change in ({"effects": ["unknown"]}, {"runs": ""},
                       {"language_ids": {"ruby": "go"}}, {"command": "exec"}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                row = deepcopy(self.row)
                row["servers"][0].update(change)
                lang.review(row, self.manifest, self.files)

    def test_missing_module_query_licence_or_new_code_fails(self):
        for key in ("grammars/go.wasm", "queries/highlights.scm", "script.js"):
            files = dict(self.files)
            files[key] = b""
            with self.subTest(key=key), self.assertRaises(ValueError):
                lang.review(self.row, self.manifest, files)
        with self.assertRaises(ValueError):
            lang.review(self.row, self.manifest,
                        {k: v for k, v in self.files.items() if not k.startswith("LICENSES/")})

    def test_conflicting_paths_and_links_never_extract(self):
        for path in ("extension/../package.json", "extension/PACKAGE.json",
                     "extension/C:/file", "extension/.secret", "extension/link"):
            data = BytesIO()
            with zipfile.ZipFile(data, "w") as z:
                z.writestr("extension/package.json", b"{}")
                info = zipfile.ZipInfo(path)
                if path.endswith("link"):
                    info.external_attr = 0o120777 << 16
                z.writestr(info, b"")
            with self.subTest(path=path), self.assertRaises(ValueError):
                lang.read_archive(data.getvalue())

    def test_dependencies_require_an_exact_version_and_an_acyclic_graph(self):
        for name in ("pigit.go", "pigit.unknown"):
            self.manifest["pigit"]["requires"] = {name: "1.0.0"}
            with self.assertRaises(ValueError):
                lang.graph({"pigit.go": (self.row, self.manifest)})

    def test_placeholders_cannot_turn_a_file_run_into_a_whole_suite(self):
        for argv in ([{"slot": "case"}], [{"literal": "run"}], [{"literal": "|"}]):
            with self.assertRaises(ValueError):
                lang.check_effects("runners", {"effects": ["project-code"],
                                               "report": "tap", "runs": "Runs tests.",
                                               "run_file": argv})

    def test_an_unadapted_runner_needs_a_common_report(self):
        runner = {"effects": ["project-code"], "runs": "Runs tests.", "report": "ctrf"}
        lang.check_effects("runners", runner)
        for change in ({"report": "dbt"}, {"scripts": ["npm"]}):
            with self.assertRaisesRegex(ValueError, "needs an adapter"):
                lang.check_effects("runners", {**runner, **change})

    def test_versions_platforms_and_unknown_fields_are_closed(self):
        for patch in ({"schema": 2}, {"uses": ["native"]}, {"shell": True},
                      {"package": {"dos": self.row["package"]["any"]}}):
            with self.subTest(patch=patch), self.assertRaises(ValueError):
                lang.valid(lang.ENTRY, dict(self.row, **patch))

    def test_json_never_selects_the_last_duplicate(self):
        with self.assertRaises(ValueError):
            lang.decode(b'{"schema": 1, "schema": 2}')


if __name__ == "__main__":
    unittest.main()
