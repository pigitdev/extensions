//! MySQL and MariaDB as a database that a run goes on: how one statement is done, and
//! what its words say of it.

use mysql_common::value::Value;
use pigit_driver::text::{filled, first_word, place, words};
use pigit_driver::wire::{Connection, Contents, Statement};
use pigit_driver::{Cancel, Database, Error, Means, Result, Rows, Said};

use crate::server::{Columns, Server};
use crate::{cells, contents};

/// What begins a statement that gives rows and does nothing else.
const GIVES: [&str; 4] = ["SELECT", "TABLE", "VALUES", "WITH"];

impl Database for Server {
    /// A procedure can end the transaction it is called in and begin one that writes, so
    /// the server's own word is not enough.
    const REFUSES: bool = true;

    fn open(to: &Connection) -> Result<Self> {
        Self::open(to)
    }

    fn cancel(&self) -> Cancel {
        Box::new(self.cancel())
    }

    fn test(&mut self) -> Result<String> {
        self.ask("SELECT 1")?;
        Ok(self.version().to_owned())
    }

    fn contents(&mut self) -> Result<Contents> {
        contents::read(self)
    }

    fn begin(&mut self, reads: bool) -> Result<()> {
        if reads {
            // so is one that begins where something ends this one
            self.ask("SET SESSION TRANSACTION READ ONLY")?;
            self.ask("START TRANSACTION READ ONLY")?;
        } else {
            self.ask("START TRANSACTION")?;
        }
        Ok(())
    }

    fn commit(&mut self) -> Result<()> {
        self.ask("COMMIT").map(drop)
    }

    fn is_idle(&mut self) -> bool {
        Self::is_idle(self)
    }

    fn one(&mut self, statement: &Statement, rows: &mut Rows<'_>) -> Result<Option<u64>> {
        let most = rows.wants();
        if self.most != Some(most) {
            // it gives no more than are looked at, but for a statement that says itself
            self.ask(&format!("SET SESSION sql_select_limit = {most}"))?;
            self.most = Some(most);
        }
        let named = |_| "?".to_owned();
        let (sql, values) = filled(&statement.sql, &statement.blanks, named);
        let done = self.gives(&sql, &values, rows);
        done.map_err(|error| match error {
            Error::Said(said) => Error::Said(Said {
                at: found(&sql, &said)
                    .map(|at| place(&statement.sql, &statement.blanks, named, at)),
                ..said
            }),
            lost => lost,
        })
    }

    fn means(said: &Said) -> Means {
        match said.code.as_str() {
            // "this may not be done in a transaction that only reads"
            "1792" => Means::Writes,
            // it was told to stop, by a person or by its own limit of time
            "1317" | "3024" | "1969" => Means::Stopped,
            _ => Means::Another,
        }
    }

    fn writes(sql: &str) -> bool {
        const READS: [&str; 12] = [
            "SELECT", "WITH", "TABLE", "VALUES", "SHOW", "EXPLAIN", "DESCRIBE", "DESC", "ANALYZE",
            "USE", "HELP", "DO",
        ];
        let word = first_word(sql);
        let has = |of: &[&str]| words(sql).any(|word| of.contains(&word.as_str()));
        match word.as_str() {
            // one that begins with a parenthesis is a select
            "" => false,
            // the server's own, and not this connection's
            "SET" => has(&["GLOBAL", "PERSIST", "PERSIST_ONLY", "PASSWORD", "ROLE"]),
            // `ANALYZE TABLE` writes what it found; `ANALYZE SELECT` is MariaDB's
            "ANALYZE" if words(sql).nth(1).is_some_and(|word| word == "TABLE") => true,
            // and a file of the server is written by a select
            _ if READS.contains(&word.as_str()) => has(&["OUTFILE", "DUMPFILE"]),
            _ => !Self::is_of_a_transaction(sql),
        }
    }

    fn is_of_a_transaction(sql: &str) -> bool {
        let word = first_word(sql);
        [
            "BEGIN",
            "START",
            "COMMIT",
            "ROLLBACK",
            "SAVEPOINT",
            "RELEASE",
        ]
        .contains(&word.as_str())
            || (word == "SET"
                && words(sql).any(|word| {
                    [
                        "TRANSACTION",
                        "AUTOCOMMIT",
                        "TX_READ_ONLY",
                        "TRANSACTION_READ_ONLY",
                    ]
                    .contains(&word.as_str())
                }))
    }

    fn ends_by_itself(sql: &str) -> bool {
        const WORDS: [&str; 14] = [
            "CREATE", "ALTER", "DROP", "TRUNCATE", "RENAME", "GRANT", "REVOKE", "LOCK", "UNLOCK",
            "ANALYZE", "OPTIMIZE", "REPAIR", "FLUSH", "INSTALL",
        ];
        WORDS.contains(&first_word(sql).as_str())
    }
}

impl Server {
    /// Has the server do `sql` with `values` in its blanks.
    fn gives(&mut self, sql: &str, values: &[&str], rows: &mut Rows<'_>) -> Result<Option<u64>> {
        // one without blanks is asked as it is: there are some that are not taken with any
        let prepared = if values.is_empty() {
            self.query(sql)?;
            None
        } else {
            Some(self.execute(sql, values)?)
        };
        let given = self.take(sql, prepared.is_some(), rows);
        if let Some(statement) = prepared
            && !matches!(given, Err(Error::Lost(_)))
        {
            self.close(statement)?;
        }
        given
    }

