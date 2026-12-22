"""Build the language channel from reviewed entries and pinned package bytes."""

from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory
import tomllib
import zipfile

from jsonschema import Draft202012Validator

ROOT = Path(__file__).resolve().parents[1]
CONTRACT = ROOT / "contracts/v1"
BASE = "https://raw.githubusercontent.com/pigitdev/extensions/index/languages/v1/packages/"
ROLES = {"servers": "server-profile", "runners": "test-runner",
         "formatters": "formatter", "presets": "run-preset"}
MIB = 1024 * 1024


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def unique(pairs):
    obj = dict(pairs)
    require(len(obj) == len(pairs), "duplicate JSON keys")
    return obj


def decode(data):
    return json.loads(data.decode("utf-8"), object_pairs_hook=unique,
                      parse_constant=lambda s: require(False, s))


def validator(name):
    schema = decode((CONTRACT / f"{name}.schema.json").read_bytes())
    Draft202012Validator.check_schema(schema)
    return Draft202012Validator(schema)


ENTRY, MANIFEST = validator("entry"), validator("manifest")
PATH = re.compile(ENTRY.schema["$defs"]["path"]["pattern"])


def valid(schema, value):
    error = next(schema.iter_errors(value), None)
    if error:
        raise ValueError(f"{error.json_path}: {error.message}")


def digest(data):
    return sha256(data).hexdigest()


def checked_path(name):
    require(len(name) <= 512 and PATH.fullmatch(name)
            and all(not p.endswith(".") for p in name.split("/")), f"unsafe path {name}")
    return name


def distinct(items, description):
    result = set(items)
    require(len(result) == len(items), f"duplicate {description}")
    return result


def check_effects(role, tool):
    effects = set(tool["effects"])
    require(not effects or tool.get("runs"), "the offer must describe the effects")
    if role in ("presets", "runners"):
        require("project-code" in effects, "tool runs project code")
    if role == "runners" and "adapter" not in tool:
        require(not tool.get("scripts") and tool.get("report") in
                {"tap", "junit", "ctrf", "go-json", "libtest", "nextest"},
                "this report needs an adapter")
    if role == "servers":
        require(len(json.dumps([tool.get("settings"), tool.get("initialization_options")]))
                <= 65536, "settings too large")
        require(set(tool.get("language_ids", {})) <= set(tool["languages"]) | {"jsx"},
                "unknown language override")
        for word in tool.get("version", []) + tool.get("args", []):
            require(word.isprintable(), "control in argument")
        return
    for action in ("list", "run", "run_file", "run_case", "args"):
        words = tool.get(action, [])
        slots = {w["slot"] for w in words if "slot" in w}
        case = slots & {"case", "go-subtest", "exact-regex"}
        require(bool(case) == (action == "run_case" and action in tool), "wrong case slot")
        if action == "run_file" and action in tool:
            require("absolute-file" in slots, "missing file slot")
        require("report-file" not in slots or role == "runners", "unexpected report")
        for word in words:
            literal = word.get("literal", "x")
            require(literal.isprintable() and not any(c in literal for c in "\x60$|&;<>"),
                    "unsafe command word")


