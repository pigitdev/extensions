//! The statements a person runs.
//!
//! What only reads is run in a transaction the server lets nothing be written in,
//! so it is the server that says what writes, whatever a function does. The words of
//! a statement are looked at first: a run with one that is known to write asks before
//! anything of it is done. The others are run once a person said that they may be, in
//! one transaction, so a run that fails or is stopped changes nothing. A text that
//! says its own transactions, or has a statement the server runs in none, is run as
//! it is written.

use std::collections::HashMap;
use std::sync::atomic::{AtomicBool, Ordering};
use std::time::{Duration, Instant};

use crate::server::{Came, Column, Error, Said, Server};
use crate::wire::{self, Cell, Cut, Done, Ended, Failed, Holds, Run, Statement, Told};

/// How many rows the server gives at once.
const BATCH: usize = 500;
/// About how many bytes of rows one statement gives before it is cut.
const MOST_BYTES: usize = 64 * 1024 * 1024;
/// The largest text a cell holds whole, in bytes, and how many letters of a longer
/// one it holds.
const MOST_TEXT: usize = 64 * 1024;
const SHOWN: usize = 1_000;

/// The server's number for "this may not be done in a transaction that only reads".
const READ_ONLY: &str = "25006";
/// And for "it was asked to stop".
const CANCELED: &str = "57014";

const LOST_AT_COMMIT: &str = "The connection was lost as the changes were being kept, so nobody can say whether they were. Look at the database before you run it again.";
const UNENDED: &str = "It begins a transaction and does not end it, so nothing of that was kept. A run is by itself: select BEGIN, COMMIT and what is between them, and run it together.";

pub fn run(
    server: &mut Server,
    ask: &Run,
    is_read_only: bool,
    stopped: &AtomicBool,
    tell: &mut dyn FnMut(Told),
) -> Ended {
    let mut runner = Runner {
        server,
        ask,
        stopped,
        types: HashMap::new(),
        tell,
    };
    if ask.may_write && !is_read_only {
        return runner.writes();
    }
    // a server that lets nothing be written says that itself
    let writes = ask.statements.iter().enumerate();
    let writes = writes.filter(|(_, one)| is_a_write(&one.sql));
    let writes: Vec<usize> = writes.map(|(number, _)| number).collect();
    if !writes.is_empty() && !is_read_only {
        return Ended::Writes(writes);
    }
    runner.reads(is_read_only)
}

/// How a statement was not done.
enum Halt {
    Said(Said),
    Lost(String),
}

impl From<Error> for Halt {
    fn from(error: Error) -> Self {
        match error {
            Error::Said(said) => Self::Said(said),
            Error::Lost(why) => Self::Lost(why),
        }
    }
}

struct Runner<'a> {
    server: &'a mut Server,
    ask: &'a Run,
    stopped: &'a AtomicBool,
    /// The names of the types that came.
    types: HashMap<u32, String>,
    tell: &'a mut dyn FnMut(Told),
}

