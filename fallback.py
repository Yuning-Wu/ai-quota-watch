"""One shared, bounded X search when a public announcement feed fails."""

import datetime as dt
import json
import re
from email.utils import parsedate_to_datetime
from http.client import HTTPException, HTTPSConnection
from pathlib import Path

from news import local, preview

HOUR = 3600
DAY = 24 * HOUR
TOKEN = Path.home() / ".config/ai-quota-watch/apify.token"
ACTOR = "/v2/actors/apidojo~twitter-scraper-lite/run-sync-get-dataset-items"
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
        "searchTerms": [f"({query}) -filter:retweets"],
        "sort": "Latest",
        "maxItems": 40,
    }
    # Single POST, no redirects or automatic retries. Never put the token in a URL.
    conn = HTTPSConnection("api.apify.com", timeout=75)
    try:
        conn.request(
            "POST",
            ACTOR + "?timeout=60&maxTotalChargeUsd=0.016&restartOnError=false",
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
        if item.get("noResults") or item.get("isRetweet"):
            continue
        if item.get("error"):
            raise ValueError("search error")
        url = item.get("url") or item.get("twitterUrl") or ""
        matched = re.fullmatch(r"https://(?:x|twitter)\.com/(\w+)/status/(\d+)", url)
        if not matched:
            raise ValueError("missing post URL")
        user = matched[1].lower()
        for name, posts in by_name.items():
            if user not in AUTHORS[name]:
                continue
            created = item["createdAt"]
            try:
                when = parsedate_to_datetime(created)
            except ValueError:
                when = dt.datetime.fromisoformat(created.replace("Z", "+00:00"))
            if when.tzinfo is None:
                when = when.replace(tzinfo=utc)
            text = item["text"]
            if (
                name == "Antigravity"
                and user == "googleaidevs"
                and "antigravity" not in text.lower()
            ):
                continue
            posts.append(
                {
                    "url": f"https://x.com/{user}/status/{matched[2]}",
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


def handle(state, failed, now, persist, notify):
    """Retry delivery without repeating a paid query. The caller holds the state lock."""
    if not failed:
        state.pop("outage", None)
        return True
    group = "、".join(sorted(failed))
    incident = state.setdefault("outage", {"since": now, "attempts": 0})
    start = incident["since"]
    end = start + DAY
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
            f"{group} 免费预告源在 24 小时后仍未恢复。已停止 Apify，继续每 5 分钟检查免费源。",
        )
    try:
        secret = token()
    except ERRORS:
        return notice(
            "no-token",
            f"{group} 免费预告源不可用，Apify 凭据缺失或权限不正确，未发起付费查询。请检查配置。",
        )

    ok = notice(
        "start",
        f"{group} 免费预告源不可用，启用 Apify，每小时最多一次。免费源恢复即停，最晚北京时间 {local(end)} 停止。",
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
                f"{group} 的 Apify 备用查询失败。请检查 Token、套餐与服务状态。本小时不重复扣费查询。",
            )
            and ok
        )
    if incident.get("pending"):
        if notify(incident["pending"]):
            incident.pop("pending")
        else:
            ok = False
    return ok
