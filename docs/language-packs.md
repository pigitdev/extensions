# Language packs

The registry owns pack sources, upstream provenance, reproducible VSIX
builds, grants and the published listing. PiGit owns the schema, runtime,
installation policy and release selection. Keep these repositories
independently buildable. A checkout of the other repository is useful
for a local comparison and is never an implicit input.

## Existing channel

At `aa32bd9`, `extensions/*.toml` holds four theme entries and two server
entries. `tools/registry.py` reads only those files. The workflow checks
them and publishes `index.json` and `icons/` from the same artifact on
the `index` branch. Existing clients reject a different top-level format.
Preserve the [legacy contract](../README.md) and test its output byte for
byte. New language-only uses must never reach it.

## Proposed layout on main

```text
contracts/v1/
  SOURCE                         PiGit revision and file digests
  manifest.schema.json           validated subset of package.json
  entry.schema.json              reviewed TOML after decoding
  index.schema.json              language channel
  examples/                      contract fixtures, never published
packages/<publisher>.<name>/
  upstream.lock                  source pins, licence and toolchain versions
  extension/
    package.json
    language-configuration.json
    queries/
  fixtures/                      source, expected captures and reports
  LICENSES/                      files included in the built package
languages/<publisher>.<name>.toml reviewed uses, tool plans and archive pins
tools/                           schema checks, packaging and index builder
.github/workflows/registry.yml   validate, stage and publish
```

`pigit.sql` owns the base grammar. `pigit.postgresql` can extend it for
PostgreSQL and PL/pgSQL. `pigit.pgtap` attaches a test query and pg_prove
profile. `pigit.dbt` owns templated SQL and dbt-specific runner data. A
Go pack and its test package prove named selection. Keep language,
framework and server lifetimes independent. Use the same split when
moving the rest of PiGit's built-ins.

PiGit's authority is `docs/language-extensions/v1/` in
[mambisi/pigit](https://github.com/mambisi/pigit). Import a reviewed
snapshot at a specific revision. Record the source tree and hashes.
An update first changes PiGit's reader and fixtures, then this snapshot.
Keep consumer tests for both old and new channels. Never make a release
build depend on the mutable tip of a different repository.

## Source to catalogue

1. Record the exact upstream URL and revision, archive digest, grammar
   symbol, scanner, query sources, modifications, build tools and licence
   evidence. Require redistributable bytes and notices for every component.
   No installation, postinstall, activation or arbitrary build hook.
2. Build grammar modules in an isolated job with a pinned compiler and
   no publishing rights. Inspect the Tree-sitter exports, ABI and
   allowed parser imports. Run the consumer's query fixtures for all
   node names and captures. A generic WIT component is a different
   module kind and has no grant here.
3. Package an allowlist in sorted order with fixed timestamps and modes.
   Keep tests, source archives and credentials out. Include notices.
   Compare two builds and fail if bytes differ. Verify every platform's
   files, limits, licence, use set and identity. Never run a server,
   test, database or formatter to inspect a package.
4. Publish a reviewed immutable asset separately. Review its exact size,
   SHA-256 and HTTPS URL in a `languages/` row. Use `package.any` only
   for portable assets. A packaged native server requires target pins.
   An existing `[server]` carrier can supply the program without copying
   it into the portable language pack. A package cannot grant itself
   a command through its manifest.
5. Write `languages/v1/index.json` under the same staged directory as the
   legacy listing. Its `format` is 1 and `extensions` is the sorted list
   of decoded language entries. Include only complete reviewed rows.
   Reject duplicate IDs across channels. Add the new directory to the
   publish job's explicit staged paths. Publish a single successful
   artifact for the checked main commit. A failed or older job must
   leave the last good listing in place.
6. Pin selected archives and reviewed rows under `assets/languages/` in
   PiGit with a separate review. Test clean offline install, upgrade
   and downgrade. Withdrawing a row prevents new installs. Ship a new
   lock or explicit revocation to replace an offline release.

## Checks in order

Run `python3 tools/test_registry.py` and `python3 tools/registry.py check`
first. Keep unit fixtures local. Run `python3 tools/registry.py build dist`
for the full networked check. The build needs no permission to publish.
Check generated language JSON against PiGit's Rust reader. Keep extensions
of the schema behind explicit compatible versions.

Cover unknown keys, unsupported targets, changed bytes, duplicate archive
members, paths outside the package, empty grants, executable roles, invalid
query references, mismatched marker or language IDs, missing dependencies,
cycles, settings that hide effects, and differences between platform
copies. Never weaken the legacy tests to accept a new shape.

The first registry PR can prepare pack sources, checker and staged output
before any public language entry exists. No dummy pin or unreachable URL
belongs in the published index.
