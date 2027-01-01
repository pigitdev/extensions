#!/usr/bin/env python3
"""Speaks to the built driver as PiGit does: `try.py <driver>`.

It makes a database in a folder of its own, asks the files beside it as well, and takes the
folder away again. No server is needed.
"""

import os
import pathlib
import sys
import tempfile

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "shared"))
from asks import Driver, filled, rows  # noqa: E402


def of(program, path):
    """The driver of the database at `path`; the folder's own files where it is empty."""
    driver = Driver(program, "duckdb://nobody@nowhere/")
    driver.connection.update(host="", port=0, user="", password=None, database=path)
    return driver


def check(driver):
    # a file that is not there is made as something is written in it, and not before
    [missing] = driver.ask("test")
    assert missing == {"failed": "There is no database at shop.duckdb yet."}, missing
    [answer] = driver.ask("contents")
    assert answer["contents"]["schemas"] == [], answer
    make = [
        "create table customers (id integer primary key, name varchar not null, city varchar)",
        "create type state as enum ('late', 'sent')",
        "create table orders (id bigint primary key, customer integer references customers (id), total decimal(9, 2), "
        "placed timestamp, day date, seen timestamptz, state state, tags varchar[], extra json, picture blob, paid boolean, "
        "ratio double, big hugeint)",
        "create index by_total on orders (total, placed)",
        "create view late as select * from orders where state = 'late'",
        "create sequence numbers",
        "create macro count_up(n) as n + 1",
        "insert into customers select i, 'c' || i, if(i % 2 = 0, 'Berlin', 'Oslo') from range(1, 5001) t(i)",
        "insert into orders values (1, 1, 12.50, '2026-12-26 10:00:00.12', '2026-12-26', '2026-12-26 10:00:00+00', 'late', "
        "['a', 'b'], '{\"a\": 1}', '\\x01\\x02'::blob, true, 0.5, 170141183460469231731687303715884105727), "
        "(2, 2, null, null, null, null, 'sent', null, null, null, false, null, null)",
    ]
    told, ended = driver.run("select 1", *make)
    assert (told, ended) == ([], {"Writes": list(range(1, len(make) + 1))}), ended
    assert not os.path.exists("shop.duckdb")
    told, ended = driver.run(*make, may_write=True)
    assert ended == "Done", ended
    assert told[-1]["Done"][1]["changed"] == 2, told[-1]
    [tested] = driver.ask("test")
    assert tested["tested"].startswith("DuckDB "), tested

    # rows by their types, the same with a blank and without
    plain = driver.run("set timezone = 'UTC'", "select * from orders order by id")
    blank = driver.run("set timezone = 'UTC'", filled("select * from orders where id > :id order by id", id="0"))
    for told, ended in (plain, blank):
        assert ended == "Done", ended
        [columns] = [one["Gives"][1] for one in told if "Gives" in one]
        assert [column["declared"] for column in columns] == [
            "BIGINT", "INTEGER", "DECIMAL", "TIMESTAMP", "DATE", "TIMESTAMPTZ", "ENUM", "VARCHAR[]", "VARCHAR", "BLOB",
            "BOOLEAN", "DOUBLE", "HUGEINT"], columns
        [first, second] = rows(told, 1)
        assert first == [1, 1, "12.50", "2026-12-26 10:00:00.120", "2026-12-26", "2026-12-26 10:00:00+00:00", "late",
                         "[a, b]", '{"a": 1}', 2, "true", "0.5", "170141183460469231731687303715884105727"], first
        assert second[2] == "Null" and second[10] == "false", second

    # blanks: each its own type, and never SQL
    by_city = "select count(*) from customers where city = :city and id > :id and name <> :city"
    told, ended = driver.run(filled(by_city, city="Berlin", id="100"))
    assert rows(told) == [[2450]], (told, ended)
    told, _ = driver.run(filled("select count(*) from customers where city = :city", city="x' or '1' = '1"))
    assert rows(told) == [[0]]
    _, ended = driver.run(filled("select 1 from customers where id = :id", id="many"))
    assert "many" in ended["Failed"]["said"], ended

    # as many rows as are wanted, and a word that there are more
    told, ended = driver.run("select id from customers order by id", "select 2", most=1200)
    assert len(rows(told)) == 1200 and rows(told, 1) == [[2]] and ended == "Done", ended
    assert [one["Done"][1]["cut"] for one in told if "Done" in one] == ["Rows", None]
    told, _ = driver.run("select id from customers where false")
    assert told[0]["Gives"][1][0]["declared"] == "INTEGER" and rows(told) == []

    # an error is at its place, over a blank and letters of two bytes
    wrong = filled("select 'ü', :a , nme from customers", a="1")
    _, ended = driver.run("select 1", wrong)
    failed = ended["Failed"]
    assert failed["statement"] == 1 and wrong["sql"].encode()[failed["at"]:].startswith(b"nme"), failed
    assert "LINE" not in failed["said"], failed

    # what does not say that it writes is found out by the database
    _, ended = driver.run("select 1", "select nextval('numbers')")
    assert ended == {"Writes": [1]}, ended
    # and one that fails leaves nothing of the run
    _, ended = driver.run("delete from orders", "create table made (id int)", "delete from nothing", may_write=True)
    assert ended["Failed"]["statement"] == 2 and ended["Failed"]["kept"] == [], ended
    assert rows(driver.run("select count(*) from orders")[0]) == [[2]]
    _, ended = driver.run("begin", "delete from orders where id = 2", "commit", "select x", may_write=True)
    assert ended["Failed"]["kept"] == [1], ended
    _, ended = driver.run("begin", "delete from orders", may_write=True)
    assert ended["Failed"]["said"].startswith("It begins a transaction"), ended
    assert rows(driver.run("select count(*) from orders")[0]) == [[1]]

    # a connection that is only read writes nothing, whatever the text says
    for sly in (["delete from orders"], ["commit", "delete from orders"], ["copy orders to 'out.csv'"],
                ["attach 'other.duckdb'"], ["explain analyze insert into customers values (9999, 'x', 'y')"]):
        _, ended = driver.run(*sly, may_write=True, read_only=True)
        assert "read only" in ended["Failed"]["said"] or "read-only" in ended["Failed"]["said"], ended
    assert rows(driver.run("select count(*) from orders")[0]) == [[1]] and not os.path.exists("out.csv")

    # it stops when it is told to
    slow = "select count(*) from range(1000000) a, range(1000000) b where a.range + b.range = 7"
    _, ended = driver.run(slow, stop_after=0.5)
    assert ended == {"Stopped": {"kept": []}}, ended
    _, ended = driver.run("delete from orders", slow, may_write=True, stop_after=0.5)
    assert ended == {"Stopped": {"kept": []}}, ended

    [answer] = driver.ask("contents")
    assert answer["contents"]["looks_in"] == "main", answer
    [main] = answer["contents"]["schemas"]
    names = [(one["kind"], one["name"]) for one in main["objects"]]
    assert names == [("Table", "customers"), ("Table", "orders"), ("View", "late"), ("Function", "count_up(n)"),
                     ("Sequence", "numbers")], names
    customers, orders = main["objects"][:2]
    assert customers["rows"] == 5000 and customers["columns"][1] == {"name": "name", "declared": "VARCHAR"}, customers
    assert orders["columns"][2] == {"name": "total", "declared": "DECIMAL(9,2)"}
    assert orders["keys"] == [{"name": None, "primary": True, "columns": ["id"]}], orders["keys"]
    assert orders["references"] == [{"columns": ["customer"], "table": "customers", "to": ["id"]}], orders["references"]
    assert orders["indexes"] == [{"name": "by_total", "unique": False, "columns": ["total", "placed"]}], orders["indexes"]


