"""Compact, line-oriented notifications for text and card adapters."""

from datetime import datetime

from news import BJ, local


def percent(value):
    return f"{value:.2f}".rstrip("0").rstrip(".") + "%"


def group_name(group):
    return group.replace("Gemini Models", "Gemini").replace(
        "Claude and GPT models", "Claude / GPT"
    )


def short_time(ts):
    return datetime.fromtimestamp(ts, BJ).strftime("%m/%d %H:%M") if ts else "待定"


def digest(groups, credits, now, issues=(), signals=(), snapshot=None):
    rows = []
    for readings in groups.values():
        for group, period, pct, end in readings:
            if period != "weekly":
                continue
            model = (
                group_name(group)
                .removeprefix("Antigravity · ")
                .removeprefix("ChatGPT / ")
            )
            when = short_time(end) if end else "时间未知"
            rows.append(f"{model} | {percent(pct)} | {when}")
    parts = ["AI 额度一览"]
    if rows:
        parts.extend(["模型 | 周剩余 | 下次刷新", *rows])
    else:
        parts.append("暂时无法读取周额度")

    unavailable = [
        name.removesuffix(" 公开预告") for name in issues if name.endswith(" 公开预告")
    ]
    for title, url in signals:
        parts.extend(["官方刷新预告 | " + title, url])
    if not signals and not unavailable:
        parts.append("官方刷新预告 | 暂未发现额外刷新")
    if unavailable:
        status = "、".join(unavailable) + " 预告源暂不可用"
        if not signals and len(unavailable) == 1:
            other = "Codex" if unavailable[0] == "Antigravity" else "Antigravity"
            status = f"{other} 暂未发现 · {status}"
        parts.append("官方刷新预告 | " + status)

    if credits is None:
        status = "暂时无法查询"
    else:
        status = f"可用 {credits['count']} 张"
        if credits["count"]:
            expiries = [e for _, e in credits["cards"] if e and e > now]
            if expiries:
                status += f" · 最早到期 {short_time(min(expiries))}"
            if len(expiries) < credits["count"]:
                status += " · 到期信息不全"
    parts.append("Codex 重置卡 | " + status)
    missing = [s for s in issues if not s.endswith(" 公开预告") and s != "重置卡"]
    if missing:
        parts.append("暂不可用  " + "、".join(missing))
    if snapshot:
        parts.append("Google 快照  " + short_time(snapshot))
    parts.append(f"北京时间 {short_time(now)}")
    return "\n".join(parts)


def weekly_message(group, pct, end):
    return f"周额度即将刷新\n{group_name(group)}\n剩余 | {percent(pct)}\n刷新 | {local(end)}（北京时间）"


def credit_message(expires):
    return f"重置卡即将过期\nChatGPT / Codex\n到期 | {local(expires)}（北京时间）\nhttps://chatgpt.com/settings/usage"
