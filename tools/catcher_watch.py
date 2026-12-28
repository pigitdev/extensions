#!/usr/bin/env python3
"""Holds the catchers against the newest version of each program.

    tools/catcher_watch.py              every program, each in a container
    tools/catcher_watch.py curl go-tests  only these

A catcher that lags behind its program fails quietly: PiGit leaves a command alone that has an
option nobody described, and shows no result for a runner that says it in new words. So once a
week the newest version of each is asked for its options, and each runner is given a small project
with one test that passes, one that fails and one that is skipped.

Prints what differs as Markdown, and exits 1 where something does. Needs docker.
"""

import json
from pathlib import Path
import re
import subprocess
import sys
import tomllib

import catchers

SAMPLES = Path(__file__).resolve().parents[1] / "catchers/samples"

# Where each program is asked what options it has: an image, and what is run there.
HELP = {
    "curl": ("curlimages/curl:latest", ["curl", "--help", "all"]),
    "psql": ("postgres:alpine", ["psql", "--help"]),
    "mysql": ("mysql:latest", ["mysql", "--help"]),
    "mariadb": ("mariadb:latest", ["mariadb", "--help"]),
    "sqlite3": ("alpine:latest", ["sh", "-c", "apk add -q sqlite >/dev/null 2>&1; sqlite3 -help"]),
    # its image holds nothing else, and no shell
    "duckdb": ("duckdb/duckdb:latest", ["/duckdb", "-help"]),
}
# The programs that share the catcher of another.
SAME = {"mariadb": "mysql"}


class Broken(Exception):
    """A program could not be asked. That is no difference, and is not taken for one."""


def every():
    """All catchers of the registry by id, those in an entry among them."""
    found = {one["id"]: one for one in catchers.own()}
    for path in sorted((catchers.ROOT.parent / "extensions").glob("*.toml")):
        entry = tomllib.loads(path.read_text(encoding="utf-8"))
        found.update({one["id"]: one for one in entry.get("catchers", [])})
    return found


def docker(image, command, folder=None):
    mount = ["-v", f"{folder}:/sample:ro"] if folder else []
    asked = ["docker", "run", "--rm", "--pull", "always", "--quiet", "--entrypoint", "", *mount, image, *command]
    try:
        ran = subprocess.run(asked, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=900,
                             encoding="utf-8", errors="replace")
    except (OSError, subprocess.TimeoutExpired) as why:
        raise Broken(f"{image} could not be run: {why}") from why
    if ran.returncode in {125, 126, 127}:
        raise Broken(f"{image} could not be run: {ran.stdout[-400:]}")
    return ran.returncode, ran.stdout


def listed(text, is_words):
    """The options a help text lists, each with how many values it takes. One whose value may be
    left out, `--password[=name]`, takes it in the same word alone and counts as with none; where
    it would be the next word, as in `-serve [TOKEN]`, nobody can tell, which is None."""
    options = {}
    for line in re.sub(r"\x1b\[[0-9;]*m", "", text).splitlines():
        found = re.match(r"^ {0,8}(-[^\s,=<-]|--?[A-Za-z0-9\[][^\s,=<]*?)((?:, ?| +)(--[A-Za-z0-9][^\s=\[<]*))?((?:\[=|[\s=<]|$).*)$", line)
        if not found:
            continue
        names, rest = [one for one in (found[1], found[3]) if one], found[4]
        if rest.startswith(" ["):
            values = None
        elif is_words:
            # `-newline SEP   what it does`: its values are in capitals, before two spaces
            said = re.match(r"^((?: [A-Z][A-Z0-9_]*)*)(?:\s{2,}|$|[ .]+[a-z])", rest)
            values = len(said[1].split()) if said else 0
        else:
            values = int(re.match(r"^(=| ?<)", rest) is not None)
        for name in names:
            # `-[no]header` is two of them
            both = re.match(r"^-\[(no)\](.+)$", name)
            for one in ([f"-{both[2]}", f"-{both[1]}{both[2]}"] if both else [name]):
                options.setdefault(one, values)
    return options


