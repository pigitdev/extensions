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


def bundle(ident, folder, listed, out):
    """What a release of PiGit brings by itself, in `<folder>/v1/bundle.json`: the rows of `ident`, and of
    the entries its extension.toml names in `bundled`. PiGit keeps a copy of this file and edits none of it
    (its tools/registry-bundle.py)."""
    kind = folder.name
    named = tomllib.loads((folder / "extension.toml").read_text(encoding="utf-8")).get("bundled", [])
    rows = {row["id"]: row for row in listed if row.get(kind)}
    if len(set(named)) != len(named) or ident in named or not set(named) <= set(rows):
        raise ValueError(f"`bundled` names other entries that hold {kind}, each once")
    sets = [{"id": one, "version": rows[one]["version"], "revision": rows[one].get("revision", 0),
             kind: rows[one][kind]} for one in sorted([ident, *named])]
    at = out / kind / "v1"
    at.mkdir(parents=True, exist_ok=True)
    (at / "bundle.json").write_text(json.dumps({"format": 1, "sets": sets}, indent=1, ensure_ascii=False) + "\n",
                                    encoding="utf-8")


def build(ident, folder, uses, rows, read_package, taken, out=None):
    """The row of the extension `ident`, with `rows` under the name of `folder`. What PiGit uses is in
    the reviewed row, as a server's and a driver's are."""
    entry = tomllib.loads((folder / "extension.toml").read_text(encoding="utf-8"))
    if set(entry) - {"bundled"} != {"version", "revision", "displayName", "summary"}:
        raise ValueError("extension.toml has version, revision, displayName and summary, and may have bundled")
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
