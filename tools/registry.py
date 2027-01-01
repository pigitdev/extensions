#!/usr/bin/env python3
"""Checks the registry's entries and builds the index PiGit reads.

    registry.py check              read every entry and validate local packages
    registry.py runs <folder>      stage Run providers and release pins offline
    registry.py catchers           check the catchers of programs without an extension
    registry.py adapters           check the adapters PiGit has
    registry.py build <folder>     fetch every package, hold it against its
                                   entry, and write <folder>/index.json and
                                   <folder>/icons/<id>.png

A package is data here. It is hashed, and its package.json and its picture
are read from the archive in memory. Nothing in it is unpacked or run.

Needs Python 3.11 or later and jsonschema 4.
"""

import hashlib
import importlib
import io
import json
import pathlib
import re
import sys
import tomllib
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
import zipfile
import zlib

ROOT = pathlib.Path(__file__).resolve().parent.parent
ENTRIES = ROOT / "extensions"

# What PiGit may use from an extension, as an entry's `uses` names it: PiGit's own table
# (`grants.rs` there), with the newest form of each that a PiGit reads.
GRANTS = {grant["name"]: grant for grant in json.loads((ROOT / "contracts/v1/grants.json").read_bytes())["grants"]}
# The key of package.json that each is declared under. The others are of the entry itself.
USES = {name: tuple(grant["declared"]) for name, grant in GRANTS.items() if grant["declared"]}
# The one use package.json declares nothing for: the program the entry's
# own `[server]` names, which PiGit starts in the place of the extension's
# script.
SERVER = "language-server"
# What `[server]` may hold, and the most words it is started or asked with.
SERVER_KEYS = {"id", "language", "grammars", "program", "args", "version", "runs",
               "language_id", "initialization_options", "vscode", "zed"}
MAX_WORDS = 32
# The other program an entry can name: what speaks to a kind of database in PiGit's
# place, over its standard streams, in the format of docs/database-drivers.md.
DRIVER = "database-driver"
DRIVER_KEYS = {"id", "name", "program", "format"}
# What it may say besides of the kind of database it is for: PiGit has no other word of it.
DRIVER_SAYS = {"port", "schemes", "tls", "dialect", "opens", "without-file", "file-type", "icon"}
TLS = {"off", "encrypt", "verify"}
# How a database writes SQL, a trait at a time, each with what it may be. What is left out is
# as SQLite and PostgreSQL have it.
DIALECT = {
    "comments": lambda says: isinstance(says, list) and 0 < len(says) <= 8
    and all(isinstance(one, str) and 0 < len(one) <= 4 and not any(c.isalnum() or c.isspace() for c in one) for one in says),
    "backslashes": lambda says: isinstance(says, bool),
    "names": lambda says: isinstance(says, str) and len(says) == 2 and not any(c.isalnum() or c.isspace() for c in says),
    "first-rows": lambda says: isinstance(says, str) and len(says) <= 200 and "\n" not in says
    and says.count("{table}") == 1 and says.count("{rows}") == 1,
    "delimiter": lambda says: isinstance(says, str) and says.isascii() and says.isalpha(),
    "batch": lambda says: isinstance(says, str) and says.isascii() and says.isalpha(),
}
# How PiGit reads what an agent runs of a program, as the entry's own `[[catchers]]` say it
# (docs/catchers.md), and the leave for one of a shell to bring its start files.
CATCHERS = "catchers"
SHELLS = "shell-start"
# How PiGit reads an engine that runs containers, a kind that is added to a cluster and what an image
# holds, as the entry's own `[[adapters]]` say it (docs/adapters.md).
ADAPTERS = "adapters"
# The platforms a package may be pinned for. `any` is one package for all.
PLATFORMS = {
    "any",
    "linux-x64",
    "linux-arm64",
    "darwin-x64",
    "darwin-arm64",
    "win32-x64",
    "win32-arm64",
}
# PiGit's own limits: a package it would refuse has no place here.
MAX_PACKAGE = 256 * 1024 * 1024
MAX_FILES = 50_000
MAX_UNPACKED = 1024 * 1024 * 1024
MAX_MANIFEST = 4 * 1024 * 1024
MAX_ICON = 2 * 1024 * 1024
MAX_REDIRECTS = 3

PLAIN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+-]{0,127}$")
SHA256 = re.compile(r"^[0-9a-f]{64}$")


class Refused(Exception):
    """An entry or its package is not as the registry needs it."""


def plain(text):
    return isinstance(text, str) and bool(PLAIN.match(text))


