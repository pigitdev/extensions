#!/usr/bin/env python3
"""Holds an index that was built against the one that is published: `published.py <old> <new>`.

What is installed reads the next index as the later one. So a version never goes back, a version that
is there keeps its packages, and what an entry says of its catchers and adapters changes with its
`revision`. An entry that is gone is said, and refuses nothing.
"""
import json
from pathlib import Path
import sys

import versions

ROWS = ("catchers", "adapters")


def compare(old, new):
    """What is wrong with publishing `new` after `old`, a line each."""
    wrong = []
    after = {row["id"]: row for row in new["extensions"]}
    if len(after) != len(new["extensions"]):
        wrong.append("an extension is listed twice")
    for row in old["extensions"]:
        ident, now = row["id"], after.get(row["id"])
        if now is None:
            continue
        before, version = versions.key(row["version"]), versions.key(now["version"])
        if version < before:
            wrong.append(f"{ident}: {now['version']} is older than {row['version']}, which is published")
        was, revision = row.get("revision", 0), now.get("revision", 0)
        if revision < was:
            wrong.append(f"{ident}: revision {revision} is less than {was}, which is published")
        if now["version"] == row["version"]:
            # one more platform is no other package
            packages = {name: now["packages"].get(name) for name in row["packages"]}
            if packages != row["packages"]:
                wrong.append(f"{ident}: another package under {row['version']}, which is published: count the version up")
            if revision == was and any(now.get(key) != row.get(key) for key in ROWS):
                wrong.append(f"{ident}: its catchers or adapters changed: count `revision` up from {was}")
    return wrong


def gone(old, new):
    return sorted({row["id"] for row in old["extensions"]} - {row["id"] for row in new["extensions"]})


def main(args):
    if len(args) != 2:
        print(__doc__, file=sys.stderr)
        return 2
    old, new = (json.loads(Path(path).read_text(encoding="utf-8")) for path in args)
    wrong = compare(old, new)
    for ident in gone(old, new):
        print(f"{ident} is listed no more")
    for line in wrong:
        print(line, file=sys.stderr)
    return 1 if wrong else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
