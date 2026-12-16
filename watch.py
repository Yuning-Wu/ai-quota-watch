"""One pass of the monitor. Run every five minutes via a systemd user timer."""

import argparse
import fcntl
import hashlib
import json
import os
import subprocess
import time
from http.client import HTTPException
from pathlib import Path
from urllib.error import HTTPError, URLError

import fallback
from news import SOURCES, RetryLater, get_feed, local
from presentation import credit_message, digest, group_name, percent, weekly_message
from providers import codex_usage, codex_windows, google_usage, read_snapshot

ROOT = Path(
    os.environ.get("WATCH_STATE_DIR", "~/.local/state/ai-quota-watch")
).expanduser()
STATE = ROOT / "state.json"
DAY = 86400
READ_ERRORS = (
    ValueError,
    KeyError,
    TypeError,
    OSError,
    subprocess.SubprocessError,
    HTTPException,
    AttributeError,
    IndexError,
)


def feed_error(error):
    """Log only the failure category, never request URLs or response text."""
    if isinstance(error, HTTPError):
        return f"HTTP {error.code}"
    if isinstance(error, URLError) and isinstance(error.reason, Exception):
        return type(error.reason).__name__
    return type(error).__name__


def key(value):
    return hashlib.sha256(value.encode()).hexdigest()[:32]


def card_data(result):
    info = result.get("rateLimitResetCredits")
    if not info or not isinstance(info.get("availableCount"), int):
        raise ValueError("reset credit details unavailable")
    rows = [
        (key(str(c["id"])), c.get("expiresAt"))
        for c in info.get("credits") or []
        if c["status"] == "available"
    ]
    return {"count": info["availableCount"], "cards": rows}


def weekly_alerts(rows, now):
    for group, period, remaining, reset in rows:
        if period == "weekly" and reset and 0 < reset - now <= DAY:
            yield (
                f"week:{group}:{int(reset)}",
                reset,
                weekly_message(group, remaining, reset),
            )


def card_alerts(info, now):
    for card, expires in info["cards"]:
        if expires and 0 < expires - now <= 3 * DAY:
            yield (
                f"card:{card}:{int(expires)}",
                expires,
                credit_message(expires),
            )
    if len(info["cards"]) < info["count"]:
        yield (
            "partial-card-list",
            now + DAY,
            "部分重置卡未返回到期信息，请查看用量设置。",
        )


def summary(rows):
    return (
        "\n".join(
            f"{group_name(name)} · 周剩余 {percent(pct)} · "
            + (local(end) + " 刷新" if end else "未返回刷新时间")
            for name, period, pct, end in rows
            if period == "weekly"
        )
        or "暂时无法读取周额度"
    )


def send(event, body):
    # The local hook selects the recipient and owns all messaging credentials.
    hook = os.environ["WATCH_NOTIFY"]
    subprocess.run(
        [hook, key(event)],
        input=body.encode(),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        check=True,
        timeout=40,
    )


def save(state):
    tmp = STATE.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False))
    tmp.replace(STATE)


def deliver(state, events, now, sender, persist):
    sent = state.setdefault("sent", {})
    for old in list(sent):
        if sent[old] <= now:
            del sent[old]
    success = True
    for event, until, body in events:
        digest = key(event)
        if digest in sent or until <= now:
            continue
        try:
            sender(event, body)
        except (OSError, KeyError, subprocess.SubprocessError):
            print("Notification failed. Will retry.", flush=True)
            success = False
        else:
            sent[digest] = until
            persist(state)
    return success