def read_entry(path):
    """One entry, checked as far as its own text goes."""
    with open(path, "rb") as file:
        entry = tomllib.load(file)
    unknown = set(entry) - {"id", "version", "summary", "uses", "package", "server", "driver", "catchers", "adapters",
                            "needs", "revision"}
    if unknown:
        raise Refused(f"it has keys the registry does not read: {sorted(unknown)}")
    ident = entry.get("id")
    if not isinstance(ident, str) or ident != ident.lower() or ident.count(".") < 1:
        raise Refused("`id` is `publisher.name`, in lower case")
    publisher, _, name = ident.partition(".")
    if not plain(publisher) or not plain(name):
        raise Refused("`id` holds a character a folder's name cannot")
    if path.name != f"{ident}.toml":
        raise Refused(f"the file is named after its id: {ident}.toml")
    if not plain(entry.get("version")):
        raise Refused("`version` is missing, or holds a character a folder's name cannot")
    summary = entry.get("summary")
    if not isinstance(summary, str) or not 0 < len(summary) <= 200 or "\n" in summary:
        raise Refused("`summary` is one line of at most 200 characters")
    uses = entry.get("uses")
    if not isinstance(uses, list) or not uses or len(set(uses)) != len(uses):
        raise Refused("`uses` lists what PiGit may use, each once")
    if not set(uses) <= set(GRANTS):
        raise Refused(f"`uses` may hold {sorted(GRANTS)}")
    needs = entry.get("needs", {})
    if not isinstance(needs, dict) or not set(needs) <= set(uses) or not all(
        type(form) is int and 1 < form <= GRANTS[use]["version"] for use, form in needs.items()
    ):
        raise Refused("`needs` says, by what is in `uses`, the form it is written in where that is not the first")
    revision = entry.get("revision", 0)
    if type(revision) is not int or not 0 <= revision < 2**53 or (revision and not {CATCHERS, ADAPTERS} & set(uses)):
        raise Refused("`revision` counts the changes of an entry's catchers and adapters")
    if "run-detectors" in uses and (publisher == "personal" or ident.startswith("pigit.run-")):
        raise Refused("Reserved Run identity. PiGit packages belong in runs/.")
    if ("server" in entry) != (SERVER in uses):
        raise Refused(f"`[server]` and `{SERVER}` in `uses` go together")
    if "server" in entry:
        entry["server"] = read_server(entry["server"])
    if ("driver" in entry) != (DRIVER in uses):
        raise Refused(f"`[driver]` and `{DRIVER}` in `uses` go together")
    if "driver" in entry:
        entry["driver"] = read_driver(entry["driver"])
    if (CATCHERS in entry) != (CATCHERS in uses):
        raise Refused(f"`[[catchers]]` and `{CATCHERS}` in `uses` go together")
    if CATCHERS in entry:
        import catchers
        try:
            catchers.read(entry[CATCHERS])
        except catchers.Wrong as why:
            raise Refused(f"catchers: {why}") from why
    if (ADAPTERS in entry) != (ADAPTERS in uses):
        raise Refused(f"`[[adapters]]` and `{ADAPTERS}` in `uses` go together")
    if ADAPTERS in entry:
        import adapters
        try:
            adapters.read(entry[ADAPTERS])
        except adapters.Wrong as why:
            raise Refused(f"adapters: {why}") from why
    has_shell = any(one["kind"] == "shell" for one in entry.get(CATCHERS, []))
    if has_shell != (SHELLS in uses):
        raise Refused(f"a shell among the catchers and `{SHELLS}` in `uses` go together")
    if has_shell and set(uses) != {CATCHERS, SHELLS}:
        raise Refused("an entry that brings a shell's start files brings nothing but catchers")
    packages = entry.get("package")
    if not isinstance(packages, dict) or not packages:
        raise Refused("it pins no package")
    if not set(packages) <= PLATFORMS:
        raise Refused(f"a package is pinned for one of {sorted(PLATFORMS)}")
    if "any" in packages and len(packages) > 1:
        raise Refused("`any` is the one package for every platform")
    for platform, package in packages.items():
        if not isinstance(package, dict) or set(package) != {"url", "sha256", "size"}:
            raise Refused(f"package.{platform} holds exactly url, sha256 and size")
        url = urllib.parse.urlsplit(str(package["url"]))
        if url.scheme != "https" or not url.hostname or url.username or url.password:
            raise Refused(f"package.{platform}: the url is https, with no user in it")
        if not isinstance(package["sha256"], str) or not SHA256.match(package["sha256"]):
            raise Refused(f"package.{platform}: sha256 is 64 lower-case hex digits")
        size = package["size"]
        if not isinstance(size, int) or isinstance(size, bool) or not 0 < size <= MAX_PACKAGE:
            raise Refused(f"package.{platform}: size is the package's bytes, at most {MAX_PACKAGE}")
    return entry


def editor_path(path):
    """The same relative, slash-separated components as a language pack."""
    return (isinstance(path, str) and 0 < len(path) <= 512
            and all(re.fullmatch(r"[a-zA-Z0-9_+@-][a-zA-Z0-9._+@-]*", part)
                    and len(part) <= 255 and not part.endswith(".")
                    and not re.fullmatch(r"CON|PRN|AUX|NUL|(?:COM|LPT)[1-9]", part.split(".", 1)[0].upper())
                    for part in path.split("/")))


def server_details(server):
    """Optional settings of a server PiGit has no shipped record for."""
    details = {}
    if "language_id" in server:
        language = server["language_id"]
        if not isinstance(language, str) or not re.fullmatch(r"[a-z0-9][a-z0-9+_-]{0,127}", language):
            raise Refused("server.language_id must be a language id")
        details["language_id"] = language
    if "initialization_options" in server:
        options = server["initialization_options"]
        if not isinstance(options, dict):
            raise Refused("server.initialization_options must be an object")
        pending = [(options, 1)]
        while pending:
            item, depth = pending.pop()
            if depth > 32:
                raise Refused("server.initialization_options is nested too deeply")
            if isinstance(item, dict) and not all(isinstance(key, str) for key in item):
                raise Refused("server.initialization_options needs string keys")
            for child in item.values() if isinstance(item, dict) else item:
                if isinstance(child, (list, dict)):
                    pending.append((child, depth + 1))
                elif not isinstance(child, (str, bool, int, float, type(None))):
                    raise Refused("server.initialization_options must be JSON")
        try:
            raw = json.dumps(options, allow_nan=False, ensure_ascii=False, separators=(",", ":"))
            size = len(raw.encode("utf-8"))
        except (ValueError, TypeError, RecursionError) as error:
            raise Refused("server.initialization_options must be JSON") from error
        if size > 65536:
            raise Refused("server.initialization_options exceeds 64 KiB")
        details["initialization_options"] = options
    if "vscode" in server:
        editor = server["vscode"]
        if (not isinstance(editor, dict) or set(editor) != {"prefix", "program"}
                or not editor_path(editor["prefix"])
                or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]*\.[a-zA-Z0-9][a-zA-Z0-9_-]*-", editor["prefix"])
                or not editor_path(editor["program"])):
            raise Refused("server.vscode needs one folder prefix and a relative program path")
        details["vscode"] = editor
    if "zed" in server:
        name = server["zed"]
        if not isinstance(name, str) or len(name) > 512 or not editor_path(name.removesuffix("/.bin")):
            raise Refused("server.zed must be a relative language folder")
        details["zed"] = name
    return details


