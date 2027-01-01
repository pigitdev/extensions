//! The statements a person runs.
//!
//! What only reads is run in a transaction the database lets nothing be written in, so
//! it is the database that says what writes, whatever a function does. The words of a
//! statement are looked at first: a run with one that is known to write asks before
//! anything of it is done. The others are run once a person said that they may be, in
//! one transaction, so a run that fails or is stopped changes nothing. A text that says
//! its own transactions, or has a statement the database runs in none, is run as it is
//! written.

use std::sync::atomic::{AtomicBool, Ordering};
use std::time::{Duration, Instant};

use crate::Cancel;
use crate::error::{Error, Result, Said};
use crate::text::first_word;
use crate::wire::{
    Cell, Column, Connection, Contents, Cut, Done, Ended, Failed, Run, Statement, Told,
};

/// How many rows are told at once.
pub const BATCH: usize = 500;
/// About how many bytes of rows one statement gives before it is cut.
const MOST_BYTES: usize = 64 * 1024 * 1024;
/// The largest text a cell holds whole, in bytes, and how many letters of a longer one
/// it holds.
const MOST_TEXT: usize = 64 * 1024;
const SHOWN: usize = 1_000;

const LOST_AT_COMMIT: &str = "The connection was lost as the changes were being kept, so nobody can say whether they were. Look at the database before you run it again.";
const UNENDED: &str = "It begins a transaction and does not end it, so nothing of that was kept. A run is by itself: select BEGIN, COMMIT and what is between them, and run it together.";
/// Said where a connection that is only read is asked to write.
pub const ONLY_READ: &str = "This connection is read only, so nothing was run that could write.";

/// What an error is about, which its number says.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Means {
    /// What only reads was about to write.
    Writes,
    /// It was asked to stop.
    Stopped,
    Another,
}

/// A connection to a database, as a driver has it.
pub trait Database: Sized {
    fn open(to: &Connection) -> Result<Self>;

    /// What ends what it does, from another thread.
    fn cancel(&self) -> Cancel;

    /// Asks it something: which database answers, by its name and version.
    fn test(&mut self) -> Result<String>;

    fn contents(&mut self) -> Result<Contents>;

    /// Begins a transaction, in which nothing may be written where it `reads`.
    fn begin(&mut self, reads: bool) -> Result<()>;

    fn commit(&mut self) -> Result<()>;

    /// Whether it is in no transaction.
    fn is_idle(&mut self) -> bool;

    /// Runs `statement` and gives its rows to `rows`: how many it changed, where it is
    /// one that does.
    fn one(&mut self, statement: &Statement, rows: &mut Rows<'_>) -> Result<Option<u64>>;

    fn means(said: &Said) -> Means;

    /// Whether `sql` is known to change the database by its words. What reads by them
    /// can still write, which the database says.
    fn writes(sql: &str) -> bool;

    /// Whether `sql` begins or ends a transaction.
    fn is_of_a_transaction(sql: &str) -> bool;

    /// Whether `sql` is one the database runs in no transaction.
    fn stands_alone(_sql: &str) -> bool {
        false
    }

    /// Whether `sql` ends the transaction it is in by itself, before it does anything.
    fn ends_by_itself(_sql: &str) -> bool {
        false
    }

    /// Whether what writes by its words is refused by this driver on a connection that
    /// is only read: where the database has no such promise, or lets a statement take
    /// it back.
    const REFUSES: bool = false;
}

/// The rows of one statement, on their way.
pub struct Rows<'a> {
    number: usize,
    most: usize,
    tell: &'a mut dyn FnMut(Told),
    columns: Option<Vec<Column>>,
    batch: Vec<Vec<Cell>>,
    gave: usize,
    bytes: usize,
    cut: Option<Cut>,
}

impl<'a> Rows<'a> {
    fn of(number: usize, most: usize, tell: &'a mut dyn FnMut(Told)) -> Self {
        Self {
            number,
            most,
            tell,
            columns: None,
            batch: Vec::new(),
            gave: 0,
            bytes: 0,
            cut: None,
        }
    }

