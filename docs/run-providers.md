# Run providers

A reviewed package describes project markers and task names. PiGit owns the
parsers and resolves tools on the user's machine. Reading a project starts no
program. The separate `run-detectors` grant never permits a package script or
an executable from a VSIX.

## Add a provider

1. Copy [Turbo](../runs/turbo.json) for JSON keys or [Mise](../runs/mise.json)
   for a TOML table. Use [Swift](../runs/swift.json) for fixed arguments.
   Save it in `runs/<tool>.json`, with publisher `pigit` and name
   `run-<tool>`. Keep identifiers stable and bump the package version when
   changing its behavior. Include the licence and describe every effect.
2. Use version 1 and 1 to 16 rules. An id starts with a lowercase ASCII letter
   followed by lowercase letters, digits or hyphens, up to 64 bytes total.
   A label and a plain sentence in `runs` explain the action. Include
   `project-code` in `effects` and add `writes`, `build`, `network` and
   `project-executable` when applicable.
3. Supply 1 to 8 plain filenames in `requires`. A marker matches the first
   readable alternative. For a key reader name its input in `file` and
   `requires` and the table or object in `path` (1 to 8 components).
   The project supplies up to 128 keys, sorted by name. A key is one argument.
   Use only letters, digits, underscores, colons, hyphens and periods. A key
   starting with a hyphen or period invalidates that result.
4. Give a lowercase program name and up to 16 arguments. A literal is a single
   word such as `{"literal":"run"}`. A key reader needs exactly one
   `{"key":true}`. A marker needs none. No shell, interpolation, path,
   environment change or download is part of this format.
5. Leave optional providers out of [the bundled order](../runs/release.json).
   Native readers are reserved for existing PiGit adapters. Their input
   groups and cardinalities are checked in both repositories.

## Verify and publish

Run these commands from the registry root with Python 3.12.

```sh
python3 tools/test_run_providers.py
python3 tools/registry.py runs dist
```

Staging uses local sources only. It produces `dist/runs/v1/index.json`,
content-addressed VSIX archives, a release lock and a deterministic zip of
bundled archives. Review the shared [contract examples](../contracts/v1/run-detectors.json)
against PiGit. Run the PiGit release check with this staging directory before
merging. Keep the compatible application reader ahead of public updates.
The registry workflow publishes the reviewed rows in the main index and
archives on the index branch. An older client can skip an unfamiliar row
and continue reading the rest.

A release pins both generated files in PiGit. A new optional provider needs
only this registry when the installed app already supports its reader.
A new reader or a change to the offline defaults requires a PiGit release.