def check_files(driver):
    """The files of a folder, asked as tables are."""
    pathlib.Path("data/node_modules").mkdir(parents=True)
    pathlib.Path("data/sales.csv").write_text("city,total\nBerlin,12.5\nOslo,3\n")
    pathlib.Path("data/node_modules/other.csv").write_text("a\n1\n")
    pathlib.Path("package.json").write_text("{}")
    [tested] = driver.ask("test")
    assert "tested" in tested, tested
    [answer] = driver.ask("contents")
    [files] = answer["contents"]["schemas"]
    assert [one["name"] for one in files["objects"]] == ["data/sales.csv"] and answer["contents"]["looks_in"] == files["name"]
    told, ended = driver.run('SELECT * FROM "data/sales.csv" LIMIT 100;')
    assert rows(told) == [["Berlin", "12.5"], ["Oslo", "3.0"]] and ended == "Done", (told, ended)
    _, ended = driver.run("copy (select 1) to 'out.csv'")
    assert ended == {"Writes": [0]}, ended
    _, ended = driver.run("copy (from 'data/sales.csv') to 'data/sales.parquet' (format parquet)", may_write=True)
    assert ended == "Done", ended
    told, _ = driver.run("select sum(total) from 'data/sales.parquet'")
    assert rows(told) == [["15.5"]], told


def main(program):
    program = os.path.abspath(program)
    with tempfile.TemporaryDirectory() as folder:
        os.chdir(folder)
        check(of(program, "shop.duckdb"))
        check_files(of(program, ""))
        # what is no database is said to be none
        pathlib.Path("no.duckdb").write_text("no database at all, and long enough to be looked at")
        [wrong] = of(program, "no.duckdb").ask("test")
        assert "no database of DuckDB" in wrong["failed"], wrong
        os.chdir("/")
    print("it does what PiGit asks")


if __name__ == "__main__":
    main(*sys.argv[1:])
