#!/usr/bin/env python3
"""The slash commands of Codex's terminal, read from its source.

Codex's app-server lists its skills and none of its commands: they are an enum
in its terminal's own crate. This reads that one file at a release's tag with
ast-grep and keeps what it says in harnesses/codex/commands.json, so a release
that adds, renames or drops a command shows as a change to review.

    tools/codex_commands.py                 the newest release, compared with the file
    tools/codex_commands.py --write         and written to it
    tools/codex_commands.py --write 0.180.0 a release by its version

It says what Codex has. What PiGit offers is `pigit.harnessCommands` in a
package, and what a command does is PiGit's adapter's. Exits 1 where the file
and the release differ.
"""

import argparse
import json
import os
import pathlib
import re
import subprocess
import sys
import tempfile
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parent.parent
KEPT = ROOT / "harnesses/codex/commands.json"
SOURCE = "codex-rs/tui/src/slash_command.rs"
MOST = 4 * 1024 * 1024


class Refused(Exception):
    """The source does not read as it did: a person has to look."""


def fetch(url):
    headers = {"User-Agent": "pigit-extensions"}
    token = os.environ.get("GITHUB_TOKEN")
    if token and url.startswith("https://api.github.com/"):
        headers["Authorization"] = f"Bearer {token}"
    with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=60) as reply:
        data = reply.read(MOST + 1)
    if len(data) > MOST:
        raise Refused("the answer is larger than a source file")
    return data.decode("utf-8")


def newest():
    tag = json.loads(fetch("https://api.github.com/repos/openai/codex/releases/latest"))["tag_name"]
    return version_of(tag.removeprefix("rust-v"))


def version_of(words):
    if not re.fullmatch(r"\d+\.\d+\.\d+", words):
        raise Refused(f"{words} is not a release's version")
    return words


def found(path, rule):
    """The text of every node `rule` matches in the file, in its order."""
    rule = {"id": "read", "language": "rust", "rule": rule}
    ran = subprocess.run(
        ["ast-grep", "scan", "--inline-rules", json.dumps(rule), "--json=compact", str(path)],
        capture_output=True, text=True, check=False)
    if ran.returncode not in (0, 1) or not ran.stdout.strip():
        raise Refused(f"ast-grep could not read the source: {ran.stderr.strip()[:200]}")
    rows = sorted(json.loads(ran.stdout), key=lambda row: row["range"]["byteOffset"]["start"])
    return [row["text"] for row in rows]


def within(function):
    return {"kind": "function_item", "stopBy": "end",
            "has": {"field": "name", "regex": f"^{function}$"}}


def kebab(variant):
    return re.sub(r"(?<!^)(?=[A-Z])", "-", variant).lower()


def names_in(words):
    return re.findall(r"\b(?:SlashCommand|Self)::([A-Z]\w*)", words)


def read(source):
    """The commands `source` declares, in the order Codex shows them."""
    with tempfile.TemporaryDirectory() as folder:
        path = pathlib.Path(folder) / "slash_command.rs"
        path.write_text(source, encoding="utf-8")
        enum = found(path, {"kind": "enum_item", "has": {"field": "name", "regex": "^SlashCommand$"}})
        described = found(path, {"kind": "match_arm", "inside": within("description")})
        arguments = found(path, {"kind": "macro_invocation", "inside": within("supports_inline_args")})
        during = found(path, {"kind": "match_arm", "inside": within("available_during_task")})
    if len(enum) != 1:
        raise Refused("there is no one SlashCommand enum")
    if 'serialize_all = "kebab-case"' not in source:
        raise Refused("the commands are no longer named from their variants")

    commands = {}
    attribute = ""
    body = re.sub(r"//[^\n]*", "", enum[0][enum[0].index("{") + 1:enum[0].rindex("}")])
    for part in re.findall(r"#\[[^\]]*\]|[A-Z]\w*", body):
        if part.startswith("#["):
            attribute += part
            continue
        shown = re.search(r'to_string\s*=\s*"([^"]+)"', attribute)
        others = re.findall(r'\bserialize\s*=\s*"([^"]+)"', attribute)
        name = shown[1] if shown else others.pop(0) if others else kebab(part)
        commands[part] = {"name": name, "aliases": sorted(others)}
        attribute = ""

    for arm in described:
        left, _, right = arm.partition("=>")
        said = re.search(r'"((?:[^"\\]|\\.)*)"', right)
        for variant in names_in(left):
            if said and variant in commands:
                commands[variant]["description"] = json.loads(f'"{said[1]}"')
    waits = set()
    for arm in during:
        left, _, right = arm.partition("=>")
        if right.strip().rstrip(",") == "false":
            waits.update(names_in(left))
    takes = set(names_in(" ".join(arguments)))

    if not commands or not takes or not waits:
        raise Refused("a part of the source reads as empty")
    missing = [row["name"] for row in commands.values() if "description" not in row]
    if missing:
        raise Refused("no description for " + ", ".join(missing))
    if len({row["name"] for row in commands.values()}) != len(commands):
        raise Refused("two commands have one name")
    return [{**row, "arguments": variant in takes, "duringTurn": variant not in waits}
            for variant, row in commands.items()]


def changes(before, after):
    """What a reader is told of the difference, a line each."""
    old = {row["name"]: row for row in before}
    new = {row["name"]: row for row in after}
    lines = [f"- Added `/{name}`: {new[name]['description']}" for name in new if name not in old]
    lines += [f"- Removed `/{name}`" for name in old if name not in new]
    lines += [f"- Changed `/{name}`: " + ", ".join(key for key in new[name] if new[name][key] != old[name].get(key))
              for name in new if name in old and new[name] != old[name]]
    if not lines and list(old) != list(new):
        lines.append("- The order changed")
    return lines


def main(args):
    asked = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    asked.add_argument("version", nargs="?")
    asked.add_argument("--write", action="store_true")
    asked = asked.parse_args(args)
    try:
        version = version_of(asked.version) if asked.version else newest()
        commands = read(fetch(f"https://raw.githubusercontent.com/openai/codex/rust-v{version}/{SOURCE}"))
    except (Refused, OSError, ValueError) as why:
        print(f"Codex's commands could not be read: {why}", file=sys.stderr)
        return 2
    kept = json.loads(KEPT.read_text(encoding="utf-8")) if KEPT.exists() else {"commands": []}
    lines = changes(kept["commands"], commands)
    if asked.write and (lines or not KEPT.exists()):
        KEPT.parent.mkdir(parents=True, exist_ok=True)
        KEPT.write_text(json.dumps(
            {"source": f"https://github.com/openai/codex/blob/rust-v{version}/{SOURCE}",
             "licence": "Apache-2.0", "version": version, "commands": commands},
            indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"Codex {version}: {len(commands)} commands")
    print("\n".join(lines) if lines else "Nothing changed")
    return 1 if lines else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
