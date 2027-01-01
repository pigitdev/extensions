#!/usr/bin/env python3
"""Speaks to the built driver as PiGit does: `try.py <driver> [<url>]`.

With the address of a SQL Server that may be written,
`sqlserver://user:password@host:port/database`, it runs SQL there, in a schema of its own
that it takes away again. Without one it asks a server that is not there.
"""

import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "shared"))
from asks import Driver, filled, nobody, rows  # noqa: E402

THINGS = [
    "view late", "function count_up", "procedure two", "procedure escapes", "table orders", "table customers", "table made",
    "sequence numbers",
]


def check(driver):
    [tested] = driver.ask("test")
    assert tested.get("tested", "").startswith("SQL Server 20"), tested
    [wrong] = driver.ask("test", password="wrong")
    assert "Login failed" in wrong["failed"], wrong

    # what writes asks first, and nothing of the run is done before that
    make = [
        "create table pigit_shop.customers (id int identity primary key, name nvarchar(80) not null, city varchar(40))",
        "create table pigit_shop.orders (id bigint primary key, customer int, total decimal(9, 2), price money, "
        "placed datetime2(3), day date, old datetime, at datetimeoffset(0), paid bit, picture varbinary(max), ratio float, "
        "code uniqueidentifier, constraint one_a_day unique (customer, day), "
        "constraint of_customer foreign key (customer) references pigit_shop.customers (id))",
        "create index by_total on pigit_shop.orders (total, placed)",
        "create sequence pigit_shop.numbers as int start with 1",
        "insert into pigit_shop.customers (name, city) select top 900 concat('c', row_number() over (order by a.object_id)), "
        "iif(row_number() over (order by a.object_id) % 2 = 0, 'Berlin', 'Oslo') from sys.all_columns a cross join sys.all_columns b",
        "insert into pigit_shop.orders values (1, 1, 12.50, 12.5, '2026-12-26 10:00:00.120', '2026-12-26', "
        "'2026-12-26 10:00:00.007', '2026-12-26 10:00:00 +02:00', 1, 0x0102, 0.5, '6f9619ff-8b86-d011-b42d-00c04fc964ff'), "
        "(2, 2, null, null, null, null, null, null, null, null, null, null)",
    ]
    told, ended = driver.run("select 1", *make)
    assert (told, ended) == ([], {"Writes": list(range(1, len(make) + 1))}), ended
    told, ended = driver.run("create schema pigit_shop", may_write=True)
    assert ended == "Done", ended
    told, ended = driver.run(*make, may_write=True)
    assert ended == "Done", ended
    assert told[-1]["Done"][1]["changed"] == 2, told[-1]
    for one in ("create view pigit_shop.late as select * from pigit_shop.orders where total is null",
                "create function pigit_shop.count_up(@n int) returns int as begin return @n + 1 end"):
        _, ended = driver.run(one, may_write=True)
        assert ended == "Done", ended

    # rows by their types, the same with a blank and without
    plain = driver.run("select * from pigit_shop.orders order by id")
    blank = driver.run(filled("select * from pigit_shop.orders where id > :id order by id", id="0"))
    for told, ended in (plain, blank):
        assert ended == "Done", ended
        columns = told[0]["Gives"][1]
        assert [column["declared"] for column in columns] == [
            "BIGINT", "INT", "DECIMAL", "MONEY", "DATETIME2", "DATE", "DATETIME", "DATETIMEOFFSET", "BIT", "VARBINARY",
            "FLOAT", "UNIQUEIDENTIFIER"], columns
        [first, second] = rows(told)
        assert first == [1, 1, "12.50", "12.5000", "2026-12-26 10:00:00.120", "2026-12-26", "2026-12-26 10:00:00.007",
                         "2026-12-26 10:00:00 +02:00", 1, 2, "0.5", "6F9619FF-8B86-D011-B42D-00C04FC964FF"], first
        assert second == [2, 2] + ["Null"] * 10, second

    # blanks: each its own type, and never SQL
    by_city = "select count(*) from pigit_shop.customers where city = :city and id > :id and name <> :city"
    told, ended = driver.run(filled(by_city, city="Berlin", id="100"))
    assert rows(told) == [[400]], (told, ended)
    told, _ = driver.run(filled("select count(*) from pigit_shop.customers where city = :city", city="x' or '1' = '1"))
    assert rows(told) == [[0]]
    told, _ = driver.run(filled("select :word + N'!'", word="wörd"))
    assert rows(told) == [["wörd!"]], told
    _, ended = driver.run(filled("select 1 from pigit_shop.customers where id = :id", id="many"))
    assert "many" in ended["Failed"]["said"], ended

    # as many rows as are wanted, and a word that there are more
    told, ended = driver.run("select id from pigit_shop.customers order by id", "select 2", most=600)
    assert len(rows(told)) == 600 and rows(told, 1) == [[2]] and ended == "Done", ended
    assert [one["Done"][1]["cut"] for one in told if "Done" in one] == ["Rows", None]
    told, ended = driver.run("select a.id from pigit_shop.customers a, pigit_shop.customers b", "select 3", most=600)
    assert len(rows(told)) == 600 and rows(told, 1) == [[3]] and ended == "Done", ended
    told, _ = driver.run("select id from pigit_shop.customers where 1 = 2")
    assert told[0]["Gives"][1][0]["declared"] == "INT" and rows(told) == []
    # what a statement declares is there to its end
    told, ended = driver.run("declare @n int = 4; select @n * 2")
    assert rows(told) == [[8]] and ended == "Done", ended

    # an error is at its place, over a blank and letters of two bytes
    wrong = filled("select 'ü', :a , nme from pigit_shop.customers", a="1")
    _, ended = driver.run("select 1", wrong)
    failed = ended["Failed"]
    assert failed["statement"] == 1 and wrong["sql"].encode()[failed["at"]:].startswith(b"nme"), failed
    sql = "select 'ü',\n  1 from pigit_shop.customers wher id = 1"
    _, ended = driver.run(sql)
    assert sql.encode()[ended["Failed"]["at"]:].startswith(b"id = 1"), ended

    # one that fails leaves nothing of the run, and a table that was made goes with it
    _, ended = driver.run("delete from pigit_shop.orders", "create table pigit_shop.made (id int)",
                          "delete from pigit_shop.nothing", may_write=True)
    assert ended["Failed"]["statement"] == 2 and ended["Failed"]["kept"] == [], ended
    assert rows(driver.run("select count(*), object_id('pigit_shop.made') from pigit_shop.orders")[0]) == [[2, "Null"]]
    # but for what the text said is done
    _, ended = driver.run("begin transaction", "delete from pigit_shop.orders where id > 1", "commit", "select x", may_write=True)
    assert ended["Failed"]["kept"] == [1], ended
    _, ended = driver.run("begin tran", "delete from pigit_shop.orders", may_write=True)
    assert ended["Failed"]["said"].startswith("It begins a transaction"), ended
    assert rows(driver.run("select count(*) from pigit_shop.orders")[0]) == [[1]]

    # a connection that is only read writes nothing, whatever the text says
    escapes = "create procedure pigit_shop.escapes as begin commit; delete from pigit_shop.orders; begin transaction end"
    assert driver.run(escapes, may_write=True)[1] == "Done"
    for sly in (["delete from pigit_shop.orders"], ["commit", "delete from pigit_shop.orders"],
                ["select 1 delete from pigit_shop.orders"], ["pigit_shop.escapes"], ["exec pigit_shop.escapes"],
                ["select * into pigit_shop.made from pigit_shop.orders"], ["select next value for pigit_shop.numbers"],
                ["with a as (select * from pigit_shop.orders) delete from a"]):
        _, ended = driver.run(*sly, may_write=True, read_only=True)
        assert "read only" in ended["Failed"]["said"], ended
    assert rows(driver.run("select count(*), object_id('pigit_shop.made') from pigit_shop.orders")[0]) == [[1, "Null"]]

    # a procedure gives the first of its answers
    assert driver.run("create procedure pigit_shop.two as select 1 as a; select 2 as b", may_write=True)[1] == "Done"
    told, ended = driver.run("exec pigit_shop.two", "select 5", may_write=True)
    assert rows(told) == [[1]] and rows(told, 1) == [[5]] and ended == "Done", ended

    # it stops when it is told to
    _, ended = driver.run("waitfor delay '00:00:30'", stop_after=1)
    assert ended == {"Stopped": {"kept": []}}, ended
    _, ended = driver.run("delete from pigit_shop.orders", "waitfor delay '00:00:30'", may_write=True, stop_after=1)
    assert ended == {"Stopped": {"kept": []}}, ended
    assert rows(driver.run("select count(*) from pigit_shop.orders")[0]) == [[1]]

    [answer] = driver.ask("contents")
    assert answer["contents"]["looks_in"] == "dbo", answer
    [shop] = [schema for schema in answer["contents"]["schemas"] if schema["name"] == "pigit_shop"]
    names = [(one["kind"], one["name"]) for one in shop["objects"]]
    assert names == [("Table", "customers"), ("Table", "orders"), ("View", "late"), ("Function", "count_up(@n int)"),
                     ("Function", "escapes()"), ("Function", "two()"), ("Sequence", "numbers")], names
    customers, orders = shop["objects"][:2]
    assert customers["rows"] == 900 and customers["columns"][1] == {"name": "name", "declared": "nvarchar(80)"}, customers
    assert orders["columns"][2] == {"name": "total", "declared": "decimal(9,2)"}
    assert orders["columns"][9]["declared"] == "varbinary(max)"
    assert orders["keys"][0]["primary"] and orders["keys"][0]["columns"] == ["id"]
    assert orders["keys"][1] == {"name": "one_a_day", "primary": False, "columns": ["customer", "day"]}, orders["keys"]
    assert orders["references"] == [{"columns": ["customer"], "table": "customers", "to": ["id"]}]
    assert orders["indexes"] == [{"name": "by_total", "unique": False, "columns": ["total", "placed"]}]


def main(program, url=None):
    nobody(Driver(program, "sqlserver://a:secret@127.0.0.1:1/b"))
    if url is None:
        return print("it answers; it was asked of no server")
    driver = Driver(program, url, port=1433)
    try:
        check(driver)
        [tested] = driver.ask("test", tls="encrypt")
        assert "tested" in tested, tested
        [verified] = driver.ask("test", tls="verify")
        assert "certificate" in verified["failed"], verified
    finally:
        gone = [f"drop {thing.replace(' ', ' if exists pigit_shop.')}" for thing in THINGS]
        driver.run(*gone, "drop schema if exists pigit_shop", may_write=True)
    print("it does what PiGit asks")


if __name__ == "__main__":
    main(*sys.argv[1:])
