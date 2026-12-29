"""Check catchers: how PiGit reads what an agent runs of one program (docs/catchers.md)."""
import hashlib
import json
from pathlib import Path
import re
import tomllib

import run_providers

ROOT = Path(__file__).resolve().parents[1] / "catchers"
BASE = "https://raw.githubusercontent.com/pigitdev/extensions/index/catchers/v1"
# The extension that holds those of programs with no extension of their own.
OWNER = "pigit.catchers"

KINDS = {"tests", "starter", "database", "request", "carrier", "shell"}
MEANINGS = {
    "database": {"database", "connection", "statement", "statement-file", "print", "separator"},
    "request": {"address", "method", "header", "body", "json", "form", "upload", "user-agent",
                "referer", "cookie", "account", "answer-file", "answer-folder"},
}
SETS = {
    "database": {"tuples-only", "no-align", "expanded", "csv", "json", "html", "table", "box",
                 "markdown", "column", "header"},
    "request": {"head", "in-address", "answer-named", "account"},
}
ROWS = {"psql", "tabs", "list", "drawn", "csv", "json"}
OPTIONS = ("takes", "takes-two", "attached", "flags", "skips", "first")
# What a line of a runner says, and the parts a line of counts may have.
SAYS = {"begins", "passed", "failed", "skipped", "counts", "why", "group-passed", "group-failed"}
COUNTS = {"passed", "failed", "errors", "skipped", "total", "took"}
FIELDS = {"id", "kind", "name", "begins", "packaged", "results", "why", "group", "style", *OPTIONS, "means", "sets", "asks",
          "words", "rest", "rows", "always", "heads", "exits", "hears", "shell"}
# What an agent's every command goes through. Nothing stands in front of those.
NEVER = {"sh", "bash", "zsh", "fish", "dash", "env", "sudo", "doas", "su", "login", "pigit", "true"}
# The variables that are not a shell's own to point somewhere else.
COMMON = re.compile(r"PATH|HOME|SHELL|USER|TMPDIR|(LD|DYLD|PIGIT|GIT)_.*|XDG_CONFIG.*")


class Wrong(ValueError):
    """A catcher is not as one must be."""


def require(is_so, why):
    if not is_so:
        raise Wrong(why)


def plain(text):
    return isinstance(text, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._+-]{0,127}", text) is not None


def option(text):
    return isinstance(text, str) and 1 < len(text) <= 128 and re.fullmatch(r"-[^\s=]+", text) is not None


def texts(value, check=lambda _: True):
    return isinstance(value, list) and all(isinstance(one, str) and check(one) for one in value)


def table(value):
    return isinstance(value, dict) and all(isinstance(one, str) for one in value.values())


def check_line(told):
    """How one line says how a test went. PiGit's patterns have no way to look ahead or back and
    none to say a part again, so that their time grows evenly with the text."""
    require(isinstance(told, dict) and set(told) == {"says", "line"}, "a line has `says` and `line`")
    says, line = told["says"], told["line"]
    require(says in SAYS, f"`says` is one of {sorted(SAYS)}")
    require(isinstance(line, str) and 1 <= len(line.encode()) <= 256, "a line's pattern has 1 to 256 bytes")
    plainly = re.sub(r"\\\\", "", line)
    require(not re.search(r"\(\?(=|!|<=|<!|>|P=|\()", plainly) and not re.search(r"\\[1-9kGZ]", plainly),
            "a pattern looks neither ahead nor back, and says no part again")
    try:
        parts = set(re.compile(re.sub(r"\(\?<(?=[A-Za-z_])", "(?P<", line)).groupindex)
    except re.error as why:
        raise Wrong(f"{line} is no pattern: {why}") from why
    require(parts <= (COUNTS if says == "counts" else {"name"}), "a part of a line's pattern has a name nobody reads")
    require(parts or says not in {"begins", "why", "counts"}, "a line's pattern does not hold what it says")


