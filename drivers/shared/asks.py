"""Asks a built driver as PiGit does, for the `try.py` of each."""

import json
import subprocess
import threading
import urllib.parse


class Driver:
    def __init__(self, program, url, port=0):
        at = urllib.parse.urlsplit(url)
        self.program = program
        self.connection = {
            "host": at.hostname, "port": at.port or port, "database": at.path[1:],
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


def nobody(driver):
    """What is said of a server that is not there: `driver` is of 127.0.0.1, port 1."""
    [answer] = driver.ask("test")
    assert answer == {"failed": "No server answers at 127.0.0.1:1."}, answer
    _, ended = driver.run("select 1")
    assert ended["Failed"]["said"] == "No server answers at 127.0.0.1:1.", ended
