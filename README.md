# PiGit extensions

[Run providers](docs/run-providers.md) describe project tasks and the offline defaults shipped with PiGit.

The extensions PiGit has reviewed. Each entry pins one package in VS Code's
format by its SHA-256 and says what PiGit may use from it. PiGit's
Preferences › Extensions lists what is here and installs from it.

PiGit has no extension host. It reads an extension's colour themes and icon
themes as files and never loads its script. So an entry is a statement about
files: this package, with this hash, holds these themes. An entry for a
language server names one more file: the program PiGit may start.

## Language packs

The [language pack guide](docs/language-packs.md) describes the
source folders, compatibility rules and publication order. The current
index below stays available to existing PiGit installations.

## An entry

One file per extension, `extensions/<publisher>.<name>.toml`:

```toml
id = "catppuccin.catppuccin-vsc-icons"
version = "1.26.0"
summary = "Soothing pastel icons for files and folders, in the four Catppuccin flavours."
uses = ["icon-themes"]

[package.any]
url = "https://open-vsx.org/api/Catppuccin/catppuccin-vsc-icons/1.26.0/file/Catppuccin.catppuccin-vsc-icons-1.26.0.vsix"
sha256 = "57566136d0a8ba8d040eb6e5be866c88ccbb04f3d219d3a7e52a19978900ff3d"
size = 1946592
```

| Key | What it is |
|---|---|
| `id` | `publisher.name` as the package's own `package.json` has them, in lower case. The file is named after it. |
| `version` | The package's version. An update is a change of this line and of the package below it. |
| `summary` | One line, written here, at most 200 characters. |
| `uses` | What PiGit may use from the package, by the names in [`grants.json`](contracts/v1/grants.json). That is PiGit's own table, copied from its `docs/language-extensions/v1`. What a package brings beyond this is ignored. |
| `needs` | The form of a use, where it is not the first: `needs = { catchers = 2 }`. A PiGit that reads no such form passes over that use and keeps the rest of the entry. |
| `revision` | Of an entry with catchers or adapters: counts up with each change of them at one version. |
| `[package.any]` | The one package for every platform: where it is fetched from (https), its SHA-256 and its size in bytes. A package that differs by platform has `[package.linux-x64]`, `[package.darwin-arm64]` and so on in its place. |

The name a person reads, the licence, the repository, the themes by name and
the picture are not written here. They are read from the pinned package when
the index is built, so they cannot disagree with it.

## Tool icons

Give a package `tool-icons` in `uses` to list the sets declared in
`pigit.toolIcons` in its `package.json`. Each set names an `id`, an optional
`label` and the `path` of its JSON file inside the package. The index checks that each set has a
distinct ID, a JSON object of at most 4 MiB and nonempty SVG files inside
the package. Review the mapping and its pictures together. The grant lets PiGit draw programs, servers
and tools. It gives no permission to start a program.

## Tool descriptions

Give a package `tools` in `uses` to describe MCP servers, command lines and
harness tools in `pigit.tools` in its `package.json`. The index records the
counts of servers, programs and any harness tools. A package can describe
up to 4096 in total. Review the names, aliases, colours and argument order
together. A program can name a script
language, a check label rule, a subcommand, a filter or a work kind. These
change what a person sees. They grant no permission to execute code.
Pictures still need `tool-icons` and a language server still needs its
reviewed entry. Use single spaces between words. Leave out soft hyphens,
zero-width spaces and joiners, byte order marks, directional marks and
bidirectional formatting controls.

The optional `tools` map inside `pigit.tools` gives an unfamiliar harness
call a title and a glyph. For example, `"Forecast": {"title": "Look up weather", "glyph": "world"}`.
Use an exact name. The `mcp__` prefix is reserved in every case. Names and titles start with an
ASCII letter or digit and have up to 128 characters. Both also allow dots,
hyphens, underscores and plus signs. Titles allow parentheses and single internal
spaces. The glyph is `tool`, `bolt`, `search`, `file-text`, `message`,
`terminal` or `world`. PiGit keeps the original call name visible. A title
never decides whether a tool can write or how a call is approved.

## Private forge names