    /// How many more of them are wanted, with one that says that there are more.
    pub fn wants(&self) -> usize {
        (self.most + 1).saturating_sub(self.gave)
    }

    /// The statement gives rows of these columns. They are told with its first rows: one
    /// that fails before it gives any has none.
    pub fn gives(&mut self, columns: Vec<Column>) {
        self.columns = Some(columns);
    }

    /// Takes the next of them: whether another is wanted.
    pub fn take(&mut self, row: Vec<Cell>) -> bool {
        let cut = if self.gave >= self.most {
            Some(Cut::Rows)
        } else if self.bytes >= MOST_BYTES {
            Some(Cut::Bytes)
        } else {
            None
        };
        if cut.is_some() {
            self.cut = cut;
            return false;
        }
        self.gave += 1;
        self.bytes += row.iter().map(size).sum::<usize>();
        self.batch.push(row);
        if self.batch.len() >= BATCH {
            self.send();
        }
        true
    }

    /// Tells of those that wait to be.
    pub fn send(&mut self) {
        if let Some(columns) = self.columns.take() {
            (self.tell)(Told::Gives(self.number, columns));
        }
        if !self.batch.is_empty() {
            let batch = std::mem::take(&mut self.batch);
            (self.tell)(Told::Rows(self.number, batch));
        }
    }
}

/// The cell of a text, which has the first letters of a long one.
pub fn text(text: String) -> Cell {
    if text.len() <= MOST_TEXT {
        return Cell::Text(text);
    }
    let bytes = text.len() as u64;
    Cell::Start(text.chars().take(SHOWN).collect(), bytes)
}