def read_server(server):
    """An entry's `[server]`, checked and with its program's path made plain."""
    if not isinstance(server, dict) or not set(server) <= SERVER_KEYS:
        raise Refused(f"`[server]` may hold {sorted(SERVER_KEYS)}")
    if not plain(server.get("id")):
        raise Refused("server.id is the server's own name, as a folder could be named")
    language = server.get("language")
    if not isinstance(language, str) or not language.strip() or "\n" in language:
        raise Refused("server.language is the language as a person names it")
    words = {}
    for key in ("grammars", "args", "version"):
        value = server.get(key, [])
        if (
            not isinstance(value, list)
            or len(value) > MAX_WORDS
            or not all(isinstance(word, str) and word for word in value)
        ):
            raise Refused(f"server.{key} is a list of at most {MAX_WORDS} words")
        words[key] = value
    if not words["grammars"]:
        raise Refused("server.grammars names the grammars or file endings it reads")
    program = inside(server.get("program", "")) if isinstance(server.get("program"), str) else None
    if program is None:
        raise Refused("server.program is a path inside the package")
    runs = server.get("runs")
    if runs is not None and (not isinstance(runs, str) or not 0 < len(runs) <= 200 or "\n" in runs):
        raise Refused("server.runs is one line of at most 200 characters")
    read = {"id": server["id"], "language": language.strip(), "program": program, **words}
    if runs is not None:
        read["runs"] = runs
    read.update(server_details(server))
    return read


def read_driver(driver):
    """An entry's `[driver]`, checked and with its program's path made plain."""
    if not isinstance(driver, dict) or not DRIVER_KEYS <= set(driver) <= DRIVER_KEYS | DRIVER_SAYS:
        raise Refused(f"`[driver]` holds {sorted(DRIVER_KEYS)}, and may hold {sorted(DRIVER_SAYS)}")
    if not plain(driver["id"]) or driver["id"] != driver["id"].lower():
        raise Refused("driver.id is the kind of database, in lower case, as a folder could be named")
    name = driver["name"]
    if not isinstance(name, str) or not 0 < len(name.strip()) <= 64 or "\n" in name:
        raise Refused("driver.name is the database as a person names it")
    if not isinstance(driver["format"], int) or isinstance(driver["format"], bool) or driver["format"] < 1:
        raise Refused("driver.format is the number of the format it speaks")
    program = inside(driver["program"]) if isinstance(driver["program"], str) else None
    if program is None:
        raise Refused("driver.program is a path inside the package")
    says = {key: driver[key] for key in sorted(DRIVER_SAYS & set(driver))}
    port = says.get("port", 1)
    if not isinstance(port, int) or isinstance(port, bool) or not 0 < port < 65536:
        raise Refused("driver.port is the port its servers answer at")
    schemes = says.get("schemes", ["a"])
    if not isinstance(schemes, list) or not 0 < len(schemes) <= 8 or not all(
        plain(scheme) and scheme == scheme.lower() for scheme in schemes
    ):
        raise Refused("driver.schemes is how an address of it begins, without `://`")
    tls = says.get("tls", {})
    if not isinstance(tls, dict) or len(tls) > 32 or not all(
        option == option.lower() and option.count("=") == 1 and said in TLS for option, said in tls.items()
    ):
        raise Refused(f"driver.tls says what `option=value` of an address means: one of {sorted(TLS)}")
    dialect = says.get("dialect", {})
    if not isinstance(dialect, dict) or not set(dialect) <= set(DIALECT):
        raise Refused(f"driver.dialect may hold {sorted(DIALECT)}")
    for trait, said in dialect.items():
        if not DIALECT[trait](said):
            raise Refused(f"driver.dialect.{trait} is not as docs/database-drivers.md has it")
    if says.get("opens", "file") != "file":
        raise Refused("driver.opens is `file`, or is left out for a server")
    without = says.get("without-file", "a")
    if not isinstance(without, str) or not 0 < len(without.strip()) <= 60 or "\n" in without or (
        "without-file" in says and "opens" not in says
    ):
        raise Refused("driver.without-file is a few words for the form of a file: what is asked without one")
    if not plain(says.get("file-type", "a")):
        raise Refused("driver.file-type is what its files end in, without the dot")
    if "icon" in says:
        says["icon"] = inside(says["icon"]) if isinstance(says["icon"], str) else None
        if says["icon"] is None or not says["icon"].endswith(".svg"):
            raise Refused("driver.icon is an SVG inside the package")
    return {"id": driver["id"], "name": name.strip(), "program": program, "format": driver["format"], **says}


