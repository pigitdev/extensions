//! What is in the databases a person may look in, read from the server's own list of them.
//! What MySQL calls a database is a schema here: one connection reaches all of them, and a
//! table of another is said with its name. Those of the server itself are left out.

use std::collections::BTreeMap;

use pigit_driver::Result;
use pigit_driver::wire::{Contents, Field, Index, Key, Kind, Object, Reference};

use crate::server::Server;

/// Each question is of these databases alone.
const OWN: &str = "NOT IN ('information_schema', 'mysql', 'performance_schema', 'sys')";

const TABLES: &str = "
SELECT TABLE_SCHEMA, TABLE_NAME, TABLE_TYPE, TABLE_ROWS
FROM information_schema.TABLES WHERE TABLE_SCHEMA";
const COLUMNS: &str = "
SELECT TABLE_SCHEMA, TABLE_NAME, COLUMN_NAME, COLUMN_TYPE
FROM information_schema.COLUMNS WHERE TABLE_SCHEMA";
/// A part of an index that is no column is an expression.
const INDEXES: &str = "
SELECT TABLE_SCHEMA, TABLE_NAME, INDEX_NAME, NON_UNIQUE, COALESCE(COLUMN_NAME, '(expression)')
FROM information_schema.STATISTICS WHERE TABLE_SCHEMA";
const REFERENCES: &str = "
SELECT TABLE_SCHEMA, TABLE_NAME, CONSTRAINT_NAME, COLUMN_NAME,
  IF(REFERENCED_TABLE_SCHEMA = TABLE_SCHEMA, REFERENCED_TABLE_NAME,
    CONCAT(REFERENCED_TABLE_SCHEMA, '.', REFERENCED_TABLE_NAME)),
  REFERENCED_COLUMN_NAME
FROM information_schema.KEY_COLUMN_USAGE
WHERE REFERENCED_TABLE_NAME IS NOT NULL AND TABLE_SCHEMA";
const ROUTINES: &str = "
SELECT r.ROUTINE_SCHEMA, CONCAT(r.ROUTINE_NAME, '(', COALESCE((
    SELECT GROUP_CONCAT(CONCAT(p.PARAMETER_NAME, ' ', p.DTD_IDENTIFIER)
      ORDER BY p.ORDINAL_POSITION SEPARATOR ', ')
    FROM information_schema.PARAMETERS p
    WHERE p.SPECIFIC_SCHEMA = r.ROUTINE_SCHEMA AND p.SPECIFIC_NAME = r.SPECIFIC_NAME
      AND p.ORDINAL_POSITION > 0), ''), ')')
FROM information_schema.ROUTINES r WHERE r.ROUTINE_SCHEMA";

type Row = Vec<Option<String>>;

/// The words of a row, where it has as many as are wanted.
fn words<const N: usize>(row: Row) -> Option<[String; N]> {
    let words: Option<Vec<String>> = row.into_iter().collect();
    words?.try_into().ok()
}

pub fn read(server: &mut Server) -> Result<Contents> {
    let looks_in = server.ask("SELECT DATABASE()")?;
    let looks_in = looks_in.into_iter().flatten().next().flatten();
    let mut own = |sql: &str, order: &str| server.ask(&format!("{sql} {OWN} ORDER BY {order}"));

    let mut tables = BTreeMap::new();
    for mut row in own(TABLES, "1, 2")? {
        // as the server takes it; a view has none
        let rows = row.pop().flatten().and_then(|rows| rows.parse().ok());
        let Some([schema, name, kind]) = words(row) else {
            continue;
        };
        let kind = match kind.as_str() {
            "VIEW" | "SYSTEM VIEW" => Kind::View,
            "SEQUENCE" => Kind::Sequence,
            _ => Kind::Table,
        };
        let object = Object {
            rows: rows.filter(|_| kind == Kind::Table),
            ..Object::named(name.clone(), kind)
        };
        tables.insert((schema, name), object);
    }
    for row in own(COLUMNS, "1, 2, ORDINAL_POSITION")? {
        if let Some([schema, table, name, declared]) = words(row)
            && let Some(table) = tables.get_mut(&(schema, table))
            && table.kind != Kind::Sequence
        {
            table.columns.push(Field { name, declared });
        }
    }
    for row in own(INDEXES, "1, 2, INDEX_NAME <> 'PRIMARY', 3, SEQ_IN_INDEX")? {
        if let Some([schema, table, name, repeats, column]) = words(row)
            && let Some(table) = tables.get_mut(&(schema, table))
        {
            // what may not repeat is a key to the server, by whichever way it was made
            if repeats == "0" {
                key(table, name, column);
            } else {
                index(table, name, column);
            }
        }
    }
    let mut last = None;
    for row in own(REFERENCES, "1, 2, 3, ORDINAL_POSITION")? {
        let Some([schema, name, constraint, column, to, other]) = words(row) else {
            continue;
        };
        let of = (schema, name);
        let Some(table) = tables.get_mut(&of) else {
            continue;
        };
        let this = Some((of, constraint));
        match table.references.last_mut() {
            Some(reference) if last == this => {
                reference.columns.push(column);
                reference.to.push(other);
            }
            _ => table.references.push(Reference {
                columns: vec![column],
                table: to,
                to: vec![other],
            }),
        }
        last = this;
    }
    let routines = own(ROUTINES, "1, 2")?;

    let mut contents = Contents {
        looks_in,
        ..Contents::default()
    };
    for ((schema, _), table) in tables {
        contents.put(&schema, table);
    }
    for row in routines {
        if let Some([schema, name]) = words(row) {
            contents.put(&schema, Object::named(name, Kind::Function));
        }
    }
    contents.sort();
    Ok(contents)
}

fn key(table: &mut Object, name: String, column: String) {
    match table.keys.last_mut() {
        Some(key) if key.name.as_ref() == Some(&name) => key.columns.push(column),
        _ => table.keys.push(Key {
            primary: name == "PRIMARY",
            name: Some(name),
            columns: vec![column],
        }),
    }
}

fn index(table: &mut Object, name: String, column: String) {
    match table.indexes.last_mut() {
        Some(index) if index.name == name => index.columns.push(column),
        _ => table.indexes.push(Index {
            name,
            unique: false,
            columns: vec![column],
        }),
    }
}
