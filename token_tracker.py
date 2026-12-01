#!/usr/bin/env python3
"""Claude spend tracker backend for the token-tracker GNOME Shell extension.

Sums this month's API-equivalent cost from the Claude Code transcripts in
~/.claude/projects, compares it against a monthly budget spread over working
days, and prints a JSON report that extension.js renders in the top bar.
Settings live in ~/.config/token-tracker/config.toml.
"""

import argparse
import calendar
import json
import os
import sys
import tomllib
from datetime import date, datetime, timedelta
from pathlib import Path

TRANSCRIPTS = Path.home() / ".claude" / "projects"
CONFIG_PATH = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "token-tracker" / "config.toml"
CACHE_DIR = Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache")) / "token-tracker"
HISTORY_PATH = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share")) / "token-tracker" / "history.json"
HISTORY_MONTHS = 12

# USD per million tokens as (input, output, cache_read), matched by model id prefix.
PRICES = {
    "claude-fable-5-2": (8.0, 40.0, 0.20),
    "claude-mythos-5-2": (8.0, 40.0, 0.20),
    "claude-fable-5-1": (10.0, 50.0, 0.25),
    "claude-fable-5": (10.0, 50.0, 1.00),
    "claude-opus-5-5": (4.0, 20.0, 0.20),
    "claude-opus-5": (5.0, 25.0, 0.50),
    "claude-opus-4": (5.0, 25.0, 0.50),
    "claude-sonnet-5-5": (2.0, 10.0, 0.10),
    "claude-sonnet-5": (2.0, 10.0, 0.20),
    "claude-sonnet-4": (3.0, 15.0, 0.30),
    "claude-haiku-5-5": (0.10, 0.50, 0.01),
    "claude-haiku-4-5": (1.0, 5.0, 0.10),
}
CACHE_WRITE_5M = 1.25
CACHE_WRITE_1H = 2.0
FAST_MODE = 2.0
WARN_RATIO = 0.8
UNATTRIBUTED = "unattributed"


def us_federal_holidays(year):
    """Returns the observed dates of the US federal holidays touching a year."""

    def nth_weekday(month, weekday, n):
        first = date(year, month, 1)
        return first + timedelta(days=(weekday - first.weekday()) % 7 + 7 * (n - 1))

    def last_weekday(month, weekday):
        last = date(year, month, calendar.monthrange(year, month)[1])
        return last - timedelta(days=(last.weekday() - weekday) % 7)

    actual = [
        date(year, 1, 1),
        nth_weekday(1, 0, 3),
        nth_weekday(2, 0, 3),
        last_weekday(5, 0),
        date(year, 6, 19),
        date(year, 7, 4),
        nth_weekday(9, 0, 1),
        nth_weekday(10, 0, 2),
        date(year, 11, 11),
        nth_weekday(11, 3, 4),
        date(year, 12, 25),
        date(year + 1, 1, 1),
    ]
    observed = set()
    for day in actual:
        if day.weekday() == 5:
            day -= timedelta(days=1)
        elif day.weekday() == 6:
            day += timedelta(days=1)
        observed.add(day)
    return observed


def expand_dates(entries):
    """Expands "YYYY-MM-DD" and "YYYY-MM-DD..YYYY-MM-DD" entries into dates."""
    days = set()
    for entry in entries:
        start, _, end = str(entry).partition("..")
        day, last = date.fromisoformat(start.strip()), date.fromisoformat((end or start).strip())
        while day <= last:
            days.add(day)
            day += timedelta(days=1)
    return days


def format_dates(days):
    """Formats dates as a TOML list of strings, joining consecutive days into ranges."""
    runs = []
    for day in sorted(days):
        if runs and day - runs[-1][1] == timedelta(days=1):
            runs[-1][1] = day
        else:
            runs.append([day, day])
    return "[" + ", ".join(f'"{a}"' if a == b else f'"{a}..{b}"' for a, b in runs) + "]"