class HttpsOnly(urllib.request.HTTPRedirectHandler):
    """Follows a few redirects, and none that leaves https."""

    max_redirections = MAX_REDIRECTS

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if urllib.parse.urlsplit(newurl).scheme != "https":
            raise Refused(f"the download was sent to a place that is not https: {newurl}")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def fetch(url, size):
    """The bytes at `url`, which must be exactly `size` of them."""
    opener = urllib.request.build_opener(HttpsOnly)
    request = urllib.request.Request(url, headers={"User-Agent": "pigit-extensions-registry"})
    try:
        with opener.open(request, timeout=120) as response:
            data = response.read(size + 1)
    except urllib.error.URLError as error:
        raise Refused(f"the package could not be fetched: {error}") from error
    if len(data) != size:
        raise Refused(f"the package is not the {size} bytes its entry says")
    return data


def fetch_pinned(package):
    """A package from its own place, or its copy where that place has it no more."""
    import mirror
    try:
        return fetch(package["url"], package["size"])
    except Refused as why:
        try:
            return fetch(f"{mirror.BASE}/{package['sha256']}.vsix", package["size"])
        except Refused:
            raise why from None


def inside(named):
    """A path a manifest names, kept only when it stays in its folder."""
    parts = []
    for part in pathlib.PurePosixPath(str(named).replace("\\", "/")).parts:
        if part == ".":
            continue
        if part in ("..", "/") or part.startswith("/"):
            return None
        parts.append(part)
    return "/".join(parts) if parts else None


def text(value, words):
    """A label, looked up where it is written as `%key%`."""
    if not isinstance(value, str):
        return None
    if value.startswith("%") and value.endswith("%") and len(value) > 2:
        found = words.get(value[1:-1])
        if isinstance(found, dict):
            found = found.get("message")
        if isinstance(found, str):
            return found
    return value


def check_editor_languages(rows, read):
    """Selectors and optional configuration files, never server or grammar grants."""
    def bounded(value, size):
        return (isinstance(value, str) and 0 < len(value) <= size
                and not any(unicodedata.category(c) in ("Cc", "Cf", "Cs", "Zl", "Zp") for c in value)
                and len(value.encode("utf-8")) <= size)

    if not isinstance(rows, list) or not 1 <= len(rows) <= 256:
        raise Refused("contributes.languages must hold between 1 and 256 declarations")
    checked_sizes = {}
    total = 0
    selectors = 0
    for row in rows:
        ident = row.get("id") if isinstance(row, dict) else None
        if (not isinstance(ident, str) or not re.fullmatch(r"[a-zA-Z0-9_+-][a-zA-Z0-9_+.-]{0,127}", ident)
                or ident.lower() == "plain"):
            raise Refused("a language needs a plain id")
        found = False
        for key in ("extensions", "filenames", "aliases"):
            words = row.get(key, [])
            if not isinstance(words, list) or len(words) > 128:
                raise Refused(f"{ident}.{key} must list at most 128 strings")
            selectors += len(words)
            if selectors > 16384:
                raise Refused("too many editor language selectors")
            for word in words:
                if not bounded(word, 128) or word.strip() != word:
                    raise Refused(f"{ident}.{key} needs short, nonempty strings")
                if key != "aliases" and (word in (".", "..") or re.search(r"[/\\:*?]", word)):
                    raise Refused(f"invalid file name in {ident}.{key}")
                if key == "extensions" and not word.startswith("."):
                    raise Refused(f"{ident} file endings must start with a dot")
                found = True
        if "configuration" not in row:
            if not found:
                raise Refused(f"{ident} has no editor language data")
            continue
        name = row["configuration"]
        if not bounded(name, 512) or "\\" in name or ":" in name or not (path := inside(name)):
            raise Refused(f"{ident} needs a configuration path in its package")
        for part in path.split("/"):
            stem = part.split(".", 1)[0].rstrip(" ").upper()
            if (len(part.encode("utf-8")) > 255
                    or part.strip() != part or part.endswith(".") or re.search(r'[<>?"*|]', part)
                    or re.fullmatch(r"CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|(?:COM|LPT)[1-9¹²³]", stem)):
                raise Refused(f"{ident} needs a portable configuration path")
        remaining = 4 * 1024 * 1024 - total
        if remaining == 0:
            raise Refused("language configurations exceed the editor's read limit")
        if path not in checked_sizes:
            raw = read(path, min(128 * 1024, remaining))
            if not raw:
                raise Refused(f"missing, empty or oversized configuration for {ident} "
                              f"(up to {min(remaining, 128 * 1024)} bytes available)")
            try:
                raw.decode("utf-8")
            except UnicodeDecodeError as error:
                raise Refused(f"{ident} needs UTF-8 configuration") from error
            checked_sizes[path] = len(raw)
        total += checked_sizes[path]
        if total > 4 * 1024 * 1024:
            raise Refused("language configurations exceed the editor's read limit")
    return {"declarations": len(rows)}


