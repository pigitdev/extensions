"""Build reviewed Run providers without downloading or executing a package."""
import hashlib
import io
import json
from pathlib import Path
import re
import zipfile

ROOT = Path(__file__).resolve().parents[1] / "runs"
BASE = "https://raw.githubusercontent.com/pigitdev/extensions/index/runs/v1"
NATIVE = {name: [name] for name in "cargo node python just make go task composer ctest phpunit dart".split()}
NATIVE.update(deno=["deno", "deno_comments"], jvm=["gradle_build", "gradle_settings", "maven"],
              dotnet=[], ruby=[], sql=[])
MANY = {"just", "make", "gradle_build", "gradle_settings", "task", "phpunit"}


def require(condition, message="Invalid Run rule"):
    if not condition:
        raise ValueError(message)


def distinct(pairs):
    result = {}
    for key, value in pairs:
        require(key not in result, f"Repeated key {key}")
        result[key] = value
    return result


def matches(pattern, value):
    return isinstance(value, str) and re.fullmatch(pattern, value) is not None


def unique(values, limit, check):
    return (isinstance(values, list) and 1 <= len(values) <= limit
            and all(isinstance(v, str) and check(v) for v in values) and len(set(values)) == len(values))


def filenames(values):
    return unique(values, 8, lambda s: matches(r"(?!-)[A-Za-z0-9_.-]{1,128}(?<!\.)", s))


def validate(raw, owner):
    require(len(raw) <= 65536, "Run manifest exceeds 64 KiB")
    rules = json.loads(raw.decode("utf-8"), object_pairs_hook=distinct)["pigit"]["runDetectors"]
    require(isinstance(rules, list) and 1 <= len(rules) <= 16)
    seen = set()
    for rule in rules:
        require(isinstance(rule, dict) and set(rule) <= {
            "version", "id", "label", "reader", "effects", "runs", "program", "args", "requires"})
        name = rule["id"]
        require(type(rule["version"]) is int and rule["version"] == 1)
        require(matches("[a-z][a-z0-9-]{0,63}", name) and name not in seen)
        seen.add(name)
        for field, limit in [("label", 64), ("runs", 256)]:
            require(matches(r"[ -~]+", rule[field]) and rule[field].strip() and len(rule[field]) <= limit)
        require(unique(rule["effects"], 5, {"project-code", "build", "network", "writes",
                                            "project-executable"}.__contains__)
                and "project-code" in rule["effects"])
        reader = rule["reader"]
        kind = reader["kind"]
        if kind == "native":
            require(len(rules) == 1 and name in NATIVE and owner == "pigit.run-" + name)
            require(rule.get("requires", []) == [] and rule.get("args", []) == [] and rule.get("program", "") == "")
            files = reader["files"]
            require(set(reader) == {"kind", "files"} and isinstance(files, dict)
                    and set(files) == set(NATIVE[name]))
            for key, group in files.items():
                require(filenames(group) and (len(group) == 1 or key in MANY))
            continue
        require(owner not in {"pigit.run-" + k for k in NATIVE})
        require(filenames(rule["requires"]) and matches("[a-z0-9][a-z0-9_+-]{0,127}", rule["program"]))
        require(rule["program"] not in {"sh", "bash", "zsh", "fish", "dash", "ksh", "cmd", "powershell",
                                        "pwsh", "env", "sudo", "doas"})
        args = rule.get("args", [])
        require(isinstance(args, list) and len(args) <= 16)
        keys = 0
        for arg in args:
            require(isinstance(arg, dict) and len(arg) == 1)
            if arg.get("key") is True:
                keys += 1
            else:
                require(matches("[A-Za-z0-9_.:=+-]{1,128}", arg.get("literal")) and ".." not in arg["literal"])
        if kind == "marker":
            require(keys == 0 and set(reader) == {"kind"})
        else:
            require(kind in ("json-keys", "toml-keys") and set(reader) == {"kind", "file", "path"})
            require(keys == 1 and reader["file"] in rule["requires"])
            require(isinstance(reader["path"], list) and 1 <= len(reader["path"]) <= 8
                    and all(matches(r"[A-Za-z0-9_:][A-Za-z0-9_:.-]{0,127}", s) for s in reader["path"]))
    return [{"id": r["id"], "label": r["label"], "runs": r["runs"], "effects": r["effects"]} for r in rules]


def packed(files):
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as archive:
        for name, content in files.items():
            info = zipfile.ZipInfo(name)
            info.create_system = 3
            info.external_attr = 0o100644 << 16
            archive.writestr(info, content)
    return data.getvalue()


def build(read_package, reserved, out=None):
    listed, pins, archives = [], [], {}
    release = json.loads((ROOT / "release.json").read_bytes(), object_pairs_hook=distinct)
    directory = out / "runs/v1" if out else None
    if directory:
        directory.mkdir(parents=True, exist_ok=True)
    for path in sorted(ROOT.glob("*.json")):
        if path.name == "release.json":
            continue
        raw = path.read_bytes()
        manifest = json.loads(raw, object_pairs_hook=distinct)
        require(matches("[a-z][a-z0-9-]{0,63}", path.stem))
        require(matches(r"[0-9]+\.[0-9]+\.[0-9]+", manifest.get("version")), "Use a numeric release version")
        require(set(manifest) == {"name", "publisher", "version", "description", "displayName", "license", "pigit"}
                and set(manifest["pigit"]) == {"runDetectors"}, "Unexpected provider manifest fields")
        owner = "pigit.run-" + path.stem
        require(owner not in reserved and manifest["publisher"] == "pigit" and
                manifest["name"] == "run-" + path.stem, f"Conflicting package {owner}")
        validate(raw, owner)
        archive = packed({"extension/package.json": raw, "extension/LICENSE": (ROOT / "LICENSE").read_bytes()})
        digest = hashlib.sha256(archive).hexdigest()
        filename = f"{digest}.vsix"
        package = {"url": f"{BASE}/{filename}", "sha256": digest, "size": len(archive)}
        entry = dict(id=owner, version=manifest["version"], summary=manifest["description"],
                     uses=["run-detectors"], package={"any": package})
        row, _ = read_package(entry, archive, "any")
        listed.append(dict(row, packages=entry["package"], icon=None))
        if directory:
            (directory / filename).write_bytes(archive)
        if path.stem in release["bundled"]:
            archives[path.stem] = archive
            pins.append(dict(id=owner, version=entry["version"], sha256=digest))
    by_id = {pin["id"]: pin for pin in pins}
    order = release["bundled"]
    require(len(order) == len(set(order)) == len(archives), "Missing or duplicate default")
    lock = json.dumps([by_id["pigit.run-" + name] for name in order], indent=2) + "\n"
    if directory:
        (directory / "providers.lock.json").write_text(lock)
        (directory / "providers.zip").write_bytes(packed({name + ".vsix": archives[name] for name in order}))
        (directory / "index.json").write_text(json.dumps({"format": 1, "extensions": listed}, indent=2) + "\n")
    return listed
