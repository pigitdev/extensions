# Adapters

PiGit lists what a project runs: the services of its Compose file, and what it has in a cluster. It
runs the person's own `docker`, `podman` and `kubectl` for that, and reads what they print. An adapter
tells it how to read something that others make and change: an engine, a kind of object that an
operator adds to a cluster, or what an image holds. It is data: a field that moved is a change of a
file here and no release of PiGit.

An adapter changes what is asked and where an answer is read. What is started, applied or removed, what
may be, and what is a secret are in PiGit's code, and no adapter reaches them.

## Where one lives

- **In the entry of an extension**, as `[[adapters]]`, with `adapters` in `uses`: that of an
  operator, or of an image's maker.
- **In [`adapters/`](../adapters)**, a file for each. All of them are one extension,
  `pigit.adapters`, whose name and version are in `extension.toml`.

PiGit ships a copy of these, so they work with nothing installed. An installed one takes the place of
PiGit's own about the same thing, and one of another extension that of `pigit.adapters`.

A change of `[[adapters]]` alone needs no new version of an entry: PiGit takes them from the index when
it reads that again, and fetches no package. A change in `adapters/` counts up the version in
`extension.toml`, so that the page of extensions says there is an update.

## What one says

Each has an `id`, a plain name, and a `kind`: `engine`, `resource` or `image`.

### An engine

```toml
[[adapters]]
kind = "engine"
id = "podman"
name = "Podman"
program = "podman"
known-by = ["Podman"]
like = "docker"

[adapters.asks]
stats = ["stats", "--no-stream", "--format", "json"]

[adapters.says]
health = ["/State/Health/Status", "/State/Healthcheck/Status"]

[adapters.stands]
stopped = "ended"

[adapters.happens]
died = "ends"
```

| Field | What it is |
|---|---|
| `program` | The program that asks it, a name on the `PATH`. |
| `known-by` | Words in the names of its parts. A `docker` that asks Podman is read as Podman by them. |
| `like` | The engine it is as, but for what is said here. One without it says all of `compose`, `asks` and the places of `server`, `id`, `labels` and `status`. |
| `compose` | The words Compose begins with. It names no file and no folder. |
| `asks` | The words of `version`, `list`, `inspect`, `events`, `stats` and `images`. Each begins with a word that only reads: `version`, `info`, `ps`, `inspect`, `events`, `stats`, or `ls`, `list`, `inspect` and `stats` after `container` or `image`. |
| `says` | The places in its answers where each thing is, as `/State/Status`: 1 to 8, of which the first that has something counts. So one adapter reads the version before and the one after. |
| `stands` | What its words for a state are: `runs`, `restarts`, `paused`, `ended` or `stopped`. |
| `happens`, `quiet` | What its words for an event are: `starts`, `ends`, `starves`, `pauses`, `goes-on`, `well` or `unwell`; and how the words begin that change nothing. |

What `says` may hold is in `FACTS` of [`tools/adapters.py`](../tools/adapters.py), and
[`adapters/docker.toml`](../adapters/docker.toml) has all of it.

### A kind of object

```toml
[[adapters]]
kind = "resource"
id = "certificate"
object = "Certificate"
group = "cert-manager.io"
plural = "certificates"
title = "Certificates"
conditions = ["Ready"]
shows = ["/spec/dnsNames/0"]
```

| Field | What it is |
|---|---|
| `object`, `group`, `plural` | The kind as the cluster writes it, its group, and what `kubectl` lists them by. A kind of Kubernetes itself is refused, a Secret among them. |
| `title` | What stands over them in the list. |
| `phase`, `well`, `coming`, `wrong` | Where it says in a word how it stands, and which words say what. |
| `counts` | The places of how many are `ready` and `wanted`, and of how many are `new`. |
| `conditions` | The conditions that say it is well, of which the first that is there counts. |
| `shows` | At most four places of what is shown of one that is well. |
| `pods` | The label that has its name on each of its pods, or the place where it says which labels they have. One with it has its output in Logs. |

Every place is in `/spec` or `/status`.

### An image

```toml
[[adapters]]
kind = "image"
id = "postgres"
name = "PostgreSQL"
images = ["postgres", "pgvector/pgvector", "postgis/postgis"]
port = 5432

[adapters.connects]
driver = "postgres"
user = ["POSTGRES_USER"]
user-else = "postgres"
password = ["POSTGRES_PASSWORD"]
database = ["POSTGRES_DB", "POSTGRES_USER"]
```

| Field | What it is |
|---|---|
| `images` | The names it is about, without a registry and a version. |
| `port`, `pages` | The port it answers on, and those a browser shows something on. |
| `connects` | For a database: the driver that connects to it, and the variables that say the user, the password and the database, of which the first that is set counts. `user-else` and `database-else` are what is so where none is. |

A change of a file counts up `revision` in `extension.toml`. `tools/published.py` refuses a change
without it.

`tools/registry.py` refuses one that is not as it must be. It and PiGit read the same examples,
[`contracts/v1/adapters.json`](../contracts/v1/adapters.json).

## What PiGit has without an extension

A release of PiGit brings these by itself, from `adapters/v1/bundle.json`, which is built from the
files here: PiGit edits none of them ([catchers.md](catchers.md#what-pigit-has-without-an-extension)).

## What a review looks for

- **It was tried with the real thing.** An engine's places are from what its program printed of a
  container that runs, one that ended and one that is not healthy; a kind's conditions from one that is
  well and one that is not. The words for a state are seldom all in a manual.
- **A place that moved is added before the old one**, and the old one stays: both versions are in use.
- **`shows` holds nothing private.** What is in `/spec` can be a password in some operators' kinds.
- **`program` is the engine's own.** PiGit runs it, with the words of `asks`.
- **No thing is told of by two extensions.** The check refuses that.