def check_harnesses(harnesses):
    """The only fields a package can supply for an existing harness."""
    if not isinstance(harnesses, dict) or not 1 <= len(harnesses) <= 4:
        raise Refused("pigit.harnesses must describe between 1 and 4 harnesses")
    fields = {"icon", "letter", "dark", "light", "install", "signIn"}
    for name, row in harnesses.items():
        if name not in ("claude", "codex", "cursor", "agenkitty"):
            raise Refused("unknown harness")
        if (not isinstance(row, dict) or not 1 <= len(row) <= len(fields)
                or not set(row) <= fields or not all(isinstance(v, str) for v in row.values())):
            raise Refused("a harness description holds only marks, colours and instructions")
        if "letter" in row and ("icon" in row or not re.fullmatch("[A-Za-z0-9]", row["letter"])):
            raise Refused("give one letter or digit instead of an icon")
        if "icon" in row and row["icon"] not in ("brand-claude", "brand-openai", "sparkles", "terminal-2", "code"):
            raise Refused("unknown harness icon")
        if "dark" in row or "light" in row:
            if not all(re.fullmatch("#[0-9a-fA-F]{6}", row.get(k, "")) for k in ("dark", "light")):
                raise Refused("give a six-digit RGB colour for each ground")
        for key in ("install", "signIn"):
            if key not in row:
                continue
            line = row[key]
            if (not 1 <= len(line) <= 160 or line.strip() != line
                    or not any(c.isalnum() for c in line)
                    or any(c in "\u115f\u1160\u3164\uffa0" for c in line)
                    or not all(c.isalnum() or c in " ,.-'()" for c in line)
                    or len(line.encode("utf-8")) > 160):
                raise Refused("a harness instruction must be short plain text")
    return {"harnesses": len(harnesses)}


HIDDEN = (r"[\u00ad\u200b-\u200f\u2028-\u202e\u2060-\u206f\ufeff"
          r"\ud800-\udfff\U000e0000-\U000e007f]")


def check_harness_commands(harnesses):
    """The commands a harness does not list, by its name. A harness PiGit does
    not run yet may be described. Gives the names of the harnesses."""
    name = r"[a-z0-9][a-z0-9_-]{0,63}"

    def line(value):
        return (isinstance(value, str) and value == value.strip()
                and not re.search(r"[\x00-\x1f\x7f-\x9f]", value) and not re.search(HIDDEN, value)
                and len(value.encode("utf-8")) <= 160)

    if not isinstance(harnesses, dict) or not 1 <= len(harnesses) <= 32:
        raise Refused("pigit.harnessCommands must describe between 1 and 32 harnesses")
    for harness, commands in harnesses.items():
        if not re.fullmatch(name, harness):
            raise Refused("a harness is named in lower case letters, digits, - and _")
        if not isinstance(commands, list) or not 1 <= len(commands) <= 64:
            raise Refused("a harness has between 1 and 64 commands")
        seen = set()
        for command in commands:
            if (not isinstance(command, dict) or not {"name", "description"} <= set(command)
                    or not set(command) <= {"name", "args", "description", "prompt"}):
                raise Refused("a command has a name, args, a description and a prompt")
            if not isinstance(command["name"], str) or not re.fullmatch(name, command["name"]):
                raise Refused("a command is named in lower case letters, digits, - and _")
            if command["name"] in seen:
                raise Refused("a harness has a command twice")
            seen.add(command["name"])
            if not line(command.get("args", "")) or not line(command["description"]) or not command["description"]:
                raise Refused("a command's arguments and description are one short line each")
            if "prompt" in command:
                prompt = command["prompt"]
                if (not isinstance(prompt, str) or not prompt.strip()
                        or re.search(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]", prompt) or re.search(HIDDEN, prompt)
                        or len(prompt.encode("utf-8")) > 16 * 1024):
                    raise Refused("a prompt is plain text of at most 16 KB")
    return set(harnesses)


def check_forges(hosts):
    """Validate private forge display names. Only the count goes in the index."""
    if not isinstance(hosts, dict) or not 1 <= len(hosts) <= 256:
        raise Refused("pigit.forges must describe between 1 and 256 hosts")
    for host, display in hosts.items():
        if (not isinstance(host, str) or len(host) > 253 or "." not in host
                or not re.match("[a-z]", host.rsplit(".", 1)[1])
                or not all(re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", part)
                           for part in host.split("."))):
            raise Refused("a forge must name an exact lower-case DNS host")
        if not isinstance(display, dict) or set(display) != {"label", "icon"}:
            raise Refused("a forge has only a label and icon")
        label = display["label"]
        if (not isinstance(label, str) or not 1 <= len(label) <= 80 or label.strip() != label
                or not any(c.isalnum() for c in label)
                or any(c in "\u115f\u1160\u3164\uffa0" for c in label)
                or not all(c.isalnum() or c in " ._-" for c in label)
                or len(label.encode("utf-8")) > 80):
            raise Refused("a forge label must be short plain text")
        if display["icon"] not in ("github", "gitlab", "bitbucket", "azure", "git", "web"):
            raise Refused("unknown forge icon")
    return {"hosts": len(hosts)}


