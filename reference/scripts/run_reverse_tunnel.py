import os
import select
import socket
import sys
import threading
import time
from pathlib import Path

import paramiko


REMOTE_HOST = os.environ.get("TIRO_TUNNEL_HOST", "43.160.195.3")
REMOTE_USER = os.environ.get("TIRO_TUNNEL_USER", "ubuntu")
REMOTE_PORT = int(os.environ.get("TIRO_TUNNEL_REMOTE_PORT", "18888"))
REMOTE_BIND = os.environ.get("TIRO_TUNNEL_REMOTE_BIND", "127.0.0.1")
LOCAL_HOST = os.environ.get("TIRO_TUNNEL_LOCAL_HOST", "127.0.0.1")
LOCAL_PORT = int(os.environ.get("TIRO_TUNNEL_LOCAL_PORT", "18888"))
PASSWORD = os.environ.get("TIRO_TUNNEL_PASSWORD", "")


def log(message):
    print(f"{time.strftime('%Y-%m-%dT%H:%M:%S')} {message}", flush=True)


def copy_channel_to_socket(channel, sock):
    while True:
        readable, _, _ = select.select([channel, sock], [], [])
        if channel in readable:
            data = channel.recv(16384)
            if not data:
                break
            sock.sendall(data)
        if sock in readable:
            data = sock.recv(16384)
            if not data:
                break
            channel.sendall(data)


def handle_channel(channel, origin, server_port):
    try:
      sock = socket.create_connection((LOCAL_HOST, LOCAL_PORT), timeout=10)
    except Exception as exc:
      log(f"local-connect-failed origin={origin} server_port={server_port} error={exc}")
      channel.close()
      return

    try:
      copy_channel_to_socket(channel, sock)
    finally:
      try:
        channel.close()
      except Exception:
        pass
      try:
        sock.close()
      except Exception:
        pass


def main():
    if not PASSWORD:
        raise SystemExit("TIRO_TUNNEL_PASSWORD is required.")

    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    log(f"connecting remote={REMOTE_USER}@{REMOTE_HOST}")
    client.connect(
        REMOTE_HOST,
        username=REMOTE_USER,
        password=PASSWORD,
        timeout=20,
        banner_timeout=20,
        auth_timeout=20,
        look_for_keys=False,
        allow_agent=False,
    )
    transport = client.get_transport()
    if transport is None:
        raise SystemExit("SSH transport did not initialize.")
    transport.set_keepalive(30)
    transport.request_port_forward(REMOTE_BIND, REMOTE_PORT)
    log(f"reverse-tunnel-ready remote={REMOTE_BIND}:{REMOTE_PORT} local={LOCAL_HOST}:{LOCAL_PORT}")

    while transport.is_active():
        channel = transport.accept(30)
        if channel is None:
            continue
        thread = threading.Thread(
            target=handle_channel,
            args=(channel, channel.origin_addr, channel.getpeername()),
            daemon=True,
        )
        thread.start()

    log("transport-inactive")
    client.close()


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
    except Exception as exc:
        log(f"fatal error={exc}")
        raise
