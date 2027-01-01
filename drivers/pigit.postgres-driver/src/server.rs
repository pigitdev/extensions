//! A connection to a PostgreSQL server: its line, how a person signs in, and the
//! messages both sides send (protocol 3.0). What it gives comes as text, as the
//! server writes it, so a type nobody thought of is shown as well.

use std::collections::HashMap;
use std::io::{self, Read, Write};

use bytes::BytesMut;
use fallible_iterator::FallibleIterator;
use pigit_driver::error::{Result, lost};
use pigit_driver::line::{Line, TAKES_NO_TLS, is_here};
use pigit_driver::wire::{self, Tls};
use pigit_driver::{Error, Said};
use postgres_protocol::authentication::{md5_hash, sasl};
use postgres_protocol::message::backend::{self, ErrorFields, Message};
use postgres_protocol::message::frontend;

/// The line to the server a connection says, encrypted where it is to be.
fn line(to: &wire::Connection) -> Result<Line> {
    if to.host.starts_with('/') {
        return Line::socket(&format!("{}/.s.PGSQL.{}", to.host, to.port));
    }
    let mut line = Line::open(&to.host, to.port)?;
    if to.tls == Tls::Off {
        return Ok(line);
    }
    let mut asked = BytesMut::new();
    frontend::ssl_request(&mut asked);
    line.write_all(&asked)?;
    let mut answer = [0];
    line.read_exact(&mut answer)?;
    if answer != *b"S" {
        return lost(TAKES_NO_TLS);
    }
    line.encrypted(&to.host, to.tls == Tls::Verify)
}

/// Ends what a connection does, from another thread.
#[derive(Clone)]
pub struct Cancel {
    to: wire::Connection,
    process: i32,
    secret: i32,
}

impl Cancel {
    /// Asks the server to end it. Where that cannot be asked it goes on.
    pub fn cancel(&self) {
        let Ok(mut line) = line(&self.to) else {
            return;
        };
        let mut asked = BytesMut::new();
        frontend::cancel_request(self.process, self.secret, &mut asked);
        let _ = line.write_all(&asked).and_then(|()| line.flush());
        // the server ends the line once it took it
        let _ = line.read(&mut [0]);
    }
}

/// A column a statement gives.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Column {
    pub name: String,
    /// Its type, by the server's number for it.
    pub of: u32,
}

/// What came of a statement so far.
#[derive(Debug)]
pub enum Came {
    Row(Vec<Option<String>>),
    /// It gave as many rows as it was asked for, and has more.
    More,
    /// It is done, and changed this many rows where it is one that does.
    Done(Option<u64>),
}

pub struct Server {
    line: Line,
    received: BytesMut,
    send: BytesMut,
    cancel: Cancel,
    version: String,
    /// The server is in a transaction, or in one that failed.
    state: u8,
    /// The names of the types that came and this driver does not know.
    pub types: HashMap<u32, String>,
}

impl Server {
    pub fn open(to: &wire::Connection) -> Result<Self> {
        let line = line(to)?;
        let mut server = Self {
            line,
            received: BytesMut::new(),
            send: BytesMut::new(),
            cancel: Cancel {
                to: to.clone(),
                process: 0,
                secret: 0,
            },
            version: String::new(),
            state: b'I',
            types: HashMap::new(),
        };
        let about = [
            ("user", to.user.as_str()),
            ("database", to.database.as_str()),
            ("application_name", "PiGit"),
            ("client_encoding", "UTF8"),
            ("DateStyle", "ISO"),
        ];
        frontend::startup_message(about, &mut server.send)?;
        server.flush()?;
        server.sign_in(to)?;
        loop {
            match server.receive()? {
                Message::BackendKeyData(key) => {
                    server.cancel.process = key.process_id();
                    server.cancel.secret = key.secret_key();
                }
                Message::ReadyForQuery(ready) => {
                    server.state = ready.status();
                    return Ok(server);
                }
                Message::ErrorResponse(body) => return Err(Error::Said(said(body.fields())?)),
                _ => {}
            }
        }
    }

    pub fn cancel(&self) -> Cancel {
        self.cancel.clone()
    }

    /// The server's version, as it says it: `17.2`.
    pub fn version(&self) -> &str {
        &self.version
    }

    pub fn is_idle(&self) -> bool {
        self.state == b'I'
    }

