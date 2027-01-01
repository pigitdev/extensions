//! PostgreSQL as a database that a run goes on: how one statement is done, and what its
//! words say of it.

use pigit_driver::text::{byte_of, filled, first_word, place, words};
use pigit_driver::wire::{self, Cell, Connection, Contents, Holds, Statement};
use pigit_driver::{Cancel, Database, Error, Means, Result, Rows, Said, run};

use crate::contents;
use crate::server::{Came, Column, Server};

impl Database for Server {
    fn open(to: &Connection) -> Result<Self> {
        Self::open(to)
    }

    fn cancel(&self) -> Cancel {
        let cancel = self.cancel();
        Box::new(move || cancel.cancel())
    }

    fn test(&mut self) -> Result<String> {
        self.ask("SELECT 1")?;
        Ok(format!("PostgreSQL {}", self.version()))
    }

    fn contents(&mut self) -> Result<Contents> {
        contents::read(self)
    }

    fn begin(&mut self, reads: bool) -> Result<()> {
        let sql = if reads { "BEGIN READ ONLY" } else { "BEGIN" };
        self.ask(sql).map(drop)
    }

    fn commit(&mut self) -> Result<()> {
        self.ask("COMMIT").map(drop)
    }

    fn is_idle(&mut self) -> bool {
        Self::is_idle(self)
    }

    fn one(&mut self, statement: &Statement, rows: &mut Rows<'_>) -> Result<Option<u64>> {
        let named = |number| format!("${number}");
        let (sql, values) = filled(&statement.sql, &statement.blanks, named);
        let done = self.gives(&sql, &values, rows);
        done.map_err(|error| match error {
            Error::Said(said) => Error::Said(Said {
                at: said.at.map(|letter| {
                    let at = byte_of(&sql, letter);
                    place(&statement.sql, &statement.blanks, named, at)
                }),
                ..said
            }),
            lost => lost,
        })
    }

    fn means(said: &Said) -> Means {
        match said.code.as_str() {
            // "this may not be done in a transaction that only reads"
            "25006" => Means::Writes,
            "57014" => Means::Stopped,
            _ => Means::Another,
        }
    }

    /// What reads by its first word can still write, which the server says.
    fn writes(sql: &str) -> bool {
        const READS: [&str; 14] = [
            "SELECT", "WITH", "TABLE", "VALUES", "SHOW", "EXPLAIN", "SET", "RESET", "DECLARE",
            "FETCH", "MOVE", "CLOSE", "DISCARD", "EXECUTE",
        ];
        let word = first_word(sql);
        // one that begins with a parenthesis is a select
        !word.is_empty() && !READS.contains(&word.as_str()) && !Self::is_of_a_transaction(sql)
    }

    fn is_of_a_transaction(sql: &str) -> bool {
        const WORDS: [&str; 9] = [
            "BEGIN",
            "START",
            "COMMIT",
            "END",
            "ROLLBACK",
            "ABORT",
            "SAVEPOINT",
            "RELEASE",
            "PREPARE",
        ];
        WORDS.contains(&first_word(sql).as_str())
    }

    fn stands_alone(sql: &str) -> bool {
        let words: Vec<String> = words(sql).take(6).collect();
        let is = |at: usize, of: &[&str]| {
            words
                .get(at)
                .is_some_and(|word| of.contains(&word.as_str()))
        };
        is(0, &["VACUUM", "REINDEX", "CLUSTER", "CALL"])
            || is(1, &["DATABASE", "TABLESPACE", "SYSTEM", "SUBSCRIPTION"])
            || words.iter().any(|word| word == "CONCURRENTLY")
    }
}

impl Server {
    /// Has the server do `sql` with `values` in its blanks.
    fn gives(&mut self, sql: &str, values: &[&str], rows: &mut Rows<'_>) -> Result<Option<u64>> {
        let mut columns = self.prepare(sql)?;
        if self.name_types(columns.as_deref().unwrap_or_default())? {
            // what was prepared is let go as the server is asked something else
            columns = self.prepare(sql)?;
        }
        self.bind(values)?;
        let Some(columns) = columns else {
            self.execute(0)?;
            let changed = loop {
                if let Came::Done(changed) = self.next()? {
                    break changed;
                }
            };
            self.sync()?;
            return Ok(changed);
        };
        rows.gives(columns.iter().map(|column| self.column(column)).collect());
        let kinds: Vec<u32> = columns.iter().map(|column| column.of).collect();
        let (mut wants, mut changed) = (true, None);
        while wants {
            let next = rows.wants().min(run::BATCH);
            self.execute(i32::try_from(next).unwrap_or(i32::MAX))?;
            loop {
                match self.next()? {
                    Came::Row(row) => {
                        let cells = row.into_iter().zip(&kinds);
                        wants &= rows.take(cells.map(|(cell, of)| read(cell, *of)).collect());
                    }
                    Came::More => break,
                    Came::Done(rows) => {
                        changed = rows;
                        wants = false;
                        break;
                    }
                }
            }
            rows.send();
        }
        self.sync()?;
        Ok(changed)
    }

