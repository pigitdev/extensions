#!/usr/bin/env python3
"""Takes the licences of all that a Rust program is built of.

    crate_licences.py <Cargo.toml> <folder>

Each crate in the program has its licence files in `<folder>/<name>-<version>/`. One
that has none is given the text of the licence it names, where `notices/` beside the
manifest has it as `<name>`; without that nothing is packed. What else `notices/` has is of
something in the program that is no crate, and is taken as it is.
"""

import json
import pathlib
import shutil
import subprocess
import sys

NAMES = ("licen", "copying", "notice", "unlicense", "copyright")


def built(manifest):
    """The crates that are in the program: what it needs as it runs, and so on."""
    said = subprocess.run(
        ["cargo", "metadata", "--format-version", "1", "--locked", "--manifest-path", manifest,
         "--filter-platform", host()],
        check=True, capture_output=True, text=True,
    )
    said = json.loads(said.stdout)
    needs = {node["id"]: [dep["pkg"] for dep in node["deps"]
                          if any(kind["kind"] is None for kind in dep["dep_kinds"])]
             for node in said["resolve"]["nodes"]}
    found, waiting = set(), [said["resolve"]["root"]]
    while waiting:
        crate = waiting.pop()
        if crate not in found:
            found.add(crate)
            waiting.extend(needs[crate])
    return [package for package in said["packages"] if package["id"] in found]


def host():
    said = subprocess.run(["rustc", "-vV"], check=True, capture_output=True, text=True).stdout
    return next(line.split(": ")[1] for line in said.splitlines() if line.startswith("host: "))


def take(manifest, out):
    own, without = pathlib.Path(manifest).resolve().parent, []
    crates = built(manifest)
    for crate in crates:
        folder = pathlib.Path(crate["manifest_path"]).parent
        texts = [path for path in sorted(folder.iterdir())
                 if path.is_file() and path.name.lower().startswith(NAMES)]
        notice = own / "notices" / crate["name"]
        if not texts and notice.is_file():
            texts = [notice]
        if not texts:
            without.append(f"{crate['name']} {crate['version']} ({crate['license']})")
            continue
        place = out / f"{crate['name']}-{crate['version']}"
        place.mkdir(parents=True, exist_ok=True)
        for text in texts:
            shutil.copyfile(text, place / text.name)
    names = {crate["name"] for crate in crates}
    notices = own / "notices"
    for notice in sorted(notices.iterdir()) if notices.is_dir() else []:
        if notice.name not in names:
            (out / notice.name).mkdir(parents=True, exist_ok=True)
            shutil.copyfile(notice, out / notice.name / "LICENSE")
    if without:
        raise SystemExit("no licence is known of: " + ", ".join(without))


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit(__doc__)
    take(sys.argv[1], pathlib.Path(sys.argv[2]))
