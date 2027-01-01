//! What every driver of a database does the same. PiGit starts a driver for one
//! question, tells it where the database is over its standard input and hears what
//! comes of it over its standard output ([`wire`]). It keeps nothing: what it was told,
//! the password among it, goes as it ends. Where it fails, that one question does.
//!
//! A driver is a [`Database`] and a `main` that calls [`answer`].

pub mod error;
pub mod line;
pub mod run;
pub mod text;
pub mod tls;
pub mod wire;

use std::io::{self, BufRead, Write};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex, PoisonError};

pub use error::{Error, Result, Said};
pub use run::{Database, Means, Rows};
use wire::{Ask, Ended, FORMAT, Reply, Request};

/// Ends what a database does, from another thread.
pub type Cancel = Box<dyn Fn() + Send>;

/// Ends what is done, once PiGit says so or is gone.
#[derive(Default)]
struct Stop {
    stopped: AtomicBool,
    cancel: Mutex<Option<Cancel>>,
}

impl Stop {
    fn listen(self: Arc<Self>) {
        std::thread::spawn(move || {
            let mut line = String::new();
            // the end of the input is PiGit's own
            let _ = io::stdin().lock().read_line(&mut line);
            self.stopped.store(true, Ordering::SeqCst);
            let cancel = self.cancel.lock().unwrap_or_else(PoisonError::into_inner);
            if let Some(cancel) = &*cancel {
                cancel();
            }
        });
    }

    fn over(&self, cancel: Cancel) {
        *self.cancel.lock().unwrap_or_else(PoisonError::into_inner) = Some(cancel);
    }
}

fn say(reply: &Reply) {
    let mut line = serde_json::to_vec(reply).unwrap_or_default();
    line.push(b'\n');
    let mut out = io::stdout().lock();
    if out.write_all(&line).and_then(|()| out.flush()).is_err() {
        // nobody listens any more
        std::process::exit(1);
    }
}

/// Answers the one question on the standard input, by a driver of this version.
pub fn answer<D: Database>(version: &str) {
    if std::env::args().nth(1).as_deref() == Some("--version") {
        println!("{version} (format {FORMAT})");
        return;
    }
    let mut line = String::new();
    let read = io::stdin().lock().read_line(&mut line);
    let request = read
        .map_err(|error| error.to_string())
        .and_then(|_| serde_json::from_str::<Request>(&line).map_err(|error| error.to_string()));
    let request = match request {
        Ok(request) if request.format == FORMAT => request,
        Ok(_) => {
            return say(&Reply::Failed(
                "This driver is of another version of PiGit.".into(),
            ));
        }
        // it says where in the line it is wrong, and nothing of what is there
        Err(why) => {
            return say(&Reply::Failed(format!(
                "The driver was asked something else: {why}"
            )));
        }
    };
    let stop = Arc::new(Stop::default());
    stop.clone().listen();
    let is_run = matches!(request.ask, Ask::Run(_));
    let mut database = match D::open(&request.connection) {
        Ok(database) => database,
        Err(error) if is_run => return say(&Reply::Ended(run::whole(&error))),
        Err(error) => return say(&Reply::Failed(error.to_string())),
    };
    stop.over(database.cancel());
    let failed = |error: Error| Reply::Failed(error.to_string());
    let reply = match &request.ask {
        Ask::Test => database.test().map_or_else(failed, Reply::Tested),
        Ask::Contents => database.contents().map_or_else(failed, Reply::Contents),
        Ask::Run(_) if stop.stopped.load(Ordering::SeqCst) => {
            Reply::Ended(Ended::Stopped { kept: Vec::new() })
        }
        Ask::Run(ask) => {
            let is_read_only = request.connection.read_only;
            let mut tell = |told| say(&Reply::Told(told));
            let stopped = &stop.stopped;
            Reply::Ended(run::run(
                &mut database,
                ask,
                is_read_only,
                stopped,
                &mut tell,
            ))
        }
    };
    say(&reply);
}
