//! A database file, or none: how it is opened, and what ends what is done in it.

use std::path::{Path, PathBuf};
use std::sync::{Arc, Mutex, PoisonError};

use duckdb::{AccessMode, Config, InterruptHandle};
use pigit_driver::text::line_at;
use pigit_driver::wire::Connection;
use pigit_driver::{Error, Result, Said};

/// What a statement is ended by from another thread, once the file is open.
type Ends = Arc<Mutex<Option<Arc<InterruptHandle>>>>;

pub struct File {
    /// The file; none where it is asked of the folder's own.
    pub path: Option<PathBuf>,
    /// It is opened as something is asked of it: to be read alone, where nothing is to be
    /// written, so that other programs may read it at the same time.
    open: Option<duckdb::Connection>,
    ends: Ends,
    /// It is in a transaction, which DuckDB is not asked: nothing ends one but the words
    /// for it.
    pub is_in_one: bool,
}

impl File {
    pub fn of(to: &Connection) -> Self {
        let path = to.database.trim();
        Self {
            path: (!path.is_empty()).then(|| path.into()),
            open: None,
            ends: Ends::default(),
            is_in_one: false,
        }
    }

    /// Whether it is one that was not made yet.
    pub fn is_missing(&self) -> bool {
        self.path.as_deref().is_some_and(|path| !path.exists())
    }

    /// The file, opened to be read alone where it `reads`.
    pub fn open(&mut self, reads: bool) -> Result<&duckdb::Connection> {
        if self.open.is_none() {
            let opened = self.opened(reads)?;
            let mut ends = self.ends.lock().unwrap_or_else(PoisonError::into_inner);
            *ends = Some(opened.interrupt_handle());
            drop(ends);
            self.open = Some(opened);
        }
        self.now()
    }

    /// The file as it was opened.
    pub fn now(&self) -> Result<&duckdb::Connection> {
        let closed = || Error::Lost("The database is not open.".into());
        self.open.as_ref().ok_or_else(closed)
    }

    fn opened(&self, reads: bool) -> Result<duckdb::Connection> {
        let config = || {
            // what DuckDB would fetch from its own site as a file needs it is installed by
            // the person, in so many words
            let config = Config::default().with("autoinstall_known_extensions", "false")?;
            config.with("custom_user_agent", "pigit")
        };
        let opened = match &self.path {
            None => config().and_then(duckdb::Connection::open_in_memory_with_flags),
            Some(path) if reads && self.is_missing() => {
                return Err(Error::Lost(format!(
                    "There is no database at {} yet.",
                    path.display()
                )));
            }
            Some(path) => {
                let mode = if reads {
                    AccessMode::ReadOnly
                } else {
                    AccessMode::ReadWrite
                };
                let config = config().and_then(|config| config.access_mode(mode));
                config.and_then(|config| duckdb::Connection::open_with_flags(path, config))
            }
        };
        opened.map_err(|error| unopened(&error.to_string(), self.path.as_deref()))
    }

    pub fn cancel(&self) -> impl Fn() + Send + 'static {
        let ends = Arc::clone(&self.ends);
        move || {
            let ends = ends.lock().unwrap_or_else(PoisonError::into_inner);
            if let Some(ends) = &*ends {
                ends.interrupt();
            }
        }
    }

    /// Has it do `sql`, which is the driver's own: the rows it gave, each of texts.
    pub fn ask(&self, sql: &str) -> Result<Vec<Vec<Option<String>>>> {
        let mut statement = self
            .now()?
            .prepare(sql)
            .map_err(|error| said(&error, sql))?;
        let mut rows = statement.query([]).map_err(|error| said(&error, sql))?;
        let mut all = Vec::new();
        while let Some(row) = rows.next().map_err(|error| said(&error, sql))? {
            let columns = row.as_ref().column_count();
            all.push((0..columns).map(|at| row.get(at).ok().flatten()).collect());
        }
        Ok(all)
    }
}

/// What DuckDB says against `sql`, without the picture of its place, which is read.
pub fn said(error: &duckdb::Error, sql: &str) -> Error {
    let text = error.to_string();
    let words = text.split("\n\nLINE ").next().unwrap_or(&text);
    let words = words.split("\nLINE ").next().unwrap_or(words).trim();
    Error::Said(Said {
        // it has no numbers: the kind of error comes first
        code: words.split(':').next().unwrap_or_default().to_owned(),
        words: words.to_owned(),
        at: found(&text, sql),
    })
}

/// Where in `sql` the mark under a line of `text` points:
///
/// ```text
/// LINE 1: select nme from a
///                ^
/// ```
fn found(text: &str, sql: &str) -> Option<usize> {
    let mut lines = text.lines().skip_while(|line| !line.starts_with("LINE "));
    let (line, mark) = (lines.next()?, lines.next()?);
    let (number, shown) = line.strip_prefix("LINE ")?.split_once(": ")?;
    let before = line.chars().count() - shown.chars().count();
    let letter = mark
        .chars()
        .position(|letter| letter == '^')?
        .checked_sub(before)?;
    let at = shown
        .char_indices()
        .nth(letter)
        .map_or(shown.len(), |(at, _)| at);
    // of a long line a part is shown, between dots
    let cut = if shown.starts_with("...") { 3 } else { 0 };
    let part = shown.get(cut..)?;
    let part = part.strip_suffix("...").unwrap_or(part);
    let from = line_at(sql, number.parse().ok()?);
    Some(from + sql.get(from..)?.find(part)? + at.saturating_sub(cut))
}

fn unopened(why: &str, path: Option<&Path>) -> Error {
    let path = path
        .unwrap_or(Path::new("the folder"))
        .display()
        .to_string();
    Error::Lost(if why.contains("Could not set lock") {
        format!("Another program has {path} open to write in it. Close it there first.")
    } else if why.contains("not a valid DuckDB database file") {
        format!("{path} is no database of DuckDB.")
    } else {
        format!("{path} could not be opened: {why}")
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_mark_under_a_line_is_read_as_a_place() {
        let sql = "select 'ü',\n  nme from a";
        let text = "Binder Error: no nme\n\nLINE 2:   nme from a\n          ^";
        let at = found(text, sql).unwrap();
        assert_eq!(&sql[at..], "nme from a");
        let long = format!("select {}nme from a", "1, ".repeat(60));
        let text = "Binder Error: no nme\n\nLINE 1: ...1, 1, nme from a\n                 ^";
        let at = found(text, &long).unwrap();
        assert_eq!(&long[at..], "nme from a");
        assert_eq!(found("Something else", sql), None);
    }
}