def review(entry, manifest, files):
    valid(ENTRY, entry)
    valid(MANIFEST, manifest)
    require(entry["id"] == manifest["publisher"] + "." + manifest["name"]
            and entry["version"] == manifest["version"], "identity mismatch")
    p = manifest["pigit"]
    languages = manifest.get("contributes", {}).get("languages", [])
    ids = distinct([l["id"] for l in languages], "language")
    grants = set()
    required = {"package.json"}
    if ids or p.get("fences") or p.get("lexers"):
        grants.add("language")
    for language in languages:
        if "configuration" in language:
            path = language["configuration"]
            required.add(path)
            require(isinstance(decode(files[path]), dict), "invalid configuration")
    grammars = p.get("grammars", [])
    distinct([g["id"] for g in grammars], "grammar")
    for g in grammars:
        grants.add("grammar")
        required.add(g["module"])
        required.update(g["queries"].values())
        module = files[g["module"]]
        require(g["module"].endswith(".wasm") and len(module) <= 32 * MIB
                and module.startswith(b"\0asm\1\0\0\0")
                and ("tree_sitter_" + g["entry"]).encode() in module,
                "invalid grammar module")
    tests = p.get("tests", [])
    distinct([t["id"] for t in tests], "test query")
    for test in tests:
        grants.add("test-query")
        required.add(test["query"])
        require(any(r["id"] == test["runner"] for r in entry.get("runners", [])),
                "unknown test runner")
    tools = []
    for role, grant in ROLES.items():
        for tool in entry.get(role, []):
            grants.add(grant)
            tools.append(tool["id"])
            check_effects(role, tool)
            if tool["source"]["kind"] == "package":
                require("any" not in entry["package"], "portable executable")
                required.add(tool["source"]["program"])
    require(distinct(tools, "tool") == set(p.get("tools", [])), "tools differ")
    require(grants == set(entry["uses"]), "grants differ")
    for path in required:
        data = files[checked_path(path)]
        if path.endswith((".json", ".scm")):
            require(0 < len(data) <= (4 if path == "package.json" else 1) * MIB,
                    "invalid text size")
            data.decode()
    require(required == {n for n in files if not n.startswith("LICENSES/")},
            "undeclared package file")
    require(any(k.startswith("LICENSES/") and v.strip() for k, v in files.items()),
            "missing licence")


def read_archive(data):
    require(len(data) <= 256 * MIB, "package too large")
    with zipfile.ZipFile(BytesIO(data)) as z:
        entries = z.infolist()
        require(len(entries) <= 50000 and sum(i.file_size for i in entries) <= 1024 * MIB,
                "archive too large")
        distinct([i.filename.lower() for i in entries], "archive path")
        files = {}
        for info in entries:
            require(info.filename.startswith("extension/") and
                    (info.external_attr >> 16) & 0o170000 in (0, 0o100000), "unsafe member")
            name = checked_path(info.filename[len("extension/"):])
            files[name] = z.read(info)
        return files


