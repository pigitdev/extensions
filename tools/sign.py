#!/usr/bin/env python3
"""Signs the index that waits, on the computer of whoever holds the key. Nothing else signs one.

    sign.py --new-key <file>     makes a key, sealed with a passphrase, and prints its public half
    sign.py --key <file>         shows what the waiting index changes, asks, signs it and publishes it
    sign.py --key <file> --again signs the published index with one more key, for a change of keys

The key never leaves its file: openssl reads it and asks for the passphrase itself.
"""
import argparse
import base64
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile

import index_v2

REMOTE = "https://github.com/pigitdev/extensions.git"


def name_of(public):
    """A key's id: the start of its SHA-256, so that it says which key and nobody chooses it."""
    return hashlib.sha256(public).hexdigest()[:16]


def new_key(path):
    if path.exists():
        raise index_v2.Wrong(f"{path} is there already")
    path.touch(mode=0o600)
    try:
        index_v2.openssl("genpkey", "-algorithm", "ed25519", "-aes-256-cbc", "-out", path)
    except subprocess.CalledProcessError:
        path.unlink()
        raise
    public = index_v2.public_of(path)
    print("Add this to `keys` in contracts/v1/keys.json, here and in PiGit:")
    print(json.dumps({"id": name_of(public), "public": base64.b64encode(public).decode()}))


def changes(old, new):
    """What signing `new` changes for those who have `old`, a line each."""
    rows = {row["id"]: row for row in (old or {}).get("extensions", [])}
    lines = []
    for row in new["extensions"]:
        was = rows.pop(row["id"], None)
        if was is None:
            lines.append(f"new        {row['id']} {row['version']}")
        elif was != row:
            what = [key for key in {*was, *row} if was.get(key) != row.get(key)]
            lines.append(f"changed    {row['id']} {was['version']} > {row['version']} ({', '.join(sorted(what))})")
    lines += [f"gone       {ident}" for ident in rows]
    before = (old or {}).get("withdrawn", [])
    lines += [f"withdrawn  {one['id']} {', '.join(one['versions']) or 'every version'}: {one['why']}"
              for one in new["withdrawn"] if one not in before]
    lines += [f"allowed again  {one['id']}" for one in before if one["id"] not in {now["id"] for now in new["withdrawn"]}]
    if (old or {}).get("files") != new["files"]:
        lines.append("changed    the language packs")
    return lines


def signed(outer, private, known, others=()):
    """The envelope with a signature by the key in `private`, which has to be one PiGit knows."""
    public = index_v2.public_of(private)
    name = name_of(public)
    if known.get(name) != public:
        raise index_v2.Wrong(f"the key {name} is not in contracts/v1/keys.json, so PiGit would refuse it")
    made = {"key": name, "signature": base64.b64encode(index_v2.sign(outer["index"], private)).decode()}
    signatures = [one for one in others if one["key"] != name] + [made]
    done = {**outer, "signatures": signatures}
    if not index_v2.is_trusted({**done, "signatures": [made]}, known):
        raise index_v2.Wrong("the signature does not hold")
    return json.dumps(done, ensure_ascii=False) + "\n"


def git(folder, *args):
    return subprocess.run(["git", "-C", str(folder), *args], check=True, stdout=subprocess.PIPE, text=True).stdout


def publish(private, is_again, ask=input, remote=REMOTE):
    with tempfile.TemporaryDirectory() as folder:
        folder = Path(folder)
        git(folder, "clone", "--quiet", "--depth", "1", "--branch", "index", remote, "branch")
        branch = folder / "branch"
        live, staged = branch / index_v2.PLACE, branch / index_v2.STAGED
        before, held = index_v2.opened(live.read_bytes()) if live.is_file() else (None, None)
        path = live if is_again else staged
        if not path.is_file():
            print("No index waits for a signature.")
            return 0
        index, outer = index_v2.opened(path.read_bytes())
        known = index_v2.keys()
        if is_again:
            if not index_v2.is_trusted(held, known):
                raise index_v2.Wrong("the published index is signed by no key PiGit knows")
        elif before is not None and index["serial"] <= before["serial"]:
            raise index_v2.Wrong(f"index {index['serial']} is no later than {before['serial']}, which is published")
        print(f"Index {index['serial']}, after {before['serial'] if before else 'none'}:")
        for line in changes(None if is_again else before, index):
            print(f"  {line}")
        if ask("Sign and publish it? Type yes: ").strip() != "yes":
            print("Nothing was signed.")
            return 1
        live.write_text(signed(outer, private, known, held["signatures"] if is_again else ()), encoding="utf-8")
        if not is_again:
            staged.unlink()
        git(branch, "add", "--all")
        git(branch, "commit", "--quiet", "--message", f"Sign index {index['serial']}")
        # one that was built meanwhile stops this, and is read first
        git(branch, "push", "--quiet", "origin", "index")
        print(f"Index {index['serial']} is published.")
        return 0


def main(args):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    what = parser.add_mutually_exclusive_group(required=True)
    what.add_argument("--new-key", type=Path, metavar="FILE")
    what.add_argument("--key", type=Path, metavar="FILE")
    parser.add_argument("--again", action="store_true")
    given = parser.parse_args(args)
    try:
        if given.new_key:
            new_key(given.new_key)
            return 0
        return publish(given.key, given.again)
    except (index_v2.Wrong, subprocess.CalledProcessError) as why:
        print(why, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
