//! DuckDB as a database that a run goes on: how one statement is done, and what its words
//! say of it.

use duckdb::arrow::util::display::ArrayFormatter;
use pigit_driver::text::{bare, filled, first_word, place, words};
use pigit_driver::wire::{Connection, Contents, Statement};
use pigit_driver::{Cancel, Database, Error, Means, Result, Rows, Said};

use crate::file::{File, said};
use crate::{cells, contents};

impl Database for File {
    /// A file beside the database is written by a statement that leaves the database as it
    /// is, which no transaction knows of.
    const REFUSES: bool = true;

    fn open(to: &Connection) -> Result<Self> {
        Ok(Self::of(to))
    }

    fn cancel(&self) -> Cancel {
        Box::new(self.cancel())
    }

    fn test(&mut self) -> Result<String> {
        self.open(true)?;
        let version = self.ask("SELECT version()")?;
        let version = version.into_iter().flatten().next().flatten();
        let version = version.unwrap_or_default();
        Ok(format!("DuckDB {}", version.trim_start_matches('v')))
    }

    fn contents(&mut self) -> Result<Contents> {
        contents::read(self)
    }

    fn begin(&mut self, reads: bool) -> Result<()> {
        self.open(reads)?;
        let sql = if reads {
            "BEGIN TRANSACTION READ ONLY"
        } else {
            "BEGIN TRANSACTION"
        };
        self.ask(sql)?;
        self.is_in_one = true;
        Ok(())
    }

    fn commit(&mut self) -> Result<()> {
        self.ask("COMMIT")?;
        self.is_in_one = false;
        Ok(())
    }

    fn is_idle(&mut self) -> bool {
        !self.is_in_one
    }

    fn one(&mut self, statement: &Statement, rows: &mut Rows<'_>) -> Result<Option<u64>> {
        // a text that says its own transactions begins none before it
        self.open(false)?;
        let named = |number| format!("${number}");
        let (sql, values) = filled(&statement.sql, &statement.blanks, named);
        let done = self.gives(&sql, &values, rows);
        if done.is_ok() && Self::is_of_a_transaction(&sql) {
            self.is_in_one = ["BEGIN", "START"].contains(&first_word(&sql).as_str());
        }
        done.map_err(|error| match error {
            Error::Said(said) => Error::Said(Said {
                at: said
                    .at
                    .map(|at| place(&statement.sql, &statement.blanks, named, at)),
                ..said
            }),
            lost => lost,
        })
    }

    fn means(said: &Said) -> Means {
        if said.code == "INTERRUPT Error" {
            Means::Stopped
        } else if said.words.contains("read-only") {
            Means::Writes
        } else {
            Means::Another
        }
    }

    fn writes(sql: &str) -> bool {
        const READS: [&str; 17] = [
            "SELECT",
            "FROM",
            "WITH",
            "TABLE",
            "VALUES",
            "SHOW",
            "DESCRIBE",
            "DESC",
            "SUMMARIZE",
            "EXPLAIN",
            "PRAGMA",
            "SET",
            "RESET",
            "USE",
            "PIVOT",
            "UNPIVOT",
            "LOAD",
        ];
        let word = words(&bare(sql)).next().unwrap_or_default();
        // one that begins with a parenthesis is a select
        !sql.starts_with('(')
            && !word.is_empty()
            && !READS.contains(&word.as_str())
            && !Self::is_of_a_transaction(sql)
    }

    fn is_of_a_transaction(sql: &str) -> bool {
        ["BEGIN", "START", "COMMIT", "END", "ROLLBACK", "ABORT"].contains(&first_word(sql).as_str())
    }

    fn stands_alone(sql: &str) -> bool {
        ["CHECKPOINT", "FORCE", "VACUUM", "INSTALL"].contains(&first_word(sql).as_str())
    }
}

impl File {
    /// Has it do `sql` with `values` in its blanks.
    fn gives(&self, sql: &str, values: &[&str], rows: &mut Rows<'_>) -> Result<Option<u64>> {
        let wrong = |error: duckdb::Error| said(&error, sql);
        let mut statement = self.now()?.prepare(sql).map_err(wrong)?;
        let values = duckdb::params_from_iter(values.iter());
        // what changes something gives how many it changed as its one row
        let changes = ["INSERT", "UPDATE", "DELETE", "MERGE", "COPY"];
        if changes.contains(&first_word(sql).as_str()) && !has_returning(sql) {
            let changed = statement.execute(values).map_err(wrong)?;
            return Ok(u64::try_from(changed).ok());
        }
        let batches = statement.stream_arrow(values).map_err(wrong)?;
        let schema = batches.get_schema();
        if !schema.fields().is_empty() && !gives_nothing(sql) {
            let columns = schema.fields().iter().map(|field| cells::column(field));
            rows.gives(columns.collect());
        } else {
            for batch in batches {
                batch.map_err(wrong)?;
            }
            return Ok(None);
        }
        let options = cells::options();
        for batch in batches {
            let batch = batch.map_err(wrong)?;
            let written = batch.columns().iter().map(|array| {
                let written = ArrayFormatter::try_new(array.as_ref(), &options);
                written.map(|written| (array.as_ref(), written))
            });
            let written: std::result::Result<Vec<_>, _> = written.collect();
            let written = written.map_err(|error| Error::Lost(error.to_string()))?;
            for row in 0..batch.num_rows() {
                let cells = written
                    .iter()
                    .map(|(array, written)| cells::read(*array, written, row));
                if !rows.take(cells.collect()) {
                    return Ok(None);
                }
            }
        }
        Ok(None)
    }
}

fn has_returning(sql: &str) -> bool {
    words(&bare(sql)).any(|word| word == "RETURNING")
}

/// Whether `sql` is one whose answer is empty, with a column for how many were changed.
fn gives_nothing(sql: &str) -> bool {
    !matches!(
        words(&bare(sql)).next().as_deref(),
        Some(
            "SELECT"
                | "FROM"
                | "WITH"
                | "TABLE"
                | "VALUES"
                | "SHOW"
                | "DESCRIBE"
                | "DESC"
                | "SUMMARIZE"
                | "EXPLAIN"
                | "PRAGMA"
                | "PIVOT"
                | "UNPIVOT"
                | "CALL"
                | "INSERT"
                | "UPDATE"
                | "DELETE"
                | "MERGE"
        ) | None
    )
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_statement_writes_by_its_first_word() {
        for sql in [
            "insert into a values (1)",
            "copy a to 'a.csv'",
            "attach 'b.duckdb'",
            "install httpfs",
            "call p()",
        ] {
            assert!(File::writes(sql), "{sql}");
        }
        for sql in [
            "select 1",
            "from 'sales.csv'",
            "(select 1)",
            "summarize a",
            "begin",
        ] {
            assert!(!File::writes(sql), "{sql}");
        }
    }
}
