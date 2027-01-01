//! What a column holds and how a value of it is shown: as the server itself writes it.

use mysql_common::constants::{ColumnFlags, ColumnType};
use mysql_common::packets::Column;
use mysql_common::value::Value;
use pigit_driver::run;
use pigit_driver::wire::{self, Cell, Holds};

/// The letters of a column that has bytes and no letters.
const BYTES: u16 = 63;

pub fn column(of: &Column) -> wire::Column {
    wire::Column {
        name: of.name_str().into_owned(),
        declared: Some(declared(of)),
        holds: holds(of),
    }
}

fn holds(of: &Column) -> Holds {
    use ColumnType::*;
    match of.column_type() {
        MYSQL_TYPE_TINY | MYSQL_TYPE_SHORT | MYSQL_TYPE_LONG | MYSQL_TYPE_INT24
        | MYSQL_TYPE_LONGLONG | MYSQL_TYPE_YEAR | MYSQL_TYPE_BIT => Holds::Integer,
        MYSQL_TYPE_DECIMAL | MYSQL_TYPE_NEWDECIMAL | MYSQL_TYPE_FLOAT | MYSQL_TYPE_DOUBLE => {
            Holds::Real
        }
        MYSQL_TYPE_GEOMETRY => Holds::Bytes,
        MYSQL_TYPE_TINY_BLOB
        | MYSQL_TYPE_MEDIUM_BLOB
        | MYSQL_TYPE_LONG_BLOB
        | MYSQL_TYPE_BLOB
        | MYSQL_TYPE_VARCHAR
        | MYSQL_TYPE_VAR_STRING
        | MYSQL_TYPE_STRING
            if of.character_set() == BYTES =>
        {
            Holds::Bytes
        }
        _ => Holds::Text,
    }
}

/// The type of a column as a person writes it. The server says a text and its bytes by
/// one number, and a choice of words by the one of a text.
fn declared(of: &Column) -> String {
    use ColumnType::*;
    let or = |letters: &'static str, bytes: &'static str| {
        if holds(of) == Holds::Bytes {
            bytes
        } else {
            letters
        }
    };
    let name = match of.column_type() {
        _ if of.flags().contains(ColumnFlags::ENUM_FLAG) => "ENUM",
        _ if of.flags().contains(ColumnFlags::SET_FLAG) => "SET",
        MYSQL_TYPE_TINY => "TINYINT",
        MYSQL_TYPE_SHORT => "SMALLINT",
        MYSQL_TYPE_INT24 => "MEDIUMINT",
        MYSQL_TYPE_LONG => "INT",
        MYSQL_TYPE_LONGLONG => "BIGINT",
        MYSQL_TYPE_YEAR => "YEAR",
        MYSQL_TYPE_BIT => "BIT",
        MYSQL_TYPE_DECIMAL | MYSQL_TYPE_NEWDECIMAL => "DECIMAL",
        MYSQL_TYPE_FLOAT => "FLOAT",
        MYSQL_TYPE_DOUBLE => "DOUBLE",
        MYSQL_TYPE_DATE | MYSQL_TYPE_NEWDATE => "DATE",
        MYSQL_TYPE_TIME | MYSQL_TYPE_TIME2 => "TIME",
        MYSQL_TYPE_DATETIME | MYSQL_TYPE_DATETIME2 => "DATETIME",
        MYSQL_TYPE_TIMESTAMP | MYSQL_TYPE_TIMESTAMP2 => "TIMESTAMP",
        MYSQL_TYPE_JSON => "JSON",
        MYSQL_TYPE_GEOMETRY => "GEOMETRY",
        MYSQL_TYPE_STRING => or("CHAR", "BINARY"),
        MYSQL_TYPE_VARCHAR | MYSQL_TYPE_VAR_STRING => or("VARCHAR", "VARBINARY"),
        MYSQL_TYPE_TINY_BLOB | MYSQL_TYPE_MEDIUM_BLOB | MYSQL_TYPE_LONG_BLOB | MYSQL_TYPE_BLOB => {
            or("TEXT", "BLOB")
        }
        _ => "TEXT",
    };
    let is_whole = holds(of) == Holds::Integer || holds(of) == Holds::Real;
    let is_unsigned = of.flags().contains(ColumnFlags::UNSIGNED_FLAG);
    let is_plain = !matches!(of.column_type(), MYSQL_TYPE_YEAR | MYSQL_TYPE_BIT);
    if is_whole && is_unsigned && is_plain {
        format!("{name} UNSIGNED")
    } else {
        name.into()
    }
}

