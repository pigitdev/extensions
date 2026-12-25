#!/usr/bin/env python3
"""Speaks to a built sqls as PiGit does: `try.py <sqls>`.

It is told of two SQLite files, one after the other, and has to offer what the one
it was told of last has. A patch in `patches/` has its line here. Needs nothing but
Python.
"""

import json
import pathlib
import sqlite3
import subprocess
import sys
import tempfile
import urllib.parse


class Server:
    def __init__(self, program, folder):
        self.process = subprocess.Popen(
            [program], stdin=subprocess.PIPE, stdout=subprocess.PIPE, cwd=folder
        )
        self.asked = 0

    def send(self, message):
        body = json.dumps({"jsonrpc": "2.0", **message}).encode()
        self.process.stdin.write(b"Content-Length: %d\r\n\r\n" % len(body) + body)
        self.process.stdin.flush()

    def ask(self, method, params):
        self.asked += 1
        self.send({"id": self.asked, "method": method, "params": params})
        while True:
            size = 0
            while line := self.process.stdout.readline().strip():
                if line.lower().startswith(b"content-length:"):
                    size = int(line.split(b":")[1])
            if not size:
                raise SystemExit("sqls ended")
            answer = json.loads(self.process.stdout.read(size))
            if answer.get("id") == self.asked and "method" not in answer:
                if "error" in answer:
                    raise SystemExit(f"{method}: {answer['error']}")
                return answer.get("result")

    def reads(self, database):
        name = urllib.parse.quote(database.as_posix())
        connection = {"driver": "sqlite3", "dataSourceName": f"file:{name}?mode=ro"}
        settings = {"settings": {"sqls": {"connections": [connection]}}}
        self.send({"method": "workspace/didChangeConfiguration", "params": settings})
        self.ask("workspace/executeCommand", {"command": "switchConnections", "arguments": ["1"]})

    def offers(self, text):
        """What can come at the bar in `text`, each as it is put there."""
        at = {"line": 0, "character": text.index("|")}
        text = text.replace("|", "", 1)
        document = {"uri": "file:///a.sql", "languageId": "sql", "version": 1, "text": text}
        self.send({"method": "textDocument/didOpen", "params": {"textDocument": document}})
        offered = self.ask(
            "textDocument/completion", {"textDocument": {"uri": document["uri"]}, "position": at}
        )
        return {one.get("insertText") or one["label"] for one in offered or []}


def main(program):
    # a file that is open cannot be taken away on every system
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        folder = pathlib.Path(folder)
        made = {
            "one.sqlite": """CREATE TABLE a (x INT PRIMARY KEY, y TEXT);
                CREATE TABLE b (z INT, a_x INT REFERENCES a (x));
                CREATE VIEW seen AS SELECT x FROM a;""",
            "a #2.sqlite": """CREATE TABLE "order" (id INT PRIMARY KEY);
                CREATE TABLE "paid orders" (total REAL, "in" INT REFERENCES "order" (id));""",
        }
        for name, sql in made.items():
            database = sqlite3.connect(folder / name)
            database.executescript(sql)
            database.close()
        server = Server(program, folder)
        plain = {"textDocument": {"completion": {"completionItem": {"snippetSupport": False}}}}
        server.ask("initialize", {"processId": None, "rootUri": folder.as_uri(), "capabilities": plain})
        server.send({"method": "initialized", "params": {}})
        server.reads(folder / "one.sqlite")

        def has(text, wanted, unwanted=()):
            offered = server.offers(text)
            assert set(wanted) <= offered and not set(unwanted) & offered, (text, offered)

        assert server.offers("SELECT * FROM |") == {"a", "b", "seen"}
        has("SELECT | FROM a", ["x", "y", "count", "strftime"], ["z"])
        has("SELECT m.| FROM a n, b m", ["z", "a_x"], ["y"])
        has("SELECT * FROM a wh|", ["WHERE"], ["wh", "WHEN"])
        assert not server.offers("SELECT * FROM a o|")
        has("SELECT CASE x wh|", ["WHEN"])
        has("SELECT * FROM (SELECT x AS n FROM a) AS s WHERE s.|", ["n"], ["x"])
        has("SELECT x fr|", ["FROM"])
        has("WITH few(n) AS (SELECT 1), all_x AS (SELECT x, count(*) AS much FROM a) SELECT | FROM all_x",
            ["x", "much"], ["n", "y"])
        has("WITH few(n) AS (SELECT 1) SELECT * FROM |", ["few", "a"])
        has("SELECT * FROM a JOIN |", ["b b1 ON b1.a_x = a.x"])
        assert not server.offers("-- sel|")
        server.reads(folder / "a #2.sqlite")
        assert server.offers("SELECT * FROM |") == {'"order"', '"paid orders"'}
        has('SELECT * FROM "order" o JOIN |', ['"paid orders" p1 ON p1."in" = o.id'])
        server.process.stdin.close()
        server.process.kill()
        server.process.wait()
    print("sqls offers what each database has")


if __name__ == "__main__":
    main(pathlib.Path(sys.argv[1]).resolve())
