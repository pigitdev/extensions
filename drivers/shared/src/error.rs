//! Why something was not done.

use std::{fmt, io};

#[derive(Debug)]
pub enum Error {
    /// The server said so, and the connection goes on.
    Said(Said),
    /// There is no connection, or no more of it.
    Lost(String),
}

/// What a server says against a statement.
#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct Said {
    /// Its number in the database's own list of errors (`42P01`, `1146`).
    pub code: String,
    pub words: String,
    /// Where in the statement it is about, in bytes of the text PiGit sent.
    pub at: Option<usize>,
}

pub type Result<T> = std::result::Result<T, Error>;

impl fmt::Display for Error {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Self::Said(said) => f.write_str(&said.words),
            Self::Lost(why) => f.write_str(why),
        }
    }
}

impl From<io::Error> for Error {
    fn from(error: io::Error) -> Self {
        use io::ErrorKind;
        Self::Lost(match error.kind() {
            ErrorKind::UnexpectedEof | ErrorKind::ConnectionReset | ErrorKind::BrokenPipe => {
                "The connection to the server was lost.".into()
            }
            _ => format!("The connection to the server failed: {error}"),
        })
    }
}

pub fn lost<T>(why: impl Into<String>) -> Result<T> {
    Err(Error::Lost(why.into()))
}
