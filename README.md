# Claude Spend Tracker

A GNOME Shell top-bar indicator that shows how your Claude spend is tracking
against a monthly budget, paced over your working days.

It prices the Claude Code transcripts on this machine, so the numbers are
current to within a minute rather than waiting on a billing dashboard.

![The dropdown in percent mode](docs/screenshot.png)

## What it shows

The top bar shows an icon, a bar and a short label for today:

- The bar fills as today's spend approaches today's allowance.
- The icon and bar are green below 80% of the allowance, orange from 80% to
  100%, and red above it.
- The label is today's spend against the allowance (`$19/$50`), or the share of
  the allowance used (`38%`) in percent mode.

The `$` and `%` buttons at the top of the dropdown switch every amount between
dollars and a percentage of the monthly budget, which keeps dollar figures off
the screen.

Clicking the indicator opens a dropdown with:

- **Month summary**: spend against budget, with a marker at today's on-pace
  target.
- **Even monthly pace**: budget divided by the working days in the month, and
  whether today is over or under that.
- **Rebalanced**: what is left divided by the working days remaining, and
  whether today is over or under that. When you are over for the month this
  becomes a catch-up rate.
- **Cumulative spend vs even pace** for the current month.
- **History**: week, month, 3 month, 6 month and 1 year windows aligned to
  calendar weeks and months, opening on the current month. Per period shows
  bars against each period's allowance; cumulative shows month-to-date spend
  against pace, restarting on the 1st of each month. Scroll over the chart or
  use the arrows to page back in time.
- **By model**: a bar chart of spend per model over the range the history
  view shows.

## Requirements

- GNOME Shell 46 (tested), 47 or 48
- Python 3.11 or newer
- GTK 4 and libadwaita Python bindings (`python3-gi`, `gir1.2-gtk-4.0`,
  `gir1.2-adw-1`) for the calendar editor

## Install

```bash
git clone https://github.com/jpowen898/token-tracker-widget.git
cd token-tracker-widget
./install.sh
```

This symlinks the repository into
`~/.local/share/gnome-shell/extensions/token-tracker@jpowen898.github.io` and enables the
extension. On Wayland, log out and back in to load it. The same applies after
changing `extension.js`; changes to the Python files take effect on the next
refresh.

## Working days, holidays and vacation

Working days are weekdays minus holidays and vacation. Choose **Edit budget,
holidays and vacation…** in the dropdown to open a calendar:

- Click a weekday to cycle it between working, vacation and holiday.
- US federal holidays are marked already. Click one to make it a working day.
- The monthly budget is set at the bottom of the window.

Changes are saved as you click. Settings live in
`~/.config/token-tracker/config.toml`, which can also be edited by hand:

| Key | Meaning |
| --- | --- |
| `monthly_budget_usd` | Monthly budget in dollars. |
| `holidays` | `"us_federal"` or `"none"`. |
| `extra_holidays` | Extra holidays, as dates or `"start..end"` ranges. |
| `working_holidays` | Built-in holidays you work. |
| `vacation` | Vacation days, as dates or `"start..end"` ranges. |
| `refresh_minutes` | How often the indicator refreshes. |
| `units` | `"dollars"` or `"percent"`; set by the `$` and `%` buttons. |
| `[prices]` | Per-model rate overrides: `[input, output, cache_read]` per million tokens. |

## How spend is calculated

`token_tracker.py` reads every transcript under `~/.claude/projects`, takes the
token usage of each response, and prices it at API list rates per model:
input, output, cache reads, and cache writes at 1.25x input for 5 minute
entries and 2x for 1 hour entries. Fast mode responses are priced at 2x.

The result is an estimate. It covers Claude Code and the desktop app's Code tab
on this machine only, and uses list prices, so it can differ from what your
organization is billed.

Claude Code deletes old transcripts, so each finished month is saved once to
`~/.local/share/token-tracker/history.json`. Past months keep the dollar totals
from when they were archived, while the budget and day-off settings applied to
them are the current ones.

## Files

| File | Purpose |
| --- | --- |
| `extension.js` | The indicator, dropdown and charts. |
| `stylesheet.css` | Styles for the indicator and dropdown. |
| `token_tracker.py` | Scans transcripts and prints the report as JSON. |
| `calendar_editor.py` | The calendar window for days off and budget. |
| `metadata.json` | GNOME Shell extension metadata. |
| `install.sh` | Links and enables the extension. |

`token_tracker.py --text` prints a readable summary, and `--date YYYY-MM-DD`
runs it as if it were that day.

## License

MIT. See [LICENSE](LICENSE).
