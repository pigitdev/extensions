//! What is in a database, read from DuckDB's own list of it; or, where there is none, the
//! files of the folder that can be asked as tables are.

use std::collections::BTreeMap;
use std::path::Path;

use pigit_driver::Result;
use pigit_driver::wire::{Contents, Field, Kind, Object, words};

use crate::file::File;

const OBJECTS: &str = "
SELECT schema_name, table_name, 'table', CAST(estimated_size AS VARCHAR) FROM duckdb_tables() WHERE NOT internal
UNION ALL SELECT schema_name, view_name, 'view', '' FROM duckdb_views() WHERE NOT internal
UNION ALL SELECT schema_name, sequence_name, 'sequence', '' FROM duckdb_sequences()
ORDER BY 1, 2";
const COLUMNS: &str = "
SELECT schema_name, table_name, column_name, data_type FROM duckdb_columns() WHERE NOT internal
ORDER BY schema_name, table_name, column_index";
/// A key's columns and those it points at come one of each in a row.
const KEYS: &str = "
SELECT schema_name, table_name, CAST(constraint_index AS VARCHAR), constraint_type,
  unnest(constraint_column_names),
  CASE WHEN constraint_type = 'FOREIGN KEY' THEN referenced_table ELSE '' END,
  CASE WHEN constraint_type = 'FOREIGN KEY' THEN unnest(referenced_column_names) ELSE '' END
FROM duckdb_constraints() WHERE constraint_type IN ('PRIMARY KEY', 'UNIQUE', 'FOREIGN KEY')
ORDER BY schema_name, table_name, constraint_type <> 'PRIMARY KEY', constraint_index";
const INDEXES: &str = "
SELECT schema_name, table_name, index_name, CAST(is_unique AS VARCHAR), expressions
FROM duckdb_indexes() ORDER BY 1, 2, 3";
const FUNCTIONS: &str = "
SELECT DISTINCT schema_name, function_name || '(' || array_to_string(parameters, ', ') || ')'
FROM duckdb_functions() WHERE NOT internal ORDER BY 1, 2";

pub fn read(file: &mut File) -> Result<Contents> {
    if file.path.is_none() {
        return Ok(beside(Path::new(".")));
    }
    let mut contents = Contents {
        looks_in: Some("main".into()),
        ..Contents::default()
    };
    // one that is made as something is written in it has nothing yet
    if file.is_missing() {
        return Ok(contents);
    }
    file.open(true)?;
    let mut all = BTreeMap::new();
    for row in file.ask(OBJECTS)? {
        if let Some([schema, name, kind, rows]) = words(row) {
            let kind = match kind.as_str() {
                "view" => Kind::View,
                "sequence" => Kind::Sequence,
                _ => Kind::Table,
            };
            let object = Object {
                rows: rows.parse().ok(),
                ..Object::named(name.clone(), kind)
            };
            all.insert((schema, name), object);
        }
    }
    for row in file.ask(COLUMNS)? {
        if let Some([schema, table, name, declared]) = words(row)
            && let Some(table) = all.get_mut(&(schema, table))
        {
            table.columns.push(Field { name, declared });
        }
    }
    for row in file.ask(KEYS)? {
        if let Some([schema, table, number, kind, column, to, other]) = words(row)
            && let Some(table) = all.get_mut(&(schema, table))
        {
            match kind.as_str() {
                "FOREIGN KEY" => table.refers(number, column, to, other),
                kind => table.keyed(number, kind == "PRIMARY KEY", column),
            }
        }
    }
    for table in all.values_mut() {
        // they have no names but a number
        for key in &mut table.keys {
            key.name = None;
        }
    }
    for row in file.ask(INDEXES)? {
        if let Some([schema, table, name, unique, columns]) = words(row)
            && let Some(table) = all.get_mut(&(schema, table))
        {
            // `[state, placed]`
            for column in columns.trim_matches(['[', ']']).split(", ") {
                let column = column.trim_matches(['\'', '"']).to_owned();
                table.indexed(name.clone(), unique == "true", column);
            }
        }
    }
    for ((schema, _), object) in all {
        contents.put(&schema, object);
    }
    for row in file.ask(FUNCTIONS)? {
        if let Some([schema, name]) = words(row) {
            contents.put(&schema, Object::named(name, Kind::Function));
        }
    }
    contents.sort();
    Ok(contents)
}

/// What the files are called that are asked by their names.
const ENDINGS: [&str; 7] = ["csv", "tsv", "parquet", "json", "jsonl", "ndjson", "csv.gz"];
/// Folders of tools, which no person keeps data in.
const TOOLS: [&str; 6] = ["node_modules", "target", "vendor", "venv", "dist", "build"];
/// How many folders deep they are looked for, and how many are listed.
const DEEP: usize = 6;
const MOST: usize = 500;

/// The files in `folder` that can be asked as tables are: `SELECT * FROM 'data/sales.csv'`.
fn beside(folder: &Path) -> Contents {
    let mut found = Vec::new();
    look(folder, "", DEEP, &mut found);
    found.sort();
    found.truncate(MOST);
    let mut contents = Contents {
        looks_in: Some("files".into()),
        ..Contents::default()
    };
    for name in found {
        contents.put("files", Object::named(name, Kind::Table));
    }
    contents
}

fn look(folder: &Path, within: &str, deep: usize, found: &mut Vec<String>) {
    let entries = std::fs::read_dir(folder).into_iter().flatten().flatten();
    for entry in entries {
        let name = entry.file_name().to_string_lossy().into_owned();
        // no link is followed
        let Ok(kind) = entry.file_type() else {
            continue;
        };
        let at = format!("{within}{name}");
        if kind.is_dir() {
            if deep > 0 && !name.starts_with('.') && !TOOLS.contains(&name.as_str()) {
                look(&entry.path(), &format!("{at}/"), deep - 1, found);
            }
        } else if kind.is_file() {
            let lower = name.to_ascii_lowercase();
            let is_one = |ending: &&str| {
                let rest = lower.strip_suffix(*ending);
                rest.is_some_and(|rest| rest.len() > 1 && rest.ends_with('.'))
            };
            // settings of tools are no data, and there are many
            let is_setting = lower.starts_with('.')
                || ["package.json", "package-lock.json", "tsconfig.json"].contains(&lower.as_str());
            if !is_setting && ENDINGS.iter().any(is_one) {
                found.push(at);
            }
        }
    }
}
