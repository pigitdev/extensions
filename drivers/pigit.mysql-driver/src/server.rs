//! A connection to a MySQL or MariaDB server: how a person signs in, and the packets both
//! sides send. Packets are as [`mysql_common`] reads and writes them.

use std::io::{self, Read, Write};
use std::sync::Arc;

use bytes::BytesMut;
use mysql_common::auth::plugins::{AuthProc, ChallengeResponsePlugin, Context};
use mysql_common::constants::{CapabilityFlags, StatusFlags};
use mysql_common::io::ParseBuf;
use mysql_common::packets::{
    AuthMoreData, AuthPlugin, AuthSwitchRequest, Column, ComStmtClose,
    ComStmtExecuteRequestBuilder, CommonOkPacket, ErrPacket, HandshakePacket, HandshakeResponse,
    OkPacketDeserializer, OldEofPacket, SslRequest, StmtPacket,
};
use mysql_common::proto::codec::PacketCodec;
use mysql_common::proto::{Binary, MySerialize, Text};
use mysql_common::row::RowDeserializer;
use mysql_common::value::{ServerSide, Value};
use pigit_driver::error::{Result, lost};
use pigit_driver::line::{Line, TAKES_NO_TLS, is_here};
use pigit_driver::wire::{Connection, Tls};
use pigit_driver::{Error, Said};

/// The largest packet either side may send: as large as they go.
const LARGEST: usize = 1024 * 1024 * 1024;
/// The letters of both sides, `utf8mb4_general_ci`: each of the two servers knows it.
const LETTERS: u8 = 45;

const QUERY: u8 = 0x03;
const PING: u8 = 0x0e;
const PREPARE: u8 = 0x16;

const NO_SUCH_SIGN_IN: &str = "The server asks for a kind of sign-in this driver does not have.";

/// What the server has for a statement.
pub type Columns = Arc<[Column]>;

pub struct Server {
    line: Line,
    received: BytesMut,
    codec: PacketCodec,
    to: Connection,
    /// The server's number for this connection.
    number: u32,
    version: String,
    can: CapabilityFlags,
    status: StatusFlags,
    /// It refused something since it said its status.
    refused: bool,
    /// How many rows what it did last changed.
    changed: u64,
    /// How many rows it gives of a statement at most.
    pub most: Option<usize>,
}

/// What a way to sign in reads.
struct Who<'a> {
    password: &'a str,
    nonce: &'a [u8],
    is_encrypted: bool,
    is_here: bool,
}

impl Context for &Who<'_> {
    fn pass(&self) -> &[u8] {
        self.password.as_bytes()
    }
    fn is_ipc_transport(&self) -> bool {
        self.is_here
    }
    fn is_tls_transport(&self) -> bool {
        self.is_encrypted
    }
    fn scramble(&self) -> &[u8] {
        self.nonce
    }
    fn server_key_pem(&self) -> Option<&[u8]> {
        None
    }
}

impl Server {
    pub fn open(to: &Connection) -> Result<Self> {
        let mut codec = PacketCodec::default();
        codec.max_allowed_packet = LARGEST;
        let line = if to.host.starts_with('/') {
            Line::socket(&to.host)?
        } else {
            Line::open(&to.host, to.port)?
        };
        let mut server = Self {
            line,
            received: BytesMut::new(),
            codec,
            to: to.clone(),
            number: 0,
            version: String::new(),
            can: CapabilityFlags::empty(),
            status: StatusFlags::empty(),
            refused: false,
            changed: 0,
            most: None,
        };
        let greeting = server.receive()?;
        if greeting.first() == Some(&0xff) {
            return Err(server.said(&greeting));
        }
        let greeting: HandshakePacket<'_> = ParseBuf(&greeting).parse(())?;
        server.number = greeting.connection_id();
        server.version = named(&greeting.server_version_str());
        server.can = greeting.capabilities()
            & (CapabilityFlags::CLIENT_PROTOCOL_41
                | CapabilityFlags::CLIENT_SECURE_CONNECTION
                | CapabilityFlags::CLIENT_LONG_PASSWORD
                | CapabilityFlags::CLIENT_LONG_FLAG
                | CapabilityFlags::CLIENT_TRANSACTIONS
                | CapabilityFlags::CLIENT_MULTI_RESULTS
                | CapabilityFlags::CLIENT_PS_MULTI_RESULTS
                | CapabilityFlags::CLIENT_PLUGIN_AUTH
                | CapabilityFlags::CLIENT_PLUGIN_AUTH_LENENC_CLIENT_DATA);
        if to.tls != Tls::Off && !server.line.is_a_socket() {
            if !greeting
                .capabilities()
                .contains(CapabilityFlags::CLIENT_SSL)
            {
                return lost(TAKES_NO_TLS);
            }
            server.can |= CapabilityFlags::CLIENT_SSL;
            let largest = u32::try_from(LARGEST).unwrap_or(u32::MAX);
            server.send(&SslRequest::new(server.can, largest, LETTERS))?;
            server.line = server.line.encrypted(&to.host, to.tls == Tls::Verify)?;
        }
        let plugin = greeting.auth_plugin();
        let plugin = plugin.unwrap_or(AuthPlugin::MysqlNativePassword);
        server.sign_in(plugin, greeting.nonce())?;
        Ok(server)
    }