/// The cell of `value` of the column `of`.
pub fn read(value: Value, of: &Column) -> Cell {
    let bytes = match value {
        Value::NULL => return Cell::Null,
        Value::Bytes(bytes) => bytes,
        Value::Int(number) => return Cell::Integer(number),
        other => written(&other, of).into_bytes(),
    };
    if of.column_type() == ColumnType::MYSQL_TYPE_BIT {
        // its bits, the first of them the largest
        let bits = bytes
            .iter()
            .fold(0_u64, |bits, byte| bits << 8 | u64::from(*byte));
        return run::integer(bits.to_string());
    }
    if holds(of) == Holds::Bytes {
        return Cell::Bytes(bytes.len() as u64);
    }
    let text = String::from_utf8_lossy(&bytes).into_owned();
    match holds(of) {
        Holds::Integer => run::integer(text),
        Holds::Real => Cell::Number(text),
        Holds::Text | Holds::Bytes => run::text(text),
    }
}

/// A value that came by its parts, as the server writes it where it writes it itself.
fn written(value: &Value, of: &Column) -> String {
    let small = |micros: u32| {
        // none is said of a column that has none
        let digits = usize::from(of.decimals()).min(6);
        match digits {
            0 => String::new(),
            digits => format!(".{}", &format!("{micros:06}")[..digits]),
        }
    };
    match value {
        Value::UInt(number) => number.to_string(),
        Value::Float(number) => number.to_string(),
        Value::Double(number) => number.to_string(),
        Value::Date(year, month, day, hour, minute, second, micros) => {
            let day = format!("{year:04}-{month:02}-{day:02}");
            if of.column_type() == ColumnType::MYSQL_TYPE_DATE {
                return day;
            }
            format!("{day} {hour:02}:{minute:02}:{second:02}{}", small(*micros))
        }
        Value::Time(is_before, days, hours, minutes, seconds, micros) => {
            let sign = if *is_before { "-" } else { "" };
            let hours = days * 24 + u32::from(*hours);
            format!(
                "{sign}{hours:02}:{minutes:02}:{seconds:02}{}",
                small(*micros)
            )
        }
        Value::NULL | Value::Bytes(_) | Value::Int(_) => String::new(),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn of(kind: ColumnType) -> Column {
        Column::new(kind).with_character_set(45)
    }

    #[test]
    fn a_type_is_said_as_a_person_writes_it() {
        use ColumnType::*;
        let unsigned = of(MYSQL_TYPE_LONGLONG).with_flags(ColumnFlags::UNSIGNED_FLAG);
        assert_eq!(declared(&unsigned), "BIGINT UNSIGNED");
        assert_eq!(declared(&of(MYSQL_TYPE_BLOB)), "TEXT");
        let blob = of(MYSQL_TYPE_BLOB).with_character_set(BYTES);
        assert_eq!(
            (declared(&blob).as_str(), holds(&blob)),
            ("BLOB", Holds::Bytes)
        );
        let choice = of(MYSQL_TYPE_STRING).with_flags(ColumnFlags::ENUM_FLAG);
        assert_eq!(declared(&choice), "ENUM");
        // what is no letters to the server is a text all the same
        let json = of(MYSQL_TYPE_JSON).with_character_set(BYTES);
        assert_eq!(holds(&json), Holds::Text);
    }

    #[test]
    fn a_value_is_the_same_whether_it_came_as_text_or_by_its_parts() {
        use ColumnType::*;
        let text = |text: &str| Value::Bytes(text.into());
        let at = of(MYSQL_TYPE_DATETIME).with_decimals(3);
        let parts = Value::Date(2026, 12, 26, 9, 5, 0, 120_000);
        assert_eq!(read(parts, &at), read(text("2026-12-26 09:05:00.120"), &at));
        let day = of(MYSQL_TYPE_DATE);
        let parts = Value::Date(2026, 12, 26, 0, 0, 0, 0);
        assert_eq!(read(parts, &day), read(text("2026-12-26"), &day));
        let time = of(MYSQL_TYPE_TIME);
        let parts = Value::Time(true, 1, 2, 3, 4, 0);
        assert_eq!(read(parts, &time), read(text("-26:03:04"), &time));
        let whole = of(MYSQL_TYPE_LONG);
        assert_eq!(read(Value::Int(7), &whole), read(text("7"), &whole));
    }

    #[test]
    fn bits_are_the_number_they_make() {
        let bits = of(ColumnType::MYSQL_TYPE_BIT);
        assert_eq!(read(Value::Bytes(vec![1, 2]), &bits), Cell::Integer(258));
    }
}
