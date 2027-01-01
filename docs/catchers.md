# Catchers

An agent runs tests, asks databases and sends requests in its shell. PiGit stands in front of
those programs and shows what they did, whole. A catcher tells it how to read one of them: which
commands are its, what their words mean, and how to read what it prints. It is data: PiGit starts
nothing for it, and a new option is a change of a file here and no release of PiGit.

## Where one lives

- **In the entry of the program's own extension**, as `[[catchers]]`, with `catchers` in `uses`.
  `psql`'s is in [the PostgreSQL driver's](../extensions/pigit.postgres-driver.toml).
- **In [`catchers/`](../catchers)**, a file for each, where the program has no extension. All of
  them are one extension, `pigit.catchers`, whose name and version are in `extension.toml`.

PiGit ships a copy of these, so they work with nothing installed. An installed one takes the place
of PiGit's own for the same program, and one of the program's own extension that of
`pigit.catchers`. Two are never mixed.

A change of `[[catchers]]` alone needs no new version of an entry: PiGit takes them from the index
when it reads that again, and fetches no package. A change in `catchers/` counts up the version in
`extension.toml`, so that the page of extensions says there is an update.

## What one says

```toml
[[catchers]]
id = "clickhouse"
kind = "database"
begins = [["clickhouse-client"], ["clickhouse", "client"]]
takes = ["-h", "--host", "--password", "-d", "--database", "-q", "--query"]
flags = ["-s", "--secure"]
skips = ["--help", "--version"]
rows = "tabs"
always = ["tuples-only"]

[catchers.means]
"-d" = "database"
"--database" = "database"
"-q" = "statement"
"--query" = "statement"
```

| Field | What it is |
|---|---|
| `id` | A plain name, the file's in `catchers/`. |
| `kind` | `tests`, `starter` (`npx`), `database`, `request`, `carrier` (`ssh`, `docker`) or `shell`. |
| `begins` | The words its commands begin with, 1 to 32 of them. The first is the program's name. |
| `takes`, `takes-two`, `attached`, `flags` | Its options: with a value, with two, with one in the same word alone, and with none. Each is written with its dash. |
| `skips` | Options that make a command none of its kind, such as `--help`. |
| `style` | `words` where options are words after one dash, as `sqlite3 -header` has them. |
| `means` | What the value of an option is. Nothing else of a command is written down. |
| `words`, `rest` | What the words are that are no option, in their order, and all after those. |
| `sets`, `asks`, `always` | What a flag tells of the rows or the request, the statement a flag stands for, and what is so without a flag. |
| `rows` | How a database's program prints rows: `psql`, `tabs`, `list`, `drawn`, `csv` or `json`. |
| `heads`, `first` | For a request: the option that has the heads of answers written to a file besides, and the options that count only as the first word. |
| `exits` | For a request: what it came to by the code its program ends with, for one that no answer tells of: `7 = "refused"`. |
| `hears` | The words that have a carrier pass on what it is sent. One with none always does. |
| `results` | What the lines of a runner say of its tests. See below. |
| `why`, `group` | `before` where a runner says why a test failed before it says that it did, and what a group of its tests is called: `package`. |
| `packaged` | A runner a package brings, so that `npx` and the like start it. |
| `shell` | The variable that says where the shell's start files are, the one it names, and their text. |

`means` and `words` hold: for a database `database`, `connection`, `statement`, `statement-file`,
`print` and `separator`; for a request `address`, `method`, `header`, `body`, `json`, `form`,
`upload`, `user-agent`, `referer`, `cookie`, `account`, `answer-file` and `answer-folder`.

### Results

Each of `[[catchers.results]]` is a pattern, `line`, and what a line it matches `says`:

| `says` | A line of it |
|---|---|
| `begins` | A test begins, by `name`. What is printed until the next begins is about it, and a line that says how a test went without a name is of this one. |
| `passed`, `failed`, `skipped` | How one went, by `name` where the line has it. |
| `counts` | How many there were: `passed`, `failed`, `errors`, `skipped`, or `total` in place of those that passed, and how long it `took`. Several add up, and count over the lines above. |
| `why` | Why the test of that `name` failed is told from here on, where the runner does that in a place of its own. |
| `group-passed`, `group-failed` | A package or a file of tests, where the runner says no more of those that passed. |

A part of a pattern is written `(?<name>…)`. A pattern looks neither ahead nor back and says no part
again: its time grows evenly with the text. It has at most 256 bytes, and a runner 64 of them.

Take them from what the real program prints of one test that passes, one that fails and one that is
skipped, and of a run where all pass. `zig build test` prints nothing then, `go test` names only its
packages, and Bun says why before the test: none of that is in a manual.

A change of a file counts up `revision` in `extension.toml`, or in the entry that holds it: PiGit takes
the change by it and never goes back to an earlier one. `tools/published.py` refuses a change without it.

`tools/registry.py` refuses one that is not as it must be. It and PiGit read the same examples,
[`contracts/v1/catchers.json`](../contracts/v1/catchers.json).

## What PiGit has without an extension

A release of PiGit brings these by itself. The files here are the only ones that are edited:
`tools/registry.py build` writes them with those of the entries named in `bundled` of
`extension.toml` to `catchers/v1/bundle.json`, and PiGit takes that file whole with its
`tools/registry-bundle.py --refresh`. Of its own and the installed ones the newer count.

## When a program changes

Once a week `tools/catcher_watch.py` runs the newest version of each program in a container. It
holds the options its help lists against its catcher, and gives each runner of tests the project in
`catchers/samples/<id>`: one test that passes, one that fails, one that is skipped. What differs
opens an issue. By hand, with docker: `python3 tools/catcher_watch.py curl go-tests`.

A runner with `results` has a sample. A database's program or one that asks servers is named in
`HELP` of that file.

## What a review looks for

- **Every option is there.** Take them from what the program's own help lists, those with a value
  and those without. PiGit leaves a command alone when it has an option nobody described: the word
  after it may be a password.
- **`means` names no secret.** The name of a header is written down and never its value, an account
  is told of by nothing but that there is one, and PiGit does both. An option that holds a password
  in any other way has no meaning here.
- **It was tried with the real program**, with PiGit in front and without, and printed the same.
- **A shell's files run in every shell of the agent.** They read the person's own start files, whose
  place is in `PIGIT_` and the name of `variable`, put `PIGIT_FRONT` first on `PATH`, and do
  nothing else. An entry with one needs `shell-start` in `uses` and brings nothing but catchers.
- **No program is told of by two extensions.** The check refuses that.