    /// Who answers, and in which version: `MySQL 8.4.3`, `MariaDB 11.8.2`.
    pub fn version(&self) -> &str {
        &self.version
    }

    /// What ends what the server does for this connection, asked through another.
    pub fn cancel(&self) -> impl Fn() + Send + 'static {
        let (to, number) = (self.to.clone(), self.number);
        move || {
            if let Ok(mut other) = Self::open(&to) {
                let _ = other.ask(&format!("KILL QUERY {number}"));
            }
        }
    }

    fn sign_in(&mut self, plugin: AuthPlugin<'_>, mut nonce: Vec<u8>) -> Result<()> {
        let to = self.to.clone();
        // one that is not there is none that the server would take
        let password = to.password.as_deref().unwrap_or_default();
        let mut steps = self.steps(&plugin)?;
        let data = self.step(&mut steps, password, &nonce, &nonce)?;
        let largest = u32::try_from(LARGEST).unwrap_or(u32::MAX);
        let database = (!to.database.is_empty()).then_some(to.database.as_bytes());
        let response = HandshakeResponse::new(
            Some(data.unwrap_or_default()),
            (8, 0, 0),
            Some(to.user.as_bytes()),
            database,
            Some(plugin.borrow()),
            self.can,
            None,
            largest,
        );
        if database.is_some() {
            self.can |= CapabilityFlags::CLIENT_CONNECT_WITH_DB;
        }
        self.send(&response)?;
        loop {
            let packet = self.receive()?;
            let data = match packet.first() {
                Some(0x00) => return self.done(&packet),
                Some(0xff) => {
                    let error = self.said(&packet);
                    return Err(match error {
                        Error::Said(said) if said.code == "1045" && to.password.is_none() => {
                            Error::Lost(format!(
                                "{} asks for a password, and none is kept.",
                                to.host
                            ))
                        }
                        error => error,
                    });
                }
                Some(0x01) => {
                    let more: AuthMoreData<'_> = ParseBuf(&packet).parse(())?;
                    self.step(&mut steps, password, &nonce, more.data())?
                }
                Some(0xfe) if packet.len() > 1 => {
                    let other: AuthSwitchRequest<'_> = ParseBuf(&packet).parse(())?;
                    steps = self.steps(&other.auth_plugin())?;
                    nonce = other.plugin_data().to_vec();
                    self.step(&mut steps, password, &nonce, &nonce)?
                }
                _ => return lost(NO_SUCH_SIGN_IN),
            };
            if let Some(data) = data {
                self.write(&data)?;
            }
        }
    }

    /// The steps of a way to sign in that this driver has.
    fn steps(&self, plugin: &AuthPlugin<'_>) -> Result<AuthProc> {
        match plugin {
            AuthPlugin::MysqlClearPassword
                if !self.line.is_encrypted() && !is_here(&self.to.host) =>
            {
                lost("The server asks for the password in the open. Turn TLS on to send it.")
            }
            // its hash is one that is broken since long
            AuthPlugin::MysqlOldPassword | AuthPlugin::Parsec => lost(NO_SUCH_SIGN_IN),
            plugin => plugin
                .init()
                .map_err(|_| Error::Lost(NO_SUCH_SIGN_IN.into())),
        }
    }

    fn step(
        &self,
        steps: &mut AuthProc,
        password: &str,
        nonce: &[u8],
        challenge: &[u8],
    ) -> Result<Option<Vec<u8>>> {
        let who = Who {
            password,
            nonce,
            is_encrypted: self.line.is_encrypted(),
            is_here: self.line.is_a_socket(),
        };
        let step = steps.run(&who, challenge);
        let step = step.map_err(|error| Error::Lost(format!("The sign-in failed: {error}")))?;
        Ok(step.data().map(<[u8]>::to_vec))
    }

    fn write(&mut self, packet: &[u8]) -> Result<()> {
        let mut out = BytesMut::new();
        let encoded = self.codec.encode(&mut &*packet, &mut out);
        encoded.map_err(|error| Error::Lost(error.to_string()))?;
        self.line.write_all(&out)?;
        self.line.flush()?;
        Ok(())
    }

    fn send(&mut self, packet: &impl MySerialize) -> Result<()> {
        let mut bytes = Vec::new();
        packet.serialize(&mut bytes);
        self.write(&bytes)
    }

    fn command(&mut self, command: u8, text: &str) -> Result<()> {
        self.codec.reset_seq_id();
        let mut bytes = Vec::with_capacity(text.len() + 1);
        bytes.push(command);
        bytes.extend_from_slice(text.as_bytes());
        self.write(&bytes)
    }

    fn receive(&mut self) -> Result<Vec<u8>> {
        let mut packet = Vec::new();
        loop {
            let whole = self.codec.decode(&mut self.received, &mut packet);
            if whole.map_err(|error| Error::Lost(error.to_string()))? {
                return Ok(packet);
            }
            let mut more = [0; 16 * 1024];
            let read = self.line.read(&mut more)?;
            if read == 0 {
                return Err(io::Error::from(io::ErrorKind::UnexpectedEof).into());
            }
            self.received.extend_from_slice(&more[..read]);
        }
    }

    /// Reads that what was asked is done.
    fn done(&mut self, packet: &[u8]) -> Result<()> {
        let done: OkPacketDeserializer<'_, CommonOkPacket> = ParseBuf(packet).parse(self.can)?;
        let done = done.into_inner();
        self.changed = done.affected_rows();
        self.status = done.status_flags();
        self.refused = false;
        Ok(())
    }

    /// Reads the end of the columns or the rows, where `packet` is that.
    fn is_end(&mut self, packet: &[u8]) -> Result<bool> {
        if packet.first() != Some(&0xfe) || packet.len() >= 9 {
            return Ok(false);
        }
        let end: OkPacketDeserializer<'_, OldEofPacket> = ParseBuf(packet).parse(self.can)?;
        self.status = end.into_inner().status_flags();
        self.refused = false;
        Ok(true)
    }

    fn said(&mut self, packet: &[u8]) -> Error {
        self.refused = true;
        let read: io::Result<ErrPacket<'_>> = ParseBuf(packet).parse(self.can);
        match read {
            Ok(ErrPacket::Error(error)) => Error::Said(Said {
                code: error.error_code().to_string(),
                words: error.message_str().into_owned(),
                at: None,
            }),
            Ok(ErrPacket::Progress(_)) => Error::Lost("The server said something else.".into()),
            Err(error) => error.into(),
        }
    }

    /// Whether the server is in no transaction.
    pub fn is_idle(&mut self) -> bool {
        // what it refused says nothing of that
        if self.refused && self.ping().is_err() {
            return false;
        }
        !self.status.contains(StatusFlags::SERVER_STATUS_IN_TRANS)
    }

    fn ping(&mut self) -> Result<()> {
        self.command(PING, "")?;
        let packet = self.receive()?;
        self.done(&packet)
    }

    /// Has the server do `sql`, which is the driver's own: the rows it gave.
    pub fn ask(&mut self, sql: &str) -> Result<Vec<Vec<Option<String>>>> {
        self.command(QUERY, sql)?;
        let mut rows = Vec::new();
        if let Some(columns) = self.columns()? {
            while let Some(row) = self.row(&columns, false)? {
                let cells = row.into_iter().map(|cell| match cell {
                    Value::Bytes(text) => Some(String::from_utf8_lossy(&text).into_owned()),
                    _ => None,
                });
                rows.push(cells.collect());
            }
        }
        Ok(rows)
    }

    /// Has the server do `sql`: what comes of it is read with [`Self::columns`].
    pub fn query(&mut self, sql: &str) -> Result<()> {
        self.command(QUERY, sql)
    }

    /// The same with `values` in its blanks: the server's number for the statement, which
    /// is let go with [`Self::close`].
    pub fn execute(&mut self, sql: &str, values: &[&str]) -> Result<u32> {
        self.command(PREPARE, sql)?;
        let packet = self.receive()?;
        if packet.first() == Some(&0xff) {
            return Err(self.said(&packet));
        }
        let made: StmtPacket = ParseBuf(&packet).parse(())?;
        for many in [made.num_params(), made.num_columns()] {
            if many > 0 {
                while !{
                    let packet = self.receive()?;
                    self.is_end(&packet)?
                } {}
            }
        }
        let values: Vec<Value> = values
            .iter()
            .map(|value| Value::Bytes(value.as_bytes().to_vec()))
            .collect();
        let (request, _) = ComStmtExecuteRequestBuilder::new(made.statement_id()).build(&values);
        self.codec.reset_seq_id();
        self.send(&request)?;
        Ok(made.statement_id())
    }

    pub fn close(&mut self, statement: u32) -> Result<()> {
        self.codec.reset_seq_id();
        self.send(&ComStmtClose::new(statement))
    }

    /// The columns of what comes next, or none where it gives no rows.
    pub fn columns(&mut self) -> Result<Option<Columns>> {
        let packet = self.receive()?;
        let many = match packet.first() {
            Some(0x00) => return self.done(&packet).map(|()| None),
            Some(0xff) => return Err(self.said(&packet)),
            // it asks for a file of this computer, which it is not given
            Some(0xfb) => {
                self.write(&[])?;
                let packet = self.receive()?;
                return match packet.first() {
                    Some(0xff) => Err(self.said(&packet)),
                    _ => lost("LOAD DATA LOCAL is not run here."),
                };
            }
            _ => ParseBuf(&packet).checked_eat_lenenc_int(),
        };
        let mut columns = Vec::new();
        for _ in 0..many.unwrap_or_default() {
            let packet = self.receive()?;
            columns.push(ParseBuf(&packet).parse::<Column>(())?);
        }
        let end = self.receive()?;
        self.is_end(&end)?;
        Ok(Some(columns.into()))
    }

    /// The next row, or none once there are no more.
    pub fn row(&mut self, columns: &Columns, is_binary: bool) -> Result<Option<Vec<Value>>> {
        let packet = self.receive()?;
        if packet.first() == Some(&0xff) {
            return Err(self.said(&packet));
        }
        if self.is_end(&packet)? {
            return Ok(None);
        }
        let mut packet = ParseBuf(&packet);
        let row = if is_binary {
            packet
                .parse::<RowDeserializer<ServerSide, Binary>>(columns.clone())?
                .into_inner()
        } else {
            packet
                .parse::<RowDeserializer<ServerSide, Text>>(columns.clone())?
                .into_inner()
        };
        Ok(Some(row.unwrap()))
    }

    /// Whether what was asked gives more than this, as a procedure does.
    pub fn has_more(&self) -> bool {
        self.status
            .contains(StatusFlags::SERVER_MORE_RESULTS_EXISTS)
    }

    /// How many rows what it did last changed.
    pub fn changed(&self) -> u64 {
        self.changed
    }
}

/// Who a server is by what it says of its version: `8.4.3`, `11.8.2-MariaDB-ubu2404`, and
/// `5.5.5-10.6.18-MariaDB` of one that has older programs take it for MySQL.
fn named(says: &str) -> String {
    let Some((before, _)) = says.split_once("-MariaDB") else {
        let version = says.split(['-', '+', ' ']).next().unwrap_or(says);
        return format!("MySQL {version}");
    };
    let version = before.rsplit('-').next().unwrap_or(before);
    format!("MariaDB {version}")
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_server_is_known_by_what_it_says_of_its_version() {
        assert_eq!(named("8.4.3"), "MySQL 8.4.3");
        assert_eq!(named("8.0.40-0ubuntu0.24.04.1"), "MySQL 8.0.40");
        assert_eq!(named("11.8.2-MariaDB-ubu2404"), "MariaDB 11.8.2");
        assert_eq!(named("5.5.5-10.6.18-MariaDB-log"), "MariaDB 10.6.18");
    }
}
