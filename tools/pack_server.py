#!/usr/bin/env python3
"""Packs a language server or a database's driver that was built here as the package
an entry pins.

    pack_server.py <name> <program> <notices> <package.vsix>

`<name>` is a folder of `servers/` or `drivers/`, `<program>` what was built of it, and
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
    """Writes the package at `out`: the manifest, the program, its picture and the notices. The
    program is in `server/` or `driver/`, as its source is in one of the two."""
    place = source.parent.name.removesuffix("s")
    manifest = (source / "package.json").read_bytes()
    name = json.loads(manifest)["name"]
    licences = {
        f"LICENSES/{path.relative_to(notices).as_posix()}": path.read_bytes()
        for path in notices.rglob("*")
        if path.is_file()
    }
    if not licences:
        raise SystemExit(f"{notices} holds no licence")
    files = {"package.json": manifest, f"{place}/{name}": program.read_bytes(), **licences}
    # a driver's own picture, which its entry names
    icon = source / "icon.svg"
    if icon.is_file():
        files[f"{place}/icon.svg"] = icon.read_bytes()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        for path, data in sorted(files.items()):
            info = zipfile.ZipInfo(f"extension/{path}", TIME)
            info.create_system = 3
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = (0o100755 if path == f"{place}/{name}" else 0o100644) << 16
            archive.writestr(info, data)


def main(args):
    if len(args) != 4:
        print(__doc__, file=sys.stderr)
        return 2
    name, program, notices, out = args
    folders = [ROOT / kind / name for kind in ("servers", "drivers")]
    source = next((folder for folder in folders if folder.is_dir()), None)
    if source is None:
        raise SystemExit(f"nothing here is called {name}")
    pack(source, pathlib.Path(program), pathlib.Path(notices), pathlib.Path(out))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
