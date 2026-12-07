"""Local-only JSON control socket inside the policy container."""
import asyncio
import json
import os
from pathlib import Path
import socket
import sys

PATH = Path("/tmp/wvla-dispatch.sock")


async def start(batches):
    PATH.unlink(missing_ok=True)

    async def handle(reader, writer):
        try:
            req = json.loads(await asyncio.wait_for(reader.readline(), 3))
            if req == {"op": "status"}:
                result = batches.status()
            elif isinstance(req, dict) and set(req) == {"op", "size", "wait_ms", "order"} and req["op"] == "set":
                result = await batches.configure(req["size"], req["wait_ms"], req["order"])
            else:
                raise ValueError("unknown dispatch control request")
            reply = {"ok": True, "state": result}
        except (ValueError, TypeError, asyncio.TimeoutError) as error:
            reply = {"ok": False, "error": str(error)}
        try:
            writer.write((json.dumps(reply) + "\n").encode())
            await writer.drain()
        finally:
            writer.close()
            await writer.wait_closed()

    server = await asyncio.start_unix_server(handle, path=str(PATH))
    os.chmod(PATH, 0o600)
    return server


if __name__ == "__main__":
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
        sock.settimeout(5)
        sock.connect(str(PATH))
        sock.sendall((sys.argv[1] + "\n").encode())
        with sock.makefile("r") as stream:
            reply = json.loads(stream.readline())
    if not reply["ok"]:
        sys.exit(reply["error"])
    print(json.dumps(reply["state"]))
