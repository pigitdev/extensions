#!/usr/bin/env python3
"""What the branch `index` holds next: `publish.py <published> <built> <next>`.

`published` is a copy of the branch as it is. The next one holds what was built, and each package and
list that was published before and is listed no more, for twelve months: an index somebody read yesterday still
leads to its packages. What was built is refused where it goes back from what is published.

While `contracts/v1/keys.json` has no key, the second index goes out as it was built. With one in it,
the signed index stays as it is, and the new one waits as `v2/staged.json` for `tools/sign.py`.
"""
import datetime
import json
from pathlib import Path
import shutil
import sys

import index_v2
import published

KEPT = "kept.json"
DAYS = 365


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def live(folder):
    """The second index as it is published, or none where there is none yet."""
    path = folder / index_v2.PLACE
    return index_v2.opened(path.read_bytes())[0] if path.is_file() else None


def serial(old, new):
    """The count of `new`: one more than what is published, unless it says the same."""
    if old is None:
        return 1
    is_same = {**old, "serial": 0} == {**new, "serial": 0}
    return old["serial"] + (not is_same)


def keep(old, out, today):
    """Takes along the packages that are published and were not built again."""
    since = read(old / KEPT) if (old / KEPT).is_file() else {}
    kept = {}
    for path in sorted([*old.rglob("*.vsix"), *old.glob("v2/files/*.json")]):
        name = path.relative_to(old).as_posix()
        if (out / name).exists() or name.startswith(".git/"):
            continue
        gone = since.get(name, today.isoformat())
        if (today - datetime.date.fromisoformat(gone)).days > DAYS:
            continue
        (out / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, out / name)
        kept[name] = gone
    (out / KEPT).write_text(json.dumps(kept, indent=1) + "\n", encoding="utf-8")
    return kept


def prepare(old, built, out, today, keys):
    """Writes the next branch to `out`, and gives what is wrong with it, a line each."""
    wrong = []
    if (old / "index.json").is_file():
        wrong += published.compare(read(old / "index.json"), read(built / "index.json"))
    before = live(old)
    index, _ = index_v2.opened((built / index_v2.PLACE).read_bytes())
    if before is not None:
        wrong += published.compare(before, index)
        for ident in published.gone(before, index):
            print(f"{ident} is listed no more")
    if wrong:
        return sorted(set(wrong))
    shutil.copytree(built, out)
    index["serial"] = serial(before, index)
    made = index_v2.envelope(index)
    if not keys:
        (out / index_v2.PLACE).write_text(made, encoding="utf-8")
    else:
        (out / index_v2.STAGED).write_text(made, encoding="utf-8")
        (out / index_v2.PLACE).unlink()
        if (old / index_v2.PLACE).is_file():
            shutil.copyfile(old / index_v2.PLACE, out / index_v2.PLACE)
        if before == index:
            (out / index_v2.STAGED).unlink()
    kept = keep(old, out, today)
    print(f"index {index['serial']}: {len(index['extensions'])} listed, {len(index['withdrawn'])} withdrawn, "
          f"{len(kept)} packages kept from before")
    return []


def main(args):
    if len(args) != 3:
        print(__doc__, file=sys.stderr)
        return 2
    wrong = prepare(*map(Path, args), datetime.date.today(), index_v2.keys())
    for line in wrong:
        print(line, file=sys.stderr)
    return 1 if wrong else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
