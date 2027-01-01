//! SQL Server as a database that a run goes on: how one statement is done, and what its
//! words say of it.
//!
//! SQL Server has no transaction that only reads, so here it is the words of a statement
//! that say whether it writes. They can: a function writes nothing, and what does is a
//! word of the language that no plain name can be. What only reads is never kept either,
//! as its transaction is not ended.

use pigit_driver::text::{bare, filled, first_word, line_at, place, word_at, words};
use pigit_driver::wire::{Connection, Contents, Statement};
use pigit_driver::{Cancel, Database, Error, Means, Result, Rows, Said};

use crate::server::{STOPPED, Server};
use crate::{cells, contents};

impl Database for Server {
    const REFUSES: bool = true;

    fn open(to: &Connection) -> Result<Self> {
        Self::open(to)
    }

    fn cancel(&self) -> Cancel {
        Box::new(self.cancel())
    }

    fn test(&mut self) -> Result<String> {
        let asked = "SELECT CAST(SERVERPROPERTY('ProductVersion') AS nvarchar(60)), @@VERSION";
        let row = self.ask(asked)?.into_iter().next().unwrap_or_default();
        let mut words = row.into_iter().map(Option::unwrap_or_default);
        let (version, name) = (words.next(), words.next());
        Ok(named(
            &name.unwrap_or_default(),
            &version.unwrap_or_default(),
        ))
    }

    fn contents(&mut self) -> Result<Contents> {
        contents::read(self)
    }

    fn begin(&mut self, _reads: bool) -> Result<()> {
        // a statement that fails ends the whole of it, as it does in the other databases
        self.ask("SET XACT_ABORT ON; BEGIN TRANSACTION").map(drop)
    }

    fn commit(&mut self) -> Result<()> {
        self.ask("COMMIT TRANSACTION").map(drop)
    }

    fn is_idle(&mut self) -> bool {
        let open = self.ask("SELECT @@TRANCOUNT");
        let open = open.ok().and_then(|rows| rows.into_iter().flatten().next());
        open.flatten().is_some_and(|open| open == "0")
    }

    fn one(&mut self, statement: &Statement, rows: &mut Rows<'_>) -> Result<Option<u64>> {
        let named = |number| format!("@p{number}");
        let (sql, values) = filled(&statement.sql, &statement.blanks, named);
        let done = self.gives(&sql, &values, rows);
        done.map_err(|error| match error {
            Error::Said(said) => Error::Said(Said {
                at: said.at.map(|line| {
                    let at = found(&sql, line, &said.words);
                    place(&statement.sql, &statement.blanks, named, at)
                }),
                ..said
            }),
            lost => lost,
        })
    }

    fn means(said: &Said) -> Means {
        match said.code.as_str() {
            STOPPED => Means::Stopped,
            _ => Means::Another,
        }
    }

    fn writes(sql: &str) -> bool {
        // any other begins a procedure's name, or changes something
        const READS: [&str; 11] = [
            "SELECT", "WITH", "DECLARE", "SET", "PRINT", "USE", "IF", "WHILE", "BEGIN", "RETURN",
            "WAITFOR",
        ];
        const WRITES: [&str; 31] = [
            "INSERT",
            "UPDATE",
            "DELETE",
            "MERGE",
            "INTO",
            "CREATE",
            "ALTER",
            "DROP",
            "TRUNCATE",
            "EXEC",
            "EXECUTE",
            "GRANT",
            "REVOKE",
            "DENY",
            "BACKUP",
            "RESTORE",
            "BULK",
            "RECONFIGURE",
            "KILL",
            "SHUTDOWN",
            "DBCC",
            "CHECKPOINT",
            "WRITETEXT",
            "UPDATETEXT",
            "OPENROWSET",
            "OPENQUERY",
            "OPENDATASOURCE",
            "TRIGGER",
            "RECEIVE",
            "COMMIT",
            "ROLLBACK",
        ];
        let words: Vec<String> = words(&bare(sql)).collect();
        let Some(first) = words.first() else {
            return false;
        };
        if Self::is_of_a_transaction(sql) {
            return false;
        }
        // one that begins with a parenthesis is a select
        let reads = sql.starts_with('(') || READS.contains(&first.as_str());
        // a sequence goes on by a select of its next value
        let counts = words
            .windows(3)
            .any(|three| three == ["NEXT", "VALUE", "FOR"]);
        !reads || counts || words.iter().any(|word| WRITES.contains(&word.as_str()))
    }

