"""Rebuild the locked grammar modules on Linux x86_64 in a disposable builder."""

import argparse
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import re
import subprocess
import tarfile
from tempfile import TemporaryDirectory
from urllib.request import urlopen

from languages import ROOT, archive, decode, digest, require, sources

BINARIES = {
    "tree-sitter": "a658dfc7704d6595a3d2f50eba2590f5919ecd54beedf978ba9888ec914fec1f",
    "wasi-sdk/bin/clang": "d2b53e405d7f985c939ffe63a2fab1479625a90d6251ffb4dcdcc612b693abf6",
    "binaryen/bin/wasm-opt": "1014958e6f20d412f1542320b43970214b0fb1ed780595e8f7c0d8761ed53725",
}


def build(toolchain, cache, folder):
    lock = decode((folder / "upstream.lock").read_bytes())
    files = sources(folder)
    for symbol, source in lock["modules"].items():
        crate, version = source["crate"], source["version"]
        require(re.fullmatch(r"tree-sitter-[a-z0-9_-]+", crate)
                and re.fullmatch(r"[0-9.]+", version), "bad source name")
        stem = f"{crate}-{version}"
        name = stem + ".crate"
        with TemporaryDirectory() as temp:
            root = Path(temp)
            local = cache / name
            if local.exists():
                data = local.read_bytes()
            else:
                with urlopen(f"https://static.crates.io/crates/{crate}/{name}", timeout=60) as r:
                    data = r.read(64 * 1024 * 1024)
            require(digest(data) == source["sha256"], name + " differs")
            path = root / name
            path.write_bytes(data)
            with tarfile.open(path) as tar:
                require(all(m.isfile() or m.isdir() for m in tar), "link in upstream source")
                tar.extractall(root, filter="data")
            base = (root / stem / source["directory"]).resolve()
            require(base.is_relative_to(root / stem), "bad source directory")
            if symbol == "swift":
                scanner = base / "src/scanner.c"
                old = 'fprintf(stderr, "tree-sitter-swift: out of memory allocating scanner state\n");\n        exit(1);'
                old = old.replace('state\n"', 'state\\n"')
                text = scanner.read_text()
                require(text.count(old) == 1, "Swift scanner has changed")
                scanner.write_text(text.replace(old, "__builtin_trap();"))
            binary = root / "module.wasm"
            env = dict(PATH=os.environ["PATH"], HOME=str(root),
                       XDG_CACHE_HOME=str(toolchain / "cache"),
                       TREE_SITTER_WASI_SDK_PATH=str(toolchain / "wasi-sdk"))
            subprocess.run([toolchain / "tree-sitter", "build", "--wasm", "-o",
                            binary, base], check=True, cwd=root, env=env)
            data = binary.read_bytes()
            require(digest(data) == source["wasm"], symbol + " differs")
            files[f"grammars/{symbol}.wasm"] = data
    data = archive(files)
    require(data == archive(files), "non-deterministic archive")
    file = ROOT / "artifacts" / (digest(data) + ".vsix")
    if file.exists():
        require(file.read_bytes() == data, "archive differs")
    elif ARGS.write:
        file.write_bytes(data)
    else:
        raise ValueError(f"{folder.name}: no matching archive {file.name}")
    print(folder.name, file.name, len(data), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("toolchain", type=Path)
    parser.add_argument("--cache", type=Path, default=Path("sources"))
    parser.add_argument("--write", action="store_true", help="write new artifacts for review")
    parser.add_argument("packages", nargs="*")
    ARGS = parser.parse_args()
    tools = ARGS.toolchain.resolve()
    for name, expected in BINARIES.items():
        require(digest((tools / name).read_bytes()) == expected, f"wrong {name}")
    cached = tools / "cache/tree-sitter"
    cached.mkdir(exist_ok=True, parents=True)
    if not (cached / "binaryen").exists():
        (cached / "binaryen").symlink_to(tools / "binaryen")
    require((cached / "binaryen").resolve() == (tools / "binaryen").resolve(),
            "wrong Binaryen cache")
    folders = sorted((ROOT / "packages").glob("pigit.*"))
    if ARGS.packages:
        folders = [f for f in folders if f.name in ARGS.packages]
        require(len(folders) == len(ARGS.packages), "unknown package")
    with ThreadPoolExecutor(3) as pool:
        list(pool.map(lambda f: build(tools, ARGS.cache, f), folders))