def check_tools(tools):
    """Check display descriptions and return only their counts for the index."""
    def word(value):
        return (isinstance(value, str) and 0 < len(value) <= 128
                and not re.search(r"[\ud800-\udfff]", value)
                and len(value.encode("utf-8")) <= 128
                and value == value.strip() and "  " not in value
                and all(c == " " or not c.isspace() for c in value)
                and not re.search(r"[\x00-\x1f\x7f-\x9f\u00ad\u061c\u200b-\u200f"
                                  r"\u202a-\u202e\u2060-\u206f\ufeff]", value))

    def names(values):
        return (isinstance(values, list) and len(values) <= 64
                and all(map(word, values)) and len(set(values)) == len(values))

    def identifier(value):
        return word(value) and re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_+.-]*", value)

    def key(name):
        if name.startswith("claude_ai_"):
            name = name[len("claude_ai_"):]
        elif name.startswith("plugin_"):
            _, _, server = name[len("plugin_"):].partition("_")
            name = server or name
        return "-".join(part.lower() for part in re.split(r"[_\s-]+", name) if part)

    if not isinstance(tools, dict) or set(tools) - {"servers", "programs", "tools"}:
        raise Refused("pigit.tools needs server, program or harness tool descriptions")
    servers = tools.get("servers", {})
    programs = tools.get("programs", {})
    calls = tools.get("tools", {})
    if (not isinstance(servers, dict) or not isinstance(programs, dict) or not isinstance(calls, dict)
            or not 1 <= len(servers) + len(programs) + len(calls) <= 4096):
        raise Refused("pigit.tools needs 1 to 4096 descriptions")
    seen = set()
    for name, item in servers.items():
        if (not word(name) or key(name) != name or not isinstance(item, dict)
                or set(item) - {"title", "icon", "aliases", "arguments", "dark", "light"}
                or not word(item.get("title")) or not names(item.get("aliases", []))
                or not names(item.get("arguments", []))
                or ("icon" in item and not identifier(item["icon"]))):
            raise Refused("invalid MCP server description")
        if "dark" in item or "light" in item:
            for ground in ("dark", "light"):
                colour = item.get(ground)
                if not isinstance(colour, str) or not re.fullmatch(r"#[0-9a-fA-F]{6}", colour):
                    raise Refused("MCP server colours need dark and light #RRGGBB values")
        for alias in [name, *item.get("aliases", [])]:
            folded = key(alias)
            if not folded or folded in seen:
                raise Refused("empty or repeated MCP server name")
            seen.add(folded)
    for name, item in programs.items():
        if (not word(name) or not isinstance(item, dict) or not item
                or set(item) - {"kind", "subcommand", "filter", "language", "check"}
                or name.count(" ") > 1 or (" " in name and set(item) != {"kind"})
                or any(flag in item and not isinstance(item[flag], bool) for flag in ("subcommand", "filter"))
                or ("language" in item and not identifier(item["language"]))
                or ("kind" in item and item["kind"] not in ("run", "read", "search", "test"))
                or ("check" in item and item["check"] not in ("subcommand", "module", "hook"))):
            raise Refused("invalid program description")
    counts = {"servers": len(servers), "programs": len(programs)}
    for name, item in calls.items():
        if (not identifier(name) or name.lower().startswith("mcp__") or not isinstance(item, dict)
                or len(item) != 2 or "title" not in item or "glyph" not in item
                or not word(item["title"])
                or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9 ._+()-]*", item["title"])
                or item["glyph"] not in ("tool", "bolt", "search", "file-text", "message", "terminal", "world")):
            raise Refused("invalid harness tool description")
    if calls:
        counts["tools"] = len(calls)
    return counts


def check_tool_icons(path, raw, files):
    """Each mapping names at least one picture the app can read."""
    try:
        icons = json.loads(raw.decode("utf-8"))
    except (ValueError, RecursionError) as error:
        raise Refused(f"invalid tool icons in {path}") from error
    if not isinstance(icons, dict):
        raise Refused(f"invalid tool icons in {path}")

    def check_picture(picture):
        if not isinstance(picture, str) or not picture.lower().endswith(".svg"):
            raise Refused(f"{path} needs an SVG picture")
        name = pathlib.PurePosixPath(picture)
        if name.is_absolute() or "\\" in picture or ":" in picture:
            raise Refused(f"{path} needs a picture inside the extension")
        parts = list(pathlib.PurePosixPath(path).parent.parts)
        for part in name.parts:
            if part == "..":
                if not parts:
                    raise Refused(f"{path} needs a picture inside the extension")
                parts.pop()
            else:
                parts.append(part)
        info = files.get("extension/" + "/".join(parts))
        if not info or info.is_dir() or not info.file_size:
            raise Refused(f"{path} names a missing or empty SVG picture")

    count = 0
    for key in ("programs", "servers", "tools"):
        table = icons.get(key, {})
        if not isinstance(table, dict) or len(table) > 20_000:
            raise Refused(f"{path} needs a table of at most 20000 {key}")
        for name, value in table.items():
            pictures = [value]
            if isinstance(value, dict):
                pictures = [value[k] for k in ("icon", "dark", "light") if k in value]
            if not name.strip() or not pictures:
                raise Refused(f"{path} needs a name and a picture for each tool icon")
            for picture in pictures:
                check_picture(picture)
            count += 1
    if not count:
        raise Refused(f"{path} holds no tool icons")