    fn column(&self, column: &Column) -> wire::Column {
        let known = name_of(column.of).map(str::to_owned);
        wire::Column {
            name: column.name.clone(),
            declared: known.or_else(|| self.types.get(&column.of).cloned()),
            holds: holds(column.of),
        }
    }

    /// Asks for the names of the types of `columns` this driver does not know:
    /// whether there were any.
    fn name_types(&mut self, columns: &[Column]) -> Result<bool> {
        let is_new = |of: &u32| name_of(*of).is_none() && !self.types.contains_key(of);
        let new: Vec<String> = columns
            .iter()
            .map(|column| column.of)
            .filter(is_new)
            .map(|of| of.to_string())
            .collect();
        if new.is_empty() {
            return Ok(false);
        }
        let sql = format!(
            "SELECT oid, upper(format_type(oid, NULL)) FROM pg_catalog.pg_type WHERE oid IN ({})",
            new.join(", ")
        );
        for row in self.ask(&sql)? {
            if let [Some(of), Some(name)] = &row[..]
                && let Ok(of) = of.parse()
            {
                self.types.insert(of, name.clone());
            }
        }
        Ok(true)
    }
}

const BOOL: u32 = 16;
const BYTEA: u32 = 17;

/// What a person calls the types most tables are made of. The server is asked for the
/// others.
fn name_of(of: u32) -> Option<&'static str> {
    Some(match of {
        BOOL => "BOOLEAN",
        BYTEA => "BYTEA",
        18 => "CHAR",
        19 => "NAME",
        20 => "BIGINT",
        21 => "SMALLINT",
        23 => "INTEGER",
        25 => "TEXT",
        26 => "OID",
        114 => "JSON",
        700 => "REAL",
        701 => "DOUBLE",
        1042 => "CHAR",
        1043 => "VARCHAR",
        1082 => "DATE",
        1083 => "TIME",
        1114 => "TIMESTAMP",
        1184 => "TIMESTAMPTZ",
        1186 => "INTERVAL",
        1700 => "NUMERIC",
        2950 => "UUID",
        3802 => "JSONB",
        _ => return None,
    })
}

fn holds(of: u32) -> Holds {
    match of {
        20 | 21 | 23 | 26 => Holds::Integer,
        700 | 701 | 1700 => Holds::Real,
        BYTEA => Holds::Bytes,
        _ => Holds::Text,
    }
}

/// The cell of what the server wrote of a value of the type `of`.
fn read(text: Option<String>, of: u32) -> Cell {
    let Some(text) = text else {
        return Cell::Null;
    };
    match holds(of) {
        Holds::Integer => run::integer(text),
        Holds::Real => Cell::Number(text),
        // `\x0102`: two letters for each
        Holds::Bytes => Cell::Bytes(text.len().saturating_sub(2) as u64 / 2),
        Holds::Text if of == BOOL => Cell::Text(if text == "t" { "true" } else { "false" }.into()),
        Holds::Text => run::text(text),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_statement_writes_by_its_first_word_or_is_run_alone() {
        for sql in [
            "insert into a values (1)",
            "CREATE TABLE a (b int)",
            "call p()",
        ] {
            assert!(Server::writes(sql), "{sql}");
        }
        for sql in [
            "select 1",
            "(select 1) union select 2",
            "with a as (select 1) table a",
            "begin",
        ] {
            assert!(!Server::writes(sql), "{sql}");
        }
        for sql in [
            "vacuum a",
            "create index concurrently i on a (b)",
            "drop database a",
        ] {
            assert!(Server::stands_alone(sql), "{sql}");
        }
        assert!(!Server::stands_alone("create table a (b int)"));
        assert!(Server::is_of_a_transaction("commit"));
    }

    #[test]
    fn a_value_is_what_its_type_says_it_is() {
        let read = |text: &str, of| read(Some(text.into()), of);
        assert_eq!(read("12", 23), Cell::Integer(12));
        assert_eq!(read("12.50", 1700), Cell::Number("12.50".into()));
        assert_eq!(read("NaN", 701), Cell::Number("NaN".into()));
        assert_eq!(read("t", BOOL), Cell::Text("true".into()));
        assert_eq!(read("\\x0102", BYTEA), Cell::Bytes(2));
        assert_eq!(super::read(None, 25), Cell::Null);
        let long = "é".repeat(64 * 1024);
        assert_eq!(read(&long, 25), Cell::Start("é".repeat(1000), 128 * 1024));
    }
}