def compare(catcher, options):
    """What a program has that its catcher does not, or has as something else."""
    sorts = {}
    for key, values in (("takes", 1), ("takes-two", 2), ("attached", 0), ("flags", 0), ("skips", None)):
        sorts.update({one: values for one in catcher.get(key, [])})
    differs = []
    for option, values in sorted(options.items()):
        if option not in sorts:
            # nothing can be made of a command with one whose value may be the next word
            sort = {0: "flags", 1: "takes", 2: "takes-two", None: "skips"}[values]
            differs.append(f"`{option}` is new: it belongs in `{sort}`")
        elif sorts[option] is not None and sorts[option] != values:
            differs.append(f"`{option}` takes {values} values now and not {sorts[option]}")
    return differs


def read(catcher, printed):
    """How the tests of `printed` went, as PiGit reads them by the catcher (`described.rs`): counts,
    and the names of those that failed."""
    lines = [(told["says"], re.compile(re.sub(r"\(\?<(?=[A-Za-z_])", "(?P<", told["line"])))
             for told in catcher["results"]]
    counted, seen, failed, groups, last = None, {"passed": 0, "skipped": 0}, [], [0, 0], None
    for line in printed.splitlines():
        said = [(says, found.groupdict()) for says, pattern in lines if (found := pattern.search(line))]
        for says, parts in sorted(said, key=lambda one: one[0] != "begins"):
            name = (parts.get("name") or "").strip() or last
            if says == "begins":
                last = name
            elif says == "failed" and name not in failed:
                failed.append(name)
            elif says in seen:
                seen[says] += 1
            elif says.startswith("group-"):
                groups[says == "group-failed"] += 1
            elif says == "counts":
                count = {key: int(value) for key, value in parts.items() if value and key != "took"}
                if not count:
                    continue
                bad, skipped = count.get("failed", 0) + count.get("errors", 0), count.get("skipped", 0)
                passed = count.get("passed", max(count.get("total", 0) - bad - skipped, 0))
                counted = [a + b for a, b in zip(counted or [0, 0, 0], [passed, bad, skipped])]
    passed, bad, skipped = counted or [seen["passed"], len(failed), seen["skipped"]]
    return {"passed": passed, "failed": bad, "skipped": skipped, "names": failed, "groups": groups}


def ask(name, all_of):
    """What differs for one program."""
    if name in HELP:
        catcher = all_of[SAME.get(name, name)]
        _, text = docker(*HELP[name])
        options = listed(text, catcher.get("style") == "words")
        if len(options) < 10:
            raise Broken(f"{name} lists {len(options)} options, so its help reads otherwise now")
        return compare(catcher, options)
    sample = json.loads((SAMPLES / name / "sample.json").read_text(encoding="utf-8"))
    differs = []
    for run in sample["runs"]:
        command = f"cp -r /sample /tmp/work && cd /tmp/work && {run['command']}"
        code, printed = docker(sample["image"], ["sh", "-c", command], SAMPLES / name)
        found = read(all_of[name], printed)
        found["code"] = code
        wrong = [f"{key} is {found[key]} and not {wanted}"
                 for key, wanted in run["expect"].items() if found[key] != wanted]
        if wrong:
            differs.append(f"`{run['command']}`: {'; '.join(wrong)}. It printed:\n\n```\n{printed[-1500:]}\n```\n")
    return differs


def main(names):
    all_of = every()
    names = names or [*HELP, *sorted(path.parent.name for path in SAMPLES.glob("*/sample.json"))]
    is_other = is_broken = False
    for name in names:
        try:
            differs = ask(name, all_of)
        except Broken as why:
            print(f"{name}: {why}", file=sys.stderr)
            is_broken = True
            continue
        print(f"{name}: {len(differs)} differ", file=sys.stderr)
        if differs:
            is_other = True
            print(f"### {name}\n")
            print("\n".join(f"- {one}" for one in differs) + "\n")
    # what differs is told of even where another program could not be asked
    return 1 if is_other else 3 if is_broken else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