def read_package(entry, data, platform):
    """What a package holds, held against its entry. Reads the archive in
    memory: its manifest, the labels beside it and its picture."""
    package = entry["package"][platform]
    digest = hashlib.sha256(data).hexdigest()
    if digest != package["sha256"]:
        raise Refused(f"package.{platform}: its SHA-256 is {digest}, not the one pinned")
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as error:
        raise Refused(f"package.{platform} is no .vsix: {error}") from error
    files = {info.filename: info for info in archive.infolist()}
    if len(files) != len(archive.infolist()):
        raise Refused(f"package.{platform} repeats a filename")
    places = [inside(name) for name in files if not name.endswith("/")]
    if len(set(places)) != len(places):
        raise Refused(f"package.{platform} names one file twice")
    if sum(info.file_size for info in files.values()) > MAX_UNPACKED:
        raise Refused(f"package.{platform} exceeds the unpacked size limit")
    if len(files) > MAX_FILES:
        raise Refused(f"package.{platform} holds more than {MAX_FILES} files")
    for info in files.values():
        # the file type is in the high bits of a Unix entry's attributes
        if (info.external_attr >> 16) & 0o170000 == 0o120000:
            raise Refused(f"package.{platform} holds a link: {info.filename}")

    # each is as long as it says, and whole
    try:
        broken = archive.testzip()
    except (zipfile.BadZipFile, EOFError, zlib.error) as error:
        raise Refused(f"package.{platform} is no .vsix: {error}") from error
    if broken:
        raise Refused(f"package.{platform}: {broken} is not what the package says of it")

    def read(name, most):
        info = files.get(f"extension/{name}")
        if info is None or info.is_dir() or info.file_size > most:
            return None
        with archive.open(info) as stream:
            content = stream.read(most + 1)
        return content if len(content) <= most else None

    raw = read("package.json", MAX_MANIFEST)
    if raw is None:
        raise Refused(f"package.{platform} has no extension/package.json PiGit would read")
    manifest = json.loads(raw)
    words_raw = read("package.nls.json", MAX_MANIFEST)
    words = json.loads(words_raw) if words_raw else {}
    if not isinstance(words, dict):
        words = {}
    ident = f"{manifest.get('publisher')}.{manifest.get('name')}".lower()
    if ident != entry["id"]:
        raise Refused(f"package.{platform} is {ident}, not {entry['id']}")
    if manifest.get("version") != entry["version"]:
        raise Refused(f"package.{platform} is version {manifest.get('version')}, not {entry['version']}")
    licence = manifest.get("license")
    if not isinstance(licence, str) or not licence.strip():
        raise Refused(f"package.{platform} names no licence")

    brings = {}
    for use, (group, key) in USES.items():
        if use not in entry["uses"]:
            continue
        section = manifest.get(group)
        declared = section.get(key) if isinstance(section, dict) else None
        if use == "run-detectors":
            if len(data) > 131072:
                raise Refused("A Run provider package exceeds 128 KiB.")
            import run_providers
            try:
                brings[use] = run_providers.validate(raw, ident)
            except (KeyError, ValueError, TypeError) as why:
                raise Refused(f"Invalid Run provider. {why}") from why
            continue
        if use == "languages":
            brings[use] = check_editor_languages(declared, read)
            continue
        if use == "harnesses":
            commands = section.get("harnessCommands") if isinstance(section, dict) else None
            named = set()
            if declared is not None or commands is None:
                check_harnesses(declared)
                named.update(declared)
            if commands is not None:
                named.update(check_harness_commands(commands))
            brings[use] = {"harnesses": min(len(named), 4)}
            continue
        if use == "forges":
            brings[use] = check_forges(declared)
            continue
        if use == "tools":
            brings[use] = check_tools(declared)
            continue
        kept = []
        seen = set()
        checked = set()
        for item in (declared if isinstance(declared, list) else []):
            if not isinstance(item, dict):
                continue
            # PiGit resolves these fields with package.nls.json too.
            named = text(item.get("path"), words) or ""
            if use == "tool-icons" and ("\\" in named or ":" in named):
                raise Refused("tool icon paths must use relative forward slashes")
            path = inside(named)
            info = files.get(f"extension/{path}") if path else None
            if info is None or info.is_dir() or info.file_size == 0:
                continue
            set_id = text(item.get("id"), words)
            if use != "colour-themes" and (not set_id or not set_id.strip()):
                continue
            if use == "tool-icons":
                if set_id in seen:
                    raise Refused(f"tool-icons repeats the id {set_id}")
                seen.add(set_id)
                if path not in checked:
                    raw = read(path, MAX_MANIFEST)
                    if raw is None:
                        raise Refused(f"tool icons in {path} exceed {MAX_MANIFEST} bytes")
                    check_tool_icons(path, raw, files)
                    checked.add(path)
            label = text(item.get("label"), words) or set_id or path
            if use == "tool-icons" and not label.strip():
                label = set_id
            if use == "colour-themes":
                light = item.get("uiTheme") in ("vs", "hc-light")
                kept.append({"label": label, "base": "light" if light else "dark"})
            else:
                kept.append({"id": set_id, "label": label})
        if not kept:
            raise Refused(f"`uses` names {use}, and package.{platform} brings none")
        brings[use] = kept
    server, driver = entry.get("server"), entry.get("driver")
    for what, named in (("server", server), ("driver", driver)):
        if named is None:
            continue
        # the program is a plain file of this platform's package: PiGit makes
        # that one file runnable and starts nothing else
        info = files.get(f"extension/{named['program']}")
        if info is None or info.is_dir() or info.file_size == 0:
            raise Refused(f"package.{platform} does not hold the {what} at {named['program']}")
    if driver is not None and "icon" in driver:
        read(driver["icon"], MAX_ICON)
    contributes = manifest.get("contributes") or {}
    left_out = {
        "script": "main" in manifest or "browser" in manifest,
        "settings": "configuration" in contributes,
        "commands": len(contributes.get("commands") or []),
        "grammars": len(contributes.get("grammars") or []),
        "fontIcons": len(contributes.get("productIconThemes") or []),
    }
    icon = None
    icon_path = inside(manifest.get("icon", "")) if manifest.get("icon") else None
    if icon_path and icon_path.lower().endswith(".png"):
        icon = read(icon_path, MAX_ICON)
    repository = manifest.get("repository")
    if isinstance(repository, dict):
        repository = repository.get("url")
    return {
        "id": entry["id"],
        "publisher": manifest["publisher"],
        "name": manifest["name"],
        "version": entry["version"],
        "displayName": text(manifest.get("displayName"), words) or manifest["name"],
        "summary": entry["summary"],
        "licence": licence.strip(),
        "repository": repository if isinstance(repository, str) else None,
        "uses": entry["uses"],
        **({"needs": entry["needs"]} if entry.get("needs") else {}),
        **({"revision": entry["revision"]} if entry.get("revision") else {}),
        "brings": brings,
        "leftOut": left_out,
        **({"server": server} if server is not None else {}),
        **({"driver": driver} if driver is not None else {}),
        **({"catchers": entry[CATCHERS]} if CATCHERS in entry else {}),
        **({"adapters": entry[ADAPTERS]} if ADAPTERS in entry else {}),
    }, icon


