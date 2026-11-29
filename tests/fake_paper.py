#!/usr/bin/env python3
"""Stands in for Paper in runtime tests: speaks RCON, records commands, creates worlds on `mv create`."""
import os
import socket
import struct
import sys
import threading
import time
from pathlib import Path

props = dict(line.split("=", 1) for line in Path("server.properties").read_text().splitlines() if "=" in line)
port, password = int(props["rcon.port"]), props["rcon.password"]
record = open(os.environ["FAKE_LOG"], "a")


def send(conn, rid, kind, body):
    payload = struct.pack("<ii", rid, kind) + body.encode() + b"\x00\x00"
    conn.sendall(struct.pack("<i", len(payload)) + payload)


def read(conn, n):
    buf = b""
    while len(buf) < n:
        chunk = conn.recv(n - len(buf))
        if not chunk:
            return None
        buf += chunk
    return buf


def handle(conn):
    while True:
        head = read(conn, 4)
        if head is None:
            break
        data = read(conn, struct.unpack("<i", head)[0])
        rid, kind = struct.unpack("<ii", data[:8])
        body = data[8:-2].decode()
        if kind == 3:
            send(conn, rid if body == password else -1, 2, "")
            continue
        if body == "gpreload":  # record what the plugin would read back
            body += " " + ("sees creative" if "creative: Creative" in gp.read_text() else "lost creative")
        record.write(body + "\n")
        record.flush()
        if body.startswith("mv create "):
            world = Path("worlds") / props["level-name"] / "dimensions/minecraft" / body.split()[2]
            (world / "region").mkdir(parents=True, exist_ok=True)
        reply = "Unknown or incomplete command, see below for error" if "bad" in body else "§aok"
        send(conn, rid, 0, reply)
    conn.close()
    time.sleep(0.5)  # give the runtime a moment, then shut down like a stopped server would
    print("Stopping server", flush=True)
    os._exit(0)


def stdin_reader():
    for line in sys.stdin:
        if line.strip() == "stop":
            print("Stopping server (stdin)", flush=True)
            os._exit(0)


srv = socket.socket()
srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
srv.bind(("127.0.0.1", port))
srv.listen()
threading.Thread(target=stdin_reader, daemon=True).start()
print("Starting minecraft server version fake", flush=True)
gp = Path("plugins/GriefPreventionData/config.yml")
if gp.exists():  # like GriefPrevention: rewrite its config on enable with only the loaded worlds
    gp.write_text("GriefPrevention:\n  Claims:\n    Mode:\n      hub: Disabled\n")
print('Done (1.234s)! For help, type "help"', flush=True)
while True:
    c, _ = srv.accept()
    threading.Thread(target=handle, args=(c,), daemon=True).start()
