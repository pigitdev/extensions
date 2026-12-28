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
| `hears` | The words that have a carrier pass on what it is sent. One with none always does. |
| `packaged` | A runner a package brings, so that `npx` and the like start it. |
| `shell` | The variable that says where the shell's start files are, the one it names, and their text. |

`means` and `words` hold: for a database `database`, `connection`, `statement`, `statement-file`,
`print` and `separator`; for a request `address`, `method`, `header`, `body`, `json`, `form`,
`upload`, `user-agent`, `referer`, `cookie`, `account`, `answer-file` and `answer-folder`.

`tools/registry.py` refuses one that is not as it must be. It and PiGit read the same examples,
[`contracts/v1/catchers.json`](../contracts/v1/catchers.json).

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
