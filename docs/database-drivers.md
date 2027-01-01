# Database drivers

A driver is a program that speaks to one kind of database for PiGit. PiGit has SQLite
built in. Any other kind is a driver from this registry, which a person installs as they
do a language server.

PiGit starts the driver for one question, and it leaves once that is answered. So a
driver that fails ends one question and nothing else, and no password stays in it.

The format below is version 1. It is PiGit's own for now and can change: a driver says
which version it speaks (`format` in its entry), and PiGit installs none of another.

## The entry

```toml
id = "pigit.postgres-driver"
version = "0.1.0"
summary = "PostgreSQL databases: run SQL and look through schemas and tables."
uses = ["database-driver"]

[driver]
id = "postgres"
name = "PostgreSQL"
program = "driver/postgres-driver"
format = 1
```

| Key | What it is |
|---|---|
| `id` | The kind of database, which a connection is kept under. |
| `name` | The database as a person names it. |
| `program` | The driver, as a path inside the package. It is the one file PiGit makes runnable and starts. |
| `format` | The version of the format it speaks. |
| `port` | Where its servers answer, which the form has until a person says another. |
| `schemes` | How a whole address of one begins: `["mysql", "mariadb"]` for `mysql://` and `mariadb://`. |
| `tls` | What an option of such an address says of the line: `"ssl-mode=required" = "encrypt"`, in small letters, one of `off`, `encrypt` and `verify`. |
| `dialect` | How its SQL is written, below. |
| `opens` | `file` for a database that is a file and no server. Its connection has no address and nobody signs in: `database` is the path, from the folder the driver is started in. |
| `without-file` | What is asked where no file is said, in the words of the form: `the project's CSV and Parquet files`. `database` is empty then. Without this key there has to be a file. |
| `icon` | Its picture, an SVG inside the package. A theme of file icons that names its files has the first word. |
| `file-type` | What its files end in to such a theme, where that is not the `id`. |

Those from `port` on are optional. **They are all that PiGit knows of the database.** It has no
list of databases and no name of one in its code, so another is added here alone: the kind is in
the form, its addresses are read, and its SQL is taken apart and written as the entry says.

### Its SQL

`[driver.dialect]` says what is another way than SQLite and PostgreSQL have it, a trait at a
time. PiGit takes a text apart by it, into statements and blanks, and writes the question for a
table's first rows.

| Key | What it is |
|---|---|
| `comments` | What begins a comment to the end of its line besides `--`: `["#"]`. |
| `backslashes` | `true` where a quote after `\` is a letter of the string and does not end it. |
| `names` | What a name stands between that has to be in quotes, the first and the last: two backticks, or `[]`. |
| `first-rows` | The question for a table's first rows: `SELECT TOP {rows} * FROM {table};`. |
| `delimiter` | The word of a line that says what ends a statement from there on, as `DELIMITER //` does. The line is never sent. |
| `batch` | The word that ends a batch on a line of its own, as `GO` does. It is never sent, and a batch that declares a variable, holds a block or makes a procedure is run whole. |

A trait that PiGit does not know is passed over.

An entry pins one package per platform, as one of a language server does.

Its id ends in `-driver`: the language of a database can have a pack here too, and the
pack of PostgreSQL's is `pigit.postgres`.

## What it is asked

One line of JSON on its standard input:

```json
{"format": 1,
 "connection": {"host": "db.example.com", "port": 5432, "database": "shop",
                "user": "reader", "password": "…", "tls": "verify", "read_only": true},
 "ask": "contents"}
```

- `tls` is `verify` (encrypted, to the server its certificate names), `encrypt`
  (encrypted, to whichever answers) or `off`.
- `read_only` is a promise: nothing is written, whatever else is asked. The database is
  to keep it, and not the words of the SQL.
- `password` is left out where none is kept. It is in no argument and in no variable of
  the environment, where other programs could read it. A driver writes it nowhere, and in
  no error.

`ask` is one of:

| `ask` | What is wanted |
|---|---|
| `"test"` | Whether the database can be reached. |
| `"contents"` | What is in it. |
| `{"run": {"statements": […], "most": 1000, "may_write": false}}` | Run SQL. |

A statement is `{"sql": "… city = :city", "blanks": [{"from": 9, "to": 14, "value": "Berlin"}]}`.
Its blanks are where a value goes, in bytes and in order. A driver binds each as a value;
it never writes one into the SQL as SQL.

`"stop"` on the next line, or the end of the input, asks it to end what it does.

## What it answers

Lines of JSON on its standard output. `told` can come many times; any other line is the
last.

| Line | What it says |
|---|---|
| `{"told": {"Gives": [0, [columns]]}}` | Statement 0 gives rows of these columns. |
| `{"told": {"Rows": [0, [rows]]}}` | The next of them. |
| `{"told": {"Done": [0, {"cut": null, "changed": 3, "took": {"secs": 0, "nanos": 1200}}]}}` | It is done. |
| `{"ended": "Done"}` | The run is over. |
| `{"ended": {"Writes": [1, 2]}}` | Those statements would change the database, and nobody said that they may. |
| `{"ended": {"Failed": {"statement": 1, "said": "…", "at": 12, "kept": []}}}` | It failed there, at that byte. What the statements in `kept` changed stays. |
| `{"ended": {"Stopped": {"kept": []}}}` | It was stopped. |
| `{"ended": {"Unknown": "…"}}` | Whether what it changed is there cannot be told. |
| `{"contents": {"schemas": […]}}` | What is in it. |
| `{"tested": "PostgreSQL 18.1"}` | It can be reached. |
| `{"failed": "…"}` | A test or the contents could not be had. |

A column is `{"name": "total", "declared": "NUMERIC", "holds": "Real"}`, where `holds` is
`Text`, `Integer`, `Real` or `Bytes`. A cell is `"Null"`, `{"Integer": 3}`,
`{"Number": "12.50"}`, `{"Text": "…"}`, `{"Start": ["the first letters", 90000]}` of a text
of that many bytes, or `{"Bytes": 12}`.

The contents may say `"looks_in": "shop"`: the schema a name without one is looked for in, which
PiGit then leaves out of the questions it writes.

`drivers/shared/src/wire.rs` has all of it.

## The rules of a run

- **What only reads is run at once; what would write asks first.** With `may_write` off a
  run with a statement that would write does nothing but say so. The database decides what
  writes where it can.
- **One run is one transaction.** Where a statement fails or the run is stopped, nothing
  of it stays, but for a text that has `BEGIN`, `COMMIT` or a statement the database runs in
  no transaction. That is run as it is written. A database that ends the transaction itself, as
  MySQL does at a `CREATE`, has kept what came before that, and `kept` says so.
- **At most `most` rows** of a statement are given, and about 64 MB. `cut` says why there
  are more: `Rows` or `Bytes`.
- **Values are as the database writes them.** A type the driver does not know is a text.

## One that is built here

`drivers/shared` is what every driver does the same: the lines it is asked in, TLS, and how a
run goes (`src/run.rs`), which asks first, keeps to one transaction and says what stayed. A
driver is that library's `Database` for one kind of server.

`drivers/<id>/` has the source, its `package.json`, `LICENSE`, `Cargo.lock` and `try.py`,
which speaks to the built driver as PiGit does, against a server it can write in.
`servers.toml` lists the versions of the server that is done with, and
`drivers/shared/servers.py drivers/<id> <program>` does it with Docker. A driver without a
server, as DuckDB's is, has no such list. `entry.toml` is the entry without its packages, until
there is a release to pin. A tag
`driver-<id>-<version>` starts `.github/workflows/drivers.yml`: it builds the driver on
each platform, tries it, packs it with the licences of all that is in it, and makes a
release. The entry pins those packages by their hashes.

## What review means

The review of an entry with `[driver]` is that of one with `[server]`. It is also of these:

- it keeps `read_only`, and `try.py` shows it;
- it writes the password nowhere;
- it reaches the server it is told of and no other.