    fn take(&mut self, sql: &str, is_binary: bool, rows: &mut Rows<'_>) -> Result<Option<u64>> {
        let word = first_word(sql);
        let gives = word.is_empty() || GIVES.contains(&word.as_str());
        let Some(columns) = self.columns()? else {
            const CHANGES: [&str; 6] = ["INSERT", "UPDATE", "DELETE", "REPLACE", "LOAD", "WITH"];
            let changed = CHANGES.contains(&word.as_str()).then(|| self.changed());
            self.rest(is_binary)?;
            return Ok(changed);
        };
        rows.gives(columns.iter().map(cells::column).collect());
        while let Some(row) = self.row(&columns, is_binary)? {
            if rows.take(read(row, &columns)) {
                continue;
            }
            if gives {
                // it would send them all
                (self.cancel())();
                self.passed(&columns, is_binary)?;
                // and what comes next is not what was to be ended
                let _ = self.ask("DO 0");
            } else {
                while self.row(&columns, is_binary)?.is_some() {}
            }
            break;
        }
        // a procedure can give more than one answer, and has the place of one
        self.rest(is_binary)?;
        Ok(None)
    }

    /// Reads on to the end of rows that nobody wants any more.
    fn passed(&mut self, columns: &Columns, is_binary: bool) -> Result<()> {
        loop {
            match self.row(columns, is_binary) {
                Ok(Some(_)) => {}
                Ok(None) => return Ok(()),
                Err(Error::Said(said)) if Self::means(&said) == Means::Stopped => return Ok(()),
                Err(error) => return Err(error),
            }
        }
    }

    fn rest(&mut self, is_binary: bool) -> Result<()> {
        while self.has_more() {
            if let Some(columns) = self.columns()? {
                while self.row(&columns, is_binary)?.is_some() {}
            }
        }
        Ok(())
    }
}

fn read(row: Vec<Value>, columns: &Columns) -> Vec<pigit_driver::wire::Cell> {
    let cells = row.into_iter().zip(columns.iter());
    cells.map(|(value, of)| cells::read(value, of)).collect()
}

/// Where in `sql` what the server says is: the server has no number for it, and says the
/// text from there on, or the name that it does not know.
fn found(sql: &str, said: &Said) -> Option<usize> {
    if let Some((_, near)) = said.words.split_once(" near '") {
        let (near, line) = near.rsplit_once("' at line ")?;
        if near.is_empty() {
            return Some(sql.trim_end().len());
        }
        let line: usize = line.trim().parse().ok()?;
        let lines = sql.split_inclusive('\n').take(line.saturating_sub(1));
        let from = lines.map(str::len).sum();
        return Some(from + sql.get(from..)?.find(near)?);
    }
    // a column, a table or a function that is not there
    if !["1054", "1146", "1305", "1049", "1051"].contains(&said.code.as_str()) {
        return None;
    }
    // `Unknown column 'a.b' in …`, `FUNCTION a.b does not exist`
    let quoted = said.words.split('\'').nth(1);
    let name = quoted.or_else(|| said.words.split(' ').nth(1))?;
    let name = name.rsplit('.').next().filter(|name| !name.is_empty())?;
    let is_word = |letter: char| letter.is_alphanumeric() || letter == '_';
    let places = sql.match_indices(name);
    places.map(|(at, _)| at).find(|at| {
        let before = sql.get(..*at).and_then(|sql| sql.chars().next_back());
        let after = sql
            .get(at + name.len()..)
            .and_then(|sql| sql.chars().next());
        !before.is_some_and(is_word) && !after.is_some_and(is_word)
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_statement_writes_by_its_words() {
        for sql in [
            "insert into a values (1)",
            "CREATE TABLE a (b int)",
            "call p()",
            "set global max_connections = 5",
            "set @@persist.max_connections = 5",
            "select * from a into outfile '/tmp/a'",
            "analyze table a",
            "execute s",
            "lock tables a write",
        ] {
            assert!(Server::writes(sql), "{sql}");
        }
        for sql in [
            "select 1",
            "(select 1) union select 2",
            "with a as (select 1) select * from a",
            "show tables",
            "set @a = 1",
            "set names utf8mb4",
            "analyze format=json select 1",
            "begin",
            "set autocommit = 0",
        ] {
            assert!(!Server::writes(sql), "{sql}");
        }
        for sql in [
            "commit",
            "set session transaction read write",
            "SET @@autocommit = 1",
        ] {
            assert!(Server::is_of_a_transaction(sql), "{sql}");
        }
        assert!(Server::ends_by_itself("create table a (b int)"));
        assert!(!Server::ends_by_itself("insert into a values (1)"));
    }

    #[test]
    fn what_the_server_says_is_found_in_the_statement() {
        let at = |sql: &str, code: &str, words: &str| {
            let said = Said {
                code: code.into(),
                words: words.into(),
                at: None,
            };
            found(sql, &said).map(|at| sql[at..].to_owned())
        };
        let wrong = "You have an error in your SQL syntax; check the manual that corresponds to your MySQL server version for the right syntax to use near";
        let sql = "select 'form'\nform a";
        assert_eq!(
            at(sql, "1064", &format!("{wrong} 'form a' at line 2")),
            Some("form a".into())
        );
        assert_eq!(
            at("select (1", "1064", &format!("{wrong} '' at line 1")),
            Some(String::new())
        );
        let sql = "select renamed, nme from a";
        let unknown = "Unknown column 'nme' in 'field list'";
        assert_eq!(at(sql, "1054", unknown), Some("nme from a".into()));
        let missing = "Table 'shop.orders' doesn't exist";
        assert_eq!(
            at("select 1 from shop.orders", "1146", missing),
            Some("orders".into())
        );
        assert_eq!(at(sql, "1045", "Access denied for user 'a'@'b'"), None);
    }
}
