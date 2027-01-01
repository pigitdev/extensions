//! What a column holds and how a value of it is shown.

use duckdb::arrow::array::Array;
use duckdb::arrow::datatypes::{DataType, Field};
use duckdb::arrow::util::display::{ArrayFormatter, FormatOptions};
use pigit_driver::run;
use pigit_driver::wire::{self, Cell, Holds};

/// A moment as DuckDB writes it, with as many digits after the second as it has.
const MOMENT: &str = "%Y-%m-%d %H:%M:%S%.f";
const MOMENT_THERE: &str = "%Y-%m-%d %H:%M:%S%.f%:z";

/// How a value is written: what cannot be is an error of its own, and no cell.
pub fn options() -> FormatOptions<'static> {
    FormatOptions::new()
        .with_timestamp_format(Some(MOMENT))
        .with_datetime_format(Some(MOMENT))
        .with_timestamp_tz_format(Some(MOMENT_THERE))
        .with_time_format(Some("%H:%M:%S%.f"))
}

pub fn column(of: &Field) -> wire::Column {
    wire::Column {
        name: of.name().clone(),
        declared: Some(declared(of.data_type())),
        holds: holds(of.data_type()),
    }
}

fn holds(of: &DataType) -> Holds {
    match of {
        // the widest whole number comes as a decimal without a fraction
        kind if kind.is_integer() => Holds::Integer,
        DataType::Decimal128(38, 0) => Holds::Integer,
        kind if kind.is_numeric() => Holds::Real,
        DataType::Binary | DataType::LargeBinary | DataType::BinaryView => Holds::Bytes,
        _ => Holds::Text,
    }
}

/// The type of a column as a person writes it.
fn declared(of: &DataType) -> String {
    match of {
        DataType::Boolean => "BOOLEAN",
        DataType::Int8 => "TINYINT",
        DataType::Int16 => "SMALLINT",
        DataType::Int32 => "INTEGER",
        DataType::Int64 => "BIGINT",
        DataType::UInt8 => "UTINYINT",
        DataType::UInt16 => "USMALLINT",
        DataType::UInt32 => "UINTEGER",
        DataType::UInt64 => "UBIGINT",
        DataType::Decimal128(38, 0) => "HUGEINT",
        DataType::Decimal128(..) | DataType::Decimal256(..) => "DECIMAL",
        DataType::Float16 | DataType::Float32 => "FLOAT",
        DataType::Float64 => "DOUBLE",
        DataType::Utf8 | DataType::LargeUtf8 | DataType::Utf8View => "VARCHAR",
        DataType::Binary | DataType::LargeBinary | DataType::BinaryView => "BLOB",
        DataType::Date32 | DataType::Date64 => "DATE",
        DataType::Time32(_) | DataType::Time64(_) => "TIME",
        DataType::Timestamp(_, None) => "TIMESTAMP",
        DataType::Timestamp(_, Some(_)) => "TIMESTAMPTZ",
        DataType::Interval(_) | DataType::Duration(_) => "INTERVAL",
        DataType::Dictionary(..) => "ENUM",
        DataType::Struct(_) => "STRUCT",
        DataType::Map(..) => "MAP",
        DataType::Union(..) => "UNION",
        DataType::List(of) | DataType::LargeList(of) | DataType::FixedSizeList(of, _) => {
            return format!("{}[]", declared(of.data_type()));
        }
        DataType::Null => "NULL",
        _ => "VALUE",
    }
    .into()
}

/// The cell of the value at `row` of `array`, which `written` writes.
pub fn read(array: &dyn Array, written: &ArrayFormatter<'_>, row: usize) -> Cell {
    if array.is_null(row) {
        return Cell::Null;
    }
    let text = written.value(row).to_string();
    match holds(array.data_type()) {
        Holds::Integer => run::integer(text),
        Holds::Real => Cell::Number(text),
        // two letters for each
        Holds::Bytes => Cell::Bytes(text.len() as u64 / 2),
        Holds::Text => run::text(text),
    }
}
