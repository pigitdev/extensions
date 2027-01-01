//! SQL Server for PiGit: what it is asked over a pipe is [`pigit_driver`]'s, and how SQL
//! Server does it is here.

mod cells;
mod contents;
mod run;
mod server;

fn main() {
    pigit_driver::answer::<server::Server>(env!("CARGO_PKG_VERSION"));
}