def save_config(config):
    """Rewrites the config file from a config dict, filling in defaults."""
    prices = config.get("prices") or {}
    if prices:
        price_lines = ["[prices]", *(f'"{model}" = {list(rates)}' for model, rates in prices.items())]
    else:
        price_lines = ["# [prices]", '# "claude-opus-5-5" = [4.0, 20.0, 0.20]']
    lines = [
        "# Claude spend tracker settings. Changes apply on the next refresh.",
        "# The calendar window opened from the tracker's menu rewrites this file.",
        "",
        f"monthly_budget_usd = {float(config.get('monthly_budget_usd', 600)):g}",
        "",
        '# "us_federal" excludes the observed US federal holidays; "none" excludes nothing.',
        f"holidays = \"{config.get('holidays', 'us_federal')}\"",
        "",
        "# Extra company holidays: single dates or inclusive ranges.",
        f"extra_holidays = {format_dates(expand_dates(config.get('extra_holidays', [])))}",
        "",
        "# Built-in holidays that are normal working days for you.",
        f"working_holidays = {format_dates(expand_dates(config.get('working_holidays', [])))}",
        "",
        '# Vacation days: single dates or inclusive ranges like "2026-12-28..2026-12-31".',
        f"vacation = {format_dates(expand_dates(config.get('vacation', [])))}",
        "",
        f"refresh_minutes = {float(config.get('refresh_minutes', 1)):g}",
        "",
        '# "dollars" shows amounts in USD; "percent" shows them as a share of the monthly budget.',
        f"units = \"{config.get('units', 'dollars')}\"",
        "",
        "# Per-model rate overrides in USD per million tokens: [input, output, cache_read].",
        *price_lines,
        "",
    ]
    CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = CONFIG_PATH.with_suffix(".tmp")
    tmp.write_text("\n".join(lines))
    tmp.replace(CONFIG_PATH)


def load_config():
    if not CONFIG_PATH.exists():
        save_config({})
    with CONFIG_PATH.open("rb") as f:
        return tomllib.load(f)


def workdays_in_month(today, config):
    days_off = expand_dates(config.get("extra_holidays", [])) | expand_dates(config.get("vacation", []))
    if config.get("holidays", "us_federal") == "us_federal":
        days_off |= us_federal_holidays(today.year) - expand_dates(config.get("working_holidays", []))
    last = calendar.monthrange(today.year, today.month)[1]
    month = (date(today.year, today.month, d) for d in range(1, last + 1))
    return [d for d in month if d.weekday() < 5 and d not in days_off]


def price_for(model, prices):
    match = max((p for p in prices if model.startswith(p)), key=len, default=None)
    return prices[match] if match else None


def message_cost(usage, rates):
    rate_in, rate_out, rate_read = rates
    writes = usage.get("cache_creation") or {}
    write_1h = writes.get("ephemeral_1h_input_tokens", 0)
    write_5m = usage.get("cache_creation_input_tokens", 0) - write_1h
    cost = (
        usage.get("input_tokens", 0) * rate_in
        + usage.get("output_tokens", 0) * rate_out
        + usage.get("cache_read_input_tokens", 0) * rate_read
        + write_5m * rate_in * CACHE_WRITE_5M
        + write_1h * rate_in * CACHE_WRITE_1H
    ) / 1e6
    return cost * (FAST_MODE if usage.get("speed") == "fast" else 1.0)


def scan_file(path, start, end, prices):
    """Returns {message key: [local day, cost, model]} for days in [start, end).

    A response is logged once per content block, so the costliest record per
    message id wins; that is the one carrying the final output token count.
    """
    found = {}
    with path.open(errors="replace") as f:
        for line in f:
            if '"usage"' not in line:
                continue
            try:
                record = json.loads(line)
                message = record["message"]
                usage, model = message["usage"], message["model"]
                day = datetime.fromisoformat(record["timestamp"]).astimezone().date().isoformat()
            except (ValueError, KeyError, TypeError):
                continue
            if not start <= day < end or model == "<synthetic>":
                continue
            rates = price_for(model, prices)
            cost = message_cost(usage, rates) if rates else None
            key = f"{message.get('id')}:{record.get('requestId')}"
            if key not in found or (cost or 0) > (found[key][1] or 0):
                found[key] = [day, cost, model]
    return found