def check(state, now, live=False, announce=False, report=False):
    events, lines, failures = [], [], []
    data = state.setdefault("quota", {})
    down = state.setdefault("failures", {})

    def fail(name):
        failures.append(name)
        since = down.setdefault(name, now)
        if now - since >= 6 * 3600:
            events.append(
                (
                    f"missing:{name}",
                    now + DAY,
                    f"额度查询异常\n来源 | {name}\n已连续 6 小时无法读取，请检查登录和网络。",
                )
            )

    def refresh(name, func, due):
        cached = data.get(name)
        if live and cached and now - cached["at"] < 900 and not due(cached["value"]):
            return cached["value"]
        try:
            value = func()
        except READ_ERRORS:
            fail(name)
            lines.append(name + " 本次无法读取")
            return None
        down.pop(name, None)
        data[name] = {"at": now, "value": value}
        return value

    def near(rows):
        return any(
            period == "weekly"
            and end
            and -900 < end - now <= DAY
            and (end - now > DAY - 900 or end <= now)
            for _, period, _, end in rows
        )

    def read_openai():
        raw = codex_usage()
        try:
            info = card_data(raw)
        except (ValueError, KeyError, TypeError):
            info = None
        return {"rows": codex_windows(raw), "credits": info}

    def openai_due(value):
        return near(value["rows"]) or any(
            e and 3 * DAY - 900 < e - now <= 3 * DAY
            for _, e in (value["credits"] or {}).get("cards", [])
        )

    account = refresh("Codex", read_openai, openai_due)
    all_rows = {}
    info = None
    if account:
        all_rows["Codex"] = account["rows"]
        info = account["credits"]
        if info is not None:
            down.pop("重置卡", None)
            events.extend(card_alerts(info, now))
            lines.append(
                f"可用重置卡 {info['count']} 张"
                + "".join(
                    " · " + local(expires) + " 到期"
                    for _, expires in info["cards"]
                    if expires
                )
            )
        else:
            fail("重置卡")
            lines.append("重置卡详情暂不可用")

    def read_google():
        try:
            return {"rows": google_usage(), "device": False, "time": now}
        except READ_ERRORS:
            if "WATCH_GOOGLE_SNAPSHOT" not in os.environ:
                raise
            at, rows = read_snapshot(os.environ["WATCH_GOOGLE_SNAPSHOT"], now)
            return {"rows": rows, "device": True, "time": at}

    google = refresh(
        "Antigravity", read_google, lambda g: g["device"] or near(g["rows"])
    )
    if google:
        all_rows["Antigravity"] = google["rows"]
        if google["device"]:
            lines.append("Antigravity 来自设备快照 " + local(google["time"]))
    # A previous schedule can still be useful when the account cannot be reached.
    # Never label the last observed balance as live or assume the reset happened.
    for name in ("Codex", "Antigravity"):
        if name in all_rows or name not in data:
            continue
        old = data[name]
        seen = old["value"].get("time", old["at"])
        if 0 < now - seen < 7 * DAY:
            for event, until, body in weekly_alerts(old["value"]["rows"], now):
                events.append(
                    (
                        event,
                        until,
                        body + "\n上次记录 " + local(seen) + "，当前无法复核。",
                    )
                )
    for rows in all_rows.values():
        lines.append(summary(rows))
        events.extend(weekly_alerts(rows, now))

    unavailable = set()
    deferred = set()
    signals = []
    for name, (url, parse, credit) in SOURCES.items():
        channel = name + " 公开预告"
        started = time.monotonic()
        try:
            result = parse(get_feed(url, state, now), now)
            if result:
                link, label, _ = result
                signals.append((name + " · " + label, link))
                weekly = "\n".join(
                    f"{group_name(group).removeprefix('Antigravity · ')} 周剩余 | {percent(pct)}"
                    for group, period, pct, _ in all_rows.get(name, [])
                    if period == "weekly"
                )
                body = "\n".join(
                    s
                    for s in [
                        name + " 临时刷新预告",
                        label,
                        weekly,
                        link,
                        "来源 " + credit,
                    ]
                    if s
                )
                events.append((link, now + 14 * DAY, body))
                lines.append(body)
            else:
                lines.append(name + " 暂无明确预告")
            down.pop(channel, None)
        except READ_ERRORS as error:
            if isinstance(error, RetryLater):
                deferred.add(name)
            else:
                elapsed = time.monotonic() - started
                print(
                    f"{channel} 查询失败 {feed_error(error)} 耗时 {elapsed:.2f}s",
                    flush=True,
                )
            down.setdefault(channel, now)
            failures.append(channel)
            unavailable.add(name)
            lines.append(channel + " 暂不可用")

    state["last_check"] = now
    text = "北京时间 " + local(now) + "\n" + "\n".join(lines)
    if report:
        print(text)
    if announce:
        events.append(
            (
                "setup-v1",
                now + 365 * DAY,
                digest(
                    all_rows,
                    info,
                    now,
                    failures,
                    signals,
                    google["time"] if google and google["device"] else None,
                ),
            )
        )
    if live:
        save(state)
        news_ok = fallback.handle(
            state,
            unavailable,
            now,
            save,
            lambda batch: deliver(state, batch, now, send, save),
            deferred=deferred,
        )
        save(state)
        return deliver(state, events, now, send, save) and news_ok
    for _, _, body in events:
        print(body)
    return not failures


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--run", action="store_true", help="send due notifications")
    mode.add_argument(
        "--announce", action="store_true", help="also send one setup summary"
    )
    mode.add_argument(
        "--inspect", action="store_true", help="show latest cached readings offline"
    )
    args = parser.parse_args()
    os.umask(0o077)
    ROOT.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (ROOT / "lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        state = json.loads(STATE.read_text()) if STATE.exists() else {}
        if args.inspect:
            print(
                "上次检查",
                local(state["last_check"]) if "last_check" in state else "无",
            )
            for name, entry in state.get("quota", {}).items():
                value = entry["value"]
                print(
                    name, local(value.get("time", entry["at"])), summary(value["rows"])
                )
                if value.get("credits"):
                    print("可用重置卡", value["credits"]["count"])
                if value.get("device"):
                    print("设备快照")
            print("待恢复", list(state.get("failures", {})))
            for source, count in state.get("feed_streaks", {}).items():
                print(source, "预告连续失败", count, "次")
            try:
                fallback.token()
                print("Apify 凭据已配置（不验证计费权限）")
            except fallback.ERRORS:
                print("Apify 凭据未配置或文件权限不正确")
            incident = state.get("outage")
            if incident:
                print(
                    "故障开始",
                    local(incident["since"]),
                    "备用查询已尝试",
                    incident["attempts"],
                    "次，截止",
                    local(incident["since"] + DAY),
                )
            else:
                print("Apify 备用查询未启动")
            return
        live = args.run or args.announce
        if not check(state, time.time(), live, args.announce, not live):
            raise SystemExit(1)


if __name__ == "__main__":
    main()
