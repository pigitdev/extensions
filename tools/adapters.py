"""Check adapters: how PiGit reads an engine that runs containers, a kind of object that is added to a
cluster, and what an image holds (docs/adapters.md)."""
from pathlib import Path
import re
import unicodedata

import data_package

ROOT = Path(__file__).resolve().parents[1] / "adapters"
# The extension that holds those PiGit has, as they are now.
OWNER = "pigit.adapters"

# What an engine is asked, and the words such a question begins with: each reads and changes nothing.
ASKS = {"version", "list", "inspect", "events", "stats", "images"}
READS = [["version"], ["info"], ["ps"], ["inspect"], ["events"], ["stats"], ["container", "ls"],
         ["container", "list"], ["container", "inspect"], ["container", "stats"], ["system", "events"],
         ["image", "ls"], ["image", "list"]]
# What may stand after the first word of `compose`. A file or a folder named there would be read
# beside the one that PiGit checked.
COMPOSE = {"--ansi", "never", "--progress", "plain", "quiet", "json"}
FACTS = {
    "server", "version", "parts",
    "id", "name", "image", "labels", "variables", "entrypoint", "command", "ports", "mounts", "networks",
    "status", "health", "checks", "code", "error", "out-of-memory", "restarts", "policy", "made", "started",
    "ended", "cpus", "memory", "terminal",
    "used-by", "used-cpu", "used-memory", "used-share", "used-network", "used-disk",
    "happened", "happened-labels", "happened-code", "happened-at",
}
STANDS = {"runs", "restarts", "paused", "ended", "stopped"}
HAPPENS = {"starts", "ends", "starves", "pauses", "goes-on", "well", "unwell"}
# Of each kind: the fields one must have, and those it may.
FIELDS = {
    "engine": ({"id", "name", "program"},
               {"known-by", "like", "compose", "asks", "says", "stands", "happens", "quiet"}),
    "resource": ({"id", "object", "group", "plural", "title"},
                 {"pods", "counts", "conditions", "phase", "well", "coming", "wrong", "shows"}),
    "image": ({"id", "name", "images", "port"}, {"pages", "connects"}),
}
# What cannot be seen, or turns the direction of what is read.
HIDDEN = re.compile("[\u00ad\u061c\u200b-\u200f\u202a-\u202e\u2060-\u206f\ufeff]")


class Wrong(ValueError):
    """An adapter is not as one must be."""


def require(is_so, why):
    if not is_so:
        raise Wrong(why)


def fits(value, least=1):
    return isinstance(value, str) and least <= len(value.encode()) <= 128


def controls(value):
    return any(unicodedata.category(one) == "Cc" for one in value)


def plain(value):
    return fits(value) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", value) is not None


def words(value):
    """Whether it is a line that a person reads."""
    return fits(value) and value == value.strip() and not controls(value) and not HIDDEN.search(value)


def texts(value, check, most=32):
    return isinstance(value, list) and len(value) <= most and all(check(one) for one in value)


def said(value):
    """Whether they are words a program says, or the names of variables."""
    return texts(value, lambda one: fits(one) and not controls(one))


def place(value):
    """Whether it names a place in JSON: `/State/Status`."""
    return fits(value, 2) and value.startswith("/") and not re.search(r"\s", value) and not controls(value)


def places(value):
    return texts(value, place, 8) and bool(value)


def table(value, keys, check):
    return isinstance(value, dict) and set(value) <= keys and all(check(one) for one in value.values())


def port(value):
    return type(value) is int and 0 < value < 65536


def engine(one):
    require(words(one["name"]), "`name` is a line of words")
    require(plain(one["program"]), "`program` is a program's name")
    require(said(one.get("known-by", [])), "`known-by` holds a few words")
    require("like" not in one or plain(one["like"]), "`like` is an engine's id")

    def asked(question):
        return (texts(question, lambda word: fits(word) and not controls(word.replace("\t", "")) and ";" not in word)
                and any(question[:len(read)] == read for read in READS))
    require(table(one.get("asks", {}), ASKS, asked),
            "a question only reads: version, ps, inspect, events, stats or images")
    compose = one.get("compose", [])
    require(texts(compose, lambda word: isinstance(word, str))
            and (not compose or (plain(compose[0]) and set(compose[1:]) <= COMPOSE)),
            "`compose` names Compose and how it prints, and no file")
    require(table(one.get("says", {}), FACTS, places), "`says` holds places in JSON, as /State/Status")
    stands, happens = one.get("stands", {}), one.get("happens", {})
    require(isinstance(stands, dict) and texts(list(stands), plain) and texts(list(stands.values()), lambda one: isinstance(one, str) and one in STANDS),
            "`stands` holds the engine's words")
    require(isinstance(happens, dict) and said(list(happens)) and texts(list(happens.values()), lambda one: isinstance(one, str) and one in HAPPENS)
            and said(one.get("quiet", [])), "`happens` and `quiet` hold the engine's words")


