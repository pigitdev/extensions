//! What is in a database, read from the server's own catalogue in two questions.
//! Schemas of the server itself are left out, and so are the functions an extension
//! brought.

use serde::Deserialize;
use serde::de::DeserializeOwned;

use crate::server::{Error, Server};
use crate::wire::{Contents, Field, Index, Key, Kind, Object, Reference, Schema};

const TABLES: &str = "
SELECT n.nspname, c.relname, c.relkind, c.reltuples::bigint,
  (SELECT json_agg(json_build_array(a.attname, format_type(a.atttypid, a.atttypmod)) ORDER BY a.attnum)
    FROM pg_catalog.pg_attribute a
    WHERE a.attrelid = c.oid AND a.attnum > 0 AND NOT a.attisdropped),
  (SELECT json_agg(json_build_object('name', k.conname, 'primary', k.contype = 'p', 'columns',
      (SELECT json_agg(a.attname ORDER BY of.at)
        FROM unnest(k.conkey) WITH ORDINALITY of(number, at)
        JOIN pg_catalog.pg_attribute a ON a.attrelid = k.conrelid AND a.attnum = of.number))
      ORDER BY k.contype = 'p' DESC, k.conname)
    FROM pg_catalog.pg_constraint k
    WHERE k.conrelid = c.oid AND k.contype IN ('p', 'u')),
  (SELECT json_agg(json_build_object(
      'table', CASE WHEN t.relnamespace = c.relnamespace THEN t.relname
        ELSE t.relnamespace::regnamespace || '.' || t.relname END,
      'columns', (SELECT json_agg(a.attname ORDER BY of.at)
        FROM unnest(k.conkey) WITH ORDINALITY of(number, at)
        JOIN pg_catalog.pg_attribute a ON a.attrelid = k.conrelid AND a.attnum = of.number),
      'to', (SELECT json_agg(a.attname ORDER BY of.at)
        FROM unnest(k.confkey) WITH ORDINALITY of(number, at)
        JOIN pg_catalog.pg_attribute a ON a.attrelid = k.confrelid AND a.attnum = of.number))
      ORDER BY k.conname)
    FROM pg_catalog.pg_constraint k
    JOIN pg_catalog.pg_class t ON t.oid = k.confrelid
    WHERE k.conrelid = c.oid AND k.contype = 'f'),
  (SELECT json_agg(json_build_object('name', x.relname, 'unique', i.indisunique, 'columns',
      (SELECT json_agg(pg_get_indexdef(i.indexrelid, number, true) ORDER BY number)
        FROM generate_series(1, i.indnatts) number))
      ORDER BY x.relname)
    FROM pg_catalog.pg_index i
    JOIN pg_catalog.pg_class x ON x.oid = i.indexrelid
    WHERE i.indrelid = c.oid AND NOT EXISTS (
      SELECT FROM pg_catalog.pg_constraint k
      WHERE k.conindid = i.indexrelid AND k.contype IN ('p', 'u')))
FROM pg_catalog.pg_class c
JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
WHERE c.relkind IN ('r', 'p', 'f', 'v', 'm', 'S') AND NOT c.relispartition
  AND n.nspname <> 'information_schema' AND n.nspname !~ '^pg_'
  AND has_schema_privilege(n.oid, 'USAGE')
ORDER BY n.nspname, c.relname";

const FUNCTIONS: &str = "
SELECT n.nspname, p.proname || '(' || pg_get_function_identity_arguments(p.oid) || ')'
FROM pg_catalog.pg_proc p
JOIN pg_catalog.pg_namespace n ON n.oid = p.pronamespace
WHERE n.nspname <> 'information_schema' AND n.nspname !~ '^pg_'
  AND has_schema_privilege(n.oid, 'USAGE')
  AND NOT EXISTS (SELECT FROM pg_catalog.pg_depend d
    WHERE d.classid = 'pg_catalog.pg_proc'::regclass AND d.objid = p.oid AND d.deptype = 'e')
ORDER BY 1, 2";

#[derive(Deserialize)]
struct ReadKey {
    name: String,
    primary: bool,
    columns: Vec<String>,
}

#[derive(Deserialize)]
struct ReadReference {
    table: String,
    columns: Vec<String>,
    to: Vec<String>,
}

#[derive(Deserialize)]
struct ReadIndex {
    name: String,
    unique: bool,
    columns: Vec<String>,
}

/// What the server put together as JSON; nothing where it had nothing to.
fn list<T: DeserializeOwned>(json: Option<String>) -> Vec<T> {
    json.and_then(|json| serde_json::from_str(&json).ok())
        .unwrap_or_default()
}

pub fn read(server: &mut Server) -> Result<Contents, Error> {
    let mut contents = Contents::default();
    // the two are of one moment
    server.ask("BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY")?;
    for row in server.ask(TABLES)? {
        let mut row = row.into_iter();
        let mut next = || row.next().flatten();
        let (Some(schema), Some(name), Some(kind)) = (next(), next(), next()) else {
            continue;
        };
        let kind = match kind.as_str() {
            "v" | "m" => Kind::View,
            "S" => Kind::Sequence,
            _ => Kind::Table,
        };
        // below nothing where the server never looked
        let rows = next().and_then(|rows| rows.parse().ok());
        let columns = list::<(String, String)>(next());
        let keys = list::<ReadKey>(next());
        let references = list::<ReadReference>(next());
        let indexes = list::<ReadIndex>(next());
        let is_table = kind == Kind::Table;
        put(
            &mut contents,
            schema,
            Object {
                name,
                kind,
                rows: rows.filter(|_| is_table),
                columns: columns
                    .into_iter()
                    .filter(|_| kind != Kind::Sequence)
                    .map(|(name, declared)| Field { name, declared })
                    .collect(),
                keys: keys
                    .into_iter()
                    .map(|key| Key {
                        name: Some(key.name),
                        primary: key.primary,
                        columns: key.columns,
                    })
                    .collect(),
                references: references
                    .into_iter()
                    .map(|one| Reference {
                        columns: one.columns,
                        table: one.table,
                        to: one.to,
                    })
                    .collect(),
                indexes: indexes
                    .into_iter()
                    .map(|index| Index {
                        name: index.name,
                        unique: index.unique,
                        columns: index.columns,
                    })
                    .collect(),
            },
        );
    }
    for row in server.ask(FUNCTIONS)? {
        if let [Some(schema), Some(name)] = &row[..] {
            let function = Object {
                name: name.clone(),
                kind: Kind::Function,
                rows: None,
                columns: Vec::new(),
                keys: Vec::new(),
                references: Vec::new(),
                indexes: Vec::new(),
            };
            put(&mut contents, schema.clone(), function);
        }
    }
    server.ask("COMMIT")?;
    contents.schemas.sort_by(|one, other| {
        // what a person makes without saying where is first
        (one.name != "public", &one.name).cmp(&(other.name != "public", &other.name))
    });
    for schema in &mut contents.schemas {
        schema.objects.sort_by_key(|object| object.kind);
    }
    Ok(contents)
}

fn put(contents: &mut Contents, schema: String, object: Object) {
    let place = contents.schemas.iter().position(|one| one.name == schema);
    match place.and_then(|at| contents.schemas.get_mut(at)) {
        Some(schema) => schema.objects.push(object),
        None => contents.schemas.push(Schema {
            name: schema,
            objects: vec![object],
        }),
    }
}
