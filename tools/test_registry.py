#!/usr/bin/env python3
"""Tests of the registry's checks. They build their packages in memory and
fetch nothing: `python3 tools/test_registry.py`."""

import hashlib
import io
import json
import pathlib
import stat
import sys
import tempfile
import unittest
from unittest import mock
import zipfile

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import registry  # noqa: E402

MANIFEST = {
    "publisher": "Someone",
    "name": "night",
    "version": "1.2.0",
    "displayName": "%name%",
    "license": "MIT",
    "icon": "icon.png",
    "main": "./dist/main.js",
    "repository": {"type": "git", "url": "https://example.com/someone/night"},
    "contributes": {
        "themes": [
            {"label": "Night", "uiTheme": "vs-dark", "path": "./themes/night.json"},
            {"label": "Day", "uiTheme": "vs", "path": "themes/day.json"},
            {"label": "Gone", "uiTheme": "vs", "path": "./themes/gone.json"},
            {"label": "Outside", "uiTheme": "vs", "path": "../outside.json"},
        ],
        "configuration": {"title": "Night"},
        "commands": [{"command": "night.reset", "title": "Reset"}],
    },
}


def package(manifest=None, extra=(), link=None, words=None):
    """A .vsix in memory, and the entry that pins it."""
    held = io.BytesIO()
    with zipfile.ZipFile(held, "w") as archive:
        archive.writestr("extension/package.json", json.dumps(manifest or MANIFEST))
        archive.writestr("extension/package.nls.json", json.dumps({"name": "Night Themes"} if words is None else words))
        archive.writestr("extension/themes/night.json", "{}")
        archive.writestr("extension/themes/day.json", "{}")
        archive.writestr("extension/icon.png", b"\x89PNG")
        for name, content in extra:
            archive.writestr(name, content)
        if link:
            info = zipfile.ZipInfo(link)
            info.external_attr = (stat.S_IFLNK | 0o777) << 16
            archive.writestr(info, "/etc/hostname")
    data = held.getvalue()
    entry = {
        "id": "someone.night",
        "version": "1.2.0",
        "summary": "Two themes.",
        "uses": ["colour-themes"],
        "package": {
            "any": {
                "url": "https://example.com/night.vsix",
                "sha256": hashlib.sha256(data).hexdigest(),
                "size": len(data),
            }
        },
    }
    return entry, data


