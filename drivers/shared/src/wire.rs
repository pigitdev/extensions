//! What PiGit asks and what it is told, each a line of JSON: PiGit writes one
//! [`Request`] to the driver's standard input, and `"stop"` after it to end what
//! is done. The driver writes [`Reply`] lines to its standard output, the last of
//! which ends the answer, and leaves.
//!
//! `docs/database-drivers.md` says the same for a person.

use std::time::Duration;

use serde::{Deserialize, Serialize};

/// The version of these lines. PiGit asks no driver of another.
pub const FORMAT: u32 = 1;

#[derive(Debug, Deserialize)]
pub struct Request {
    pub format: u32,
    pub connection: Connection,
    pub ask: Ask,
}

/// Where a database is, and who asks.
#[derive(Clone, Deserialize)]
pub struct Connection {
    /// A name, an address, or the folder of a socket.
    pub host: String,
    pub port: u16,
    pub database: String,
    pub user: String,
    #[serde(default)]
    pub password: Option<String>,
    pub tls: Tls,
    /// Nothing is ever written, whoever says that it may be.
    pub read_only: bool,
}

/// It is never written anywhere with its password.
impl std::fmt::Debug for Connection {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        write!(
            f,
            "{}@{}:{}/{}",
            self.user, self.host, self.port, self.database
        )
    }
}

/// How the line to the server is kept from others.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Deserialize)]
#[serde(rename_all = "kebab-case")]
pub enum Tls {
    /// Encrypted, to the server the certificate is of.
    Verify,
    /// Encrypted, to whichever server answers.
    Encrypt,
    Off,
}

#[derive(Debug, Deserialize)]
#[serde(rename_all = "kebab-case")]
pub enum Ask {
    /// Whether the database can be reached.
    Test,
    Contents,
    Run(Run),
}

#[derive(Debug, Clone, Deserialize)]
pub struct Run {
    pub statements: Vec<Statement>,
    /// The most rows of each that are read.
    pub most: usize,
    /// A person said that they may change the database.
    pub may_write: bool,
}

#[derive(Debug, Clone, Deserialize)]
pub struct Statement {
    pub sql: String,
    /// Its blanks: where each is in the SQL, in bytes and in order, and what goes
    /// in it.
    #[serde(default)]
    pub blanks: Vec<Blank>,
}

#[derive(Debug, Clone, Deserialize)]
pub struct Blank {
    pub from: usize,
    pub to: usize,
    pub value: String,
}

#[derive(Debug, Serialize)]
#[serde(rename_all = "kebab-case")]
pub enum Reply {
    Told(Told),
    Ended(Ended),
    Contents(Contents),
    /// The server that answered, by its name and version.
    Tested(String),
    /// What was asked could not be done at all.
    Failed(String),
}

#[derive(Debug, Clone, PartialEq, Serialize)]
pub enum Told {
    Gives(usize, Vec<Column>),
    Rows(usize, Vec<Vec<Cell>>),
    Done(usize, Done),
}

#[derive(Debug, Clone, PartialEq, Serialize)]
pub struct Column {
    pub name: String,
    pub declared: Option<String>,
    pub holds: Holds,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
pub enum Holds {
    Text,
    Integer,
    Real,
    Bytes,
}

#[derive(Debug, Clone, PartialEq, Serialize)]
pub enum Cell {
    Null,
    Integer(i64),
    /// Any other number, as the database writes it.
    Number(String),
    Text(String),
    /// The first letters of a text that is this many bytes long.
    Start(String, u64),
    /// Bytes, by how many they are.
    Bytes(u64),
}

#[derive(Debug, Clone, Copy, PartialEq, Serialize)]
pub struct Done {
    pub cut: Option<Cut>,
    pub changed: Option<u64>,
    pub took: Duration,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
pub enum Cut {
    Rows,
    Bytes,
}

#[derive(Debug, Clone, PartialEq, Serialize)]
pub enum Ended {
    Done,
    /// Nothing was run: the statements of these numbers would change the database,
    /// and nobody said that they may.
    Writes(Vec<usize>),
    Failed(Failed),
    /// What the statements of these numbers changed before that stays.
    Stopped {
        kept: Vec<usize>,
    },
    /// Nobody can say whether what it changed is in the database.
    Unknown(String),
}

#[derive(Debug, Clone, PartialEq, Serialize)]
pub struct Failed {
    pub statement: Option<usize>,
    pub said: String,
    /// Where in that statement, in bytes.
    pub at: Option<usize>,
    pub kept: Vec<usize>,
}

#[derive(Debug, Clone, Default, PartialEq, Serialize)]
pub struct Contents {
    /// The schema a name without one is looked for in.
    #[serde(skip_serializing_if = "Option::is_none")]
    pub looks_in: Option<String>,
    pub schemas: Vec<Schema>,
}

impl Contents {
    /// Puts `object` in the schema called `schema`, after those that are there.
    pub fn put(&mut self, schema: &str, object: Object) {
        match self.schemas.iter_mut().find(|one| one.name == schema) {
            Some(schema) => schema.objects.push(object),
            None => self.schemas.push(Schema {
                name: schema.to_owned(),
                objects: vec![object],
            }),
        }
    }

