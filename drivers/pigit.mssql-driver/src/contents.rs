//! What is in a database, read from the server's own catalogue. What the server brought
//! itself is left out.

use std::collections::BTreeMap;

use pigit_driver::Result;
use pigit_driver::wire::{Contents, Field, Kind, Object, words};

use crate::server::Server;

const OBJECTS: &str = "
SELECT s.name, o.name, RTRIM(o.type),
  (SELECT SUM(p.rows) FROM sys.partitions p WHERE p.object_id = o.object_id AND p.index_id IN (0, 1))
FROM sys.objects o JOIN sys.schemas s ON s.schema_id = o.schema_id
WHERE o.is_ms_shipped = 0 AND o.type IN ('U', 'V', 'P', 'PC', 'FN', 'IF', 'TF', 'FS', 'FT', 'SO')
ORDER BY 1, 2";
/// The type of a column, or of what a function is given, as a person writes it.
const DECLARED: &str = "TYPE_NAME(c.user_type_id) + CASE
    WHEN TYPE_NAME(c.user_type_id) IN ('varchar', 'char', 'varbinary', 'binary')
      THEN '(' + IIF(c.max_length = -1, 'max', CAST(c.max_length AS varchar(10))) + ')'
    WHEN TYPE_NAME(c.user_type_id) IN ('nvarchar', 'nchar')
      THEN '(' + IIF(c.max_length = -1, 'max', CAST(c.max_length / 2 AS varchar(10))) + ')'
    WHEN TYPE_NAME(c.user_type_id) IN ('decimal', 'numeric')
      THEN '(' + CAST(c.precision AS varchar(10)) + ',' + CAST(c.scale AS varchar(10)) + ')'
    WHEN TYPE_NAME(c.user_type_id) IN ('datetime2', 'datetimeoffset', 'time')
      THEN '(' + CAST(c.scale AS varchar(10)) + ')'
    ELSE '' END";
const INDEXES: &str = "
SELECT s.name, o.name, i.name, IIF(i.is_primary_key = 1, 'P', IIF(i.is_unique_constraint = 1, 'K',
    IIF(i.is_unique = 1, 'U', 'I'))), c.name
FROM sys.indexes i
JOIN sys.objects o ON o.object_id = i.object_id AND o.is_ms_shipped = 0
JOIN sys.schemas s ON s.schema_id = o.schema_id
JOIN sys.index_columns ic ON ic.object_id = i.object_id AND ic.index_id = i.index_id
JOIN sys.columns c ON c.object_id = i.object_id AND c.column_id = ic.column_id
WHERE i.name IS NOT NULL AND ic.is_included_column = 0
ORDER BY 1, 2, i.is_primary_key DESC, 3, ic.key_ordinal";
const REFERENCES: &str = "
SELECT s.name, o.name, f.name, c.name, IIF(r.schema_id = o.schema_id, '', SCHEMA_NAME(r.schema_id) + '.') + r.name,
  rc.name
FROM sys.foreign_keys f
JOIN sys.objects o ON o.object_id = f.parent_object_id
JOIN sys.schemas s ON s.schema_id = o.schema_id
JOIN sys.objects r ON r.object_id = f.referenced_object_id
JOIN sys.foreign_key_columns k ON k.constraint_object_id = f.object_id
JOIN sys.columns c ON c.object_id = k.parent_object_id AND c.column_id = k.parent_column_id
JOIN sys.columns rc ON rc.object_id = k.referenced_object_id AND rc.column_id = k.referenced_column_id
ORDER BY 1, 2, 3, k.constraint_column_id";

/// A question of each `c` of `of`, a catalogue of what has a type.
fn typed(of: &str, and: &str) -> String {
    format!(
        "SELECT s.name, o.name, c.name, {DECLARED}
FROM sys.{of} c
JOIN sys.objects o ON o.object_id = c.object_id AND o.is_ms_shipped = 0
JOIN sys.schemas s ON s.schema_id = o.schema_id
WHERE {and} ORDER BY 1, 2, c.{}_id",
        of.trim_end_matches('s')
    )
}

pub fn read(server: &mut Server) -> Result<Contents> {
    let looks_in = server.ask("SELECT SCHEMA_NAME()")?;
    let looks_in = looks_in.into_iter().flatten().next().flatten();
    let mut all = BTreeMap::new();
    for mut row in server.ask(OBJECTS)? {
        let rows = row.pop().flatten().and_then(|rows| rows.parse().ok());
        let Some([schema, name, kind]) = words(row) else {
            continue;
        };
        let kind = match kind.as_str() {
            "U" => Kind::Table,
            "V" => Kind::View,
            "SO" => Kind::Sequence,
            _ => Kind::Function,
        };
        let object = Object {
            rows: rows.filter(|_| kind == Kind::Table),
            ..Object::named(name.clone(), kind)
        };
        all.insert((schema, name), object);
    }
    for row in server.ask(&typed("columns", "o.type IN ('U', 'V')"))? {
        if let Some([schema, table, name, declared]) = words(row)
            && let Some(table) = all.get_mut(&(schema, table))
        {
            table.columns.push(Field { name, declared });
        }
    }
    // what a function gives back is the one of them without a name
    let mut given: BTreeMap<_, Vec<String>> = BTreeMap::new();
    for row in server.ask(&typed("parameters", "c.parameter_id > 0"))? {
        if let Some([schema, function, name, declared]) = words(row) {
            let of = given.entry((schema, function)).or_default();
            of.push(format!("{name} {declared}"));
        }
    }
    for row in server.ask(INDEXES)? {
        if let Some([schema, table, name, kind, column]) = words(row)
            && let Some(table) = all.get_mut(&(schema, table))
        {
            match kind.as_str() {
                "P" | "K" => table.keyed(name, kind == "P", column),
                kind => table.indexed(name, kind == "U", column),
            }
        }
    }
    for row in server.ask(REFERENCES)? {
        if let Some([schema, table, name, column, to, other]) = words(row)
            && let Some(table) = all.get_mut(&(schema, table))
        {
            table.refers(name, column, to, other);
        }
    }
    let mut contents = Contents {
        looks_in,
        ..Contents::default()
    };
    for (of, mut object) in all {
        if object.kind == Kind::Function {
            let given = given.remove(&of).unwrap_or_default();
            object.name = format!("{}({})", object.name, given.join(", "));
        }
        contents.put(&of.0, object);
    }
    contents.sort();
    Ok(contents)
}
