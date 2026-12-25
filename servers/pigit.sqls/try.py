#!/usr/bin/env python3
"""Speaks to a built sqls as PiGit does: `try.py <sqls>`.

It is told of two SQLite files, one after the other, and has to offer the tables
and columns of the one it was told of last. Needs nothing but Python.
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
        document = {"uri": "file:///a.sql", "languageId": "sql", "version": 1, "text": text}
        self.send({"method": "textDocument/didOpen", "params": {"textDocument": document}})
        at = {"line": 0, "character": len(text)}
        offered = self.ask(
            "textDocument/completion", {"textDocument": {"uri": document["uri"]}, "position": at}
        )
        return {one["label"] for one in offered or []}


def main(program):
    # a file that is open cannot be taken away on every system
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        folder = pathlib.Path(folder)
        made = {
            "one.sqlite": "CREATE TABLE a (x INT, y TEXT); CREATE VIEW seen AS SELECT x FROM a;",
            "a #2.sqlite": 'CREATE TABLE "order" (id INT); CREATE TABLE "paid orders" (total REAL);',
        }
        for name, sql in made.items():
            database = sqlite3.connect(folder / name)
            database.executescript(sql)
            database.close()
        server = Server(program, folder)
        server.ask("initialize", {"processId": None, "rootUri": folder.as_uri(), "capabilities": {}})
        server.send({"method": "initialized", "params": {}})
        server.reads(folder / "one.sqlite")
        tables = server.offers("SELECT * FROM ")
        assert tables == {"a", "seen"}, tables
        columns = server.offers("SELECT * FROM a WHERE ")
        assert {"x", "y"} <= columns, columns
        server.reads(folder / "a #2.sqlite")
        tables = server.offers("SELECT * FROM ")
        assert tables == {"order", "paid orders"}, tables
        server.process.stdin.close()
        server.process.kill()
        server.process.wait()
    print("sqls offers what each database has")


if __name__ == "__main__":
    main(pathlib.Path(sys.argv[1]).resolve())