impl Runner<'_> {
    fn is_stopped(&self) -> bool {
        self.stopped.load(Ordering::SeqCst)
    }

    fn reads(&mut self, is_read_only: bool) -> Ended {
        if let Err(error) = self.server.ask("BEGIN READ ONLY") {
            return whole(error);
        }
        for (number, statement) in self.ask.statements.iter().enumerate() {
            if self.is_stopped() {
                return Ended::Stopped { kept: Vec::new() };
            }
            // a read is one transaction from its beginning to its end, and nothing
            // that would end it is let through
            if is_of_a_transaction(&statement.sql) {
                (self.tell)(Told::Done(number, nothing()));
                continue;
            }
            let halt = match self.one(number, statement) {
                Ok(done) => {
                    (self.tell)(Told::Done(number, done));
                    continue;
                }
                Err(halt) => halt,
            };
            if let Halt::Said(said) = &halt
                && said.code == READ_ONLY
                && !is_read_only
            {
                return Ended::Writes(vec![number]);
            }
            return self.halted(number, halt, Vec::new());
        }
        Ended::Done
    }

    fn writes(&mut self) -> Ended {
        let is_one = !self.ask.statements.iter().any(|one| stands_alone(&one.sql));
        if is_one && let Err(error) = self.server.ask("BEGIN") {
            return whole(error);
        }
        // the statements whose changes are in the database, and those that wait for
        // the transaction they are in to end
        let (mut kept, mut open) = (Vec::new(), Vec::new());
        for (number, statement) in self.ask.statements.iter().enumerate() {
            if self.is_stopped() {
                return Ended::Stopped { kept };
            }
            let writes = match self.one(number, statement) {
                Ok(done) => {
                    (self.tell)(Told::Done(number, done));
                    done.changed.is_some() || is_a_write(&statement.sql)
                }
                Err(halt) => return self.halted(number, halt, kept),
            };
            if writes && !is_of_a_transaction(&statement.sql) {
                open.push(number);
            }
            if self.server.is_idle() {
                if first_word(&statement.sql) == "ROLLBACK" {
                    open.clear();
                }
                kept.append(&mut open);
            }
        }
        if is_one {
            return match self.server.ask("COMMIT") {
                Ok(_) => Ended::Done,
                Err(Error::Lost(_)) => Ended::Unknown(LOST_AT_COMMIT.into()),
                Err(error) => whole(error),
            };
        }
        if !self.server.is_idle() {
            return Ended::Failed(Failed {
                kept,
                ..failed(None, UNENDED.into())
            });
        }
        Ended::Done
    }

    /// How the run ends at the statement of this number.
    fn halted(&self, number: usize, halt: Halt, kept: Vec<usize>) -> Ended {
        match halt {
            Halt::Said(said) if said.code == CANCELED && self.is_stopped() => {
                Ended::Stopped { kept }
            }
            Halt::Said(said) => {
                let statement = self.ask.statements.get(number);
                Ended::Failed(Failed {
                    at: said
                        .at
                        .and_then(|at| Some(place(&statement?.sql, &statement?.blanks, at))),
                    kept,
                    ..failed(Some(number), said.words)
                })
            }
            // one that ends its own transactions can have ended one just now
            Halt::Lost(_) if self.ask.may_write && self.server.is_idle() => {
                Ended::Unknown(LOST_AT_COMMIT.into())
            }
            Halt::Lost(why) => Ended::Failed(Failed {
                kept,
                ..failed(Some(number), why)
            }),
        }
    }

    /// Runs one statement and tells of its rows.
    fn one(&mut self, number: usize, statement: &Statement) -> Result<Done, Halt> {
        let began = Instant::now();
        let (sql, values) = numbered(&statement.sql, &statement.blanks);
        let mut columns = self.server.prepare(&sql)?;
        if self.name_types(columns.as_deref().unwrap_or_default())? {
            // what was prepared is let go as the server is asked something else
            columns = self.server.prepare(&sql)?;
        }
        self.server.bind(&values)?;
        let Some(columns) = columns else {
            self.server.execute(0)?;
            let changed = loop {
                if let Came::Done(changed) = self.server.next()? {
                    break changed;
                }
            };
            self.server.sync()?;
            return Ok(Done {
                cut: None,
                changed,
                took: began.elapsed(),
            });
        };
        let kinds: Vec<u32> = columns.iter().map(|column| column.of).collect();
        let (mut gave, mut bytes, mut cut, mut changed) = (0, 0, None, None);
        let mut told = false;
        'rows: loop {
            // one more than is wanted says whether there are more
            let next = (self.ask.most + 1 - gave).min(BATCH);
            self.server
                .execute(i32::try_from(next).unwrap_or(i32::MAX))?;
            let mut batch = Vec::new();
            let more = loop {
                match self.server.next()? {
                    Came::Row(row) if gave < self.ask.most => {
                        let row: Vec<Cell> = row
                            .into_iter()
                            .zip(&kinds)
                            .map(|(cell, of)| read(cell, *of))
                            .collect();
                        gave += 1;
                        bytes += row.iter().map(size).sum::<usize>();
                        batch.push(row);
                    }
                    Came::Row(_) => cut = Some(Cut::Rows),
                    Came::More => break true,
                    Came::Done(rows) => {
                        changed = rows;
                        break false;
                    }
                }
            };
            if !std::mem::replace(&mut told, true) {
                let columns = columns.iter().map(|column| self.column(column)).collect();
                (self.tell)(Told::Gives(number, columns));
            }
            if !batch.is_empty() {
                (self.tell)(Told::Rows(number, batch));
            }
            if !more || cut.is_some() {
                break 'rows;
            }
            if bytes >= MOST_BYTES {
                cut = Some(Cut::Bytes);
                break 'rows;
            }
        }
        self.server.sync()?;
        Ok(Done {
            cut,
            changed,
            took: began.elapsed(),
        })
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
    fn name_types(&mut self, columns: &[Column]) -> Result<bool, Halt> {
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
        for row in self.server.ask(&sql)? {
            if let [Some(of), Some(name)] = &row[..]
                && let Ok(of) = of.parse()
            {
                self.types.insert(of, name.clone());
            }
        }
        Ok(true)
    }
}