    /// Has the schema a name is looked for in first, and each kind of object together.
    pub fn sort(&mut self) {
        let first = self.looks_in.clone().unwrap_or_default();
        let place = |one: &Schema| (one.name != first, one.name.clone());
        self.schemas.sort_by_key(place);
        for schema in &mut self.schemas {
            schema.objects.sort_by_key(|object| object.kind);
        }
    }
}

#[derive(Debug, Clone, Default, PartialEq, Serialize)]
pub struct Schema {
    pub name: String,
    pub objects: Vec<Object>,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Serialize)]
pub enum Kind {
    Table,
    View,
    Function,
    Sequence,
}

#[derive(Debug, Clone, PartialEq, Serialize)]
pub struct Object {
    pub name: String,
    pub kind: Kind,
    /// How many rows it has, as the server takes it.
    pub rows: Option<u64>,
    pub columns: Vec<Field>,
    pub keys: Vec<Key>,
    pub references: Vec<Reference>,
    pub indexes: Vec<Index>,
}

impl Object {
    /// One with nothing known of it but its name and kind.
    pub fn named(name: impl Into<String>, kind: Kind) -> Self {
        Self {
            name: name.into(),
            kind,
            rows: None,
            columns: Vec::new(),
            keys: Vec::new(),
            references: Vec::new(),
            indexes: Vec::new(),
        }
    }

    /// It has the key `name`, and `column` is the next of its columns.
    pub fn keyed(&mut self, name: String, primary: bool, column: String) {
        match self.keys.last_mut() {
            Some(key) if key.name.as_ref() == Some(&name) => key.columns.push(column),
            _ => self.keys.push(Key {
                name: Some(name),
                primary,
                columns: vec![column],
            }),
        }
    }

    /// The same for the index `name`.
    pub fn indexed(&mut self, name: String, unique: bool, column: String) {
        match self.indexes.last_mut() {
            Some(index) if index.name == name => index.columns.push(column),
            _ => self.indexes.push(Index {
                name,
                unique,
                columns: vec![column],
            }),
        }
    }

    /// The same for the reference `name`, whose `column` is the column `other` of the table
    /// `to`.
    pub fn refers(&mut self, name: String, column: String, to: String, other: String) {
        match self.references.last_mut() {
            Some(reference) if reference.name == name => {
                reference.columns.push(column);
                reference.to.push(other);
            }
            _ => self.references.push(Reference {
                name,
                columns: vec![column],
                table: to,
                to: vec![other],
            }),
        }
    }
}

/// The words of a row of a database's own catalogue, where it has as many as are wanted.
pub fn words<const N: usize>(row: Vec<Option<String>>) -> Option<[String; N]> {
    let words: Option<Vec<String>> = row.into_iter().collect();
    words?.try_into().ok()
}

#[derive(Debug, Clone, PartialEq, Serialize)]
pub struct Field {
    pub name: String,
    pub declared: String,
}

#[derive(Debug, Clone, PartialEq, Serialize)]
pub struct Key {
    pub name: Option<String>,
    pub primary: bool,
    pub columns: Vec<String>,
}

#[derive(Debug, Clone, PartialEq, Serialize)]
pub struct Reference {
    /// What the database calls it, by which its columns are put together.
    #[serde(skip)]
    pub name: String,
    pub columns: Vec<String>,
    pub table: String,
    pub to: Vec<String>,
}

#[derive(Debug, Clone, PartialEq, Serialize)]
pub struct Index {
    pub name: String,
    pub unique: bool,
    pub columns: Vec<String>,
}
