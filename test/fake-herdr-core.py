"""Fake herdr-core socket for the smoke test, speaking the plain mode of its JSON-RPC API.

Usage: fake-herdr-core.py SOCKET_PATH. terminal.list answers with the terminals in $HOME/fake-terminals.json;
creating $HOME/fake-core-event sends one status event to every subscriber and removes the file.
"""

import json
import os
import socket
import sys
import threading
import time

home = os.environ["HOME"]
path = sys.argv[1]
subscribers: list[socket.socket] = []


def serve(conn: socket.socket) -> None:
    request = json.loads(conn.makefile("r").readline())
    with open(os.path.join(home, "fake-terminals.json")) as f:
        terminals = json.load(f)
    result = {"terminals": terminals, "seq": 1, "hidden_finished": 0, "machines": []}
    conn.sendall((json.dumps({"jsonrpc": "2.0", "id": request["id"], "result": result}) + "\n").encode())
    if request["method"] == "events.subscribe":
        subscribers.append(conn)
    else:
        conn.close()


def trigger() -> None:
    event = {"jsonrpc": "2.0", "method": "event", "params": {"seq": 2, "type": "status", "terminal": "t7", "data": {}}}
    flag = os.path.join(home, "fake-core-event")
    while True:
        if os.path.exists(flag):
            os.remove(flag)
            for conn in list(subscribers):
                try:
                    conn.sendall((json.dumps(event) + "\n").encode())
                except OSError:
                    subscribers.remove(conn)
        time.sleep(0.1)


if os.path.exists(path):
    os.remove(path)
server = socket.socket(socket.AF_UNIX)
server.bind(path)
server.listen()
threading.Thread(target=trigger, daemon=True).start()
while True:
    conn, _ = server.accept()
    threading.Thread(target=serve, args=(conn,), daemon=True).start()
