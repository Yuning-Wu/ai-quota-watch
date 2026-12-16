"""Read-only quota clients. No prompts, purchases or reset actions."""

import json
import os
import select
import subprocess
import time
from datetime import datetime
from pathlib import Path


def timestamp(value):
    return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()


def codex_usage():
    binary = os.environ.get("CODEX_BIN", "codex")
    with subprocess.Popen(
        [binary, "app-server"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        bufsize=0,
    ) as process:
        deadline = time.monotonic() + 40

        def request(method, params, number=None):
            data = {"method": method, "params": params}
            if number is not None:
                data["id"] = number
            process.stdin.write((json.dumps(data) + "\n").encode())
            if number is None:
                return
            while time.monotonic() < deadline:
                if not select.select(
                    [process.stdout], [], [], max(0, deadline - time.monotonic())
                )[0]:
                    break
                line = process.stdout.readline()
                if not line:
                    break
                message = json.loads(line)
                if message.get("id") == number and "method" not in message:
                    if "error" in message:
                        raise ValueError("account read failed")
                    return message["result"]
            raise TimeoutError("account read timed out")

        try:
            request(
                "initialize",
                {
                    "clientInfo": {"name": "quota_watch", "version": "1.0"},
                    "capabilities": {"experimentalApi": True},
                },
                1,
            )
            request("initialized", {})
            return request(
                "account/rateLimits/read", {"excludeResetCreditDetails": False}, 2
            )
        finally:
            process.terminate()
            try:
                process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                process.kill()


def codex_windows(result):
    limits = (result.get("rateLimitsByLimitId") or {}).get("codex") or result[
        "rateLimits"
    ]
    rows = []
    for key in ("primary", "secondary"):
        row = limits.get(key)
        if not row:
            continue
        duration = row.get("windowDurationMins")
        if duration in (300, 10080):
            rows.append(
                (
                    "ChatGPT / Codex",
                    "weekly" if duration == 10080 else "5h",
                    100 - float(row["usedPercent"]),
                    row.get("resetsAt"),
                )
            )
    if not rows:
        raise ValueError("missing quota windows")
    return rows


def google_windows(result):
    if result["status"] != "SUCCESS" or result["command"]["name"] != "usage":
        raise ValueError("usage unavailable")
    rows = []
    for group in result["command"]["data"]["groups"]:
        for bucket in group["buckets"]:
            if bucket["window"] not in ("weekly", "5h"):
                continue
            reset = bucket.get("reset_time")
            rows.append(
                (
                    "Antigravity · " + group["name"],
                    bucket["window"],
                    100 * float(bucket["remaining_fraction"]),
                    timestamp(reset) if reset else None,
                )
            )
    if not rows:
        raise ValueError("no groups")
    return rows


def google_usage():
    # Keep only the OAuth session environment. Never pass model API keys.
    env = {
        k: os.environ[k]
        for k in (
            "PATH",
            "HOME",
            "USER",
            "LANG",
            "TMPDIR",
            "LOGNAME",
            "SHELL",
            "XDG_CONFIG_HOME",
            "XDG_RUNTIME_DIR",
        )
        if k in os.environ
    }
    binary = os.environ.get("AGY_BIN", "agy")
    subprocess.run(
        [binary, "login", "--status"],
        env=env,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        timeout=12,
        check=True,
    )
    result = subprocess.run(
        [binary, "usage", "--json"],
        env=env,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        timeout=40,
        check=True,
    )
    return google_windows(json.loads(result.stdout))


def read_snapshot(path, now):
    data = json.loads(Path(path).read_text())
    if not 0 <= now - data["as_of"] <= 3600:
        raise ValueError("old snapshot")
    return data["as_of"], data["rows"]
