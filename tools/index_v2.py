"""The second form of the index, `v2/index.json`, and what is withdrawn.

    {"format": 2, "index": "<text>", "signatures": [{"key": "<id>", "signature": "<base64>"}]}

The text is the index itself, and a signature is of its bytes: both are in one file, so nobody reads
one without the other. It says `serial`, which counts up with each index that differs, `extensions`,
`withdrawn` and the SHA-256 of the other `files` that PiGit reads by themselves.
"""
import base64
import hashlib
import json
from pathlib import Path
import subprocess
import tempfile
import tomllib

ROOT = Path(__file__).resolve().parents[1]
KEYS = ROOT / "contracts/v1/keys.json"
PLACE = "v2/index.json"
# what was built and waits for its signature
STAGED = "v2/staged.json"
# the other lists PiGit fetches: each stands in `v2/files` under its SHA-256, so that the one an index
# names is there whatever is built after it
FILES = ["languages/v1/index.json"]


class Wrong(ValueError):
    pass


def withdrawn(path, listed):
    """What `withdrawn.toml` takes back. Nothing that is listed may be of it."""
    found = tomllib.loads(path.read_text(encoding="utf-8"))
    if set(found) - {"withdrawn"}:
        raise Wrong("withdrawn.toml has [[withdrawn]] and nothing else")
    rows, seen = [], set()
    for one in found.get("withdrawn", []):
        if not {"id", "why", "since"} <= set(one) <= {"id", "versions", "why", "since"}:
            raise Wrong("a withdrawal says id, why and since, and versions where it is not of each")
        versions = one.get("versions", [])
        words = [one["id"], one["why"], *versions]
        if not isinstance(versions, list) or ("versions" in one and not versions) or not all(
            isinstance(word, str) and word.strip() == word and 0 < len(word) <= 200 for word in words
        ):
            raise Wrong(f"{one['id']}: an id, versions and a reason are plain words of at most 200 letters")
        if one["id"] in seen:
            raise Wrong(f"{one['id']} is withdrawn twice: name its versions in one place")
        seen.add(one["id"])
        for row in listed:
            if row["id"] == one["id"] and (not versions or row["version"] in versions):
                raise Wrong(f"{row['id']} {row['version']} is withdrawn and still listed")
        rows.append({"id": one["id"], "versions": versions, "why": one["why"], "since": str(one["since"])})
    return rows


def envelope(index, signatures=()):
    text = json.dumps(index, indent=1, ensure_ascii=False) + "\n"
    return json.dumps({"format": 2, "index": text, "signatures": list(signatures)}, ensure_ascii=False) + "\n"


def opened(raw):
    """The index an envelope holds, and the envelope."""
    outer = json.loads(raw)
    if outer.get("format") != 2:
        raise Wrong("this is no index of the second form")
    return json.loads(outer["index"]), outer


def build(out, listed, path=ROOT / "withdrawn.toml"):
    """Writes it with no serial yet: `publish.py` knows the one that is published."""
    files = {}
    (out / "v2/files").mkdir(parents=True, exist_ok=True)
    for name in FILES:
        data = (out / name).read_bytes()
        files[name] = hashlib.sha256(data).hexdigest()
        (out / "v2/files" / f"{files[name]}.json").write_bytes(data)
    index = {"format": 2, "serial": 0, "extensions": listed, "withdrawn": withdrawn(path, listed), "files": files}
    (out / PLACE).write_text(envelope(index), encoding="utf-8")


def keys(path=KEYS):
    """The public keys PiGit takes a signature of, by their id."""
    found = json.loads(path.read_text(encoding="utf-8"))
    return {key["id"]: base64.b64decode(key["public"], validate=True) for key in found["keys"]}


# what stands before the 32 bytes of an Ed25519 key in the form openssl reads
SPKI = bytes.fromhex("302a300506032b6570032100")


def openssl(*args):
    """Runs openssl, which asks for a passphrase by itself."""
    return subprocess.run(["openssl", *map(str, args)], check=True, stdout=subprocess.PIPE).stdout


def public_of(private):
    """The public half of the key in the file `private`."""
    return openssl("pkey", "-in", private, "-pubout", "-outform", "DER")[-32:]


def sign(text, private):
    with tempfile.NamedTemporaryFile() as held:
        held.write(text.encode())
        held.flush()
        return openssl("pkeyutl", "-sign", "-rawin", "-inkey", private, "-in", held.name)


def is_signed(text, signature, public):
    with tempfile.TemporaryDirectory() as folder:
        folder = Path(folder)
        for name, data in [("key", SPKI + public), ("text", text.encode()), ("signature", signature)]:
            (folder / name).write_bytes(data)
        found = subprocess.run(
            ["openssl", "pkeyutl", "-verify", "-rawin", "-pubin", "-keyform", "DER", "-inkey", folder / "key",
             "-in", folder / "text", "-sigfile", folder / "signature"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return found.returncode == 0


def is_trusted(outer, known):
    """Whether one of the keys in `known` signed it."""
    return any(one.get("key") in known
               and is_signed(outer["index"], base64.b64decode(one["signature"]), known[one["key"]])
               for one in outer["signatures"])
