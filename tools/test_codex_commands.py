#!/usr/bin/env python3
"""Tests of the reader of Codex's commands, on a source of the same shape.
They need ast-grep and fetch nothing: `python3 tools/test_codex_commands.py`."""

import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import codex_commands  # noqa: E402

SOURCE = '''
#[derive(EnumString, EnumIter)]
#[strum(serialize_all = "kebab-case")]
pub enum SlashCommand {
    // DO NOT ALPHA-SORT! Order is shown.
    Review,
    DebugConfig,
    #[strum(to_string = "rc", serialize = "remote")]
    Rc,
    #[strum(serialize = "setup-default-sandbox")]
    ElevateSandbox,
    Quit,
    Exit,
}

impl SlashCommand {
    pub fn description(self) -> &'static str {
        match self {
            SlashCommand::Review => "review my \\"current\\" changes",
            SlashCommand::DebugConfig => {
                "show config layers"
            }
            Self::Rc => "remote control",
            SlashCommand::ElevateSandbox => "set up a sandbox",
            SlashCommand::Quit | SlashCommand::Exit => "exit Codex",
        }
    }
    pub fn supports_inline_args(self) -> bool {
        matches!(self, SlashCommand::Review | SlashCommand::Rc)
    }
    pub fn other(self) -> bool {
        matches!(self, SlashCommand::Quit)
    }
    pub fn available_during_task(self) -> bool {
        match self {
            SlashCommand::Review | SlashCommand::ElevateSandbox => false,
            SlashCommand::Quit | SlashCommand::Exit => true,
            SlashCommand::Rc | SlashCommand::DebugConfig => true,
        }
    }
}
'''


class Commands(unittest.TestCase):
    def test_every_command_is_read_in_the_order_it_is_shown(self):
        def row(name, description, arguments=False, during=True, aliases=()):
            return {"name": name, "aliases": list(aliases), "description": description,
                    "arguments": arguments, "duringTurn": during}
        self.assertEqual(codex_commands.read(SOURCE), [
            row("review", 'review my "current" changes', arguments=True, during=False),
            row("debug-config", "show config layers"),
            row("rc", "remote control", arguments=True, aliases=["remote"]),
            row("setup-default-sandbox", "set up a sandbox", during=False),
            row("quit", "exit Codex"),
            row("exit", "exit Codex"),
        ])

    def test_a_source_that_reads_otherwise_is_refused_and_never_an_empty_list(self):
        for was, now in [("enum SlashCommand", "enum Command"),
                         ("fn description", "fn words"),
                         ("fn supports_inline_args", "fn takes"),
                         ("fn available_during_task", "fn during"),
                         ('serialize_all = "kebab-case"', 'serialize_all = "lowercase"'),
                         ('Self::Rc => "remote control",', "")]:
            self.assertIn(was, SOURCE)
            with self.subTest(was=was), self.assertRaises(codex_commands.Refused):
                codex_commands.read(SOURCE.replace(was, now))

    def test_only_a_plain_release_names_what_is_fetched(self):
        self.assertEqual(codex_commands.version_of("0.180.0"), "0.180.0")
        for bad in ["", "0.180.0-alpha.1", "main", "../x", "0.1.0/../y"]:
            with self.subTest(bad=bad), self.assertRaises(codex_commands.Refused):
                codex_commands.version_of(bad)

    def test_a_change_is_told_by_the_commands_it_touches(self):
        before = codex_commands.read(SOURCE)
        after = [dict(row) for row in before if row["name"] != "quit"]
        after[0]["description"] = "review"
        after.append({**before[0], "name": "goal", "description": "set a goal"})
        self.assertEqual(codex_commands.changes(before, after), [
            "- Added `/goal`: set a goal", "- Removed `/quit`", "- Changed `/review`: description"])
        self.assertEqual(codex_commands.changes(before, before), [])
        self.assertEqual(codex_commands.changes(before, before[::-1]), ["- The order changed"])


if __name__ == "__main__":
    unittest.main()
