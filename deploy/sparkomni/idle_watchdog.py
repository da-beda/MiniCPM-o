#!/usr/bin/env python3
"""Stop the MiniCPM-o Compose stack after IDLE_TIMEOUT_S (default 300 s) idle.

The SparkOmni engine's /health reports total_requests, active_requests and
queued_requests; /health polls themselves are not counted. Any request
(chat, audio, duplex prepare/step/reset, ...) counts as use. After the timeout
the studio, vocoder and engine containers are stopped through the Docker socket
so their unified memory is released. The watchdog then exits; all Compose
services use restart: "no".

This mirrors how the other Sparks workloads release idle GPU memory while
remaining easy to remove: it lives only as a Compose service and is deleted
with the stack.
"""
from __future__ import annotations

import http.client
import json
import os
import socket
import time
import urllib.request

ENGINE_HEALTH_URL = os.environ.get("ENGINE_HEALTH_URL", "http://engine:8018/health")
IDLE_TIMEOUT_S = float(os.environ.get("IDLE_TIMEOUT_S") or "300")
POLL_INTERVAL_S = float(os.environ.get("POLL_INTERVAL_S") or "5")
DOCKER_SOCK = os.environ.get("DOCKER_SOCK", "/var/run/docker.sock")
# studio and token2wav are stateless HTTP servers running as PID 1 (which ignores
# SIGTERM); kill them immediately. The engine handles SIGTERM and frees CUDA cleanly.
KILL_FIRST = ("minicpm-o-studio", "minicpm-o-token2wav")
STOP_GRACEFUL = ("minicpm-o-engine",)


def log(message: str) -> None:
    print(f"[minicpm-o-watchdog] {message}", flush=True)


class UnixHTTPConnection(http.client.HTTPConnection):
    def __init__(self, path: str, timeout: float = 20.0) -> None:
        super().__init__("localhost", timeout=timeout)
        self._path = path

    def connect(self) -> None:
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(self.timeout)
        self.sock.connect(self._path)


def docker_action(name: str, action: str, timeout: float = 20.0) -> bool:
    try:
        connection = UnixHTTPConnection(DOCKER_SOCK, timeout=timeout)
        try:
            connection.request("POST", f"/containers/{name}/{action}")
            response = connection.getresponse()
            response.read()
            if response.status in (200, 204, 304, 409):
                log(f"{action} {name}")
                return True
            if response.status == 404:
                log(f"{name} was already absent")
                return True
            log(f"{action} {name}: Docker API returned {response.status}")
            return False
        finally:
            connection.close()
    except OSError as error:
        log(f"{action} {name} failed: {error}")
        return False


def read_health() -> dict | None:
    try:
        with urllib.request.urlopen(ENGINE_HEALTH_URL, timeout=3) as response:
            return json.loads(response.read().decode("utf-8"))
    except Exception:
        return None


def main() -> int:
    log(f"watching {ENGINE_HEALTH_URL}; idle timeout {IDLE_TIMEOUT_S:.0f}s, poll {POLL_INTERVAL_S:.0f}s")
    last_total: int | None = None
    last_activity = time.monotonic()
    last_log = last_activity

    while True:
        health = read_health()
        now = time.monotonic()
        if health is not None:
            total = int(health.get("total_requests") or 0)
            if last_total is None:
                last_total = total
            active = (
                bool(health.get("busy"))
                or int(health.get("active_requests") or 0) > 0
                or int(health.get("active_batch_size") or 0) > 0
                or int(health.get("queued_requests") or 0) > 0
            )
            if total != last_total or active:
                last_activity = now
            last_total = total

        idle = now - last_activity
        if idle >= IDLE_TIMEOUT_S:
            log(f"idle for {idle:.0f}s (limit {IDLE_TIMEOUT_S:.0f}s); stopping the stack")
            for name in KILL_FIRST:
                docker_action(name, "kill?signal=SIGKILL")
            for name in STOP_GRACEFUL:
                docker_action(name, "stop?t=10")
            log("stack stopped; memory released")
            return 0

        if now - last_log >= 60:
            log(f"idle {idle:.0f}s / {IDLE_TIMEOUT_S:.0f}s")
            last_log = now
        time.sleep(POLL_INTERVAL_S)


if __name__ == "__main__":
    raise SystemExit(main())
