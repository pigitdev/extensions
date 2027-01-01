#!/usr/bin/env python3
"""Says which drivers a run of `.github/workflows/drivers.yml` is about, as a list in JSON.

    drivers.py <ref> [<base>]

A tag `driver-<folder>-<version>` is of one driver, and has to be of the version it is in.
Any other ref is of the drivers that changed since `<base>`, and of every one where
something changed that they share.
"""

import json
import pathlib
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
TAG = "refs/tags/"
# What each driver is built, packed and tried with.
SHARED = ("drivers/shared/", ".github/workflows/drivers.yml", "tools/crate_licences.py", "tools/drivers.py",
          "tools/pack_server.py")


def versions(root=ROOT):
    """Every driver by its folder, with the version it is in."""
    made = sorted((root / "drivers").glob("*/package.json"))
    return {path.parent.name: json.loads(path.read_text())["version"] for path in made}


def tagged(ref, drivers):
    for name, version in drivers.items():
        if ref == f"{TAG}driver-{name}-{version}":
            return [name]
    raise SystemExit(f"{ref} names no driver in the version it is in")


def changed(paths, drivers):
    if any(path.startswith(SHARED) for path in paths):
        return list(drivers)
    return [name for name in drivers if any(path.startswith(f"drivers/{name}/") for path in paths)]


def main(ref, base=None):
    drivers = versions()
    if ref.startswith(TAG):
        names = tagged(ref, drivers)
    else:
        since = subprocess.run(["git", "diff", "--name-only", f"{base}...HEAD"], check=True, capture_output=True,
                               text=True, cwd=ROOT)
        names = changed(since.stdout.splitlines(), drivers)
    print(json.dumps(names))


if __name__ == "__main__":
    main(*sys.argv[1:])