    fn sign_in(&mut self, to: &wire::Connection) -> Result<()> {
        let password = |server: &str| match &to.password {
            Some(password) => Ok(password.clone()),
            None => lost(format!("{server} asks for a password, and none is kept.")),
        };
        loop {
            match self.receive()? {
                Message::AuthenticationOk => return Ok(()),
                Message::AuthenticationCleartextPassword => {
                    if !self.line.is_encrypted() && !is_here(&to.host) {
                        return lost(
                            "The server asks for the password in the open. Turn TLS on to send it.",
                        );
                    }
                    let password = password(&to.host)?;
                    frontend::password_message(password.as_bytes(), &mut self.send)?;
                    self.flush()?;
                }
                Message::AuthenticationMd5Password(body) => {
                    let password = password(&to.host)?;
                    let hash = md5_hash(to.user.as_bytes(), password.as_bytes(), body.salt());
                    frontend::password_message(hash.as_bytes(), &mut self.send)?;
                    self.flush()?;
                }
                Message::AuthenticationSasl(body) => {
                    let mut known = body.mechanisms();
                    let mut is_known = false;
                    while let Some(one) = known.next()? {
                        is_known |= one == sasl::SCRAM_SHA_256;
                    }
                    if !is_known {
                        return lost(
                            "The server asks for a kind of sign-in this driver does not have.",
                        );
                    }
                    self.scram(&password(&to.host)?)?;
                }
                Message::ErrorResponse(body) => return Err(Error::Said(said(body.fields())?)),
                _ => {
                    return lost(
                        "The server asks for a kind of sign-in this driver does not have.",
                    );
                }
            }
        }
    }

    fn scram(&mut self, password: &str) -> Result<()> {
        let mut scram =
            sasl::ScramSha256::new(password.as_bytes(), sasl::ChannelBinding::unsupported());
        frontend::sasl_initial_response(sasl::SCRAM_SHA_256, scram.message(), &mut self.send)?;
        self.flush()?;
        match self.receive()? {
            Message::AuthenticationSaslContinue(body) => scram.update(body.data())?,
            Message::ErrorResponse(body) => return Err(Error::Said(said(body.fields())?)),
            _ => return lost("The server ended the sign-in."),
        }
        frontend::sasl_response(scram.message(), &mut self.send)?;
        self.flush()?;
        match self.receive()? {
            Message::AuthenticationSaslFinal(body) => Ok(scram.finish(body.data())?),
            Message::ErrorResponse(body) => Err(Error::Said(said(body.fields())?)),
            _ => lost("The server ended the sign-in."),
        }
    }

    fn flush(&mut self) -> Result<()> {
        self.line.write_all(&self.send)?;
        self.line.flush()?;
        self.send.clear();
        Ok(())
    }

    /// The next message, but for those a server sends when it likes.
    fn receive(&mut self) -> Result<Message> {
        loop {
            match Message::parse(&mut self.received)? {
                Some(Message::ParameterStatus(body)) => {
                    if body.name()? == "server_version" {
                        self.version = body.value()?.to_owned();
                    }
                }
                Some(Message::NoticeResponse(_) | Message::NotificationResponse(_)) => {}
                Some(message) => return Ok(message),
                None => {
                    let mut more = [0; 16 * 1024];
                    let read = self.line.read(&mut more)?;
                    if read == 0 {
                        return Err(io::Error::from(io::ErrorKind::UnexpectedEof).into());
                    }
                    self.received.extend_from_slice(&more[..read]);
                }
            }
        }
    }

    /// Reads on to where the server waits for the next question.
    fn settle(&mut self) -> Result<()> {
        loop {
            if let Message::ReadyForQuery(ready) = self.receive()? {
                self.state = ready.status();
                return Ok(());
            }
        }
    }

    /// The error of `body`, once the server waits for the next question.
    fn refused<T>(&mut self, body: &backend::ErrorResponseBody) -> Result<T> {
        let said = said(body.fields())?;
        self.settle()?;
        Err(Error::Said(said))
    }

    /// Has the server do `sql`, which is the driver's own: the rows it gave.
    pub fn ask(&mut self, sql: &str) -> Result<Vec<Vec<Option<String>>>> {
        frontend::query(sql, &mut self.send)?;
        self.flush()?;
        let mut rows = Vec::new();
        loop {
            match self.receive()? {
                Message::DataRow(row) => rows.push(cells(&row)?),
                Message::ReadyForQuery(ready) => {
                    self.state = ready.status();
                    return Ok(rows);
                }
                Message::ErrorResponse(body) => return self.refused(&body),
                _ => {}
            }
        }
    }

    /// Has the server read `sql`, where `$1` and so on are blanks: the columns it
    /// will give, or none where it gives no rows.
    pub fn prepare(&mut self, sql: &str) -> Result<Option<Vec<Column>>> {
        frontend::parse("", sql, [], &mut self.send)?;
        frontend::describe(b'S', "", &mut self.send)?;
        frontend::flush(&mut self.send);
        self.flush()?;
        loop {
            match self.receive()? {
                Message::RowDescription(body) => {
                    let columns = body
                        .fields()
                        .map(|field| {
                            Ok(Column {
                                name: field.name().to_owned(),
                                of: field.type_oid(),
                            })
                        })
                        .collect()?;
                    return Ok(Some(columns));
                }
                Message::NoData => return Ok(None),
                Message::ErrorResponse(body) => {
                    frontend::sync(&mut self.send);
                    self.flush()?;
                    return self.refused(&body);
                }
                _ => {}
            }
        }
    }