def scan(start, end, prices, cache_name=None):
    """Collects priced messages dated in [start, end) from the transcripts.

    With a cache name, files unchanged since the previous scan are not reread.
    """
    start_iso, end_iso = start.isoformat(), end.isoformat()
    oldest = datetime(start.year, start.month, start.day).timestamp()
    cache_path = CACHE_DIR / cache_name if cache_name else None
    signature = json.dumps(prices, sort_keys=True)
    old_files = {}
    if cache_path:
        try:
            cache = json.loads(cache_path.read_text())
            if cache.get("prices") == signature:
                old_files = cache.get("files", {})
        except (OSError, ValueError):
            pass

    files = {}
    for path in TRANSCRIPTS.rglob("*.jsonl"):
        try:
            stat = path.stat()
        except OSError:
            continue
        if stat.st_mtime < oldest:
            continue
        stamp = [stat.st_mtime_ns, stat.st_size]
        cached = old_files.get(str(path))
        if cached and cached["stamp"] == stamp:
            files[str(path)] = cached
        else:
            files[str(path)] = {"stamp": stamp, "messages": scan_file(path, start_iso, end_iso, prices)}

    if cache_path:
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        tmp = cache_path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"prices": signature, "files": files}))
        tmp.replace(cache_path)

    # Resumed and forked sessions repeat messages across files.
    messages = {}
    for entry in files.values():
        for key, value in entry["messages"].items():
            if key not in messages or (value[1] or 0) > (messages[key][1] or 0):
                messages[key] = value
    return messages


def load_history(month_start, prices):
    """Returns {day: {model: cost}} for the months before the current one.

    Each finished month is scanned once and archived, so history outlives
    Claude Code's cleanup of old transcripts.
    """
    try:
        months = json.loads(HISTORY_PATH.read_text())
    except (OSError, ValueError):
        months = {}
    wanted, month = [], month_start
    for _ in range(HISTORY_MONTHS):
        month = (month - timedelta(days=1)).replace(day=1)
        wanted.append(month)
    # Months archived as plain daily totals are rescanned once for a per-model split.
    stale = [
        m
        for m in wanted
        if f"{m:%Y-%m}" not in months or any(not isinstance(v, dict) for v in months[f"{m:%Y-%m}"].values())
    ]
    if stale:
        by_day = {}
        for day, cost, model in scan(min(stale), month_start, prices).values():
            if cost is not None:
                models = by_day.setdefault(day, {})
                models[model] = models.get(model, 0.0) + cost
        for m in stale:
            key = f"{m:%Y-%m}"
            days = {d: models for d, models in by_day.items() if d.startswith(key)}
            # Transcripts deleted since a month was archived leave spend with no model.
            for d, total in months.get(key, {}).items():
                gone = total - sum(days.get(d, {}).values())
                if gone > 0.005:
                    days.setdefault(d, {})[UNATTRIBUTED] = gone
            months[key] = {
                d: {model: round(c, 4) for model, c in sorted(models.items())} for d, models in sorted(days.items())
            }
        HISTORY_PATH.parent.mkdir(parents=True, exist_ok=True)
        HISTORY_PATH.write_text(json.dumps(months, indent=1, sort_keys=True))
        for old_scan in CACHE_DIR.glob("scan-*.json"):
            if old_scan.name != f"scan-{month_start:%Y-%m}.json":
                old_scan.unlink(missing_ok=True)
    return {day: models for days in months.values() for day, models in days.items()}


