"""One shared, bounded X search when a public announcement feed fails."""

import datetime as dt
import json
import re
from email.utils import parsedate_to_datetime
from http.client import HTTPException, HTTPSConnection
from pathlib import Path

from news import preview

FAILURE_THRESHOLD = 3
HOUR = 3600
DAY = 24 * HOUR
TOKEN = Path.home() / ".config/ai-quota-watch/apify.token"
ACTOR = "/v2/actors/scrape.badger~twitter-tweets-scraper/run-sync-get-dataset-items"
AUTHORS = {
    "Codex": ("thsottiaux",),
    "Antigravity": ("_mohansolo", "_anshulr", "antigravity", "googleaidevs"),
}
ERRORS = (
    OSError,
    HTTPException,
    ValueError,
    TypeError,
    KeyError,
    AttributeError,
    OverflowError,
    IndexError,
)


def search(names, token):
    authors = [author for name in sorted(names) for author in AUTHORS[name]]
    query = " OR ".join("from:" + author for author in authors)
    payload = {
        "mode": "Advanced Search",
        "query": f"({query}) -is:retweet",
        "query_type": "Latest",
        "max_results": 40,
    }
    # Single POST, no redirects or automatic retries. Never put the token in a URL.
    conn = HTTPSConnection("api.apify.com", timeout=75)
    try:
        conn.request(
            "POST",
            ACTOR + "?timeout=60&maxTotalChargeUsd=0.006&restartOnError=false",
            body=json.dumps(payload).encode(),
            headers={
                "Authorization": "Bearer " + token,
                "Content-Type": "application/json",
            },
        )
        response = conn.getresponse()
        if response.status not in (200, 201):
            raise ValueError("Actor unavailable")
        items = json.loads(response.read(4000000))
        if not isinstance(items, list):
            raise TypeError("invalid results")
        return items
    finally:
        conn.close()


def announcements(items, names, now):
    by_name = {name: [] for name in names}
    utc = dt.timezone.utc
    for item in items:
        if item.get("is_retweet"):
            continue
        if item.get("error"):
            raise ValueError("search error")
        user = item["username"].lstrip("@").lower()
        post_id = str(item["id"])
        if not re.fullmatch(r"[0-9]+", post_id):
            raise ValueError("invalid post identifier")
        for name, posts in by_name.items():
            if user not in AUTHORS[name]:
                continue
            created = item["created_at"]
            try:
                when = parsedate_to_datetime(created)
            except ValueError:
                when = dt.datetime.fromisoformat(created.replace("Z", "+00:00"))
            if when.tzinfo is None:
                when = when.replace(tzinfo=utc)
            text = item.get("full_text") or item["text"]
            if (
                name == "Antigravity"
                and user == "googleaidevs"
                and "antigravity" not in text.lower()
            ):
                continue
            posts.append(
                {
                    "url": f"https://x.com/{user}/status/{post_id}",
                    "text": text,
                    "at": when.astimezone(utc).isoformat(),
                }
            )

    out = []
    for name, posts in by_name.items():
        feed = {
            "stale": False,
            "events": [],
            "tweets": posts,
            "fetched_at": dt.datetime.fromtimestamp(now, utc).isoformat(),
        }
        result = preview(feed, now, authors=AUTHORS[name], max_age=2 * HOUR)
        if result:
            url, label, _ = result
            out.append(
                (
                    url,
                    now + 14 * DAY,
                    f"{name} 临时刷新预告 · Apify 备用查询\n{label}\n{url}",
                )
            )
    return out


def token():
    if not TOKEN.is_file() or TOKEN.stat().st_mode & 0o077:
        raise ValueError("missing or non-private token")
    secret = TOKEN.read_text().strip()
    if not re.fullmatch(r"[a-zA-Z0-9._~-]{25,256}", secret):
        raise ValueError("invalid token")
    return secret


def handle(state, failed, now, persist, notify, *, deferred=()):
    """Count only attempted checks. Successful feeds drop out of the streak map."""
    previous = state.get("feed_streaks", {})
    streaks = {
        name: previous.get(name, 0) + (0 if name in deferred else 1) for name in failed
    }
    state["feed_streaks"] = streaks
    failed = {name for name, count in streaks.items() if count >= FAILURE_THRESHOLD}
    if not failed:
        state.pop("outage", None)
        return True
    group = "、".join(sorted(failed))
    incident = state.setdefault("outage", {"since": now, "attempts": 0})
    start = incident["since"]
    end = start + DAY
    # A second feed can qualify later without restarting the shared budget.
    if failed.difference(incident.get("sources", ())):
        incident["notice_since"] = now
    incident["sources"] = sorted(failed)

    def notice(kind, message):
        if kind in incident.get("notices", []):
            return True
        if not notify([(f"feed:{start}:{kind}", now + 2 * DAY, message)]):
            return False
        incident.setdefault("notices", []).append(kind)
        persist(state)
        return True

    if now >= end:
        return notice(
            "expired",
            f"备用查询已停止\n影响范围 | {group}\n免费源已中断 24 小时。\n仍会每 5 分钟检查恢复情况。",
        )
    notice_since = incident.get("notice_since", start)
    try:
        secret = token()
    except ERRORS:
        return notice(
            f"no-token:{notice_since}",
            f"免费预告连续 {FAILURE_THRESHOLD} 次查询失败\n影响范围 | {group}\n备用查询 | 未启动\n请检查 Apify 凭据和文件权限。",
        )

    ok = notice(
        f"start:{notice_since}",
        f"免费预告连续 {FAILURE_THRESHOLD} 次查询失败\n影响范围 | {group}\nApify 补查 | 每小时最多 1 次",
    )
    if incident["attempts"] < 24 and now >= state.get("next_paid", 0):
        # Reserve the slot before the network call. A crash or timeout can still incur a charge.
        incident["attempts"] += 1
        state["next_paid"] = now + HOUR
        persist(state)
        try:
            results = announcements(search(failed, secret), failed, now)
            incident["pending"] = results
            incident.pop("error", None)
        except ERRORS:
            incident["error"] = True
        persist(state)
    if incident.get("error"):
        ok = (
            notice(
                "error",
                f"Apify 补查失败\n影响范围 | {group}\n本小时不再尝试。请检查 Token、套餐和服务状态。",
            )
            and ok
        )
    if incident.get("pending"):
        if notify(incident["pending"]):
            incident.pop("pending")
        else:
            ok = False
    return ok