    /// Puts `values` in the blanks of what was prepared.
    pub fn bind(&mut self, values: &[&str]) -> Result<()> {
        let put = |value: &&str, buf: &mut BytesMut| {
            buf.extend_from_slice(value.as_bytes());
            Ok(postgres_protocol::IsNull::No)
        };
        // every value goes as text and comes as text
        let bound = frontend::bind("", "", [0], values, put, [0], &mut self.send);
        match bound {
            Ok(()) => Ok(()),
            Err(frontend::BindError::Serialization(error)) => Err(error.into()),
            Err(frontend::BindError::Conversion(error)) => lost(error.to_string()),
        }
    }

    /// Has the server give the next `most` rows of what was bound, or do it where it
    /// gives none.
    pub fn execute(&mut self, most: i32) -> Result<()> {
        frontend::execute("", most, &mut self.send)?;
        frontend::flush(&mut self.send);
        self.flush()
    }

    /// What comes of it next.
    pub fn next(&mut self) -> Result<Came> {
        loop {
            match self.receive()? {
                Message::DataRow(row) => return Ok(Came::Row(cells(&row)?)),
                Message::PortalSuspended => return Ok(Came::More),
                Message::CommandComplete(body) => return Ok(Came::Done(changed(body.tag()?))),
                Message::EmptyQueryResponse => return Ok(Came::Done(None)),
                Message::CopyInResponse(_) => {
                    let why = "COPY from a program's input is not run here.";
                    frontend::copy_fail(why, &mut self.send)?;
                    frontend::sync(&mut self.send);
                    self.flush()?;
                    self.settle()?;
                    return Err(Error::Said(Said {
                        words: why.into(),
                        ..Said::default()
                    }));
                }
                Message::ErrorResponse(body) => {
                    frontend::sync(&mut self.send);
                    self.flush()?;
                    return self.refused(&body);
                }
                // what a COPY to a program's output gives is no row
                _ => {}
            }
        }
    }

    /// Ends the statement: what it changed outside a transaction stays from here.
    pub fn sync(&mut self) -> Result<()> {
        frontend::sync(&mut self.send);
        self.flush()?;
        loop {
            match self.receive()? {
                Message::ErrorResponse(body) => return self.refused(&body),
                Message::ReadyForQuery(ready) => {
                    self.state = ready.status();
                    return Ok(());
                }
                _ => {}
            }
        }
    }
}

fn cells(row: &backend::DataRowBody) -> Result<Vec<Option<String>>> {
    let bytes = row.buffer();
    let cell = |range: Option<std::ops::Range<usize>>| {
        let text = range.map(|range| bytes.get(range).unwrap_or_default());
        Ok(text.map(|text| String::from_utf8_lossy(text).into_owned()))
    };
    Ok(row.ranges().map(cell).collect()?)
}

/// How many rows the statement that ended with `tag` changed: `UPDATE 3`,
/// `INSERT 0 3`.
fn changed(tag: &str) -> Option<u64> {
    let mut words = tag.split(' ');
    let first = words.next()?;
    if !["INSERT", "UPDATE", "DELETE", "MERGE"].contains(&first) {
        return None;
    }
    words.next_back()?.parse().ok()
}

fn said(fields: ErrorFields<'_>) -> Result<Said> {
    let mut said = Said::default();
    let mut more = Vec::new();
    let mut fields = fields;
    while let Some(field) = fields.next()? {
        let value = String::from_utf8_lossy(field.value_bytes()).into_owned();
        match field.type_() {
            b'C' => said.code = value,
            b'M' => said.words = value,
            // the number of a letter, from one
            b'P' => said.at = value.parse().ok(),
            b'D' | b'H' => more.push(value),
            _ => {}
        }
    }
    // what it adds is mostly what helps: the column it takes to be meant
    for value in more {
        if !said.words.ends_with(['.', '?', '!']) {
            said.words.push('.');
        }
        said.words.push(' ');
        said.words.push_str(&value);
    }
    Ok(said)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_tag_says_how_many_rows_were_changed() {
        assert_eq!(changed("INSERT 0 3"), Some(3));
        assert_eq!(changed("UPDATE 12"), Some(12));
        assert_eq!(changed("SELECT 12"), None);
        assert_eq!(changed("CREATE TABLE"), None);
    }
}
