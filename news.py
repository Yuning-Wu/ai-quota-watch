"""Read the public announcements, never send account data."""

import datetime as dt
import json
import re
import urllib.request
from email.utils import parsedate_to_datetime
from urllib.error import HTTPError
from zoneinfo import ZoneInfo

from providers import timestamp as stamp

BJ = ZoneInfo("Asia/Shanghai")
PT = ZoneInfo("America/Los_Angeles")


class RetryLater(TimeoutError):
    """Retry-After is still in effect. No request was made."""


class StaleFeed(ValueError):
    """The feed timestamp or freshness flag is outside our accepted range."""


def local(ts):
    return dt.datetime.fromtimestamp(ts, BJ).strftime("%m月%d日 %H:%M")


def get_feed(url, state, now):
    wait = state.setdefault("retry", {})
    if now < wait.get(url, 0):
        raise RetryLater("retry later")
    req = urllib.request.Request(
        url, headers={"User-Agent": "AI-Quota-Watch/1.0 (personal quota monitor)"}
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as response:
            return json.loads(response.read(4000000))
    except HTTPError as error:
        if error.code == 429:
            value = error.headers.get("Retry-After", "900").strip()
            wait[url] = (
                now + int(value)
                if value.isdigit()
                else parsedate_to_datetime(value).timestamp()
            )
        raise


def window(text, posted):
    match = re.search(
        r"\b(by|before|around|at)\s+(\d{1,2})(?::([0-5]\d))?\s*(am|pm)\s*(pst|pdt|pt)\b",
        text,
        re.IGNORECASE,
    )
    if not match or not 1 <= int(match[2]) <= 12:
        return None, ""
    zone = {
        "pst": dt.timezone(dt.timedelta(hours=-8)),
        "pdt": dt.timezone(dt.timedelta(hours=-7)),
        "pt": PT,
    }[match[5].lower()]
    start = dt.datetime.fromtimestamp(posted, zone)
    hour = int(match[2]) % 12 + 12 * (match[4].lower() == "pm")
    end = start.replace(hour=hour, minute=int(match[3] or 0), second=0, microsecond=0)
    if "tomorrow" in text.lower():
        end += dt.timedelta(days=1)
    suffix = {"by": "前", "before": "前", "around": "左右", "at": ""}[match[1].lower()]
    return end.timestamp(), "预计北京时间" + local(end.timestamp()) + suffix + "刷新"


def preview(feed, now, *, authors=("thsottiaux",), max_age=3600):
    if (
        feed.get("stale") is not False
        or not -300 <= now - stamp(feed["fetched_at"]) <= 1800
    ):
        raise StaleFeed("公开数据已过期")
    if not isinstance(feed["tweets"], list) or not isinstance(feed["events"], list):
        raise TypeError("invalid feed")
    last = max(
        (
            stamp(e["announced_at"])
            for e in feed["events"]
            if e.get("group") == "reset"
            and e.get("announcement_state") == "announced"
            and e.get("announced_at")
            and stamp(e["announced_at"]) <= now
        ),
        default=0,
    )
    for post in sorted(feed["tweets"], key=lambda p: p["at"], reverse=True):
        ts = stamp(post["at"])
        if ts <= last or not 0 <= now - ts < 48 * 3600:
            continue
        msg = " ".join(post["text"].lower().replace("’", "'").split())
        if (
            re.search(
                r"\b(banked|redeem|maybe|might|if|no reset|won't|not going to|would)\b",
                msg,
            )
            or "?" in msg
        ):
            continue
        if not re.search(
            r"\b(reset(?:ting|ing|s)?\b.{0,55}\b(lands|landing|coming|after|tomorrow|soon|tonight|later|by|within|in (?:a|the|\d+))|(?:we will|we'll|will|going to|tomorrow,? we)\s+(?:be )?reset(?:ting|ing)?|limits will (?:be )?reset)\b",
            msg,
        ):
            if re.search(
                r"\breset (?:has )?(?:landed|is done|is live|confirmed)\b", msg
            ):
                break
            continue
        end, label = window(msg, ts)
        if end and end <= now:
            continue
        if not end and now - ts > max_age:
            continue
        url = post["url"]
        match = re.fullmatch(r"https://x\.com/(\w+)/status/\d+", url)
        if not match or match[1] not in authors:
            continue
        quote = re.sub(r"https?://\S+", "", msg).strip()
        return url, label or "团队提到即将刷新，时间请核对原帖", quote


def google_preview(feed, now):
    if not -300 <= now - stamp(feed["meta"]["generated_at"]) <= 1800:
        raise StaleFeed("Google 预告数据过期")
    data = feed["data"]
    event = data["scheduled_reset"]
    if event is None:
        return None
    if event["status"] != "scheduled":
        raise ValueError("unknown status")
    announced = stamp(event["announced_at"])
    last = data.get("latest_reset") or {}
    if announced > now + 300 or (last and announced <= stamp(last["announced_at"])):
        return None
    url = event["source"]["url"]
    if not re.fullmatch(r"https://x\.com/[A-Za-z0-9_]+/status/\d+", url):
        raise ValueError("来源不匹配")
    end, label = window(event["text"], announced)
    if end and end <= now:
        return None
    return url, label or "团队已预告额度刷新，具体时间请查看原帖", event["text"]


SOURCES = {
    "Codex": (
        "https://codex-reset.com/api/feed?locale=zh",
        preview,
        "https://codex-reset.com/",
    ),
    "Antigravity": (
        "https://www.agyresets.com/api/v1/status",
        google_preview,
        "https://agyresets.com/",
    ),
}
