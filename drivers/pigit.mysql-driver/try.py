#!/usr/bin/env python3
"""Speaks to the built driver as PiGit does: `try.py <driver> [<url>]`.

With the address of a MySQL or a MariaDB that may be written,
`mysql://user:password@host:port/database`, it runs SQL there, in databases of its own
that it takes away again. Without one it asks a server that is not there.
"""

import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "shared"))
from asks import Driver, filled, nobody, rows  # noqa: E402


def check(driver):
    [tested] = driver.ask("test")
    assert "tested" in tested, tested
    is_maria = tested["tested"].startswith("MariaDB ")
    assert is_maria or tested["tested"].startswith("MySQL "), tested
    [wrong] = driver.ask("test", password="wrong")
    assert "Access denied" in wrong["failed"], wrong

    # what writes asks first, and nothing of the run is done before that
    make = [
        "create table pigit_shop.customers (id int auto_increment primary key, name varchar(80) not null, city text)",
        "create table pigit_shop.orders (id bigint unsigned primary key, customer int, total decimal(9, 2), "
        "placed datetime(3), day date, state enum('late', 'sent'), extra json, picture blob, flags bit(12), ratio double, "
        "unique key one_a_day (customer, day), key by_state (state, placed), "
        "constraint of_customer foreign key (customer) references pigit_shop.customers (id))",
        "create view pigit_shop.late as select * from pigit_shop.orders where state = 'late'",
        "create function pigit_shop.count_up(n int) returns int deterministic return n + 1",
        "insert into pigit_shop.customers (name, city) select concat('c', n), if(n % 2, 'Oslo', 'Berlin') from "
        "(with recursive a as (select 1 n union all select n + 1 from a where n < 900) select n from a) b",
        "insert into pigit_shop.orders values (1, 1, 12.50, '2026-12-26 10:00:00.120', '2026-12-26', 'late', "
        "'{\"a\": 1}', x'0102', b'100000001', 0.5), (18446744073709551615, 2, null, null, null, 'sent', null, null, null, null)",
    ]
    told, ended = driver.run("select 1", *make)
    assert (told, ended) == ([], {"Writes": list(range(1, len(make) + 1))}), ended
    told, ended = driver.run("create database pigit_shop character set utf8mb4", *make, may_write=True)
    assert ended == "Done", ended
    assert told[-1]["Done"][1]["changed"] == 2, told[-1]

    # rows by their types, as the server writes them, the same with a blank and without
    plain = driver.run("select * from pigit_shop.orders order by id")
    blank = driver.run(filled("select * from pigit_shop.orders where id > :id order by id", id="0"))
    for told, ended in (plain, blank):
        columns = told[0]["Gives"][1]
        assert [column["declared"] for column in columns] == [
            "BIGINT UNSIGNED", "INT", "DECIMAL", "DATETIME", "DATE", "ENUM", "TEXT" if is_maria else "JSON", "BLOB", "BIT",
            "DOUBLE"], columns
        [first, second] = rows(told)
        assert first == [1, 1, "12.50", "2026-12-26 10:00:00.120", "2026-12-26", "late", '{"a": 1}', 2, 257, "0.5"], first
        assert second[0] == "18446744073709551615" and second[2] == "Null" and ended == "Done", second

    # blanks: each its own type, and never SQL
    by_city = "select count(*) from pigit_shop.customers where city = :city and id > :id and name <> :city"
    told, ended = driver.run(filled(by_city, city="Berlin", id="100"))
    assert rows(told) == [[400]], (told, ended)
    told, _ = driver.run(filled("select count(*) from pigit_shop.customers where city = :city", city="x' or '1' = '1"))
    assert rows(told) == [[0]]

    # as many rows as are wanted, and a word that there are more, whoever says how many
    told, ended = driver.run("select id from pigit_shop.customers order by id", "select 2", most=600)
    assert len(rows(told)) == 600 and rows(told, 1) == [[2]] and ended == "Done", ended
    assert [one["Done"][1]["cut"] for one in told if "Done" in one] == ["Rows", None]
    told, ended = driver.run("select a.id from pigit_shop.customers a, pigit_shop.customers b limit 500000", "select 3", most=600)
    assert len(rows(told)) == 600 and rows(told, 1) == [[3]] and ended == "Done", ended
    told, _ = driver.run("select id from pigit_shop.customers where false")
    assert told[0]["Gives"][1][0]["declared"] == "INT" and rows(told) == []

    # an error is at its place, over a blank and letters of two bytes
    wrong = filled("select 'ü', :a , nme from pigit_shop.customers", a="1")
    _, ended = driver.run("select 1", wrong)
    failed = ended["Failed"]
    assert failed["statement"] == 1 and wrong["sql"].encode()[failed["at"]:].startswith(b"nme"), failed
    sql = "select 'ü'\nform pigit_shop.customers"
    _, ended = driver.run(sql)
    assert sql.encode()[ended["Failed"]["at"]:].startswith(b"pigit_shop.customers"), ended

    # a statement that is not known to write is found out by the server
    change = "create function pigit_shop.sly() returns int deterministic modifies sql data begin delete from pigit_shop.orders; return 1; end"
    _, ended = driver.run(change, may_write=True)
    assert ended == "Done", ended
    _, ended = driver.run("select 1", "select pigit_shop.sly()")
    assert ended == {"Writes": [1]}, ended
    # and one that fails leaves nothing of the run
    _, ended = driver.run("delete from pigit_shop.orders", "delete from pigit_shop.nothing", may_write=True)
    assert ended["Failed"]["statement"] == 1 and ended["Failed"]["kept"] == [], ended
    assert rows(driver.run("select count(*) from pigit_shop.orders")[0]) == [[2]]
    # but for what MySQL itself ends, which a CREATE does, and what the text said is done
    _, ended = driver.run("update pigit_shop.orders set total = 3 where id = 1", "create table pigit_shop.orders (id int)", may_write=True)
    assert ended["Failed"]["statement"] == 1 and ended["Failed"]["kept"] == [0], ended
    _, ended = driver.run("begin", "delete from pigit_shop.orders where id > 1", "commit", "select x", may_write=True)
    assert ended["Failed"]["kept"] == [1], ended
    _, ended = driver.run("begin", "delete from pigit_shop.orders", may_write=True)
    assert ended["Failed"]["said"].startswith("It begins a transaction"), ended
    assert rows(driver.run("select count(*) from pigit_shop.orders")[0]) == [[1]]

    # a connection that is only read writes nothing, whatever the text says
    escapes = "create procedure pigit_shop.escapes() begin commit; set session transaction read write; delete from pigit_shop.orders; end"
    assert driver.run(escapes, may_write=True)[1] == "Done"
    for sly in (["delete from pigit_shop.orders"], ["commit", "delete from pigit_shop.orders"], ["select pigit_shop.sly()"],
                ["set session transaction read write", "commit", "begin", "select pigit_shop.sly()"],
                ["call pigit_shop.escapes()"], ["prepare a from 'commit'", "execute a", "select pigit_shop.sly()"]):
        _, ended = driver.run(*sly, may_write=True, read_only=True)
        said = ended["Failed"]["said"]
        assert "read only" in said or "READ ONLY" in said, ended
    assert rows(driver.run("select count(*) from pigit_shop.orders")[0]) == [[1]]

    # a procedure gives the first of its answers
    two = "create procedure pigit_shop.two() begin select 1 as a; select 2 as b; end"
    assert driver.run(two, may_write=True)[1] == "Done"
    told, ended = driver.run("call pigit_shop.two()", "select 5", may_write=True)
    assert rows(told) == [[1]] and rows(told, 1) == [[5]] and ended == "Done", ended

    # it stops when it is told to
    _, ended = driver.run("select sleep(30)", stop_after=0.5)
    assert ended == {"Stopped": {"kept": []}}, ended
    _, ended = driver.run("delete from pigit_shop.orders", "select sleep(30)", may_write=True, stop_after=0.5)
    assert ended == {"Stopped": {"kept": []}}, ended
    assert rows(driver.run("select count(*) from pigit_shop.orders")[0]) == [[1]]

    _, ended = driver.run("load data local infile '/etc/hostname' into table pigit_shop.customers", may_write=True)
    assert "Failed" in ended, ended

    [answer] = driver.ask("contents", database="pigit_shop")
    assert answer["contents"]["looks_in"] == "pigit_shop", answer
    shop = answer["contents"]["schemas"][0]
    assert shop["name"] == "pigit_shop"
    names = [(one["kind"], one["name"]) for one in shop["objects"]]
    whole = "int(11)" if is_maria else "int"
    assert names == [("Table", "customers"), ("Table", "orders"), ("View", "late"),
                     ("Function", f"count_up(n {whole})"), ("Function", "escapes()"), ("Function", "sly()"),
                     ("Function", "two()")], names
    orders = shop["objects"][1]
    assert orders["columns"][2] == {"name": "total", "declared": "decimal(9,2)"}
    assert orders["keys"] == [{"name": "PRIMARY", "primary": True, "columns": ["id"]},
                              {"name": "one_a_day", "primary": False, "columns": ["customer", "day"]}], orders["keys"]
    assert orders["references"] == [{"columns": ["customer"], "table": "customers", "to": ["id"]}]
    assert orders["indexes"] == [{"name": "by_state", "unique": False, "columns": ["state", "placed"]}]


def main(program, url=None):
    nobody(Driver(program, "mysql://a:secret@127.0.0.1:1/b"))
    if url is None:
        return print("it answers; it was asked of no server")
    driver = Driver(program, url, port=3306)
    try:
        check(driver)
        # a password that goes to a server over a line anybody can read is not sent as it is
        [tested] = driver.ask("test", tls="encrypt")
        assert "tested" in tested or "no encrypted connection" in tested["failed"], tested
        [verified] = driver.ask("test", tls="verify")
        assert "failed" in verified, verified
    finally:
        driver.run("drop database if exists pigit_shop", may_write=True)
    print("it does what PiGit asks")


if __name__ == "__main__":
    main(*sys.argv[1:])