fn nothing() -> Done {
    Done {
        cut: None,
        changed: None,
        took: Duration::ZERO,
    }
}

fn failed(statement: Option<usize>, said: String) -> Failed {
    Failed {
        statement,
        said,
        at: None,
        kept: Vec::new(),
    }
}

/// How a run ends that no statement is at fault for.
pub fn whole(error: Error) -> Ended {
    Ended::Failed(failed(None, error.to_string()))
}

/// The first word of a statement, in capitals.
fn first_word(sql: &str) -> String {
    let letters = sql.chars().take_while(char::is_ascii_alphabetic);
    letters.map(|letter| letter.to_ascii_uppercase()).collect()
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

/// Whether `sql` is known to change the database by its first word. What reads by
/// its first word can still write, which the server says.
fn is_a_write(sql: &str) -> bool {
    const READS: [&str; 14] = [
        "SELECT", "WITH", "TABLE", "VALUES", "SHOW", "EXPLAIN", "SET", "RESET", "DECLARE", "FETCH",
        "MOVE", "CLOSE", "DISCARD", "EXECUTE",
    ];
    let word = first_word(sql);
    // one that begins with a parenthesis is a select
    !word.is_empty() && !READS.contains(&word.as_str()) && !is_of_a_transaction(sql)
}

/// Whether `sql` says itself what is one transaction, or is run in none.
fn stands_alone(sql: &str) -> bool {
    let words: Vec<String> = sql
        .split(|letter: char| !letter.is_ascii_alphanumeric())
        .filter(|word| !word.is_empty())
        .take(6)
        .map(str::to_ascii_uppercase)
        .collect();
    let is = |at: usize, of: &[&str]| {
        words
            .get(at)
            .is_some_and(|word| of.contains(&word.as_str()))
    };
    is_of_a_transaction(sql)
        || is(0, &["VACUUM", "REINDEX", "CLUSTER", "CALL"])
        || is(1, &["DATABASE", "TABLESPACE", "SYSTEM", "SUBSCRIPTION"])
        || words.iter().any(|word| word == "CONCURRENTLY")
}

/// `sql` with its blanks as the server has them, `$1` and so on, and what goes in
/// each. One that is there twice is two of them, as each can be of its own type.
fn numbered<'a>(sql: &str, blanks: &'a [wire::Blank]) -> (String, Vec<&'a str>) {
    let (mut text, mut values, mut from) = (String::with_capacity(sql.len()), Vec::new(), 0);
    for blank in blanks {
        let Some(before) = sql.get(from..blank.from) else {
            continue;
        };
        values.push(blank.value.as_str());
        text.push_str(before);
        text.push_str(&format!("${}", values.len()));
        from = blank.to;
    }
    text.push_str(sql.get(from..).unwrap_or_default());
    (text, values)
}