class Entries(unittest.TestCase):
    def write(self, name, text):
        folder = pathlib.Path(tempfile.mkdtemp())
        path = folder / name
        path.write_text(text, encoding="utf-8")
        return path

    GOOD = (
        'id = "someone.night"\nversion = "1.2.0"\nsummary = "Two themes."\n'
        'uses = ["colour-themes"]\n[package.any]\nurl = "https://example.com/night.vsix"\n'
        f'sha256 = "{"a" * 64}"\nsize = 10\n'
    )

    def test_tool_icons_are_an_independent_grant(self):
        entry = self.GOOD.replace('["colour-themes"]', '["tool-icons"]')
        self.assertEqual(registry.read_entry(self.write("someone.night.toml", entry))["uses"], ["tool-icons"])
        with self.assertRaisesRegex(registry.Refused, "go together"):
            registry.read_entry(self.write("someone.night.toml", entry + '[server]\nid = "x"\n'))

    def test_tool_descriptions_have_their_own_grant(self):
        entry = self.GOOD.replace('["colour-themes"]', '["tools"]')
        self.assertEqual(registry.read_entry(self.write("someone.night.toml", entry))["uses"], ["tools"])
        with self.assertRaisesRegex(registry.Refused, "go together"):
            registry.read_entry(self.write("someone.night.toml", entry + '[server]\nid = "x"\n'))

    def test_the_form_of_a_use_and_the_count_of_its_changes_are_held_to_the_table(self):
        two = {**registry.GRANTS, "colour-themes": {"name": "colour-themes", "version": 2}}
        with mock.patch.object(registry, "GRANTS", two):
            read = registry.read_entry(self.write("someone.night.toml", "needs = { colour-themes = 2 }\n" + self.GOOD))
            self.assertEqual(read["needs"], {"colour-themes": 2})
        for line in ["needs = { colour-themes = 2 }", "needs = { colour-themes = 1 }", "needs = { tools = 2 }", "needs = 2",
                     "revision = 1", "revision = -1"]:
            with self.subTest(line), self.assertRaises(registry.Refused):
                registry.read_entry(self.write("someone.night.toml", line + "\n" + self.GOOD))

    def test_an_entry_that_is_whole_is_read(self):
        entry = registry.read_entry(self.write("someone.night.toml", self.GOOD))
        self.assertEqual(entry["uses"], ["colour-themes"])

    def test_an_entry_is_refused_for_what_it_gets_wrong(self):
        for changed, why in [
            (self.GOOD.replace("https://", "http://"), "https"),
            (self.GOOD.replace("https://", "https://user:key@"), "no user"),
            (self.GOOD.replace('"a' , '"A'), "hex"),
            (self.GOOD.replace("size = 10", "size = 0"), "size"),
            (self.GOOD.replace("colour-themes", "scripts"), "may hold"),
            # a server and the use that lets PiGit start it go together
            (self.GOOD.replace('["colour-themes"]', '["language-server"]'), "go together"),
            (self.GOOD + '[server]\nid = "x"\n', "go together"),
            (self.GOOD.replace("someone.night", "Someone.night"), "lower case"),
            (self.GOOD.replace("[package.any]", "[package.amiga]"), "pinned for"),
            (self.GOOD + 'extra = "x"\n', "exactly"),
            (self.GOOD.replace('summary = "Two themes."', 'summary = ""'), "summary"),
        ]:
            with self.assertRaises(registry.Refused, msg=why) as refused:
                registry.read_entry(self.write("someone.night.toml", changed))
            self.assertIn(why, str(refused.exception))
        # the file is named after the extension it pins
        with self.assertRaises(registry.Refused):
            registry.read_entry(self.write("other.toml", self.GOOD))


    SERVING = GOOD.replace('["colour-themes"]', '["language-server"]') + (
        '[server]\nid = "lang-server"\nlanguage = "Lang"\ngrammars = ["lang"]\n'
        'program = "./server/lang-server"\nversion = ["--version"]\n'
    )

    def test_an_entry_names_the_one_program_pigit_may_start(self):
        entry = registry.read_entry(self.write("someone.night.toml", self.SERVING))
        self.assertEqual(
            entry["server"],
            {
                "id": "lang-server",
                "language": "Lang",
                "program": "server/lang-server",
                "grammars": ["lang"],
                "args": [],
                "version": ["--version"],
            },
        )

    def test_only_the_entry_can_supply_editor_paths_and_startup_options(self):
        text = self.SERVING + (
            'language_id = "example-lang"\n'
            'initialization_options = { diagnostics = true }\n'
            'vscode = { prefix = "sample.language-", program = "bin/lang-server" }\n'
            'zed = "example/node_modules/.bin"\n'
        )
        entry = registry.read_entry(self.write("someone.night.toml", text))
        server = entry["server"]
        self.assertEqual(server["language_id"], "example-lang")
        self.assertEqual(server["initialization_options"], {"diagnostics": True})
        self.assertEqual(server["vscode"]["program"], "bin/lang-server")
        self.assertEqual(server["zed"], "example/node_modules/.bin")
        manifest = dict(MANIFEST, pigit={"server": {"initialization_options": {"untrusted": True},
                        "language_id": "other", "vscode": {"prefix": "unknown"}, "zed": "bad"}})
        pin, data = package(manifest, extra=[("extension/server/lang-server", b"server")])
        listed, _ = registry.read_package(dict(pin, uses=["language-server"], server=server), data, "any")
        self.assertEqual(listed["server"], server)
        nested = {"leaf": True}
        for _ in range(31):
            nested = {"child": nested}
        registry.read_server(dict(server, initialization_options=nested))
        registry.read_server(dict(server, initialization_options={"a": "x"*65528}))
        nested = {"extra": nested}
        for bad in ({"language_id": "x/y"}, {"language_id": "a"*129}, {"zed": "/absolute"},
                    {"zed": "bin/../other"}, {"zed": ".bin"}, {"zed": "a"*256},
                    {"zed": "/.bin"}, {"zed": "a/.bin/.bin"}, {"zed": "a/"*252+"test/.bin"},
                    {"zed": "COM1.js"}, {"initialization_options": {"a": "x"*65529}},
                    {"initialization_options": {1: "invalid"}}, {"initialization_options": {"x": (1,)}},
                    {"vscode": {"prefix": "x", "program": "server"}},
                    {"vscode": {"prefix": "x.y", "program": "server"}},
                    {"vscode": {"prefix": "x.y-", "program": "NUL.exe"}},
                    {"vscode": {"prefix": "x.y-", "program": "server", "extra": True}},
                    {"vscode": {"prefix": 7, "program": "server"}},
                    {"vscode": {"prefix": "a/b", "program": "server"}},
                    {"vscode": {"prefix": "x.y-", "program": "../outside"}},
                    {"vscode": {"prefix": "x.y-", "program": "C:\\outside"}},
                    {"vscode": {"prefix": "sample"}}, {"initialization_options": []},
                    {"initialization_options": {"size": "é"*32768}}, {"initialization_options": nested},
                    {"initialization_options": {"amount": float("inf")}}):
            with self.assertRaises(registry.Refused):
                registry.read_server(dict(server, **bad))

    def test_a_server_is_refused_for_what_it_gets_wrong(self):
        for changed, why in [
            (self.SERVING.replace("./server/lang-server", "../../bin/sh"), "inside the package"),
            (self.SERVING.replace("./server/lang-server", "/bin/sh"), "inside the package"),
            (self.SERVING.replace('program = "./server/lang-server"\n', ""), "inside the package"),
            (self.SERVING.replace('id = "lang-server"', 'id = "../x"'), "server.id"),
            (self.SERVING.replace('language = "Lang"', 'language = " "'), "server.language"),
            (self.SERVING.replace('grammars = ["lang"]', "grammars = []"), "server.grammars"),
            (self.SERVING.replace('["--version"]', '"--version"'), "server.version"),
            (self.SERVING + "args = [1]\n", "server.args"),
            (self.SERVING + 'script = "./out/main.js"\n', "may hold"),
            (self.SERVING + 'runs = ""\n', "server.runs"),
        ]:
            with self.assertRaises(registry.Refused, msg=why) as refused:
                registry.read_entry(self.write("someone.night.toml", changed))
            self.assertIn(why, str(refused.exception))

    DRIVING = GOOD.replace('["colour-themes"]', '["database-driver"]') + (
        '[driver]\nid = "postgres"\nname = "PostgreSQL"\nprogram = "./driver/postgres"\nformat = 1\n'
    )

    def test_a_driver_is_named_by_its_entry_and_is_in_its_package(self):
        entry = registry.read_entry(self.write("someone.night.toml", self.DRIVING))
        driver = {"id": "postgres", "name": "PostgreSQL", "program": "driver/postgres", "format": 1}
        self.assertEqual(entry["driver"], driver)
        says = self.DRIVING + (
            'port = 3306\nschemes = ["mysql", "mariadb"]\nicon = "./driver/icon.svg"\n'
            '[driver.tls]\n"ssl-mode=required" = "encrypt"\n'
            '[driver.dialect]\ncomments = ["#"]\nnames = "``"\nfirst-rows = "TAKE {rows} OF {table};"\n'
        )
        said = registry.read_entry(self.write("someone.night.toml", says))["driver"]
        self.assertEqual(said, {
            **driver, "port": 3306, "schemes": ["mysql", "mariadb"], "icon": "driver/icon.svg",
            "tls": {"ssl-mode=required": "encrypt"},
            "dialect": {"comments": ["#"], "names": "``", "first-rows": "TAKE {rows} OF {table};"},
        })
        pin, data = package(extra=[("extension/driver/postgres", b"driver")])
        drives = {"uses": ["database-driver"], "driver": driver}
        self.assertEqual(registry.read_package(dict(pin, **drives), data, "any")[0]["driver"], driver)
        pin, data = package()
        with self.assertRaisesRegex(registry.Refused, "does not hold the driver"):
            registry.read_package(dict(pin, **drives), data, "any")
        for changed, why in [
            (self.DRIVING.replace("./driver/postgres", "../../bin/sh"), "inside the package"),
            (self.DRIVING.replace('id = "postgres"', 'id = "../x"'), "driver.id"),
            (self.DRIVING.replace('"PostgreSQL"', '" "'), "driver.name"),
            (self.DRIVING.replace("format = 1", 'format = "1"'), "driver.format"),
            (self.DRIVING + 'args = ["-x"]\n', "may hold"),
            (self.DRIVING + "port = 0\n", "driver.port"),
            (self.DRIVING + 'schemes = ["mysql://"]\n', "driver.schemes"),
            (self.DRIVING + 'dialect = "other"\n', "driver.dialect"),
            (self.DRIVING + "[driver.dialect]\nother = 1\n", "driver.dialect may hold"),
            (self.DRIVING + '[driver.dialect]\ncomments = ["rem"]\n', "driver.dialect.comments"),
            (self.DRIVING + '[driver.dialect]\nfirst-rows = "DROP TABLE {table}"\n', "driver.dialect.first-rows"),
            (self.DRIVING + '[driver.tls]\n"SSL" = "off"\n', "driver.tls"),
            (self.DRIVING + 'icon = "../icon.svg"\n', "driver.icon"),
            (self.DRIVING + 'opens = "door"\n', "driver.opens"),
            (self.DRIVING + 'without-file = "its folder"\n', "driver.without-file"),
            (self.DRIVING.replace("database-driver", "language-server"), "go together"),
        ]:
            with self.assertRaisesRegex(registry.Refused, why):
                registry.read_entry(self.write("someone.night.toml", changed))


