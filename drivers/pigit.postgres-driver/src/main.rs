//! PostgreSQL for PiGit: what it is asked over a pipe is [`pigit_driver`]'s, and how
//! PostgreSQL does it is here.

mod contents;
mod run;
mod server;

fn main() {
    pigit_driver::answer::<server::Server>(env!("CARGO_PKG_VERSION"));
}
