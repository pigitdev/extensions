use super::*;

/// A database that does what a statement says: `write` changes a row, `make` ends the
/// transaction it is in first, `sly` writes though its word does not say so, `wrong` is
/// refused and `lost` ends the connection. The rest give as many rows as they name.
#[derive(Default)]
struct Fake {
    is_open: bool,
    /// What it was asked, in order.
    asked: Vec<String>,
}

impl Database for Fake {
    const REFUSES: bool = true;

    fn open(_: &Connection) -> Result<Self> {
        Ok(Self::default())
    }
    fn cancel(&self) -> Cancel {
        Box::new(|| {})
    }
    fn test(&mut self) -> Result<String> {
        Ok("Fake 1".into())
    }
    fn contents(&mut self) -> Result<Contents> {
        Ok(Contents::default())
    }
    fn begin(&mut self, reads: bool) -> Result<()> {
        self.asked
            .push(if reads { "begin read" } else { "begin" }.into());
        self.is_open = true;
        Ok(())
    }
    fn commit(&mut self) -> Result<()> {
        self.asked.push("commit".into());
        self.is_open = false;
        Ok(())
    }
    fn is_idle(&mut self) -> bool {
        !self.is_open
    }
    fn one(&mut self, statement: &Statement, rows: &mut Rows<'_>) -> Result<Option<u64>> {
        let sql = statement.sql.as_str();
        self.asked.push(sql.into());
        let said = |code: &str| {
            Err(Error::Said(Said {
                code: code.into(),
                words: format!("{sql} is refused"),
                at: Some(3),
            }))
        };
        match first_word(sql).as_str() {
            "WRITE" => Ok(Some(1)),
            "MAKE" => {
                self.is_open = false;
                if sql.contains("wrong") {
                    return said("1");
                }
                Ok(None)
            }
            "BEGIN" => {
                self.is_open = true;
                Ok(None)
            }
            "COMMIT" | "ROLLBACK" => {
                self.is_open = false;
                Ok(None)
            }
            "SLY" => said("writes"),
            "WRONG" => said("1"),
            "LOST" => Err(Error::Lost("It is gone.".into())),
            _ => {
                rows.gives(Vec::new());
                let many = sql.parse().unwrap_or(1);
                (0..many).all(|number| rows.take(vec![Cell::Integer(number)]));
                Ok(None)
            }
        }
    }
    fn means(said: &Said) -> Means {
        match said.code.as_str() {
            "writes" => Means::Writes,
            _ => Means::Another,
        }
    }
    fn writes(sql: &str) -> bool {
        matches!(first_word(sql).as_str(), "WRITE" | "MAKE")
    }
    fn is_of_a_transaction(sql: &str) -> bool {
        matches!(first_word(sql).as_str(), "BEGIN" | "COMMIT" | "ROLLBACK")
    }
    fn ends_by_itself(sql: &str) -> bool {
        first_word(sql) == "MAKE"
    }
}

/// What the database was asked, what was told, and how the run ended.
fn run_of(
    statements: &[&str],
    may_write: bool,
    is_read_only: bool,
) -> (Vec<String>, Vec<Told>, Ended) {
    let statements = statements.iter().map(|sql| Statement {
        sql: (*sql).into(),
        blanks: Vec::new(),
    });
    let ask = Run {
        statements: statements.collect(),
        most: 1_000,
        may_write,
    };
    let (mut fake, mut told) = (Fake::default(), Vec::new());
    let stopped = AtomicBool::new(false);
    let ended = run(&mut fake, &ask, is_read_only, &stopped, &mut |one| {
        told.push(one);
    });
    (fake.asked, told, ended)
}

fn fails(ended: Ended) -> Failed {
    match ended {
        Ended::Failed(failed) => failed,
        other => panic!("{other:?}"),
    }
}

#[test]
fn what_writes_asks_first_and_nothing_is_done_before_that() {
    let (asked, told, ended) = run_of(&["1", "write", "make"], false, false);
    assert_eq!((asked.len(), told.len()), (0, 0));
    assert_eq!(ended, Ended::Writes(vec![1, 2]));
    // the database says it of one whose words do not
    assert_eq!(
        run_of(&["1", "sly"], false, false).2,
        Ended::Writes(vec![1])
    );
}

#[test]
fn a_connection_that_only_reads_is_never_written_whoever_says_that_it_may_be() {
    let (asked, _, ended) = run_of(&["1", "write"], true, true);
    assert!(asked.is_empty());
    let failed = fails(ended);
    assert_eq!(
        (failed.statement, failed.said.as_str()),
        (Some(1), ONLY_READ)
    );
    // what would end the transaction that only reads is not asked at all
    let (asked, _, ended) = run_of(&["commit", "sly"], true, true);
    assert_eq!(asked, ["begin read", "sly"]);
    assert_eq!(fails(ended).statement, Some(1));
}

#[test]
fn one_run_is_one_transaction_but_for_what_the_database_ends_itself() {
    let (asked, _, ended) = run_of(&["write", "write"], true, false);
    assert_eq!(asked, ["begin", "write", "write", "commit"]);
    assert_eq!(ended, Ended::Done);
    let failed = fails(run_of(&["write", "wrong"], true, false).2);
    assert_eq!((failed.at, failed.kept), (Some(3), vec![]));
    // what was written before a `make` is kept by it, done or not
    let (asked, _, ended) = run_of(&["write", "make", "write", "wrong"], true, false);
    assert_eq!(asked, ["begin", "write", "make", "begin", "write", "wrong"]);
    assert_eq!(fails(ended).kept, [0, 1]);
    assert_eq!(
        fails(run_of(&["write", "make wrong"], true, false).2).kept,
        [0]
    );
}

#[test]
fn a_text_that_says_its_own_transactions_is_run_as_it_is_written() {
    let (asked, _, ended) = run_of(&["begin", "write", "commit", "wrong"], true, false);
    assert_eq!(asked, ["begin", "write", "commit", "wrong"]);
    assert_eq!(fails(ended).kept, [1]);
    let ended = run_of(&["begin", "write"], true, false).2;
    assert!(fails(ended).said.starts_with("It begins a transaction"));
    let ended = run_of(&["begin", "write", "rollback"], true, false).2;
    assert_eq!(ended, Ended::Done);
}

#[test]
fn a_connection_lost_as_something_was_being_kept_says_that_nobody_knows() {
    assert!(matches!(
        run_of(&["begin", "commit", "lost"], true, false).2,
        Ended::Unknown(_)
    ));
    assert_eq!(fails(run_of(&["lost"], true, false).2).said, "It is gone.");
}

#[test]
fn as_many_rows_are_given_as_are_wanted_with_a_word_that_there_are_more() {
    let rows = |told: &[Told]| -> (usize, Option<Cut>) {
        let given = told.iter().map(|one| match one {
            Told::Rows(_, rows) => rows.len(),
            _ => 0,
        });
        let cut = told.iter().find_map(|one| match one {
            Told::Done(_, done) => done.cut,
            _ => None,
        });
        (given.sum(), cut)
    };
    assert_eq!(rows(&run_of(&["1000"], false, false).1), (1_000, None));
    let (_, told, _) = run_of(&["1001"], false, false);
    assert_eq!(rows(&told), (1_000, Some(Cut::Rows)));
    // one without rows tells its columns all the same
    let (_, told, _) = run_of(&["0"], false, false);
    assert!(matches!(told[..], [Told::Gives(0, _), Told::Done(0, _)]));
}