Give a package `forges` in `uses` to name 1 to 256 exact lower-case DNS
hosts in `pigit.forges` in its `package.json`. For example, a row can read
`"code.team.test": {"label": "Team Forge", "icon": "gitlab"}`.
Use a dotted ASCII name of up to 253 characters, with 1 to 63 characters
per part and a letter at the start of the last part. The label is 1 to 80
UTF-8 bytes of letters, numbers, spaces, dots, hyphens or underscores. Include
a letter or number. Use precomposed letters without combining marks, Hangul
fillers or surrounding spaces. The mark is `github`, `gitlab`,
`bitbucket`, `azure`, `git` or `web`. The index counts declared hosts. PiGit
ignores a declaration when a built-in exact host takes precedence. A package
cannot recognize public links, select a provider or supply a URL or credentials.

## Harness marks and help

A `harnesses` grant lets `pigit.harnesses` in `package.json` describe
`claude`, `codex`, `cursor` and `agenkitty`. Give each description at least
one field. The index records the number of harnesses.

- Choose an `icon` from `brand-claude`, `brand-openai`, `sparkles`, `code`
  and `terminal-2`, or a `letter` of one ASCII letter or digit.
- Give `dark` and `light` together as `#RRGGBB`.
- `install` and `signIn` add plain text beside PiGit's instructions.
  Each takes 1 to 160 UTF-8 bytes with a letter or number. Other allowed
  characters are spaces, commas, dots, hyphens, apostrophes and parentheses.
  Use precomposed letters without combining marks, surrounding spaces or
  invisible fillers.

Installation commands, URLs, probe results and sign-in state stay with PiGit.

## Harness commands

The same `harnesses` grant lets `pigit.harnessCommands` describe the slash
commands a harness does not list itself, for any harness by its name:

```json
"harnessCommands": {
  "codex": [
    { "name": "review", "args": "[what to look for]", "description": "Review the changes not committed yet" },
    { "name": "tidy", "description": "Tidy a folder", "prompt": "Tidy $ARGUMENTS up." }
  ]
}
```

A `prompt` is sent as the person's own message, so read it as one. A command
without a prompt is offered only where PiGit's adapter runs that name: a
package names no request, program or file. What a harness lists itself always
comes first.

`harnesses/codex/commands.json` keeps what Codex's own terminal offers.
`tools/codex_commands.py` reads it from Codex's source at a release's tag with
ast-grep, and a weekly job opens an issue when the newest release differs. It
is a list to choose from: PiGit offers only what a package or PiGit names.

## Editor language declarations

A `languages` grant lets PiGit use VS Code's `contributes.languages` for
file endings, exact file names, aliases and line comments. It grants no
grammar, program or language server. The index counts the declarations.

Give each of up to 256 entries a plain `id`. PiGit reserves the name
`plain` for unrecognized files. Each of `extensions`,
`filenames` and `aliases` holds up to 128 strings of at most 128 UTF-8
bytes each. Endings start with a dot. Use file names without paths or
wildcards. A package may name at most 16,384 selectors.

Use portable paths without reserved Windows names. Each component may
use at most 255 UTF-8 bytes. Selectors and paths
exclude control and format characters and line or paragraph separators.
An optional `configuration` points inside the package to a UTF-8 file
of at most 128 KiB. The registry checks the path and size. PiGit reads
`comments.lineComment` from JSON with comments and ignores malformed
configuration. The editor reads at most 4 MiB across the scan, counting
repeated references.

## A language server

In VS Code an extension's script finds or downloads its server, picks the
build for the platform and composes the command. PiGit runs no script, so
the entry says those things in the script's place:

```toml
id = "rust-lang.rust-analyzer"
version = "0.3.3113"
summary = "The Rust language server: type hints, problems and completion in Rust files."
uses = ["language-server"]

[server]
id = "rust-analyzer"
language = "Rust"
grammars = ["rust"]
program = "server/rust-analyzer"
version = ["--version"]

[package.linux-x64]
url = "https://github.com/rust-lang/rust-analyzer/releases/download/2026-11-09/rust-analyzer-linux-x64.vsix"
sha256 = "c61de3efb461118516d4c523713baffca1fbdf8255e43fbb1a6c3dd709dab895"
size = 16947595

[package.darwin-arm64]
url = "https://github.com/rust-lang/rust-analyzer/releases/download/2026-11-09/rust-analyzer-darwin-arm64.vsix"
sha256 = "103be5b0ed1cc6b1f064fdf19ebe3914b6b66a58dbae2fb4d9e503f318cc44dd"
size = 15806448
```

