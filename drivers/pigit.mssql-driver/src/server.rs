//! A connection to a SQL Server, as Microsoft's own library has it.

use std::sync::Arc;

use mssql_tds::connection::client_context::ClientContext;
use mssql_tds::connection::tds_client::{ExecuteOptions, ResultSet, StatementResult, TdsClient};
use mssql_tds::connection_provider::tds_connection_provider::TdsConnectionProvider;
use mssql_tds::core::{CancelHandle, EncryptionSetting};
use mssql_tds::datatypes::column_values::ColumnValues;
use mssql_tds::datatypes::sql_string::{EncodingType, SqlString};
use mssql_tds::datatypes::sqltypes::SqlType;
use mssql_tds::error::{Error as Tds, SqlErrorInfo};
use mssql_tds::message::parameters::rpc_parameters::{RpcParameter, StatusFlags};
use pigit_driver::wire::{Connection, Tls};
use pigit_driver::{Error, Result, Said};
use tokio::runtime::{Builder, Runtime};

/// What is said of a statement that was stopped: the library's own word, and no number of
/// the server's.
pub const STOPPED: &str = "stopped";
/// The most bytes of a text that a column of a limit holds; a longer one has a type of its own.
const SHORT: u16 = 8_000;

pub struct Server {
    runtime: Runtime,
    client: TdsClient,
    stop: Arc<CancelHandle>,
}

impl Server {
    pub fn open(to: &Connection) -> Result<Self> {
        let runtime = Builder::new_current_thread().enable_all().build()?;
        let mut context = ClientContext::default();
        context.user_name.clone_from(&to.user);
        context.password = to.password.clone().unwrap_or_default();
        context.database.clone_from(&to.database);
        context.application_name = "PiGit".into();
        context.connect_timeout = 10;
        // a connection that is lost has lost its transaction, which is said
        context.connect_retry_count = 0;
        // even one that is not encrypted has the password so
        context.encryption_options.mode = match to.tls {
            Tls::Off => EncryptionSetting::PreferOff,
            Tls::Encrypt | Tls::Verify => EncryptionSetting::On,
        };
        context.encryption_options.trust_server_certificate = to.tls != Tls::Verify;
        let at = format!("tcp:{},{}", to.host, to.port);
        let opened = runtime.block_on(TdsConnectionProvider {}.create_client(context, &at, None));
        match opened {
            Ok(client) => Ok(Self {
                runtime,
                client,
                stop: Arc::new(CancelHandle::new()),
            }),
            Err(error) => Err(unopened(error, to)),
        }
    }

    /// What ends what the server does for this connection.
    pub fn cancel(&self) -> impl Fn() + Send + 'static {
        let stop = Arc::clone(&self.stop);
        move || stop.cancel()
    }

    /// Has the server do `sql`, which is the driver's own: the rows it gave, as texts.
    pub fn ask(&mut self, sql: &str) -> Result<Vec<Vec<Option<String>>>> {
        let mut rows = Vec::new();
        let mut asked = self.begin(sql, &[])?;
        while let Some(row) = asked.row()? {
            rows.push(row.into_iter().map(|value| text_of(&value)).collect());
        }
        asked.end()?;
        Ok(rows)
    }

    /// Has the server do `sql`, with `values` in its blanks `@p1` and so on.
    pub fn begin(&mut self, sql: &str, values: &[&str]) -> Result<Asked<'_>> {
        let stop = self.stop.child_handle();
        let options = ExecuteOptions {
            cancel: Some(&stop),
            ..ExecuteOptions::default()
        };
        let begun = if values.is_empty() {
            // one without blanks is asked as it is, in no procedure
            let asked = self.client.execute(sql.to_owned(), options);
            self.runtime.block_on(asked)
        } else {
            let values = values.iter().enumerate().map(|(number, value)| {
                let name = Some(format!("@p{}", number + 1));
                RpcParameter::new(name, StatusFlags::NONE, parameter(value))
            });
            let asked =
                self.client
                    .execute_sp_executesql(sql.to_owned(), values.collect(), options);
            self.runtime.block_on(asked)
        };
        let begun = begun.map_err(said)?;
        Ok(Asked {
            server: self,
            stop,
            at: begun,
            changed: None,
        })
    }
}

/// A statement that the server does.
pub struct Asked<'a> {
    server: &'a mut Server,
    stop: CancelHandle,
    at: StatementResult,
    changed: Option<u64>,
}

