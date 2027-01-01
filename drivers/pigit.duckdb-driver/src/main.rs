//! DuckDB for PiGit: what it is asked over a pipe is [`pigit_driver`]'s, and how DuckDB does
//! it is here. There is no server: the database is a file, or none, and then what is asked
//! is asked of the files of the folder the driver is started in.

mod cells;
mod contents;
mod file;
mod run;

fn main() {
    pigit_driver::answer::<file::File>(env!("CARGO_PKG_VERSION"));
}
