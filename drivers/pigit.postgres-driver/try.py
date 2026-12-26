#!/usr/bin/env python3
"""Speaks to the built driver as PiGit does: `try.py <driver> [<url>]`.

With the address of a PostgreSQL that may be written,
`postgres://user:password@host:port/database`, it runs SQL there, in a schema of its
own that it takes away again. Without one it asks a server that is not there.
"""

import json
import subprocess
import sys
import threading
import urllib.parse


class Driver:
    def __init__(self, program, url):
        at = urllib.parse.urlsplit(url)
        self.program = program
        self.connection = {
            "host": at.hostname, "port": at.port or 5432, "database": at.path[1:],
            "user": at.username, "password": at.password, "tls": "off", "read_only": False,
        }

    def ask(self, ask, stop_after=None, **connection):
        """Every line that came of `ask`."""
        request = {"format": 1, "connection": {**self.connection, **connection}, "ask": ask}
        process = subprocess.Popen([self.program], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        process.stdin.write(json.dumps(request).encode() + b"\n")
        process.stdin.flush()
        if stop_after is not None:
            def stop():
                process.stdin.write(b'"stop"\n')
                process.stdin.flush()
            threading.Timer(stop_after, stop).start()
        replies = [json.loads(line) for line in process.stdout]
        assert process.wait(20) == 0, "it left with an error"
        return replies

    def run(self, *statements, may_write=False, most=1000, stop_after=None, **connection):
        """What was told of the statements, and how the run ended."""
        asked = [one if isinstance(one, dict) else {"sql": one} for one in statements]
        ask = {"run": {"statements": asked, "most": most, "may_write": may_write}}
        replies = self.ask(ask, stop_after, **connection)
        return [reply["told"] for reply in replies[:-1]], replies[-1]["ended"]


def filled(sql, **values):
    """`sql` with its blanks, as PiGit finds them."""
    blanks, at = [], 0
    while (at := sql.find(":", at)) >= 0:
        name = sql[at + 1:].split(" ")[0].rstrip(",;)")
        start = len(sql[:at].encode())
        blanks.append({"from": start, "to": start + 1 + len(name), "value": values[name]})
        at += 1
    return {"sql": sql, "blanks": blanks}


def rows(told, statement=0):
    given = [row for one in told if "Rows" in one and one["Rows"][0] == statement for row in one["Rows"][1]]
    return [[cell if isinstance(cell, str) else next(iter(cell.values())) for cell in row] for row in given]


def check(driver):
    [tested] = driver.ask("test")
    assert tested["tested"].startswith("PostgreSQL "), tested
    [wrong] = driver.ask("test", password="wrong")
    assert "password" in wrong["failed"], wrong

    # what writes asks first, and nothing of the run is done before that
    make = [
        "create table shop.customers (id serial primary key, name text not null, city text)",
        "create type shop.state as enum ('late', 'sent')",
        "create table shop.orders (id bigint primary key, customer int references shop.customers (id), "
        "total numeric(9, 2), placed timestamptz, state shop.state, extra jsonb, picture bytea, paid bool)",
        "create index orders_by_state on shop.orders (state, placed)",
        "create view shop.late as select * from shop.orders where state = 'late'",
        "create function shop.count_up(n int) returns int language sql as 'select n + 1'",
        "insert into shop.customers (name, city) select 'c' || n, case when n % 2 = 0 then 'Berlin' else 'Oslo' end "
        "from generate_series(1, 5000) n",
        "insert into shop.orders values (1, 1, 12.50, '2026-12-26 10:00+00', 'late', '{\"a\": 1}', '\\x0102', true), "
        "(2, 2, null, null, 'sent', null, null, false)",
    ]
    told, ended = driver.run("select 1", *make)
    assert (told, ended) == ([], {"Writes": list(range(1, len(make) + 1))}), ended
    told, ended = driver.run("create schema shop", *make, may_write=True)
    assert ended == "Done", ended
    assert told[-1]["Done"][1]["changed"] == 2

    # rows by their types, as the server writes them
    told, ended = driver.run("select * from shop.orders order by id")
    columns = told[0]["Gives"][1]
    assert [column["declared"] for column in columns] == [
        "BIGINT", "INTEGER", "NUMERIC", "TIMESTAMPTZ", "SHOP.STATE", "JSONB", "BYTEA", "BOOLEAN"], columns
    [first, second] = rows(told)
    assert first[:3] == [1, 1, "12.50"] and first[4:] == ["late", '{"a": 1}', 2, "true"], first
    assert second[2] == "Null" and ended == "Done"

    # blanks: each its own type, and never SQL
    by_city = "select count(*) from shop.customers where city = :city and id > :id and name <> :city"
    told, _ = driver.run(filled(by_city, city="Berlin", id="100"))
    assert rows(told) == [[2450]], told
    told, _ = driver.run(filled("select count(*) from shop.customers where city = :city", city="x' or '1' = '1"))
    assert rows(told) == [[0]]
    _, ended = driver.run(filled("select 1 from shop.customers where id = :id", id="many"))
    assert "many" in ended["Failed"]["said"], ended

    # as many rows as are wanted, and a word that there are more
    told, ended = driver.run("select id from shop.customers order by id", "select 2", most=1200)
    assert len(rows(told)) == 1200 and rows(told, 1) == [[2]] and ended == "Done"
    assert [one["Done"][1]["cut"] for one in told if "Done" in one] == ["Rows", None]
    told, _ = driver.run("select 1 where false")
    assert told[0]["Gives"][1][0]["declared"] == "INTEGER" and rows(told) == []

    # an error is at its place, over a blank and letters of two bytes
    wrong = filled("select 'ü', :a , nme from shop.customers", a="1")
    _, ended = driver.run("select 1", wrong)
    failed = ended["Failed"]
    assert failed["statement"] == 1 and wrong["sql"].encode()[failed["at"]:].startswith(b"nme"), failed

    # a function that writes is found out by the server
    _, ended = driver.run("select 1", "select nextval('shop.customers_id_seq')")
    assert ended == {"Writes": [1]}, ended
    # and one that fails leaves nothing of the run
    _, ended = driver.run("delete from shop.orders", "delete from shop.nothing", may_write=True)
    assert ended["Failed"]["statement"] == 1 and ended["Failed"]["kept"] == []
    assert rows(driver.run("select count(*) from shop.orders")[0]) == [[2]]
    # but for what it said is done
    _, ended = driver.run("begin", "delete from shop.orders where id = 2", "commit", "select x", may_write=True)
    assert ended["Failed"]["kept"] == [1], ended
    _, ended = driver.run("begin", "delete from shop.orders", may_write=True)
    assert ended["Failed"]["said"].startswith("It begins a transaction"), ended
    assert rows(driver.run("select count(*) from shop.orders")[0]) == [[1]]
    # one that is run in no transaction is run
    assert driver.run("vacuum shop.orders", may_write=True)[1] == "Done"

    # a connection that is only read writes nothing, whatever the text says
    for sly in (["delete from shop.orders"], ["commit", "delete from shop.orders"],
                ["set default_transaction_read_only = off", "commit", "begin", "delete from shop.orders"]):
        _, ended = driver.run(*sly, may_write=True, read_only=True)
        assert "read-only transaction" in ended["Failed"]["said"], ended
    assert rows(driver.run("select count(*) from shop.orders")[0]) == [[1]]

    # it stops when it is told to
    _, ended = driver.run("select pg_sleep(30)", stop_after=0.5)
    assert ended == {"Stopped": {"kept": []}}, ended
    _, ended = driver.run("delete from shop.orders", "select pg_sleep(30)", may_write=True, stop_after=0.5)
    assert ended == {"Stopped": {"kept": []}}, ended

    _, ended = driver.run("copy shop.orders from stdin", may_write=True)
    assert "COPY" in ended["Failed"]["said"], ended

    [answer] = driver.ask("contents")
    [shop] = [schema for schema in answer["contents"]["schemas"] if schema["name"] == "shop"]
    names = [(one["kind"], one["name"]) for one in shop["objects"]]
    assert names == [("Table", "customers"), ("Table", "orders"), ("View", "late"),
                     ("Function", "count_up(n integer)"), ("Sequence", "customers_id_seq")], names
    orders = shop["objects"][1]
    assert orders["columns"][2] == {"name": "total", "declared": "numeric(9,2)"}
    assert orders["keys"][0]["primary"] and orders["keys"][0]["columns"] == ["id"]
    assert orders["references"] == [{"columns": ["customer"], "table": "customers", "to": ["id"]}]
    assert orders["indexes"] == [{"name": "orders_by_state", "unique": False, "columns": ["state", "placed"]}]


def main(program, url=None):
    nobody = Driver(program, "postgres://a:secret@127.0.0.1:1/b")
    [answer] = nobody.ask("test")
    assert answer == {"failed": "No server answers at 127.0.0.1:1."}, answer
    _, ended = nobody.run("select 1")
    assert ended["Failed"]["said"] == "No server answers at 127.0.0.1:1.", ended
    if url is None:
        return print("it answers; it was asked of no server")
    driver = Driver(program, url)
    try:
        check(driver)
    finally:
        driver.run("drop schema if exists shop cascade", may_write=True)
    print("it does what PiGit asks")


if __name__ == "__main__":
    main(*sys.argv[1:])