/// The cell of a whole number as the database writes it.
pub fn integer(text: String) -> Cell {
    match text.parse() {
        Ok(number) => Cell::Integer(number),
        Err(_) => Cell::Number(text),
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

pub fn run<D: Database>(
    database: &mut D,
    ask: &Run,
    is_read_only: bool,
    stopped: &AtomicBool,
    tell: &mut dyn FnMut(Told),
) -> Ended {
    let mut runner = Runner {
        database,
        ask,
        stopped,
        tell,
    };
    if ask.may_write && !is_read_only {
        return runner.writes();
    }
    let writes = ask.statements.iter().enumerate();
    let writes = writes.filter(|(_, one)| D::writes(&one.sql));
    let writes: Vec<usize> = writes.map(|(number, _)| number).collect();
    match writes.first() {
        Some(_) if !is_read_only => return Ended::Writes(writes),
        Some(first) if D::REFUSES => return Ended::Failed(failed(Some(*first), ONLY_READ.into())),
        // a database that lets nothing be written says that itself
        _ => {}
    }
    runner.reads(is_read_only)
}

struct Runner<'a, D> {
    database: &'a mut D,
    ask: &'a Run,
    stopped: &'a AtomicBool,
    tell: &'a mut dyn FnMut(Told),
}

impl<D: Database> Runner<'_, D> {
    fn is_stopped(&self) -> bool {
        self.stopped.load(Ordering::SeqCst)
    }

    /// Runs the statement of this number and tells of it.
    fn one(&mut self, number: usize, statement: &Statement) -> Result<Done> {
        let began = Instant::now();
        let mut rows = Rows::of(number, self.ask.most, self.tell);
        let changed = self.database.one(statement, &mut rows)?;
        rows.send();
        let done = Done {
            cut: rows.cut,
            changed,
            took: began.elapsed(),
        };
        (self.tell)(Told::Done(number, done));
        Ok(done)
    }

    fn reads(&mut self, is_read_only: bool) -> Ended {
        if let Err(error) = self.database.begin(true) {
            return whole(&error);
        }
        for (number, statement) in self.ask.statements.iter().enumerate() {
            if self.is_stopped() {
                return Ended::Stopped { kept: Vec::new() };
            }
            // a read is one transaction from its beginning to its end, and nothing
            // that would end it is let through
            if D::is_of_a_transaction(&statement.sql) {
                let nothing = Done {
                    cut: None,
                    changed: None,
                    took: Duration::ZERO,
                };
                (self.tell)(Told::Done(number, nothing));
                continue;
            }
            match self.one(number, statement) {
                Ok(_) => {}
                Err(Error::Said(said)) if D::means(&said) == Means::Writes && !is_read_only => {
                    return Ended::Writes(vec![number]);
                }
                Err(error) => return self.halted(number, error, Vec::new()),
            }
        }
        // one that was told to stop can end as if it was done
        if self.is_stopped() {
            return Ended::Stopped { kept: Vec::new() };
        }
        Ended::Done
    }

    fn writes(&mut self) -> Ended {
        let alone = |one: &Statement| D::is_of_a_transaction(&one.sql) || D::stands_alone(&one.sql);
        let is_one = !self.ask.statements.iter().any(alone);
        if is_one && let Err(error) = self.database.begin(false) {
            return whole(&error);
        }
        // the statements whose changes are in the database, and those that wait for
        // the transaction they are in to end
        let (mut kept, mut open) = (Vec::new(), Vec::new());
        for (number, statement) in self.ask.statements.iter().enumerate() {
            if self.is_stopped() {
                return Ended::Stopped { kept };
            }
            let writes = match self.one(number, statement) {
                Ok(done) => done.changed.is_some() || D::writes(&statement.sql),
                Err(error) => {
                    let has_ended = matches!(error, Error::Said(_))
                        && D::ends_by_itself(&statement.sql)
                        && self.database.is_idle();
                    if has_ended {
                        kept.append(&mut open);
                    }
                    return self.halted(number, error, kept);
                }
            };
            if writes && !D::is_of_a_transaction(&statement.sql) {
                open.push(number);
            }
            if !self.database.is_idle() {
                continue;
            }
            if first_word(&statement.sql) == "ROLLBACK" {
                open.clear();
            }
            kept.append(&mut open);
            // what follows one that ended it is in a transaction of its own
            if is_one && let Err(error) = self.database.begin(false) {
                return self.halted(number, error, kept);
            }
        }
        if is_one {
            if self.is_stopped() {
                return Ended::Stopped { kept };
            }
            return match self.database.commit() {
                Ok(()) => Ended::Done,
                Err(Error::Lost(_)) => Ended::Unknown(LOST_AT_COMMIT.into()),
                Err(error) => Ended::Failed(Failed {
                    kept,
                    ..failed(None, error.to_string())
                }),
            };
        }
        if !self.database.is_idle() {
            return Ended::Failed(Failed {
                kept,
                ..failed(None, UNENDED.into())
            });
        }
        Ended::Done
    }

    /// How the run ends at the statement of this number.
    fn halted(&mut self, number: usize, error: Error, kept: Vec<usize>) -> Ended {
        match error {
            Error::Said(said) if D::means(&said) == Means::Stopped && self.is_stopped() => {
                Ended::Stopped { kept }
            }
            Error::Said(said) => Ended::Failed(Failed {
                at: said.at,
                kept,
                ..failed(Some(number), said.words)
            }),
            // one that ends its own transactions can have ended one just now
            Error::Lost(_) if self.ask.may_write && self.may_have_kept(number) => {
                Ended::Unknown(LOST_AT_COMMIT.into())
            }
            Error::Lost(why) => Ended::Failed(Failed {
                kept,
                ..failed(Some(number), why)
            }),
        }
    }

    fn may_have_kept(&mut self, number: usize) -> bool {
        let statement = self.ask.statements.get(number);
        statement.is_some_and(|one| D::ends_by_itself(&one.sql)) || self.database.is_idle()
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
pub fn whole(error: &Error) -> Ended {
    Ended::Failed(failed(None, error.to_string()))
}

#[cfg(test)]
mod tests;
