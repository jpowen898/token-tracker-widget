#!/usr/bin/env python3
"""Calendar window for marking vacation days and holidays.

Opened from the token-tracker dropdown. Clicking a weekday cycles it through
working, vacation and holiday, and every change is saved straight to the
tracker's config file, which token_tracker.py reads on its next refresh.
"""

import calendar
import sys
from datetime import date

import token_tracker as tracker

NEXT_STATE = {"work": "vacation", "vacation": "holiday", "holiday": "work"}

CSS = """
button.day { min-width: 46px; min-height: 42px; border-radius: 10px; padding: 0; }
button.day.vacation, .chip.vacation { background: #3584e4; color: white; }
button.day.holiday, .chip.holiday { background: #e66100; color: white; }
button.day.weekend { opacity: 0.4; }
button.day.today { font-weight: 800; box-shadow: inset 0 0 0 2px alpha(currentColor, 0.7); }
.chip { border-radius: 8px; padding: 2px 10px; }
.chip.work { background: alpha(currentColor, 0.1); }
"""


class DayMarks:
    """Tracks which days are vacation or holidays and saves changes to the config."""

    def __init__(self, config):
        self.config = config
        self.vacation = tracker.expand_dates(config.get("vacation", []))
        self.holidays = tracker.expand_dates(config.get("extra_holidays", []))
        self.working = tracker.expand_dates(config.get("working_holidays", []))

    def builtin(self, day):
        federal = self.config.get("holidays", "us_federal") == "us_federal"
        return federal and day in tracker.us_federal_holidays(day.year)

    def state(self, day):
        if day.weekday() >= 5:
            return "weekend"
        if day in self.vacation:
            return "vacation"
        if day in self.holidays or (self.builtin(day) and day not in self.working):
            return "holiday"
        return "work"

    def cycle(self, day):
        """Moves a weekday to its next state: working, vacation, then holiday.

        A built-in holiday set to working is recorded as an exception rather
        than removed, so the built-in list itself never changes.
        """
        target = NEXT_STATE[self.state(day)]
        for marks in (self.vacation, self.holidays, self.working):
            marks.discard(day)
        if target == "vacation":
            self.vacation.add(day)
        elif target == "holiday" and not self.builtin(day):
            self.holidays.add(day)
        elif target == "work" and self.builtin(day):
            self.working.add(day)
        self.save()

    def save(self):
        self.config["vacation"] = sorted(d.isoformat() for d in self.vacation)
        self.config["extra_holidays"] = sorted(d.isoformat() for d in self.holidays)
        self.config["working_holidays"] = sorted(d.isoformat() for d in self.working)
        tracker.save_config(self.config)


def run():
    import gi

    gi.require_version("Gtk", "4.0")
    gi.require_version("Adw", "1")
    from gi.repository import Adw, Gdk, Gtk

    class Window(Adw.ApplicationWindow):
        def __init__(self, app):
            super().__init__(application=app, title="Claude spend: days off", resizable=False)
            self.marks = DayMarks(tracker.load_config())
            self.month = date.today().replace(day=1)

            provider = Gtk.CssProvider()
            provider.load_from_string(CSS)
            Gtk.StyleContext.add_provider_for_display(
                Gdk.Display.get_default(), provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
            )

            self.title_label = Gtk.Label(hexpand=True, css_classes=["title-3"])
            nav = Gtk.Box(spacing=6)
            nav.append(self.button("go-previous-symbolic", lambda: self.shift(-1)))
            nav.append(self.title_label)
            today = Gtk.Button(label="Today")
            today.connect("clicked", lambda _b: self.show_month(date.today().replace(day=1)))
            nav.append(today)
            nav.append(self.button("go-next-symbolic", lambda: self.shift(1)))

            self.grid = Gtk.Grid(row_spacing=4, column_spacing=4, halign=Gtk.Align.CENTER)
            self.summary = Gtk.Label(css_classes=["dim-label"])

            legend = Gtk.Box(spacing=8, halign=Gtk.Align.CENTER)
            for name in ("work", "vacation", "holiday"):
                legend.append(Gtk.Label(label=name.capitalize(), css_classes=["chip", name]))
            hint = Gtk.Label(label="Click a weekday to cycle it", css_classes=["dim-label"])

            budget = Gtk.SpinButton.new_with_range(0, 100000, 10)
            budget.set_value(float(self.marks.config.get("monthly_budget_usd", 600)))
            budget.connect("value-changed", self.on_budget)
            budget_row = Gtk.Box(spacing=12)
            budget_row.append(Gtk.Label(label="Monthly budget ($)", hexpand=True, xalign=0))
            budget_row.append(budget)

            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
            for margin in ("top", "bottom", "start", "end"):
                box.set_property(f"margin-{margin}", 16)
            for child in (nav, self.grid, self.summary, legend, hint, Gtk.Separator(), budget_row):
                box.append(child)

            view = Adw.ToolbarView()
            view.add_top_bar(Adw.HeaderBar())
            view.set_content(box)
            self.set_content(view)
            self.show_month(self.month)

        def button(self, icon, action):
            button = Gtk.Button(icon_name=icon)
            button.connect("clicked", lambda _b: action())
            return button

        def shift(self, months):
            index = self.month.year * 12 + self.month.month - 1 + months
            self.show_month(date(index // 12, index % 12 + 1, 1))

        def show_month(self, month):
            self.month = month
            self.title_label.set_label(f"{month:%B %Y}")
            while child := self.grid.get_first_child():
                self.grid.remove(child)
            for column, name in enumerate(calendar.day_abbr):
                self.grid.attach(Gtk.Label(label=name, css_classes=["dim-label"]), column, 0, 1, 1)
            for row, week in enumerate(calendar.Calendar().monthdatescalendar(month.year, month.month), 1):
                for column, day in enumerate(week):
                    if day.month == month.month:
                        self.grid.attach(self.day_button(day), column, row, 1, 1)
            self.update_summary()

        def day_button(self, day):
            state = self.marks.state(day)
            classes = ["day", "flat", state] + (["today"] if day == date.today() else [])
            button = Gtk.Button(label=str(day.day), css_classes=classes, sensitive=state != "weekend")
            button.connect("clicked", self.on_day, day)
            return button

        def on_day(self, _button, day):
            self.marks.cycle(day)
            self.show_month(self.month)

        def on_budget(self, spin):
            self.marks.config["monthly_budget_usd"] = spin.get_value()
            self.marks.save()
            self.update_summary()

        def update_summary(self):
            config = self.marks.config
            workdays = len(tracker.workdays_in_month(self.month, config))
            budget = float(config.get("monthly_budget_usd", 600))
            daily = f"${budget / workdays:,.2f} per day" if workdays else "no working days"
            self.summary.set_label(f"{workdays} working days  ·  {daily}")

    app = Adw.Application(application_id="local.tokentracker.Calendar")
    app.connect("activate", lambda a: (a.get_active_window() or Window(a)).present())
    return app.run(sys.argv)


if __name__ == "__main__":
    sys.exit(run())
