#!/usr/bin/env python3
"""Tries a built driver against each server it is for: `servers.py <driver> <program>`.

`<driver>` is a folder of `drivers/`. Its `servers.toml` lists the images, which Docker
runs here one after the other, and its `try.py` is run against each. They are thrown away
after that.
"""

import pathlib
import platform
import subprocess
import sys
import time
import tomllib

from asks import Driver

PATIENCE = 180


def docker(*words):
    return subprocess.run(["docker", *words], check=True, capture_output=True, text=True).stdout.strip()


def waited(program, url):
    """Waits for the server at `url` to answer the driver."""
    until = time.monotonic() + PATIENCE
    while True:
        [answer] = Driver(program, url).ask("test")
        if "tested" in answer:
            return answer["tested"]
        if time.monotonic() > until:
            raise SystemExit(f"it did not answer: {answer}")
        time.sleep(2)


def main(driver, program):
    driver = pathlib.Path(driver)
    servers = tomllib.loads((driver / "servers.toml").read_text())["server"]
    for server in servers:
        # some images are made for one kind of computer alone
        if server.get("machine", platform.machine()) != platform.machine():
            print(f"{server['image']}: not made for {platform.machine()}", flush=True)
            continue
        env = [word for name, value in server["env"].items() for word in ("-e", f"{name}={value}")]
        running = docker("run", "-d", "--rm", *env, "-p", f"127.0.0.1::{server['port']}", server["image"])
        try:
            port = docker("port", running, str(server["port"])).splitlines()[0].rpartition(":")[2]
            url = server["url"].format(port=port)
            print(f"{server['image']}: {waited(program, url)}", flush=True)
            subprocess.run([sys.executable, str(driver / "try.py"), program, url], check=True)
        finally:
            docker("stop", "-t", "2", running)


if __name__ == "__main__":
    main(*sys.argv[1:])