def history_buckets(today, config, spend):
    """Groups daily spend into day, week and month buckets with their paced allowance.

    Covers at least the past year so every window in the widget can be paged.
    """
    budget = float(config.get("monthly_budget_usd", 600))
    first = min([today - timedelta(days=365), *map(date.fromisoformat, spend)]).replace(day=1)
    first_spend = date.fromisoformat(min(spend)) if spend else today
    plans = {}

    def plan_for(day):
        # Days before any recorded usage carry no allowance, so they never read as under pace.
        if day < first_spend:
            return 0.0
        key = (day.year, day.month)
        if key not in plans:
            workdays = set(workdays_in_month(day, config))
            plans[key] = (workdays, budget / len(workdays) if workdays else 0.0)
        workdays, daily = plans[key]
        return daily if day in workdays else 0.0

    days, weeks, months = [], [], []
    day = first
    while day <= today:
        fresh = {"spent": 0.0, "plan": 0.0, "start": day}
        days.append({"label": f"{day:%b} {day.day}", **fresh})
        if not weeks or day.weekday() == 0:
            weeks.append({"label": f"{day:%b} {day.day}", **fresh})
        if day.day == 1:
            months.append({"label": f"{day:%b}", **fresh})
        for group in (days, weeks, months):
            group[-1]["spent"] += spend.get(day.isoformat(), 0.0)
            group[-1]["plan"] += plan_for(day)
            group[-1]["end"] = day
        day += timedelta(days=1)

    def finish(group):
        return [
            {
                "label": b["label"],
                "spent": round(b["spent"], 2),
                "plan": round(b["plan"], 2),
                "from": f"{b['start']:%b} {b['start'].day}",
                "to": f"{b['end']:%b} {b['end'].day}, {b['end'].year}",
                "start": b["start"].isoformat(),
                "end": b["end"].isoformat(),
            }
            for b in group
        ]

    return {"days": finish(days), "weeks": finish(weeks), "months": finish(months)}


def display_unit(config):
    """Returns how amounts are shown: a scale applied to dollars plus the text around the number."""
    budget = float(config.get("monthly_budget_usd", 600))
    if config.get("units") == "percent" and budget:
        return {"scale": 100 / budget, "prefix": "", "suffix": "%", "digits": 1}
    return {"scale": 1.0, "prefix": "$", "suffix": "", "digits": 2}


def show(value, unit):
    """Formats an already scaled amount, dropping its sign."""
    return f"{unit['prefix']}{abs(value):,.{unit['digits']}f}{unit['suffix']}"


def status(delta):
    return "bad" if delta > 0 else "good"


def day_status(ratio):
    """Colours today's usage: green with room to spare, orange near the allowance, red over it."""
    if ratio > 1:
        return "bad"
    return "warn" if ratio >= WARN_RATIO else "good"