class Packages(unittest.TestCase):
    def test_a_package_says_what_it_brings_and_what_is_left_out(self):
        entry, data = package()
        described, icon = registry.read_package(entry, data, "any")
        self.assertEqual(described["displayName"], "Night Themes")
        self.assertEqual(described["licence"], "MIT")
        self.assertEqual(described["repository"], "https://example.com/someone/night")
        # a theme whose file is not there, or is named outside, is not brought
        self.assertEqual(
            described["brings"],
            {"colour-themes": [{"label": "Night", "base": "dark"}, {"label": "Day", "base": "light"}]},
        )
        self.assertEqual(
            described["leftOut"],
            {"script": True, "settings": True, "commands": 1, "grammars": 0, "fontIcons": 0},
        )
        self.assertEqual(icon, b"\x89PNG")

    def test_tool_icon_sets_are_named_only_when_the_entry_grants_them(self):
        items = [
            {"id": "cloud", "label": "%name%", "path": "./tools.json"},
            {"id": "outside", "path": "../tools.json"},
            {"id": "absent", "path": "./absent.json"},
            {"path": "./tools.json"},
        ]
        manifest = dict(MANIFEST, pigit={"toolIcons": items})
        entry, data = package(manifest, [("extension/tools.json", '{"programs":{"go":"./go.svg"}}'),
                                         ("extension/go.svg", "<svg/>")])
        described, _ = registry.read_package(entry, data, "any")
        self.assertNotIn("tool-icons", described["brings"])
        entry["uses"] = ["tool-icons"]
        described, _ = registry.read_package(entry, data, "any")
        self.assertEqual(described["uses"], ["tool-icons"])
        self.assertEqual(described["brings"], {"tool-icons": [{"id": "cloud", "label": "Night Themes"}]})
        for invalid in [items[1:], "bad", [None], [{"id": "empty", "path": "empty.json"}]]:
            other, data = package(dict(MANIFEST, pigit={"toolIcons": invalid}),
                                  [("extension/tools.json", "{}"), ("extension/empty.json", "")])
            with self.assertRaisesRegex(registry.Refused, "brings none"):
                registry.read_package(dict(other, uses=["tool-icons"]), data, "any")

    def test_tool_icons_follow_the_apps_label_fallback_and_check_each_picture(self):
        item = {"id": "%name%", "path": "./sets/tools.json"}
        icons = {"servers": {"cloud": {"light": "../cloud.svg", "dark": "dark.svg"}}}

        def inspect(mapping, items=None, words=None, dark='<svg/>'):
            manifest = dict(MANIFEST, pigit={"toolIcons": items or [item]})
            entry, data = package(manifest, [
                ("extension/sets/tools.json", mapping),
                ("extension/cloud.svg", "<svg/>"),
                ("extension/sets/dark.svg", dark),
            ], words=words)
            return registry.read_package(dict(entry, uses=["tool-icons"]), data, "any")[0]

        valid = json.dumps(icons)
        self.assertEqual(inspect(valid)["brings"]["tool-icons"],
                         [{"id": "Night Themes", "label": "Night Themes"}])
        localized = dict(item, label="  ", path="%file%")
        self.assertEqual(inspect(valid, [localized], {"file": "./sets/tools.json", "name": "sky"})
                         ["brings"]["tool-icons"], [{"id": "sky", "label": "sky"}])
        self.assertEqual(inspect(valid, [dict(item, id="sky")], words=[])
                         ["brings"]["tool-icons"], [{"id": "sky", "label": "sky"}])
        with self.assertRaisesRegex(registry.Refused, "empty SVG"):
            inspect(valid, dark="")
        with mock.patch.object(registry, "MAX_MANIFEST", 1024):
            with self.assertRaisesRegex(registry.Refused, "exceed"):
                inspect(valid + " " * 1024)
        for path in [r"sets\tools.json", "C:/sets/tools.json"]:
            with self.subTest(path=path), self.assertRaisesRegex(registry.Refused, "forward slashes"):
                inspect(valid, [dict(item, path=path)])
        for path in [r"folder\dark.svg", "C:/dark.svg"]:
            with self.subTest(path=path), self.assertRaisesRegex(registry.Refused, "inside"):
                inspect(json.dumps({"tools": {"go": path}}))
        with self.assertRaisesRegex(registry.Refused, "repeats"):
            inspect(valid, [item, item])
        for bad in ["{}", "[]", "bad", '{"programs":[]}', '{"programs":{"go":{}}}',
                    valid.replace("dark.svg", "missing.svg"), valid.replace("dark.svg", "../../outside.svg"),
                    valid.replace("dark.svg", "/dark.svg"), valid.replace("dark.svg", "dark.png")]:
            with self.subTest(bad=bad), self.assertRaises(registry.Refused):
                inspect(bad)
        for bad in [dict(item, id=" "), dict(item, id=1), dict(item, path=1)]:
            with self.assertRaisesRegex(registry.Refused, "brings none"):
                inspect(valid, [bad])

    def test_languages_grant_only_bounded_editor_declarations(self):
        row = {"id": "custom", "aliases": ["My code"], "extensions": [".ex.one"],
               "filenames": ["Examplefile"], "configuration": "./config.json"}

        def inspect(rows, content=b'{"comments":{"lineComment":"//"}}', grant=True):
            manifest = dict(MANIFEST, contributes=dict(MANIFEST["contributes"], languages=rows))
            entry, data = package(manifest, extra=[("extension/config.json", content)])
            return registry.read_package(dict(entry, uses=["languages"]) if grant else entry, data, "any")[0]

        self.assertNotIn("languages", inspect([row], grant=False)["brings"])
        self.assertEqual(inspect([row, {"id": "c++", "extensions": [".other"]}])["brings"],
                         {"languages": {"declarations": 2}})
        for bad in ([], {}, [row]*257, [None], [{"id": "empty"}], [dict(row, id=".x")], [dict(row, id="PLAIN")],
                    [dict(row, aliases=["\ud800"])], [dict(row, aliases=["é"*65])], [dict(row, extensions=["bad"])],
                    [dict(row, filenames=["/a"])], [dict(row, filenames=[".."])],
                    [dict(row, extensions=[".*"])], [dict(row, configuration="../other")],
                    [dict(row, configuration="C:\\config.json")], [dict(row, configuration="missing")],
                    [dict(row, aliases=["a"]*128)]*129):
            with self.assertRaises(registry.Refused):
                inspect(bad)
        for path in ("/config.json", "C:config.json", "a/../config.json", "NUL.json", "COM².ini",
                     "con .txt", "lpt1/config", "config.", "x/config ", "config?.json", "é"*128, None):
            with self.assertRaises(registry.Refused):
                registry.check_editor_languages([dict(row, configuration=path)], lambda *_: b"{}")
        for key, word in (("aliases", "x\u202ey"), ("extensions", ".a\u2028b"), ("extensions", "."),
                          ("extensions", " .a"), ("filenames", "a\\b"), ("filenames", "a?b")):
            with self.assertRaises(registry.Refused):
                inspect([dict(row, **{key: [word]})])
        self.assertEqual(inspect([{"id": "test", "configuration": "./config.json"}])["brings"],
                         {"languages": {"declarations": 1}})
        self.assertIn("languages", inspect([row]*32, b" "*(128*1024))["brings"])
        reader = mock.Mock(return_value=b" "*(128*1024))
        with self.assertRaises(registry.Refused):
            registry.check_editor_languages([dict(row, configuration=str(i)) for i in range(33)], reader)
        self.assertEqual(reader.call_count, 32)
        reader = mock.Mock(side_effect=[b" "*(128*1024-1), None])
        with self.assertRaisesRegex(registry.Refused, "32 bytes available"):
            registry.check_editor_languages([row]*32 + [dict(row, configuration="last")], reader)
        reader.assert_called_with("last", 32)
        for content in (b"", b"\xff", b" "*(128*1024+1)):
            with self.assertRaises(registry.Refused):
                inspect([row], content)
        with self.assertRaises(registry.Refused):
            inspect([row]*33, b" "*(128*1024))

    def test_harness_help_is_display_data_for_existing_harnesses_only(self):
        rows = {"claude": {"icon": "brand-claude", "dark": "#abcDEF", "light": "#102030"},
                "codex": {"install": "Use the approved package.", "signIn": "Use your work account."},
                "cursor": {"letter": "C"}, "agenkitty": {"icon": "sparkles"}}
        entry, data = package(dict(MANIFEST, pigit={"harnesses": rows}))
        self.assertNotIn("harnesses", registry.read_package(entry, data, "any")[0]["brings"])
        granted = dict(entry, uses=["harnesses"])
        listed, _ = registry.read_package(granted, data, "any")
        self.assertEqual(listed["brings"], {"harnesses": {"harnesses": 4}})
        self.assertNotIn("server", listed)
        self.assertEqual(registry.check_harnesses({"codex": {"signIn": "é"*80}}), {"harnesses": 1})
        for bad in [None, {}, [], {"new": {"letter": "A"}}, {"claude": None}, dict(rows, extra={"letter": "X"})]:
            with self.subTest(bad=bad), self.assertRaises(registry.Refused):
                registry.check_harnesses(bad)
        for bad in [{}, {"icon": "../path"}, {"command": "run"}, {"letter": "AA"},
                    {"letter": ""}, {"letter": "!"}, {"letter": "é"},
                    {"light": "#abcdef"}, {"dark":"#abc","light":"#def"},
                    {"install": "..."}, {"install": "hello "}, {"signIn": "e\u0301"},
                    {"letter": "A", "icon": "code"}, {"icon": "code", "letter": None},
                    {"install": ["test"]}, {"dark": "#abcdef"}, {"dark": "#+bcdef", "light": "#abcdef"},
                    {"signIn": ""}, {"install": "echo foo && exit"}, {"install": "https://example.com"},
                    {"signIn": "é"*80 + "a"}, {"install": " hello"}, {"signIn": "hello\nworld"},
                    {"install": "x\u3164"}, {"signIn": "a\ud800"}, {"install": "x\u202e"}]:
            with self.subTest(bad=bad), self.assertRaises(registry.Refused):
                registry.check_harnesses(dict(rows, codex=bad))
        with self.assertRaises(registry.Refused):
            registry.read_package(granted, package(MANIFEST)[1], "any")

    def test_harness_commands_are_words_and_never_a_request(self):
        go = {"name": "go", "args": "<folder>", "description": "Go", "prompt": "Go to\n$ARGUMENTS"}
        rows = {"codex": [go, {"name": "review", "description": "Review"}], "a-later-one": [go]}
        entry, data = package(dict(MANIFEST, pigit={"harnessCommands": rows}))
        self.assertNotIn("harnesses", registry.read_package(entry, data, "any")[0]["brings"])
        granted = dict(entry, uses=["harnesses"])
        self.assertEqual(registry.read_package(granted, data, "any")[0]["brings"], {"harnesses": {"harnesses": 2}})
        entry, data = package(dict(MANIFEST, pigit={"harnessCommands": rows, "harnesses": {"codex": {"letter": "C"}}}))
        self.assertEqual(registry.read_package(dict(entry, uses=["harnesses"]), data, "any")[0]["brings"], {"harnesses": {"harnesses": 2}})
        for bad in [None, {}, [], {"codex": []}, {"Codex": [go]}, {"codex": [go, go]}, {"codex": [go] * 65}]:
            with self.subTest(bad=str(bad)[:60]), self.assertRaises(registry.Refused):
                registry.check_harness_commands(bad)
        for bad in [{"method": "thread/delete"}, {"name": "/go"}, {"name": "go on"}, {"name": None},
                    {"description": ""}, {"description": "a\nb"}, {"description": "x" * 161}, {"args": 1},
                    {"prompt": " "}, {"prompt": "a\u202eb"}, {"prompt": "\x1b[2J"}, {"prompt": "x" * 16385}]:
            with self.subTest(bad=str(bad)[:60]), self.assertRaises(registry.Refused):
                registry.check_harness_commands({"codex": [{**go, **bad}]})

    def test_only_an_explicit_grant_lists_private_forge_names(self):
        display = {"label": "Team Forge", "icon": "gitlab"}
        hosts = {"code.team.test": display}
        entry, data = package(dict(MANIFEST, pigit={"forges": hosts}))
        self.assertNotIn("forges", registry.read_package(entry, data, "any")[0]["brings"])
        listed, _ = registry.read_package(dict(entry, uses=["forges"]), data, "any")
        self.assertEqual(listed["brings"], {"forges": {"hosts": 1}})
        longest = ".".join(["a"*63, "b"*63, "c"*63, "d"*61])
        self.assertEqual(registry.check_forges({longest: dict(display, label="é"*40)}), {"hosts": 1})
        valid = {f"x{n}.test": display for n in range(256)}
        self.assertEqual(registry.check_forges(valid), {"hosts": 256})
        for host in [longest + "e", "0x7f.0.0.1", "127.0.0.0x1", "forge.123", 123,
                     "", "localhost", "*.example.org", "a..b", "a:b", "a.-b", "a.b-",
                     "git.EXAMPLE.org", "x@y.com", "a.b/path", "127.0.0.1", "a." + "b"*64]:
            with self.subTest(host=host), self.assertRaises(registry.Refused):
                registry.check_forges({host: display})
        for bad in [None, [], {}, {f"x{n}.test": display for n in range(257)},
                    {"one.test": dict(display, provider="github")},
                    {"one.test": dict(display, label="é"*41)},
                    {"one.test": dict(display, label="...")},
                    {"one.test": dict(display, label="x\u115f")},
                    {"one.test": dict(display, label="\u3164")},
                    {"one.test": dict(display, label="abc\u202e")},
                    {"one.test": dict(display, label="a\nb")},
                    {"one.test": dict(display, icon="../icon.svg")},
                    {"one.test": dict(display, icon=[])}]:
            with self.subTest(bad=bad), self.assertRaises(registry.Refused):
                registry.check_forges(bad)

    def test_only_the_tools_grant_carries_a_fallback_name_and_glyph(self):
        label = {"title": "Look up weather", "glyph": "world"}
        tools = {"tools": {"Forecast": label}}
        entry, data = package(dict(MANIFEST, pigit={"tools": tools}))
        self.assertNotIn("tools", registry.read_package(entry, data, "any")[0]["brings"])
        listed, _ = registry.read_package(dict(entry, uses=["tools"]), data, "any")
        self.assertEqual(listed["brings"]["tools"], {"servers": 0, "programs": 0, "tools": 1})
        self.assertEqual(registry.check_tools({"tools": {"T" * 128: dict(label, title="A" * 128)}})["tools"], 1)
        self.assertEqual(registry.check_tools({"tools": {f"x{i}": label for i in range(4096)}})["tools"], 4096)
        for bad in [[], None, {"mcp__pigit__thread_ask": label}, {"bad/name": label},
                    {"Mcp__other__write": label}, {"X" * 129: label}, {"x": None},
                    {"x": dict(label, title="One  two")}, {"x": dict(label, title=1)},
                    {"x": dict(label, title=" one")}, {"x": dict(label, title="")},
                    {"Tool": dict(label, title="Invisible\u200b")},
                    {"Tool": dict(label, title="x" * 129)}, {"Tool": dict(label, glyph="shield")},
                    {"Tool": dict(label, glyph=[])}, {"Tool": {"title": "Read"}},
                    {"Tool": dict(label, kind="read")}, {"Tool": dict(label, start="run")}]:
            with self.subTest(bad=bad), self.assertRaises(registry.Refused):
                registry.check_tools({"tools": bad})
        with self.assertRaises(registry.Refused):
            registry.check_tools({"tools": {f"x{i}": label for i in range(4096)},
                                  "programs": {"extra": {"filter": True}}})

    def test_display_words_cannot_hide_the_end_of_a_name_or_change_its_direction(self):
        for gap in ["  ", "\u00ad", "\u061c", "\u200b", "\u200f", "\u202e", "\u2060", "\u2069", "\u206f", "\ufeff"]:
            text = f"one{gap}two"
            for entry in [{"servers": {"weather": {"title": text}}},
                          {"servers": {"weather": {"title": "Weather", "arguments": [text]}}},
                          {"servers": {"weather": {"title": "Weather", "aliases": [text]}}},
                          {"tools": {"Search": {"title": text, "glyph": "world"}}},
                          {"programs": {text: {"kind": "read"}}}]:
                with self.subTest(text=text, entry=entry), self.assertRaises(registry.Refused):
                    registry.check_tools(entry)
        self.assertEqual(registry.check_tools({"servers": {"weather": {"title": "Météo locale"}}}),
                         {"servers": 1, "programs": 0})

    def test_a_tools_grant_describes_calls_without_starting_anything(self):
        server = {"title": "Weather", "aliases": ["rain_api"], "dark": "#cceeff",
                  "light": "#112233", "arguments": ["city", "date"]}
        program = {"subcommand": True, "language": "lua", "check": "subcommand"}
        tools = {"servers": {"weather": server},
                 "programs": {"forecast": program, "forecast show": {"kind": "read"}}}
        entry, data = package(dict(MANIFEST, pigit={"tools": tools}))
        self.assertNotIn("tools", registry.read_package(entry, data, "any")[0]["brings"])
        listed, _ = registry.read_package(dict(entry, uses=["tools"]), data, "any")
        self.assertEqual(listed["brings"], {"tools": {"servers": 1, "programs": 2}})
        self.assertNotIn("server", listed)
        for invalid in [None, {}, {"servers": []}, {"start": "go"},
                        {"servers": {}, "programs": {}},
                        {"servers": {"one": {}}},
                        {"servers": {"One": {"title": "One"}}},
                        {"servers": {"one": {"title": "One", "dark": "#ffffff"}}},
                        {"servers": {"one": dict(server, icon="..")}},
                        {"servers": {"one": dict(server, title="é" * 65)}},
                        {"servers": {"one": dict(server, title="one\u2028two")}},
                        {"servers": {"one": dict(server, title="x\u202ey")}},
                        {"servers": {"one": dict(server, title=" one ")}},
                        {"servers": {"one": dict(server, aliases=["claude_ai_One"])}},
                        {"servers": {"one": dict(server, aliases=["plugin_shop_One"])}},
                        {"servers": {"one": dict(server, arguments=list(map(str, range(65))))}},
                        {"servers": {"one": dict(server, aliases=list(map(str, range(65))))}},
                        {"programs": {"forecast": {}}},
                        {"programs": {"forecast": {"language": "."}}},
                        {"programs": {"forecast": {"language": ".."}}},
                        {"programs": {"a\u00a0b": program}},
                        {"servers": {"weather": dict(server, light="#fff")}},
                        {"servers": {"weather": dict(server, aliases=["weather"])}},
                        {"servers": {"weather": server, "rain-api": {"title": "Rain"}}},
                        {"servers": {"weather": dict(server, arguments=["x", "x"])}},
                        {"servers": {"weather": dict(server, title="z" * 129)}},
                        {"servers": {"weather": dict(server, title="\ud800")}},
                        {"programs": {"forecast": {"mayWrite": False}}},
                        {"programs": {"forecast": {"filter": "yes"}}},
                        {"programs": {"forecast": {"check": []}}},
                        {"programs": {"forecast show": program}},
                        {"programs": {"forecast  show": {"kind": "read"}}},
                        {"programs": {"forecast show all": {"kind": "read"}}},
                        {"programs": {"forecast": {"kind": "build"}}},
                        {"programs": {"forecast": {"language": "../lua"}}}]:
            with self.subTest(invalid=invalid), self.assertRaises(registry.Refused):
                registry.check_tools(invalid)
        limit = {"servers": {"one": server}, "programs": {str(i): program for i in range(4095)}}
        self.assertEqual(registry.check_tools(limit), {"servers": 1, "programs": 4095})
        limit["programs"]["more"] = program
        with self.assertRaisesRegex(registry.Refused, "4096"):
            registry.check_tools(limit)

    def test_the_archive_bounds_apply_before_checking_tool_icon_files(self):
        entry, data = package()
        with mock.patch.object(registry, "MAX_UNPACKED", 1):
            with self.assertRaisesRegex(registry.Refused, "unpacked size"):
                registry.read_package(entry, data, "any")
        with self.assertWarns(UserWarning):
            entry, data = package(extra=[("extension/package.json", "{}")])
        with self.assertRaisesRegex(registry.Refused, "repeats a filename"):
            registry.read_package(entry, data, "any")

    def test_a_package_that_is_not_the_one_pinned_is_refused(self):
        entry, data = package()
        with self.assertRaisesRegex(registry.Refused, "SHA-256"):
            registry.read_package(entry, data + b"x", "any")
        for key, value, why in [
            ("version", "1.3.0", "version"),
            ("id", "someone.other", "not someone.other"),
            ("uses", ["icon-themes"], "brings none"),
        ]:
            other = dict(entry, **{key: value})
            with self.assertRaisesRegex(registry.Refused, why):
                registry.read_package(other, data, "any")

    def test_a_package_with_a_link_or_without_a_licence_is_refused(self):
        entry, data = package(link="extension/themes/host.json")
        with self.assertRaisesRegex(registry.Refused, "link"):
            registry.read_package(entry, data, "any")
        bare = {key: value for key, value in MANIFEST.items() if key != "license"}
        entry, data = package(manifest=bare)
        with self.assertRaisesRegex(registry.Refused, "licence"):
            registry.read_package(entry, data, "any")

    def test_a_server_must_be_a_file_of_every_package_pinned(self):
        server = {
            "id": "lang-server",
            "language": "Lang",
            "program": "server/lang-server",
            "grammars": ["lang"],
            "args": [],
            "version": ["--version"],
        }
        entry, data = package(extra=[("extension/server/lang-server", b"\x7fELF")])
        entry = dict(entry, uses=["language-server"], server=server)
        described, _ = registry.read_package(entry, data, "any")
        # it brings no theme that PiGit uses, and the index says what is started
        self.assertEqual(described["brings"], {})
        self.assertEqual(described["server"], server)
        self.assertEqual(described["uses"], ["language-server"])
        # a package without the program, with a folder in its place, or with
        # an empty file there, is refused
        for extra in ([], [("extension/server/lang-server/", b"")], [("extension/server/lang-server", b"")]):
            other, data = package(extra=extra)
            other = dict(other, uses=["language-server"], server=server)
            with self.assertRaisesRegex(registry.Refused, "does not hold the server"):
                registry.read_package(other, data, "any")

    def test_a_path_stays_inside_its_folder(self):
        self.assertEqual(registry.inside("./themes/a.json"), "themes/a.json")
        self.assertEqual(registry.inside("themes\\a.json"), "themes/a.json")
        self.assertIsNone(registry.inside("../a.json"))
        self.assertIsNone(registry.inside("/etc/hostname"))
        self.assertIsNone(registry.inside("themes/../../a.json"))


if __name__ == "__main__":
    unittest.main()
