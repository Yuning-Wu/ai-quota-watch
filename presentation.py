"""Compact, line-oriented notifications for text and card adapters."""

from datetime import datetime
from itertools import groupby

from news import BJ, local


def percent(value):
    return f"{value:.2f}".rstrip("0").rstrip(".") + "%"


def group_name(group):
    return group.replace("Gemini Models", "Gemini").replace(
        "Claude and GPT models", "Claude / GPT"
    )


def short_time(ts):
    return datetime.fromtimestamp(ts, BJ).strftime("%m/%d %H:%M") if ts else "待定"


def quota_table(rows):
    lines = []
    for group, items in groupby(rows, key=lambda row: row[0]):
        values = list(items)
        lines.append(group_name(group))
        if (
            len(values) == 2
            and {row[1] for row in values} == {"weekly", "5h"}
            and values[0][2:] == values[1][2:]
            and not values[0][3]
        ):
            lines.append(f"周 / 5 小时 | {percent(values[0][2])} | 待定")
            continue
        for _, period, pct, end in values:
            label = "周额度" if period == "weekly" else "5 小时"
            lines.append(f"{label} | {percent(pct)} | {short_time(end)}")
    return "\n".join(lines)


def digest(groups, credits, now, issues=(), signals=(), snapshot=None):
    parts = ["AI 额度一览", "周期 | 剩余 | 刷新时间"]
    for rows in groups.values():
        if rows:
            parts.append(quota_table(rows))
    if not groups:
        parts = ["AI 额度一览", "暂时无法读取账户额度"]
    notes = []
    if credits is not None:
        notes.append(f"重置卡 {credits['count']} 张")
        expiries = [e for _, e in credits["cards"] if e and e > now]
        if expiries:
            notes.append(f"最早到期 {short_time(min(expiries))}")
    if not signals and not any("公开预告" in name for name in issues):
        notes.append("暂无临时刷新预告")
    if notes:
        parts.append(" · ".join(notes))
    for title, url in signals:
        parts.extend([title, url])
    if issues:
        parts.append("暂不可用  " + "、".join(issues))
    if snapshot:
        parts.append("Google 快照  " + short_time(snapshot))
    parts.append(f"北京时间 {short_time(now)} · 周刷新前 24 小时、卡到期前 72 小时提醒")
    return "\n".join(parts)


def weekly_message(group, pct, end):
    return f"周额度即将刷新\n{group_name(group)}\n剩余 | {percent(pct)}\n刷新 | {local(end)}（北京时间）"


def credit_message(expires):
    return f"重置卡即将过期\nChatGPT / Codex\n到期 | {local(expires)}（北京时间）\nhttps://chatgpt.com/settings/usage"
