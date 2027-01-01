//! What a column holds and how a value of it is shown: as the server's own programs write it.

use mssql_tds::datatypes::column_values::{ColumnValues, SqlDateTime2, SqlTime};
use mssql_tds::datatypes::sqldatatypes::TdsDataType;
use mssql_tds::query::metadata::ColumnMetadata;
use pigit_driver::run;
use pigit_driver::wire::{self, Cell, Holds};

/// The days from the first of January of the year 1 to that of 1900, from which the older
/// types count.
const TO_1900: i64 = 693_595;

pub fn column(of: &ColumnMetadata) -> wire::Column {
    let (declared, holds) = kind(of);
    wire::Column {
        name: of.column_name.clone(),
        declared: Some(declared.into()),
        holds,
    }
}

/// The type of a column as a person writes it, and what it holds. One that can be empty is
/// said by a type of several lengths.
fn kind(of: &ColumnMetadata) -> (&'static str, Holds) {
    use Holds::{Bytes, Integer, Real, Text};
    use TdsDataType as T;
    let long = of.type_info.length;
    match of.data_type {
        T::Int1 => ("TINYINT", Integer),
        T::Int2 => ("SMALLINT", Integer),
        T::Int4 => ("INT", Integer),
        T::Int8 => ("BIGINT", Integer),
        T::IntN => match long {
            1 => ("TINYINT", Integer),
            2 => ("SMALLINT", Integer),
            8 => ("BIGINT", Integer),
            _ => ("INT", Integer),
        },
        T::Bit | T::BitN => ("BIT", Integer),
        T::Decimal | T::DecimalN => ("DECIMAL", Real),
        T::Numeric | T::NumericN => ("NUMERIC", Real),
        T::Flt4 => ("REAL", Real),
        T::FltN if long == 4 => ("REAL", Real),
        T::Flt8 | T::FltN => ("FLOAT", Real),
        T::Money4 => ("SMALLMONEY", Real),
        T::MoneyN if long == 4 => ("SMALLMONEY", Real),
        T::Money | T::MoneyN => ("MONEY", Real),
        T::DateTim4 => ("SMALLDATETIME", Text),
        T::DateTimeN if long == 4 => ("SMALLDATETIME", Text),
        T::DateTime | T::DateTimeN => ("DATETIME", Text),
        T::DateN => ("DATE", Text),
        T::TimeN => ("TIME", Text),
        T::DateTime2N => ("DATETIME2", Text),
        T::DateTimeOffsetN => ("DATETIMEOFFSET", Text),
        T::Guid => ("UNIQUEIDENTIFIER", Text),
        T::VarChar | T::BigVarChar => ("VARCHAR", Text),
        T::Char | T::BigChar => ("CHAR", Text),
        T::NVarChar => ("NVARCHAR", Text),
        T::NChar => ("NCHAR", Text),
        T::Text => ("TEXT", Text),
        T::NText => ("NTEXT", Text),
        T::Xml => ("XML", Text),
        T::Json => ("JSON", Text),
        T::Vector => ("VECTOR", Text),
        T::SsVariant => ("SQL_VARIANT", Text),
        T::VarBinary | T::BigVarBinary => ("VARBINARY", Bytes),
        T::Binary | T::BigBinary => ("BINARY", Bytes),
        T::Image => ("IMAGE", Bytes),
        T::Udt => ("CLR TYPE", Bytes),
        _ => ("UNKNOWN", Text),
    }
}

pub fn read(value: ColumnValues) -> Cell {
    use ColumnValues as V;
    match value {
        V::Null => Cell::Null,
        V::TinyInt(number) => Cell::Integer(number.into()),
        V::SmallInt(number) => Cell::Integer(number.into()),
        V::Int(number) => Cell::Integer(number.into()),
        V::BigInt(number) => Cell::Integer(number),
        V::Bit(is) => Cell::Integer(is.into()),
        V::Real(number) => Cell::Number(number.to_string()),
        V::Float(number) => Cell::Number(number.to_string()),
        V::Decimal(number) | V::Numeric(number) => Cell::Number(number.to_string()),
        V::SmallMoney(money) => Cell::Number(amount(money.int_val.into())),
        V::Money(money) => {
            // the half with the larger digits comes by itself
            let low = i64::from(money.lsb_part) & 0xffff_ffff;
            Cell::Number(amount(i64::from(money.msb_part) << 32 | low))
        }
        V::String(text) => run::text(text.to_utf8_string()),
        V::Xml(xml) => run::text(xml.as_string()),
        V::Json(json) => run::text(String::from_utf8_lossy(&json.bytes).into_owned()),
        V::Vector(vector) => run::text(format!("{vector:?}")),
        V::Uuid(id) => Cell::Text(id.to_string().to_uppercase()),
        V::Bytes(bytes) => Cell::Bytes(bytes.len() as u64),
        V::Date(date) => Cell::Text(day(date.get_days().into())),
        V::Time(time) => Cell::Text(clock(&time)),
        V::DateTime2(at) => Cell::Text(moment(&at)),
        V::DateTimeOffset(at) => {
            // it comes as the time of Greenwich, and is shown as its own place has it
            let minutes = i64::from(at.offset);
            let sign = if minutes < 0 { '-' } else { '+' };
            let (hours, rest) = (minutes.abs() / 60, minutes.abs() % 60);
            let here = moved(&at.datetime2, minutes);
            Cell::Text(format!("{here} {sign}{hours:02}:{rest:02}"))
        }
        V::DateTime(at) => {
            // three hundredths of a second, which are shown as thousandths
            let millis = (u64::from(at.time) * 10 + 1) / 3;
            let day = day(TO_1900 + i64::from(at.days));
            Cell::Text(format!("{day} {}", time_of(millis * 1_000_000, 3)))
        }
        V::SmallDateTime(at) => {
            let day = day(TO_1900 + i64::from(at.days));
            let seconds = u64::from(at.time) * 60;
            Cell::Text(format!("{day} {}", time_of(seconds * NANOS, 0)))
        }
    }
}

