"""Holds an index that was built against the one that is published, for `publish.py`.

What is installed reads the next index as the later one. So a version never goes back, a version that
is there keeps its packages, and what an entry says of its catchers and adapters changes with its
`revision`. An entry that is gone is said, and refuses nothing.
"""
import versions

ROWS = ("catchers", "adapters")


def pinned(package):
    """What the bytes of a package are known by. Where they are fetched from may change."""
    return package and package["sha256"]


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
            is_same = all(pinned(now["packages"].get(name)) == pinned(package) for name, package in row["packages"].items())
            if not is_same:
                wrong.append(f"{ident}: another package under {row['version']}, which is published: count the version up")
            if revision == was and any(now.get(key) != row.get(key) for key in ROWS):
                wrong.append(f"{ident}: its catchers or adapters changed: count `revision` up from {was}")
    return wrong


def gone(old, new):
    return sorted({row["id"] for row in old["extensions"]} - {row["id"] for row in new["extensions"]})