def check(catcher):
    """One catcher, as PiGit's `Catcher::check` holds it. The two read the same examples."""
    require(isinstance(catcher, dict) and set(catcher) <= FIELDS, "a catcher has a field nobody reads")
    require(plain(catcher.get("id")), "id is a plain name")
    kind = catcher.get("kind")
    require(kind in KINDS, f"kind is one of {sorted(KINDS)}")
    require(isinstance(catcher.get("name", ""), str), "name is a text")
    require(isinstance(catcher.get("packaged", False), bool), "packaged is yes or no")
    require(catcher.get("style", "getopt") in {"getopt", "words"}, "style is getopt or words")
    require(("shell" in catcher) == (kind == "shell"), "only a shell has a `shell`")

    begins = catcher.get("begins", [])
    require(isinstance(begins, list) and bool(begins) != (kind == "shell") and len(begins) <= 32,
            "`begins` holds 1 to 32 beginnings")
    for words in begins:
        require(texts(words, lambda word: re.fullmatch(r"\S{1,128}", word)) and 1 <= len(words) <= 8,
                "a beginning is 1 to 8 words")
        require(plain(words[0]), "a beginning's first word is a program's name")
        require(words[0] not in NEVER, "nothing stands in front of that program")

    lists = [catcher.get(key, []) for key in OPTIONS]
    require(all(texts(one, option) for one in lists), "an option is written with its dash")
    require(sum(map(len, lists)) <= 512, "it has at most 512 options")
    takes, attached, flags = (catcher.get(key, []) for key in ("takes", "attached", "flags"))
    known = [*takes, *catcher.get("takes-two", []), *attached, *flags, *catcher.get("skips", [])]
    require(len(set(known)) == len(known), "an option is of one sort")
    means, sets, asks = (catcher.get(key, {}) for key in ("means", "sets", "asks"))
    require(table(means) and table(sets) and table(asks), "`means`, `sets` and `asks` are tables of texts")
    require(set(means) <= {*takes, *attached}, "`means` is of options in `takes` or `attached`")
    require({*sets, *asks} <= set(flags), "`sets` and `asks` are of options in `flags`")
    words = catcher.get("words", [])
    require(texts(words) and isinstance(catcher.get("rest", ""), str), "`words` are meanings")
    meanings = [*means.values(), *words, *([catcher["rest"]] if "rest" in catcher else [])]
    require(set(meanings) <= MEANINGS.get(kind, set()), "a meaning belongs to another kind")
    always = catcher.get("always", [])
    require(texts(always) and {*sets.values(), *always} <= SETS.get(kind, set()),
            "a flag says something that is not known")
    require(("rows" in catcher) == (kind == "database") and catcher.get("rows", "psql") in ROWS,
            "`rows` is one of the ways a database's program prints them")
    require(not (asks or always) or kind == "database", "`asks` and `always` are of a database's program")
    require(kind == "request" or not {"heads", "first"} & set(catcher),
            "`heads` is an option of a program that asks servers")
    require("heads" not in catcher or option(catcher["heads"]), "`heads` is an option")
    require("heads" in catcher or not catcher.get("first"), "`first` goes with `heads`")
    exits = catcher.get("exits", {})
    require(table(exits) and (not exits or kind == "request")
            and all(re.fullmatch(r"[1-9][0-9]{0,2}", code) and int(code) < 256 and 0 < len(words) <= 128
                    for code, words in exits.items()),
            "`exits` says of a request what the codes 1 to 255 mean")
    require("hears" not in catcher or (kind == "carrier" and texts(catcher["hears"])), "`hears` is of a carrier")
    results = catcher.get("results", [])
    require(not (catcher.get("packaged") or results) or kind == "tests",
            "`packaged` and `results` are of a runner of tests")
    require(isinstance(results, list) and len(results) <= 64, "it has at most 64 lines in `results`")
    require(results or not {"why", "group"} & set(catcher), "`why` and `group` go with `results`")
    require(catcher.get("why", "after") in {"after", "before"}, "`why` is after or before")
    require("group" not in catcher or plain(catcher["group"]), "`group` is what one is called: package")
    for told in results:
        check_line(told)
    if kind == "shell":
        shell = catcher["shell"]
        require(isinstance(shell, dict) and set(shell) <= {"variable", "file", "files"}, "a shell has a field nobody reads")
        variable = shell.get("variable")
        require(isinstance(variable, str) and re.fullmatch(r"[A-Z0-9_]{1,128}", variable) is not None
                and COMMON.fullmatch(variable) is None, "`variable` is the shell's own")
        files = shell.get("files")
        require(isinstance(files, dict) and 1 <= len(files) <= 16
                and all(plain(name.removeprefix(".")) and isinstance(text, str) and len(text.encode()) <= 8192
                        for name, text in files.items()), "a shell has 1 to 16 start files of 8 KB")
        require("file" not in shell or shell["file"] in files, "`file` is one of `files`")
    return catcher


def about(catcher):
    """What it is about: two that share one of these cannot both count."""
    named = {("id", catcher["id"])}
    if catcher["kind"] not in {"tests", "shell"}:
        named |= {("program", words[0]) for words in catcher["begins"]}
    return named


def read(catchers):
    """The catchers of one entry, each checked, and none about what another is."""
    require(isinstance(catchers, list) and 1 <= len(catchers) <= 64, "an entry has 1 to 64 catchers")
    seen = set()
    for catcher in catchers:
        try:
            check(catcher)
        except Wrong as why:
            raise Wrong(f"{catcher.get('id') if isinstance(catcher, dict) else catcher}: {why}") from why
        require(not about(catcher) & seen, f"{catcher['id']}: another is about the same")
        seen |= about(catcher)
    return catchers


def own():
    """Those of programs with no extension of their own, a file for each."""
    found = []
    for path in sorted(ROOT.glob("*.toml")):
        if path.name == "extension.toml":
            continue
        catcher = tomllib.loads(path.read_text(encoding="utf-8"))
        require(catcher.get("id") == path.stem, f"{path.name} is named after its id")
        found.append(catcher)
    return read(found)


def build(read_package, taken, out=None):
    """The row of the extension that holds them. Its package holds nothing but its name: what
    PiGit uses is in the reviewed row, as a server's and a driver's are."""
    entry = tomllib.loads((ROOT / "extension.toml").read_text(encoding="utf-8"))
    require(set(entry) == {"version", "displayName", "summary"}, "extension.toml has version, displayName and summary")
    require(OWNER not in taken, f"{OWNER} is built from catchers/")
    publisher, name = OWNER.split(".")
    manifest = {"publisher": publisher, "name": name, "version": entry["version"], "displayName": entry["displayName"],
                "description": entry["summary"], "license": "SEE LICENSE IN LICENSE"}
    licence = (run_providers.ROOT / "LICENSE").read_bytes()
    raw = (json.dumps(manifest, indent=2) + "\n").encode()
    archive = run_providers.packed({"extension/package.json": raw, "extension/LICENSE": licence})
    digest = hashlib.sha256(archive).hexdigest()
    package = {"url": f"{BASE}/{digest}.vsix", "sha256": digest, "size": len(archive)}
    made = dict(id=OWNER, version=entry["version"], summary=entry["summary"], uses=["catchers", "shell-start"],
                package={"any": package}, catchers=own())
    row, _ = read_package(made, archive, "any")
    if out:
        folder = out / "catchers/v1"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / f"{digest}.vsix").write_bytes(archive)
    return dict(row, packages=made["package"], icon=None)