/// Where in `sql`, in bytes, the letter of this number is of the text the server was
/// given in its place.
fn place(sql: &str, blanks: &[wire::Blank], letter: usize) -> usize {
    let mut left = letter.saturating_sub(1);
    let mut from = 0;
    let within = |from: usize, to: usize, left: usize| {
        let part = sql.get(from..to).unwrap_or_default();
        let place = part.char_indices().nth(left).map(|(at, _)| from + at);
        place.ok_or(part.chars().count())
    };
    for (number, blank) in blanks.iter().enumerate() {
        match within(from, blank.from, left) {
            Ok(place) => return place,
            Err(letters) => left -= letters,
        }
        let name = format!("${}", number + 1).len();
        if left < name {
            return blank.from;
        }
        left -= name;
        from = blank.to;
    }
    within(from, sql.len(), left).unwrap_or(sql.len())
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
        Holds::Integer => match text.parse() {
            Ok(number) => Cell::Integer(number),
            Err(_) => Cell::Number(text),
        },
        Holds::Real => Cell::Number(text),
        // `\x0102`: two letters for each
        Holds::Bytes => Cell::Bytes(text.len().saturating_sub(2) as u64 / 2),
        Holds::Text if of == BOOL => Cell::Text(if text == "t" { "true" } else { "false" }.into()),
        Holds::Text if text.len() <= MOST_TEXT => Cell::Text(text),
        Holds::Text => {
            let bytes = text.len() as u64;
            Cell::Start(text.chars().take(SHOWN).collect(), bytes)
        }
    }
}

/// About how many bytes of memory `cell` takes.
fn size(cell: &Cell) -> usize {
    let words = match cell {
        Cell::Number(words) | Cell::Text(words) | Cell::Start(words, _) => words.len(),
        Cell::Null | Cell::Integer(_) | Cell::Bytes(_) => 0,
    };
    size_of::<Cell>() + words
}

#[cfg(test)]
mod tests {
    use super::*;

    fn blank(sql: &str, name: &str, value: &str) -> wire::Blank {
        let from = sql.find(name).unwrap();
        wire::Blank {
            from,
            to: from + name.len(),
            value: value.into(),
        }
    }

    #[test]
    fn blanks_are_numbered_and_a_place_after_them_is_found_again() {
        let sql = "select 'ü', :a, name from x where b = :from and c";
        let blanks = [blank(sql, ":a", "1"), blank(sql, ":from", "2")];
        let (text, values) = numbered(sql, &blanks);
        assert_eq!(text, "select 'ü', $1, name from x where b = $2 and c");
        assert_eq!(values, ["1", "2"]);
        let letter = |word: &str| {
            text.chars().count()
                - text.split(word).last().unwrap().chars().count()
                - word.chars().count()
                + 1
        };
        for word in ["name", "from x", "and c"] {
            let at = place(sql, &blanks, letter(word));
            assert!(sql[at..].starts_with(word), "{word} at {at}");
        }
        assert_eq!(place(sql, &blanks, letter("$2")), blanks[1].from);
        assert_eq!(place(sql, &blanks, 900), sql.len());
    }

    #[test]
    fn a_statement_writes_by_its_first_word_or_is_run_alone() {
        for sql in [
            "insert into a values (1)",
            "CREATE TABLE a (b int)",
            "call p()",
        ] {
            assert!(is_a_write(sql), "{sql}");
        }
        for sql in [
            "select 1",
            "(select 1) union select 2",
            "with a as (select 1) table a",
            "begin",
        ] {
            assert!(!is_a_write(sql), "{sql}");
        }
        for sql in [
            "vacuum a",
            "create index concurrently i on a (b)",
            "drop database a",
            "commit",
        ] {
            assert!(stands_alone(sql), "{sql}");
        }
        assert!(!stands_alone("create table a (b int)"));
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
        let long = "é".repeat(MOST_TEXT);
        assert_eq!(
            read(&long, 25),
            Cell::Start("é".repeat(SHOWN), 2 * MOST_TEXT as u64)
        );
    }
}
