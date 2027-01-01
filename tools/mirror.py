#!/usr/bin/env python3
"""Puts a copy of each package that is somebody else's into the release `packages` of this repository:
`mirror.py <v2/index.json>`.

A host that is gone, or a version its publisher takes down, then stops no install: PiGit asks for the copy
where the first place does not answer, and holds it against the same SHA-256. Needs `gh`. A copy is never
written twice and never taken away.
"""
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile

import index_v2

RELEASE = "packages"
BASE = f"https://github.com/pigitdev/extensions/releases/download/{RELEASE}"
OURS = ("https://github.com/pigitdev/", "https://raw.githubusercontent.com/pigitdev/")
# licences that let a package be passed on unchanged, with the licence it holds
PASSED_ON = {"MIT", "MIT-0", "Apache-2.0", "BSD-2-Clause", "BSD-3-Clause", "ISC", "0BSD", "Zlib", "Unlicense",
             "CC0-1.0", "MPL-2.0"}


def may_pass_on(licence):
    """Whether one of the licences a package may be taken under allows it: `MIT OR Apache-2.0`."""
    return any(all(one.strip() in PASSED_ON for one in choice.split(" AND "))
               for choice in re.split(r" OR ", licence.strip("()")))


def with_copies(licence, packages):
    """`packages`, each of somebody else's with where its copy is."""
    if not may_pass_on(licence):
        return packages
    return {name: package if package["url"].startswith(OURS)
            else {**package, "mirror": f"{BASE}/{package['sha256']}.vsix"}
            for name, package in packages.items()}


def gh(*args):
    return subprocess.run(["gh", *args], check=True, stdout=subprocess.PIPE, text=True).stdout


def main(args):
    if len(args) != 1:
        print(__doc__, file=sys.stderr)
        return 2
    import hashlib
    import registry
    index, _ = index_v2.opened(Path(args[0]).read_bytes())
    wanted = {package["sha256"]: package for row in index["extensions"] for package in row["packages"].values()
              if "mirror" in package}
    if RELEASE not in {one["tagName"] for one in json.loads(gh("release", "list", "--limit", "200", "--json", "tagName"))}:
        gh("release", "create", RELEASE, "--latest=false", "--title", "Copies of packages",
           "--notes", "Packages of other publishers that an entry pins, unchanged, each named by its SHA-256. "
           "PiGit takes one from here where its own place does not answer. The licence of each is in it.")
    there = {one["name"] for one in json.loads(gh("release", "view", RELEASE, "--json", "assets"))["assets"]}
    for digest, package in sorted(wanted.items()):
        name = f"{digest}.vsix"
        if name in there:
            continue
        data = registry.fetch(package["url"], package["size"])
        if hashlib.sha256(data).hexdigest() != digest:
            print(f"{package['url']} is not what its entry pins", file=sys.stderr)
            return 1
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / name
            path.write_bytes(data)
            gh("release", "upload", RELEASE, str(path))
        print(f"copied {package['url']}")
    print(f"{len(wanted)} packages have a copy")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