| Key | What it is |
|---|---|
| `id` | The server's name as its own project writes it. Where PiGit ships a record of that name, the package is one more place a copy of that server is found, and PiGit's record says how it is started. |
| `language` | The language it serves, as a person names it. |
| `grammars` | The grammar ids or file endings of the files it reads, for a server PiGit ships no record of. |
| `program` | The server, as a path inside the package. It is the one file PiGit makes runnable, and the only file in this package PiGit starts. |
| `args` | What starts it speaking over its standard streams. Left out where it needs none. |
| `version` | What makes it print its version and leave. Left out for a server with no way to say it. |
| `language_id` | Optional wire language id, such as `typescriptreact`. The default is the language name in lower case. |
| `initialization_options` | Optional JSON object sent on initialization, written as a TOML table. At most 64 KiB and 32 levels. |
| `vscode` | Optional table with an extension folder `prefix` like `publisher.name-` and the relative `program` inside it. |
| `zed` | Optional relative folder under the editor's languages folder, with an optional final `/.bin`. PiGit looks for a file starting with the server program’s file name. |
| `runs` | One line on what it runs of the project's own to read it, where it does: a build, a script. PiGit shows it before the server is turned on. Left out where it runs nothing. |

`[server]` and `language-server` in `uses` go together: an entry has both or
neither. A server differs by platform, so its entry pins one package per
platform, and PiGit offers Install only where one is pinned for the
computer it runs on. The check holds every pinned package against the
entry: the program must be a file of each.

These optional fields belong to the reviewed entry. A package cannot set
them. A shipped server keeps its own discovery rules, startup restrictions
and language mapping. For a new server, review the options and the editor
copies together with the executable and the project effects they may enable.
Use simple relative paths with forward slashes.

PiGit installs a server only from here. A package from Open VSX never
starts a program, whatever it holds. Installed, the server still starts
only when the person turns it on for a repository.

### One whose project publishes no package

`sqls` is published as zip files, for Intel and AMD computers alone. Such a
server is built here, from its project's own release:

| File in `servers/<id>/` | What it is |
|---|---|
| `upstream.toml` | The repository, the release's tag and its commit, and the Go it is built with. |
| `package.json` | The package's manifest. A version of ours ends in `-pigit.1`, counted up. |
| `patches/` | What is changed in the source, each with its reason at the top. Faults and gaps that people meet in PiGit, until a release of its project has them. They are kept so that each can be sent there. |
| `notices/` | What a module in it that has no licence file says of its licence. A module that says nothing stops the build. |
| `try.py` | Speaks to the built server as PiGit does. A package it fails on is not released. |

A tag `<id>-<version>` starts `.github/workflows/servers.yml`. It builds the
source at the pinned commit on each platform, tries it, packs it with the
licences of all that is in it, and makes a release of the packages. The entry
pins those by their hashes.

## A database driver

An entry with `[driver]` names the program that speaks to one kind of database in PiGit,
such as PostgreSQL. [Database drivers](docs/database-drivers.md) has the entry, what a
driver is asked and answers, and what its review is of. `drivers/<id>/` has those that
are built here.

## Catchers

An entry with `[[catchers]]` says how PiGit reads what an agent runs of a program in its shell:
the queries of `psql`, the tests of a runner, a request of `curl`. Those of programs with no
extension of their own are in `catchers/`. [Catchers](docs/catchers.md) has the format and what
its review is of.

## Adapters

An entry with `[[adapters]]` says how PiGit reads what others make and change: an engine that runs
containers, a kind of object that an operator adds to a cluster, or what an image holds. Those
PiGit has are in `adapters/`. [Adapters](docs/adapters.md) has the format and what its review is of.

## What review means

Before an entry is merged, someone has looked at the pinned package and
found that:

- its licence allows it to be passed on, and is the one its `package.json`
  names;
- what `uses` names is there: theme files and SVG pictures, inside the
  package's own folder;
- it is the publisher's own package, fetched from where they publish it.

