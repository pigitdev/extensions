"""The extension that holds what PiGit reads of things that have no extension of their own: the files
of a folder here, in one reviewed row. Its package holds nothing but its name."""
import hashlib
import json
import tomllib

import run_providers

BASE = "https://raw.githubusercontent.com/pigitdev/extensions/index"


def own(folder, check):
    """What the files of `folder` say, one in each, named after its id."""
    found = []
    for path in sorted(folder.glob("*.toml")):
        if path.name == "extension.toml":
            continue
        one = tomllib.loads(path.read_text(encoding="utf-8"))
        if one.get("id") != path.stem:
            raise ValueError(f"{path.name} is named after its id")
        found.append(one)
    return check(found)


def build(ident, folder, uses, rows, read_package, taken, out=None):
    """The row of the extension `ident`, with `rows` under the name of `folder`. What PiGit uses is in
    the reviewed row, as a server's and a driver's are."""
    entry = tomllib.loads((folder / "extension.toml").read_text(encoding="utf-8"))
    if set(entry) != {"version", "revision", "displayName", "summary"}:
        raise ValueError("extension.toml has version, revision, displayName and summary")
    if type(entry["revision"]) is not int or entry["revision"] < 1:
        raise ValueError("revision counts the changes of the files beside it, from 1")
    if ident in taken:
        raise ValueError(f"{ident} is built from {folder.name}/")
    publisher, name = ident.split(".")
    manifest = {"publisher": publisher, "name": name, "version": entry["version"], "displayName": entry["displayName"],
                "description": entry["summary"], "license": "SEE LICENSE IN LICENSE"}
    licence = (run_providers.ROOT / "LICENSE").read_bytes()
    raw = (json.dumps(manifest, indent=2) + "\n").encode()
    archive = run_providers.packed({"extension/package.json": raw, "extension/LICENSE": licence})
    digest = hashlib.sha256(archive).hexdigest()
    package = {"url": f"{BASE}/{folder.name}/v1/{digest}.vsix", "sha256": digest, "size": len(archive)}
    made = {"id": ident, "version": entry["version"], "summary": entry["summary"], "uses": uses,
            "revision": entry["revision"],
            "package": {"any": package}, folder.name: rows}
    row, _ = read_package(made, archive, "any")
    if out:
        at = out / folder.name / "v1"
        at.mkdir(parents=True, exist_ok=True)
        (at / f"{digest}.vsix").write_bytes(archive)
    return dict(row, packages=made["package"], icon=None)
