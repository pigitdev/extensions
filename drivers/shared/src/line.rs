//! The line to a server: over the network, encrypted or not, or to one of this computer
//! by a file.

use std::io::{self, Read, Write};
use std::net::{TcpStream, ToSocketAddrs};
use std::sync::Arc;
use std::time::Duration;

use rustls::pki_types::ServerName;

use crate::error::{Error, Result, lost};
use crate::tls;

/// How long a server is waited for to take the line.
const PATIENCE: Duration = Duration::from_secs(10);

/// Said of a server that has no TLS.
pub const TAKES_NO_TLS: &str =
    "The server takes no encrypted connection. Set TLS to Off if you trust the network between.";

pub enum Line {
    Tcp(TcpStream),
    Tls(Box<rustls::StreamOwned<rustls::ClientConnection, TcpStream>>),
    #[cfg(unix)]
    Socket(std::os::unix::net::UnixStream),
}

impl Read for Line {
    fn read(&mut self, buf: &mut [u8]) -> io::Result<usize> {
        match self {
            Self::Tcp(line) => line.read(buf),
            Self::Tls(line) => line.read(buf),
            #[cfg(unix)]
            Self::Socket(line) => line.read(buf),
        }
    }
}

impl Write for Line {
    fn write(&mut self, buf: &[u8]) -> io::Result<usize> {
        match self {
            Self::Tcp(line) => line.write(buf),
            Self::Tls(line) => line.write(buf),
            #[cfg(unix)]
            Self::Socket(line) => line.write(buf),
        }
    }

    fn flush(&mut self) -> io::Result<()> {
        match self {
            Self::Tcp(line) => line.flush(),
            Self::Tls(line) => line.flush(),
            #[cfg(unix)]
            Self::Socket(line) => line.flush(),
        }
    }
}

impl Line {
    /// The line to the server of this computer that answers at the file `path`.
    #[cfg(unix)]
    pub fn socket(path: &str) -> Result<Self> {
        match std::os::unix::net::UnixStream::connect(path) {
            Ok(line) => Ok(Self::Socket(line)),
            Err(error) => lost(format!("No server answers at {path}: {error}")),
        }
    }

    #[cfg(not(unix))]
    pub fn socket(path: &str) -> Result<Self> {
        lost(format!("No server answers at {path}."))
    }

    /// The line to `host`, which is not encrypted yet.
    pub fn open(host: &str, port: u16) -> Result<Self> {
        let Ok(places) = (host, port).to_socket_addrs() else {
            return lost(format!("There is no server called {host}."));
        };
        let at = format!("{host}:{port}");
        let mut why = None;
        for place in places {
            match TcpStream::connect_timeout(&place, PATIENCE) {
                Ok(line) => {
                    line.set_nodelay(true)?;
                    return Ok(Self::Tcp(line));
                }
                Err(error) => why = Some(error),
            }
        }
        match why {
            Some(error) if error.kind() == io::ErrorKind::ConnectionRefused => {
                lost(format!("No server answers at {at}."))
            }
            Some(error) if error.kind() == io::ErrorKind::TimedOut => {
                lost(format!("The server at {at} does not answer."))
            }
            Some(error) => lost(format!("The server at {at} cannot be reached: {error}")),
            None => lost(format!("There is no server called {host}.")),
        }
    }

    /// The same line, encrypted from here: to `host` by its certificate, or to
    /// whichever server answers.
    pub fn encrypted(self, host: &str, is_verified: bool) -> Result<Self> {
        let Self::Tcp(line) = self else {
            return Ok(self);
        };
        let Ok(name) = ServerName::try_from(host.to_owned()) else {
            return lost(format!("{host} is no name a certificate can have."));
        };
        let config = tls::config(is_verified).map_err(Error::Lost)?;
        let session = rustls::ClientConnection::new(Arc::new(config), name)
            .map_err(|error| Error::Lost(error.to_string()))?;
        let mut line = rustls::StreamOwned::new(session, line);
        // the handshake is made here, so that what is wrong with it is said as such
        while line.conn.is_handshaking() {
            if let Err(error) = line.conn.complete_io(&mut line.sock) {
                return lost(tls::why(&error));
            }
        }
        Ok(Self::Tls(Box::new(line)))
    }

    pub fn is_encrypted(&self) -> bool {
        matches!(self, Self::Tls(_))
    }

    /// Whether it goes through a file of this computer, and over no network.
    pub fn is_a_socket(&self) -> bool {
        !matches!(self, Self::Tcp(_) | Self::Tls(_))
    }
}

/// Whether `host` is this computer.
pub fn is_here(host: &str) -> bool {
    host.starts_with('/') || matches!(host, "localhost" | "127.0.0.1" | "::1")
}