def archive(files):
    result = BytesIO()
    with zipfile.ZipFile(result, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for name, data in sorted(files.items()):
            info = zipfile.ZipInfo("extension/" + checked_path(name))
            info.create_system = 3
            info.external_attr = 0o100644 << 16
            z.writestr(info, data, zipfile.ZIP_DEFLATED, compresslevel=9)
    return result.getvalue()


def sources(folder):
    files = {}
    for base in ("extension", "LICENSES"):
        for path in sorted((folder / base).rglob("*")):
            require(not path.is_symlink(), "symlink in source")
            if path.is_file():
                name = path.relative_to(folder / base if base == "extension" else folder).as_posix()
                require(name not in files, "duplicate source")
                files[checked_path(name)] = path.read_bytes()
    return files


def graph(found):
    grammars, languages, tools = {}, {}, {}
    for key, (entry, manifest) in found.items():
        for kind, rows in ((grammars, manifest["pigit"].get("grammars", [])),
                           (languages, manifest.get("contributes", {}).get("languages", [])),
                           (tools, [t for role in ROLES for t in entry.get(role, [])])):
            for row in rows:
                require(row["id"] not in kind, "conflicting ID " + row["id"])
                kind[row["id"]] = key
    for key, (entry, manifest) in found.items():
        seen = {}

        def visit(name, stack):
            require(name not in stack and len(stack) < 16, "dependency cycle or depth")
            require(name in found, f"missing dependency {name}")
            if name in seen:
                return seen[name]
            depth = 1
            for dep, v in found[name][1]["pigit"].get("requires", {}).items():
                depth = max(depth, 1 + visit(dep, stack + [name]))
                require(found[dep][0]["version"] == v, f"wrong version {dep}")

            require(depth <= 16 and len(seen) < 64, "too many dependencies")
            seen[name] = depth
            return depth

        visit(key, [])
        p = manifest["pigit"]
        direct = {key, *p.get("requires", {})}
        needs = [g["language"] for g in p.get("grammars", [])]
        needs += [l for role in ROLES for t in entry.get(role, []) for l in t["languages"]]
        needs += list(p.get("fences", {}).values()) + list(p.get("lexers", {}))
        for name in needs:
            require(languages.get(name) in direct, f"{key} lacks language {name}")
        for test in p.get("tests", []):
            require(grammars.get(test["grammar"]) in direct, f"{key} lacks grammar")


def publish_files(out, archives, index):
    """Replace the listing after its archives, then retire withdrawn files."""
    target = out / "languages/v1"
    packages = target / "packages"
    for folder in (out, out / "languages", target, packages):
        require(not folder.is_symlink(), "linked output directory")
        folder.mkdir(parents=True, exist_ok=True)
    obsolete = []
    for path in packages.iterdir():
        require(not path.is_symlink() and path.is_file()
                and re.fullmatch(r"[0-9a-f]{64}\.vsix", path.name),
                "unexpected file in generated packages")
        if path.name not in archives:
            require(digest(path.read_bytes()) == path.stem, "unrecognised obsolete package")
            obsolete.append(path)
    with TemporaryDirectory(dir=target) as tmp:
        work = Path(tmp)
        for name, data in archives.items():
            (work / name).write_bytes(data)
        (work / "index.json").write_bytes(index)
        for name in archives:
            (work / name).replace(packages / name)
        (work / "index.json").replace(target / "index.json")
    for path in obsolete:
        path.unlink()


def stage(out=None, legacy=(), root=ROOT):
    for line in (CONTRACT / "SOURCE").read_text().splitlines()[1:]:
        expected, path = line.split()
        require(digest((CONTRACT / checked_path(path)).read_bytes()) == expected,
                "contract snapshot differs")
    found = {}
    archives = {}
    for path in sorted((root / "languages").glob("*.toml"), key=lambda p: p.stem):
        key = path.stem
        try:
            entry = tomllib.loads(path.read_text(encoding="utf-8"))
            valid(ENTRY, entry)
            require(entry["id"] == key and key not in legacy, "wrong or duplicate ID")
            folder = root / "packages" / key
            known = sources(folder)
            lock = decode((folder / "upstream.lock").read_bytes())
            require(lock["notices"] == {k: digest(v) for k, v in known.items()
                                        if k.startswith("LICENSES/")}, "changed licence")
            for platform, pin in entry["package"].items():
                name = pin["sha256"] + ".vsix"
                require(pin["url"] == BASE + name, "unpublished package route")
                data = (root / "artifacts" / name).read_bytes()
                require(len(data) == pin["size"] and digest(data) == pin["sha256"],
                        "archive pin differs")
                files = read_archive(data)
                manifest = decode(files["package.json"])
                review(entry, manifest, files)
                for g in manifest["pigit"].get("grammars", []):
                    module = files[g["module"]]
                    require(digest(module) == lock["modules"][g["entry"]]["wasm"],
                            "changed grammar")
                    known[g["module"]] = module
                require(known == files, "source differs from archive")
                if out:
                    archives[name] = data
                found[key] = entry, manifest
        except (ValueError, KeyError, OSError, zipfile.BadZipFile) as e:
            raise ValueError(f"{key}: {e}") from e
    graph(found)
    index = {"format": 1, "extensions": [e for e, _ in found.values()]}
    encoded = (json.dumps(index, sort_keys=True, ensure_ascii=False, indent=1) + "\n").encode()
    require(len(encoded) <= 8 * MIB, "language index too large")
    if out:
        publish_files(out, archives, encoded)
    print(f"{len(found)} language packages checked")
    return index