const NANOS: u64 = 1_000_000_000;
const DAY: i64 = 24 * 60;

/// An amount of ten thousandths.
fn amount(of: i64) -> String {
    let sign = if of < 0 { "-" } else { "" };
    let of = of.unsigned_abs();
    format!("{sign}{}.{:04}", of / 10_000, of % 10_000)
}

fn clock(time: &SqlTime) -> String {
    time_of(nanos(time), time.scale)
}

/// How long after midnight `time` is. The library calls what it has nanoseconds, and has as
/// many as the server sends: one for each hundred of them.
fn nanos(time: &SqlTime) -> u64 {
    time.time_nanoseconds * 100
}

/// The time of day `nanos` after midnight, with this many digits after the second.
fn time_of(nanos: u64, digits: u8) -> String {
    let (seconds, rest) = (nanos / NANOS, nanos % NANOS);
    let (minutes, seconds) = (seconds / 60, seconds % 60);
    let whole = format!("{:02}:{:02}:{seconds:02}", minutes / 60, minutes % 60);
    let rest = format!("{rest:09}");
    match rest.get(..usize::from(digits)) {
        Some(digits) if !digits.is_empty() => format!("{whole}.{digits}"),
        _ => whole,
    }
}

fn moment(at: &SqlDateTime2) -> String {
    format!("{} {}", day(at.days.into()), clock(&at.time))
}

/// The moment `minutes` after `at`.
fn moved(at: &SqlDateTime2, minutes: i64) -> String {
    let minute = 60 * NANOS;
    let nanos = nanos(&at.time);
    let (past, rest) = (nanos / minute, nanos % minute);
    let minutes = i64::try_from(past).unwrap_or_default() + minutes;
    let days = i64::from(at.days) + minutes.div_euclid(DAY);
    let past = u64::try_from(minutes.rem_euclid(DAY)).unwrap_or_default();
    let time = time_of(past * minute + rest, at.time.scale);
    format!("{} {time}", day(days))
}

/// The day this many after the first of January of the year 1, by the calendar that is kept
/// today.
fn day(after: i64) -> String {
    // the year is taken to begin in March, so that the day it can have more is its last
    let days = after + 306;
    let era = days.div_euclid(146_097);
    let of_era = days.rem_euclid(146_097);
    let year = (of_era - of_era / 1_460 + of_era / 36_524 - of_era / 146_096) / 365;
    let of_year = of_era - (365 * year + year / 4 - year / 100);
    let month = (5 * of_year + 2) / 153;
    let day = of_year - (153 * month + 2) / 5 + 1;
    let month = if month < 10 { month + 3 } else { month - 9 };
    let year = year + era * 400 + i64::from(month <= 2);
    format!("{year:04}-{month:02}-{day:02}")
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_day_is_found_by_how_many_came_before_it() {
        assert_eq!(day(0), "0001-01-01");
        assert_eq!(day(TO_1900), "1900-01-01");
        assert_eq!(day(TO_1900 + 46_380), "2026-12-26");
        assert_eq!(day(730_178), "2000-02-29");
        assert_eq!(day(3_652_058), "9999-12-31");
    }

    #[test]
    fn a_time_has_as_many_digits_as_its_type() {
        let nanos = (10 * 3_600 + 5 * 60 + 9) * NANOS + 120_000_000;
        assert_eq!(time_of(nanos, 0), "10:05:09");
        assert_eq!(time_of(nanos, 3), "10:05:09.120");
        assert_eq!(time_of(nanos, 7), "10:05:09.1200000");
    }

    #[test]
    fn a_time_of_another_place_is_shown_as_that_place_has_it() {
        let at = SqlDateTime2 {
            days: u32::try_from(TO_1900).unwrap() + 46_380,
            time: SqlTime {
                time_nanoseconds: 23 * 3_600 * NANOS / 100,
                scale: 0,
            },
        };
        assert_eq!(moved(&at, 120), "2026-12-27 01:00:00");
        assert_eq!(moved(&at, -24 * 60), "2026-12-25 23:00:00");
    }

    #[test]
    fn money_is_shown_to_its_last_digit() {
        assert_eq!(amount(125_000), "12.5000");
        assert_eq!(amount(-1), "-0.0001");
        assert_eq!(amount(i64::MIN), "-922337203685477.5808");
    }
}
