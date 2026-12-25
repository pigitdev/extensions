#!/usr/bin/env python3
"""Packs a language server that was built here as the package an entry pins.

    pack_server.py <name> <program> <notices> <package.vsix>

`<name>` is a folder of `servers/`, `<program>` what was built of it, and
`<notices>` a folder with the licences of what is in it. The same files give the
same package, byte for byte: their order, times and modes are fixed.
"""

import json
import pathlib
import sys
import zipfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
TIME = (1980, 1, 1, 0, 0, 0)


def pack(source, program, notices, out):
    """Writes the package at `out`: the manifest, the program and the notices."""
    manifest = (source / "package.json").read_bytes()
    name = json.loads(manifest)["name"]
    licences = {
        f"LICENSES/{path.relative_to(notices).as_posix()}": path.read_bytes()
        for path in notices.rglob("*")
        if path.is_file()
    }
    if not licences:
        raise SystemExit(f"{notices} holds no licence")
    files = {"package.json": manifest, f"server/{name}": program.read_bytes(), **licences}
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        for path, data in sorted(files.items()):
            info = zipfile.ZipInfo(f"extension/{path}", TIME)
            info.create_system = 3
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = (0o100755 if path.startswith("server/") else 0o100644) << 16
            archive.writestr(info, data)


def main(args):
    if len(args) != 4:
        print(__doc__, file=sys.stderr)
        return 2
    name, program, notices, out = args
    pack(ROOT / "servers" / name, pathlib.Path(program), pathlib.Path(notices), pathlib.Path(out))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