# What the first index lists: the grants of PiGit 0.3.0-eap.7, the last release that reads it. It passes
# over a whole row with a use it does not know and tells the person how many it could not read, so a row
# of anything later is in the second index alone.
FIRST = {"colour-themes", "icon-themes", "interface-icons", SERVER}
LATER = {"needs", "revision", "driver", CATCHERS, ADAPTERS}


def first(rows):
    """The rows of the first index. Nothing is ever added to it but versions of what it can list."""
    return [{key: value for key, value in row.items() if key not in LATER} for row in rows if set(row["uses"]) <= FIRST]


def entries():
    found, failed = [], False
    for path in sorted(ENTRIES.glob("*.toml")):
        try:
            found.append(read_entry(path))
        except (Refused, tomllib.TOMLDecodeError) as why:
            print(f"{path.name}: {why}", file=sys.stderr)
            failed = True
    return found, failed


def build(out):
    found, failed = entries()
    out.mkdir(parents=True, exist_ok=True)
    (out / "icons").mkdir(exist_ok=True)
    listed = []
    for entry in found:
        try:
            described = None
            for platform, package in sorted(entry["package"].items()):
                data = fetch_pinned(package)
                one, icon = read_package(entry, data, platform)
                # every platform's package is the same extension: what the
                # first says of it stands for all
                if described is None:
                    described = one
                    if icon:
                        (out / "icons" / f"{entry['id']}.png").write_bytes(icon)
                        described["icon"] = f"icons/{entry['id']}.png"
                    else:
                        described["icon"] = None
            described["packages"] = entry["package"]
            listed.append(described)
            print(f"{entry['id']} {entry['version']}: checked")
        except (Refused, json.JSONDecodeError, KeyError) as why:
            print(f"{entry['id']}: {why}", file=sys.stderr)
            failed = True
    import run_providers
    listed.extend(run_providers.build(read_package, {e["id"] for e in found}, out))
    failed = build_data("catchers", found, listed, out) or failed
    failed = build_data("adapters", found, listed, out) or failed
    failed = check_languages(found, out) or failed
    import index_v2
    import mirror
    try:
        index_v2.build(out, [{**row, "packages": mirror.with_copies(row["licence"], row["packages"])} for row in listed])
    except (index_v2.Wrong, tomllib.TOMLDecodeError) as why:
        print(f"v2: {why}", file=sys.stderr)
        failed = True
    # the first form, for each PiGit from before the second
    index = {"format": 1, "extensions": first(listed)}
    (out / "index.json").write_text(json.dumps(index, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    return failed


def build_data(kind, found, listed=None, out=None):
    """Adds the extension that holds the `kind`, catchers or adapters, of what has none of its own, and
    holds those of the entries against each other: one thing is told of once."""
    import data_package
    module = importlib.import_module(kind)
    try:
        row = module.build(read_package, {e["id"] for e in found}, out)
    except (ValueError, Refused, OSError, KeyError) as why:
        print(f"{kind}: {why}", file=sys.stderr)
        return True
    if listed is not None:
        listed.append(row)
    if out is not None:
        try:
            data_package.bundle(module.OWNER, module.ROOT, listed, out)
        except ValueError as why:
            print(f"{kind}: {why}", file=sys.stderr)
            return True
    # an extension of the thing's own takes the place of the one here, so both may tell of it;
    # two extensions may not
    seen, failed = {}, False
    for entry in found:
        for one in entry.get(kind, []):
            for key in module.about(one):
                other = seen.setdefault(key, entry["id"])
                if other != entry["id"]:
                    print(f"{entry['id']}: {other} tells of {key[1]} as well", file=sys.stderr)
                    failed = True
    return failed


def check_languages(found, out=None):
    import languages
    try:
        languages.stage(out, {e["id"] for e in found})
    except (ValueError, OSError) as why:
        print(f"languages: {why}", file=sys.stderr)
        return True
    return False


def main(args):
    if len(args) == 2 and args[0] == "runs":
        import run_providers
        found, failed = entries()
        if failed:
            return 1
        run_providers.build(read_package, {e["id"] for e in found}, pathlib.Path(args[1]))
        return 0
    if args in (["catchers"], ["adapters"]):
        found, failed = entries()
        return 1 if build_data(args[0], found) or failed else 0
    if args == ["check"]:
        found, failed = entries()
        import run_providers
        run_providers.build(read_package, {e["id"] for e in found})
        failed = build_data("catchers", found) or failed
        failed = build_data("adapters", found) or failed
        print(f"{len(found)} entries read")
        return 1 if failed or check_languages(found) else 0
    if len(args) == 2 and args[0] == "build":
        return 1 if build(pathlib.Path(args[1])) else 0
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