    fn is_of_a_transaction(sql: &str) -> bool {
        let words: Vec<String> = words(sql).take(2).collect();
        let second = words.get(1).map(String::as_str);
        match first_word(sql).as_str() {
            // `BEGIN` alone begins a block
            "BEGIN" => matches!(second, Some("TRAN" | "TRANSACTION" | "DISTRIBUTED")),
            "COMMIT" | "ROLLBACK" | "SAVE" => true,
            _ => false,
        }
    }

    fn stands_alone(sql: &str) -> bool {
        let words: Vec<String> = words(sql).take(2).collect();
        let first = words.first().map_or("", String::as_str);
        let second = words.get(1).map_or("", String::as_str);
        [
            "BACKUP",
            "RESTORE",
            "RECONFIGURE",
            "KILL",
            "SHUTDOWN",
            "CHECKPOINT",
        ]
        .contains(&first)
            || ["DATABASE", "FULLTEXT"].contains(&second)
    }
}

impl Server {
    /// Has the server do `sql` with `values` in its blanks. What it gives after its first
    /// rows has no place of its own.
    fn gives(&mut self, sql: &str, values: &[&str], rows: &mut Rows<'_>) -> Result<Option<u64>> {
        let writes = Self::writes(sql);
        let mut asked = self.begin(sql, values)?;
        if let Some(columns) = asked.columns()? {
            rows.gives(columns.iter().map(cells::column).collect());
            while let Some(row) = asked.row()? {
                let wants = rows.take(row.into_iter().map(cells::read).collect());
                if !wants && !writes {
                    // it would send them all
                    return asked.leave().map(|()| None);
                }
            }
        }
        asked.end()
    }
}

/// `Microsoft SQL Server 2022 (RTM-CU13) …` of the version 16.0.4125.3, for a person.
fn named(says: &str, version: &str) -> String {
    let name = says.split(" (").next().unwrap_or(says);
    let name = name.trim().trim_start_matches("Microsoft ");
    let name = if name.is_empty() { "SQL Server" } else { name };
    let version: Vec<&str> = version.split('.').take(3).collect();
    format!("{name} ({})", version.join("."))
}

/// Where in `sql` what the server says in `words` is, which says the line alone and the
/// name or the word it is about.
fn found(sql: &str, line: usize, words: &str) -> usize {
    let from = line_at(sql, line).min(sql.len());
    let about = words.split(['\'', '"']).nth(1).unwrap_or_default();
    let about = about.rsplit('.').next().unwrap_or(about);
    word_at(sql, from, about).unwrap_or_else(|| {
        let line = sql.get(from..).unwrap_or_default();
        from + (line.len() - line.trim_start().len())
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_statement_writes_by_its_words() {
        for sql in [
            "insert into a values (1)",
            "select * into b from a",
            "with a as (select 1 b) delete from c",
            "sp_rename 'a', 'b'",
            "exec p",
            "if 1 = 1 drop table a",
            "begin delete from a end",
            "select 1 update a set b = 1",
            "select next value for a",
            "declare @a int; exec p @a",
        ] {
            assert!(Server::writes(sql), "{sql}");
        }
        for sql in [
            "select 1",
            "(select 1) union select 2",
            "select [update], \"into\" from a -- delete",
            "select 'insert it'",
            "select a from b order by a offset 5 rows fetch next 5 rows only",
            "declare @a int = 1; select @a",
            "begin tran",
            "commit",
        ] {
            assert!(!Server::writes(sql), "{sql}");
        }
        assert!(Server::is_of_a_transaction("BEGIN TRANSACTION"));
        assert!(!Server::is_of_a_transaction("begin try select 1 end try"));
        assert!(Server::stands_alone("create database a"));
        assert!(!Server::stands_alone("create table a (b int)"));
    }

    #[test]
    fn what_the_server_says_is_found_on_its_line() {
        let sql = "select renamed,\n  nme from a";
        let at = |line, words: &str| &sql[found(sql, line, words)..];
        assert_eq!(at(2, "Invalid column name 'nme'."), "nme from a");
        assert_eq!(at(2, "Something else."), "nme from a");
        assert_eq!(at(1, "Incorrect syntax near 'from'."), "from a");
        assert_eq!(found("", 3, "Invalid object name 'a.b'."), 0);
    }

    #[test]
    fn a_server_is_called_by_its_year_and_its_version() {
        let says = "Microsoft SQL Server 2022 (RTM-CU13) (KB5036432) - 16.0.4125.3 (X64) \n\tMay";
        assert_eq!(named(says, "16.0.4125.3"), "SQL Server 2022 (16.0.4125)");
        let says = "Microsoft SQL Azure (RTM) - 12.0.2000.8";
        assert_eq!(named(says, "12.0.2000.8"), "SQL Azure (12.0.2000)");
    }
}