A review says nothing of the extension's script. PiGit does not run it, so
nobody here reads it. What a script would have changed (an accent colour, a
folder's colour) is simply not there in PiGit.

For an entry with `[server]` the review is of more, because PiGit starts
what it names:

- the package is the server project's own release, fetched from where that
  project publishes it, or was built here from that release and the patches
  beside it. The pinned version is a release the project stands behind, not a
  nightly build;
- `program` is the server itself and nothing that wraps it;
- `args` and `version` are what the server's own documentation gives;
- `runs` says what the server runs of a project to read it, if anything.

## The index

`tools/registry.py build <folder>` fetches every pinned package, holds it
against its entry and writes:

- `index.json`: every entry with what was read from its package: the name,
  the licence, the repository, what it brings by name, what PiGit leaves out
  of it, and the pinned packages;
- `icons/<id>.png`: the extension's own picture.

- `v2/index.json`: the same rows with all of their `uses`, what is withdrawn, where the copy of a
  package is, the SHA-256 of the language packs' list, which is in `v2/files`, and `serial`, which counts up with each index
  that differs. Its text and the signatures of that text are in one file.

`index.json` is for PiGit 0.3.0-eap.7 and the ones before it. It lists the themes, icons and language
servers they can read and nothing that came later, which they would count as entries they cannot read.

On a push to `main` the workflow publishes that folder as the branch `index`, with `tools/publish.py`.
It refuses an index that goes back: an older version, another package under a version that is out, or
catchers that changed without their `revision`. A package that is listed no more stays there for twelve
months, as an index somebody read before still leads to it. PiGit fetches a package from the url its
entry pins and installs it only when the bytes have the pinned size and SHA-256, so the host of a
package cannot change what is installed.

Each package of another publisher whose licence lets it be passed on has a copy in the release
[`packages`](https://github.com/pigitdev/extensions/releases/tag/packages), named by its SHA-256. PiGit
takes it where the first place does not answer.

## Withdrawing an extension

A version that turns out to be harmful, or broken in a way that loses work, goes into
[`withdrawn.toml`](withdrawn.toml) with why, in words for the person who has it. Its entry is removed or
moves to a later version in the same change. An installed copy learns it when PiGit next reads the index:
it says why, and starts no program, shell file or run of it again. Its colours and icons still show.

A row stays there. Without it a copy that was not opened for a year would start its program again.

## Signing

While `contracts/v1/keys.json` names no key, the second index goes out unsigned and PiGit takes it by
https alone. With a key there, the workflow only leaves the new index as `v2/staged.json`, and PiGit
takes no index that none of the keys it knows has signed. So neither this repository nor its workflow can
change by itself what a PiGit installs.

The key is one person's, in a file sealed with a passphrase, away from GitHub. It is no secret of this
repository, and nobody sends it to anyone.

- **The first key:** `python3 tools/sign.py --new-key <file>`, and a second one for the day the first is
  lost, kept in another place. Their public halves go into `contracts/v1/keys.json`, and into PiGit's
  `crates/pigit-extensions/registry.keys.json` before the release that is to hold an index to them.
- **Each time an index waits:** `python3 tools/sign.py --key <file>` says what it changes, asks, signs
  and publishes it. Read the lines: they are what each PiGit will take.
- **Another key:** add its public half beside the old one in both places and release PiGit. Until that
  release is what people have, sign with the old key and then with `--again` and the new one: an index
  carries both, and an older PiGit takes it by the one it knows. Then the old one is taken out.
- **A lost key:** go on with the second one. Each release that names it takes its signatures at once.
- **A key somebody else may have:** take it out in both places and release PiGit at once. A PiGit from
  before still takes what that key signs, which only a newer PiGit ends. It never takes an index with a
  lower `serial` than the last signed one it read.

## Adding or updating an extension

1. Write or change its file under `extensions/`.
   A server that is built here has its package released first.
2. `python3 tools/registry.py check` reads every entry without fetching.
   `python3 tools/registry.py build /tmp/index` fetches and checks the
   packages too, as the workflow does on a pull request.
3. Open a pull request. It is merged after the review above.

The check refuses an entry whose package is not the pinned size or hash, is
another extension or version than the entry says, names no licence, holds a
link, brings none of what `uses` names, or does not hold the server its
`[server]` names.

Needs Python 3.11 or later and jsonschema 4.

## Not here yet

A server that is a Node program, or one fetched apart from its extension's
package. An entry names a program the package itself holds, built for the
platform.