impl Asked<'_> {
    /// Goes on to the first rows it gives: the columns of these, or none where it gives
    /// none.
    pub fn columns(&mut self) -> Result<Option<Vec<mssql_tds::query::metadata::ColumnMetadata>>> {
        loop {
            match &self.at {
                StatementResult::Rows => {
                    return Ok(Some(self.server.client.get_metadata().clone()));
                }
                StatementResult::NoRows { rows_affected } => {
                    self.changed = match (self.changed, rows_affected) {
                        (Some(before), Some(more)) => Some(before + more),
                        (before, more) => before.or(*more),
                    };
                }
                StatementResult::End => return Ok(None),
            }
            self.go_on()?;
        }
    }

    fn go_on(&mut self) -> Result<()> {
        let next = self.server.client.advance();
        self.at = self.server.runtime.block_on(next).map_err(said)?;
        Ok(())
    }

    /// The next row of the first rows it gives, or none once there are no more.
    pub fn row(&mut self) -> Result<Option<Vec<ColumnValues>>> {
        if self.at != StatementResult::Rows && self.columns()?.is_none() {
            return Ok(None);
        }
        let row = self.server.client.next_row();
        self.server.runtime.block_on(row).map_err(said)
    }

    /// Reads on to its end: how many rows it changed.
    pub fn end(mut self) -> Result<Option<u64>> {
        while self.at != StatementResult::End {
            self.go_on()?;
            if self.at != StatementResult::Rows {
                self.columns()?;
            }
        }
        Ok(self.changed)
    }

    /// Lets go of the rows that nobody wants, and of what it was still to do.
    pub fn leave(self) -> Result<()> {
        self.stop.cancel();
        let client = &mut self.server.client;
        match self.server.runtime.block_on(client.close_query()) {
            Ok(()) | Err(Tds::OperationCancelledError(_)) => Ok(()),
            Err(error) => Err(said(error)),
        }
    }
}

/// `value` as it goes in a blank. One that has no letter but those of ASCII is given as
/// such, so that a column of these is looked through by its index; the server makes of
/// either what it is compared with.
fn parameter(value: &str) -> SqlType {
    if value.is_ascii() {
        let text = Some(SqlString::new(value.into(), EncodingType::Utf8));
        return match u16::try_from(value.len()) {
            Ok(long) if long <= SHORT => SqlType::Varchar(text, SHORT),
            _ => SqlType::VarcharMax(text),
        };
    }
    let text = Some(SqlString::from_utf8_string(value.to_owned()));
    if value.encode_utf16().count() <= usize::from(SHORT / 2) {
        SqlType::NVarchar(text, SHORT / 2)
    } else {
        SqlType::NVarcharMax(text)
    }
}

/// A value of the driver's own questions, which are texts and numbers.
fn text_of(value: &ColumnValues) -> Option<String> {
    Some(match value {
        ColumnValues::String(text) => text.to_utf8_string(),
        ColumnValues::TinyInt(number) => number.to_string(),
        ColumnValues::SmallInt(number) => number.to_string(),
        ColumnValues::Int(number) => number.to_string(),
        ColumnValues::BigInt(number) => number.to_string(),
        ColumnValues::Bit(is) => u8::from(*is).to_string(),
        _ => return None,
    })
}

/// What the server or the library says, as every driver says it.
fn said(error: Tds) -> Error {
    match error {
        Tds::SqlServerError { diagnostics } => Error::Said(of_server(&diagnostics.errors)),
        Tds::OperationCancelledError(_) => Error::Said(Said {
            code: STOPPED.into(),
            words: "It was stopped.".into(),
            at: None,
        }),
        Tds::Io(error) => error.into(),
        error => Error::Lost(format!("The connection to the server failed: {error}")),
    }
}

/// The first of what the server says is what is wrong; the rest are mostly what came of it.
fn of_server(errors: &[SqlErrorInfo]) -> Said {
    let first = errors.first().cloned().unwrap_or_default();
    let mut words = first.message.clone();
    for other in errors.iter().skip(1).take(3) {
        words.push(' ');
        words.push_str(&other.message);
    }
    // what is wrong in a procedure is at no line of the statement
    let is_inside = first.proc_name.is_some_and(|name| !name.is_empty());
    let line = first.line_number.filter(|_| !is_inside);
    Said {
        code: first.number.to_string(),
        words,
        // the line, until it is looked for in the statement
        at: line.and_then(|line| usize::try_from(line).ok()),
    }
}

/// Why no connection was made, for a person.
fn unopened(error: Tds, to: &Connection) -> Error {
    let at = format!("{}:{}", to.host, to.port);
    let text = error.to_string();
    match error {
        Tds::SqlServerError { diagnostics } => Error::Said(Said {
            at: None,
            ..of_server(&diagnostics.errors)
        }),
        Tds::TlsError(_) | Tds::TlsHandshakeError { .. } => Error::Lost(format!(
            "The server's certificate does not do: {text}. Set TLS to Encrypt if you trust the server all the same."
        )),
        Tds::TimeoutError(_) => Error::Lost(format!("The server at {at} does not answer.")),
        _ if text.contains("refused") => Error::Lost(format!("No server answers at {at}.")),
        _ if text.contains("lookup") || text.contains("resolve") => {
            Error::Lost(format!("There is no server called {}.", to.host))
        }
        _ => Error::Lost(format!("The server at {at} cannot be reached: {text}")),
    }
}