def added(group):
    """Whether `group` is of something that is added to a cluster. Those of Kubernetes itself have no dot,
    or end in `k8s.io`, and a Secret is of one of them."""
    return plain(group) and "." in group and (not group.endswith(".k8s.io") or group == "gateway.networking.k8s.io")


def shown(value):
    """Whether what is there is shown: how an object stands and what was asked for, and no more."""
    return place(value) and value.startswith(("/spec/", "/status/"))


def resource(one):
    def word(value):
        return isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9]{1,63}", value) is not None
    require(word(one["object"]), "`object` is a kind, as Certificate")
    require(word(one["plural"]) and one["plural"] == one["plural"].lower(), "`plural` is what kubectl lists them by")
    require(added(one["group"]), "`group` is of something that is added to a cluster")
    require(words(one["title"]), "`title` is a line of words")
    pods = one.get("pods")
    require(pods is None or shown(pods)
            or (isinstance(pods, str) and pods.count("/") <= 1 and all(plain(part) for part in pods.split("/"))),
            "`pods` is a label's name, or the place of labels")
    counts = one.get("counts")
    require(counts is None or (table(counts, {"ready", "wanted", "new"}, shown) and {"ready", "wanted"} <= set(counts)),
            "`counts` has `ready` and `wanted`, in /spec or /status")
    require("phase" not in one or one["phase"] == [] or (places(one["phase"]) and all(map(shown, one["phase"]))),
            "`phase` holds places in /spec or /status")
    require(texts(one.get("shows", []), shown, 4), "`shows` holds 4 places at most, in /spec or /status")
    require(all(said(one.get(key, [])) for key in ("conditions", "well", "coming", "wrong")), "a list holds a few words")


def image(one):
    require(words(one["name"]), "`name` is a line of words")

    def named(value):
        parts = value.split("/") if isinstance(value, str) else []
        from_somewhere = len(parts) > 1 and ("." in parts[0] or parts[0] in {"localhost", "library"})
        return bool(parts) and all(plain(part) for part in parts) and not from_somewhere
    require(texts(one["images"], named) and bool(one["images"]), "`images` holds names without a registry and a version")
    require(port(one["port"]) and texts(one.get("pages", []), port), "`port` is a port, and so is each of `pages`")
    connects = one.get("connects")
    if connects is None:
        return
    variables, others = {"user", "password", "database"}, {"user-else", "database-else"}
    require(isinstance(connects, dict) and "driver" in connects and set(connects) <= {"driver"} | variables | others,
            "`connects` has a field nobody reads, or no driver")
    require(plain(connects["driver"]), "`driver` is a driver's name")
    require(all(said(connects.get(key, [])) for key in variables), "a variable is named")
    require(all(words(connects[key]) for key in others & set(connects)), "what is so by itself is a word")


def check(adapter):
    """One adapter, as PiGit's `Adapter::check` holds it. The two read the same examples."""
    require(isinstance(adapter, dict) and adapter.get("kind") in FIELDS, f"kind is one of {sorted(FIELDS)}")
    must, may = FIELDS[adapter["kind"]]
    has = set(adapter) - {"kind"}
    require(must <= has, f"it does not say {sorted(must - has)}")
    require(has <= must | may, f"it has fields nobody reads: {sorted(has - must - may)}")
    require(plain(adapter["id"]), "id is a plain name")
    {"engine": engine, "resource": resource, "image": image}[adapter["kind"]](adapter)
    return adapter


def about(adapter):
    """What it is about: two that share one of these cannot both count."""
    kind = adapter["kind"]
    if kind == "resource":
        return {(kind, f"{adapter['object']}.{adapter['group']}")}
    return {(kind, one) for one in [adapter["id"], *adapter.get("images", [])]}


def read(adapters):
    """The adapters of one entry, each checked, and none about what another is."""
    require(isinstance(adapters, list) and 1 <= len(adapters) <= 64, "an entry has 1 to 64 adapters")
    seen = set()
    for adapter in adapters:
        try:
            check(adapter)
        except Wrong as why:
            raise Wrong(f"{adapter.get('id') if isinstance(adapter, dict) else adapter}: {why}") from why
        require(not about(adapter) & seen, f"{adapter['id']}: another is about the same")
        seen |= about(adapter)
    return adapters


def own():
    """Those PiGit has, a file for each."""
    return data_package.own(ROOT, read)


def build(read_package, taken, out=None):
    """The row of the extension that holds them."""
    return data_package.build(OWNER, ROOT, ["adapters"], own(), read_package, taken, out)
