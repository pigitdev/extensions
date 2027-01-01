//! MySQL and MariaDB for PiGit: what it is asked over a pipe is [`pigit_driver`]'s, and
//! how these two do it is here.

mod cells;
mod contents;
mod run;
mod server;

fn main() {
    pigit_driver::answer::<server::Server>(env!("CARGO_PKG_VERSION"));
}