def build_report(today, config, messages, history):
    budget = float(config.get("monthly_budget_usd", 600))
    unit = display_unit(config)
    scale = unit["scale"]

    def money(value):
        return show(value * scale, unit)

    def over_under(delta):
        return f"{money(delta)} {'over' if delta > 0 else 'under'}"

    workdays = set(workdays_in_month(today, config))
    month_days = calendar.monthrange(today.year, today.month)[1]
    total_days = len(workdays)
    days_before = sum(1 for d in workdays if d < today)
    is_workday = today in workdays
    days_left = total_days - days_before

    today_iso = today.isoformat()
    by_day, by_model, day_models, unpriced = {}, {}, {}, set()
    for day, cost, model in messages.values():
        if day > today_iso:
            continue
        if cost is None:
            unpriced.add(model)
            continue
        by_day[day] = by_day.get(day, 0.0) + cost
        by_model[model] = by_model.get(model, 0.0) + cost
        models = day_models.setdefault(day, {})
        models[model] = models.get(model, 0.0) + cost
    spent = sum(by_day.values())
    spent_today = by_day.get(today_iso, 0.0)
    spent_before = spent - spent_today

    plan_daily = budget / total_days if total_days else 0.0
    plan_today = plan_daily if is_workday else 0.0
    carry = spent_before - plan_daily * days_before
    month_delta = carry + spent_today - plan_today

    # The rebalanced track spreads what is left evenly over the remaining workdays.
    rebalanced_daily = max(budget - spent_before, 0.0) / days_left if days_left else 0.0
    rebalanced_today = rebalanced_daily if is_workday else 0.0
    under_plan = carry < 0
    allowance = rebalanced_today if under_plan else plan_today

    # The panel shows today's spend as a share of today's allowance.
    percent = unit["suffix"] == "%"
    if not is_workday:
        panel = {"ratio": 0.0, "status": "neutral", "text": "off" if percent else f"${spent_today:,.0f} off"}
    else:
        ratio = spent_today / allowance if allowance else (2.0 if spent_today else 0.0)
        text = f"{ratio * 100:.0f}%" if percent else f"${spent_today:,.0f}/${allowance:,.0f}"
        panel = {"ratio": round(ratio, 4), "status": day_status(ratio), "text": text}

    month_rows = [
        ["Coming into today", over_under(carry), status(carry)],
        ["Through end of today", over_under(month_delta), status(month_delta)],
    ]
    if days_before:
        projected = spent_before / days_before * total_days
        month_rows.append(["Projected month end", money(projected), status(projected - budget)])

    def track(title, daily, today_allowance):
        delta = spent_today - today_allowance
        return {
            "title": title,
            "allowance": f"{money(daily)} / day",
            "today": f"{money(spent_today)} today",
            "verdict": over_under(delta) if is_workday else "day off",
            "status": status(delta) if is_workday else "neutral",
        }

    days, target = [], 0.0
    for dom in range(1, month_days + 1):
        day = date(today.year, today.month, dom)
        target += plan_daily if day in workdays else 0.0
        days.append(
            {
                "dom": dom,
                "workday": day in workdays,
                "spent": round(by_day.get(day.isoformat(), 0.0) * scale, 3) if day <= today else None,
                "target": round(target * scale, 3),
            }
        )

    spend_models = {**history, **day_models}
    history = history_buckets(today, config, {d: sum(m.values()) for d, m in spend_models.items()})
    for bucket in history["days"]:
        models = spend_models.get(bucket["start"], {})
        bucket["models"] = {m: round(c * scale, 3) for m, c in models.items()}
    for buckets in history.values():
        for bucket in buckets:
            bucket["spent"] = round(bucket["spent"] * scale, 3)
            bucket["plan"] = round(bucket["plan"] * scale, 3)

    return {
        "panel": panel,
        "unit": unit,
        "title": f"{money(spent)} of budget" if percent else f"{money(spent)} of {money(budget)}",
        "subtitle": f"{today.strftime('%B')}  ·  {days_before} of {total_days} working days done  ·  "
        f"{money(budget - spent)} {'left' if spent <= budget else 'over budget'}",
        "progress": {
            "spent": spent / budget if budget else 0.0,
            "target": (plan_daily * days_before + plan_today) / budget if budget else 0.0,
            "status": status(month_delta),
        },
        "tracks": [
            track("Even monthly pace", plan_daily, plan_today),
            track("Rebalanced over days left" if under_plan else "Catch-up rate", rebalanced_daily, rebalanced_today),
        ],
        "month_rows": month_rows,
        "chart": {"budget": budget * scale, "today": today.day, "days": days},
        "models": [[m, round(c * scale, 3), money(c)] for m, c in sorted(by_model.items(), key=lambda kv: -kv[1])],
        "unpriced": sorted(unpriced),
        "history": history,
        "refresh_seconds": max(int(float(config.get("refresh_minutes", 1)) * 60), 30),
        "config_path": str(CONFIG_PATH),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--date", type=date.fromisoformat, default=date.today(), help="pretend today is this date")
    parser.add_argument("--text", action="store_true", help="print a readable summary instead of JSON")
    parser.add_argument("--set-units", choices=["dollars", "percent"], help="save the display units first")
    args = parser.parse_args()

    config = load_config()
    if args.set_units and config.get("units", "dollars") != args.set_units:
        config["units"] = args.set_units
        save_config(config)
    prices = {**PRICES, **{k: tuple(v) for k, v in config.get("prices", {}).items()}}
    month_start = args.date.replace(day=1)
    messages = scan(month_start, date.max, prices, f"scan-{month_start:%Y-%m}.json")
    report = build_report(args.date, config, messages, load_history(month_start, prices))

    if not args.text:
        json.dump(report, sys.stdout)
        return
    print(f"today {report['panel']['text']} ({report['panel']['status']})")
    print(f"{report['title']}\n{report['subtitle']}")
    for label, value, _ in report["month_rows"]:
        print(f"  {label:<24}{value}")
    for t in report["tracks"]:
        print(f"{t['title']}: {t['allowance']}, {t['today']} ({t['verdict']})")
    for model, _, cost in report["models"]:
        print(f"  {model:<24}{cost}")
    for b in report["history"]["months"]:
        print(f"  {b['label']} ({b['from']} - {b['to']}): {show(b['spent'], report['unit'])} of {show(b['plan'], report['unit'])}")


if __name__ == "__main__":
    main()
