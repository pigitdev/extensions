//! What a driver reads in a statement: its words, and where its blanks are.

use crate::wire::Blank;

/// The first word of a statement, in capitals.
pub fn first_word(sql: &str) -> String {
    let letters = sql.chars().take_while(char::is_ascii_alphabetic);
    letters.map(|letter| letter.to_ascii_uppercase()).collect()
}

/// The words of a statement, in capitals, those in its strings and comments with them.
pub fn words(sql: &str) -> impl Iterator<Item = String> {
    sql.split(|letter: char| !letter.is_ascii_alphanumeric() && letter != '_')
        .filter(|word| !word.is_empty())
        .map(str::to_ascii_uppercase)
}

/// `sql` without what is in its strings, its comments and its names in quotes, so that what
/// is left are words of the language and plain names.
pub fn bare(sql: &str) -> String {
    let mut text = String::with_capacity(sql.len());
    let mut rest = sql;
    while let Some(first) = rest.chars().next() {
        let (skip, end) = match first {
            '\'' | '"' | '`' => (first.len_utf8(), first.to_string()),
            '[' => (1, "]".to_owned()),
            '-' if rest.starts_with("--") => (2, "\n".to_owned()),
            '/' if rest.starts_with("/*") => (2, "*/".to_owned()),
            letter => {
                text.push(letter);
                rest = rest.get(letter.len_utf8()..).unwrap_or_default();
                continue;
            }
        };
        text.push(' ');
        let inside = rest.get(skip..).unwrap_or_default();
        // a quote that is doubled ends one and begins another
        rest = match inside.split_once(end.as_str()) {
            Some((_, rest)) => rest,
            None => "",
        };
    }
    text
}

/// Where the word `name` is in `sql`, from the byte `from` on.
pub fn word_at(sql: &str, from: usize, name: &str) -> Option<usize> {
    let is_word = |letter: char| letter.is_alphanumeric() || letter == '_';
    let rest = sql.get(from..).filter(|_| !name.is_empty())?;
    let places = rest.match_indices(name).map(|(at, _)| from + at);
    places.into_iter().find(|at| {
        let before = sql.get(..*at).and_then(|sql| sql.chars().next_back());
        let after = sql
            .get(at + name.len()..)
            .and_then(|sql| sql.chars().next());
        !before.is_some_and(is_word) && !after.is_some_and(is_word)
    })
}

/// The byte at which the line of this number of `sql` begins, from one.
pub fn line_at(sql: &str, line: usize) -> usize {
    let before = sql.split_inclusive('\n').take(line.saturating_sub(1));
    before.map(str::len).sum()
}

/// `sql` with each blank as the server has it, `$1` or `?`, which `named` says of its
/// number from one, and what goes in each. One that is there twice is two of them, as
/// each can be of its own type.
pub fn filled<'a>(
    sql: &str,
    blanks: &'a [Blank],
    named: impl Fn(usize) -> String,
) -> (String, Vec<&'a str>) {
    let (mut text, mut values, mut from) = (String::with_capacity(sql.len()), Vec::new(), 0);
    for blank in blanks {
        let Some(before) = sql.get(from..blank.from) else {
            continue;
        };
        values.push(blank.value.as_str());
        text.push_str(before);
        text.push_str(&named(values.len()));
        from = blank.to;
    }
    text.push_str(sql.get(from..).unwrap_or_default());
    (text, values)
}

/// Where in `sql` the byte `at` of what [`filled`] made of it is.
pub fn place(sql: &str, blanks: &[Blank], named: impl Fn(usize) -> String, at: usize) -> usize {
    let (mut left, mut from) = (at, 0);
    for (number, blank) in blanks.iter().enumerate() {
        let before = blank.from.saturating_sub(from);
        if left < before {
            return from + left;
        }
        left -= before;
        let name = named(number + 1).len();
        if left < name {
            return blank.from;
        }
        left -= name;
        from = blank.to;
    }
    (from + left).min(sql.len())
}

/// The byte at which the letter of this number of `text` is, from one.
pub fn byte_of(text: &str, letter: usize) -> usize {
    let mut letters = text.char_indices();
    letters
        .nth(letter.saturating_sub(1))
        .map_or(text.len(), |(at, _)| at)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn blank(sql: &str, name: &str, value: &str) -> Blank {
        let from = sql.find(name).unwrap();
        Blank {
            from,
            to: from + name.len(),
            value: value.into(),
        }
    }

    #[test]
    fn blanks_are_numbered_and_a_place_after_them_is_found_again() {
        let sql = "select 'ü', :a, name from x where b = :from and c";
        let blanks = [blank(sql, ":a", "1"), blank(sql, ":from", "2")];
        let named = |number| format!("${number}");
        let (text, values) = filled(sql, &blanks, named);
        assert_eq!(text, "select 'ü', $1, name from x where b = $2 and c");
        assert_eq!(values, ["1", "2"]);
        for word in ["name", "from x", "and c"] {
            let at = place(sql, &blanks, named, text.find(word).unwrap());
            assert!(sql[at..].starts_with(word), "{word} at {at}");
        }
        let second = place(sql, &blanks, named, text.find("$2").unwrap());
        assert_eq!(second, blanks[1].from);
        assert_eq!(place(sql, &blanks, named, 900), sql.len());
        assert_eq!(
            filled(sql, &blanks, |_| "?".into()).0.matches('?').count(),
            2
        );
    }

    #[test]
    fn what_is_in_quotes_and_comments_is_no_word_of_the_language() {
        let sql = "select 'it''s; delete' as [a drop], \"into\" -- update\nfrom a /* merge */ b";
        let words: Vec<_> = words(&bare(sql)).collect();
        assert_eq!(words, ["SELECT", "AS", "FROM", "A", "B"]);
        assert_eq!(bare("select 'unended").trim(), "select");
    }

    #[test]
    fn a_word_is_found_by_itself_and_from_a_line_on() {
        let sql = "select renamed\nfrom named, a.named";
        assert_eq!(word_at(sql, 0, "named"), Some(20));
        assert_eq!(word_at(sql, 21, "named"), Some(29));
        assert_eq!(word_at(sql, 0, "other"), None);
        assert_eq!((line_at(sql, 1), line_at(sql, 2)), (0, 15));
    }

    #[test]
    fn a_letter_is_found_by_its_number_over_those_of_two_bytes() {
        assert_eq!(byte_of("üa", 1), 0);
        assert_eq!(byte_of("üa", 2), 2);
        assert_eq!(byte_of("üa", 9), 3);
    }
}
