// Top-bar indicator for Claude spend. Runs token_tracker.py on a timer and
// whenever the menu opens, then renders its JSON report as a panel icon, day
// bar and label, plus a dropdown with pace cards and charts.

import Clutter from 'gi://Clutter';
import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import GObject from 'gi://GObject';
import Pango from 'gi://Pango';
import St from 'gi://St';

import {Extension} from 'resource:///org/gnome/shell/extensions/extension.js';
import * as Main from 'resource:///org/gnome/shell/ui/main.js';
import * as PanelMenu from 'resource:///org/gnome/shell/ui/panelMenu.js';
import * as PopupMenu from 'resource:///org/gnome/shell/ui/popupMenu.js';

const CHART_WIDTH = 380;
const GOOD = [0.34, 0.78, 0.47];
const WARN = [0.96, 0.65, 0.25];
const BAD = [0.94, 0.38, 0.38];
const ACCENT = [0.38, 0.63, 0.92];
const RETRY_SECONDS = 60;
const SCROLL_STEP = 0.5;
const UNITS = [
    {key: 'dollars', name: '$'},
    {key: 'percent', name: '%'},
];

// History windows: which bucket size to show and how many of them.
const WINDOWS = [
    {name: 'Week', kind: 'days', count: 7},
    {name: 'Month', kind: 'days', count: 30},
    {name: '3 mo', kind: 'weeks', count: 13},
    {name: '6 mo', kind: 'weeks', count: 26},
    {name: '1 yr', kind: 'months', count: 12},
];
const DEFAULT_WINDOW = 1;
const HISTORY_MODES = [
    {key: 'bars', name: 'Per period', draw: drawHistory},
    {key: 'cumulative', name: 'Cumulative', draw: drawCumulative},
];

function statusColor(status) {
    return {bad: BAD, warn: WARN}[status] ?? GOOD;
}

function amount(value, unit, digits = unit.digits) {
    return `${unit.prefix}${Math.abs(value).toFixed(digits)}${unit.suffix}`;
}

function foreground(area) {
    const c = area.get_theme_node().get_foreground_color();
    return [c.red / 255, c.green / 255, c.blue / 255];
}

function roundedRect(cr, x, y, w, h, r) {
    r = Math.min(r, w / 2, h / 2);
    cr.newSubPath();
    cr.arc(x + w - r, y + r, r, -Math.PI / 2, 0);
    cr.arc(x + w - r, y + h - r, r, 0, Math.PI / 2);
    cr.arc(x + r, y + h - r, r, Math.PI / 2, Math.PI);
    cr.arc(x + r, y + r, r, Math.PI, 1.5 * Math.PI);
    cr.closePath();
}

// Panel icon: a spark tinted by how today's spend compares to its allowance.
function drawIcon(area, status) {
    const cr = area.get_context();
    const [w, h] = area.get_surface_size();
    const color = status === 'neutral' ? foreground(area) : statusColor(status);
    const rays = 8, inner = 2, outer = Math.min(w, h) / 2 - 1;
    cr.setSourceRGBA(...color, 1);
    cr.setLineWidth(1.8);
    cr.setLineCap(1);
    for (let i = 0; i < rays; i++) {
        const angle = (i / rays) * 2 * Math.PI;
        const reach = i % 2 ? outer * 0.72 : outer;
        cr.moveTo(w / 2 + inner * Math.cos(angle), h / 2 + inner * Math.sin(angle));
        cr.lineTo(w / 2 + reach * Math.cos(angle), h / 2 + reach * Math.sin(angle));
    }
    cr.stroke();
    cr.$dispose();
}

// Panel bar: today's spend as a share of today's allowance.
function drawDayBar(area, panel) {
    const cr = area.get_context();
    const [w, h] = area.get_surface_size();
    const fg = foreground(area);
    const barH = 8, barY = (h - barH) / 2;
    cr.setSourceRGBA(...fg, 0.25);
    roundedRect(cr, 0, barY, w, barH, barH / 2);
    cr.fill();
    const fill = Math.min(panel.ratio, 1) * w;
    if (fill > 0) {
        cr.setSourceRGBA(...statusColor(panel.status), 1);
        roundedRect(cr, 0, barY, Math.max(fill, barH), barH, barH / 2);
        cr.fill();
    }
    cr.$dispose();
}

// Budget bar: filled to the spend so far, with a tick at today's on-pace target.
function drawProgress(area, progress) {
    const cr = area.get_context();
    const [w, h] = area.get_surface_size();
    const fg = foreground(area);
    const barY = 4, barH = h - 8;

    cr.setSourceRGBA(...fg, 0.15);
    roundedRect(cr, 0, barY, w, barH, barH / 2);
    cr.fill();

    const fill = Math.max(Math.min(progress.spent, 1), 0) * w;
    if (fill > 0) {
        cr.setSourceRGBA(...statusColor(progress.status), 1);
        roundedRect(cr, 0, barY, fill, barH, barH / 2);
        cr.fill();
    }

    const tick = Math.max(Math.min(progress.target, 1), 0) * (w - 2) + 1;
    cr.setSourceRGBA(...fg, 0.9);
    cr.setLineWidth(2);
    cr.moveTo(tick, 0);
    cr.lineTo(tick, h);
    cr.stroke();
    cr.$dispose();
}

// Cumulative spend against the even-pace line and the budget ceiling.
function drawBurnup(area, chart, unit) {
    const cr = area.get_context();
    const [w, h] = area.get_surface_size();
    const fg = foreground(area);
    const left = 38, right = 8, top = 8, bottom = 16;
    const plotW = w - left - right, plotH = h - top - bottom;
    const days = chart.days;

    let total = 0;
    const actual = [];
    for (const day of days) {
        if (day.spent === null)
            break;
        total += day.spent;
        actual.push(total);
    }
    const yMax = Math.max(chart.budget, total) * 1.08 || 1;
    const x = dom => left + (dom / days.length) * plotW;
    const y = value => top + plotH - (value / yMax) * plotH;

    cr.setFontSize(10);
    cr.setLineWidth(1);
    cr.setSourceRGBA(...fg, 0.25);
    cr.moveTo(left, y(0));
    cr.lineTo(w - right, y(0));
    cr.stroke();
    cr.setDash([2, 3], 0);
    cr.moveTo(left, y(chart.budget));
    cr.lineTo(w - right, y(chart.budget));
    cr.stroke();

    cr.setSourceRGBA(...fg, 0.6);
    cr.moveTo(0, y(chart.budget) + 3);
    cr.showText(amount(chart.budget, unit, 0));
    cr.moveTo(0, y(0) + 3);
    cr.showText(amount(0, unit, 0));
    for (const dom of [1, Math.round(days.length / 2), days.length]) {
        cr.moveTo(x(dom) - (dom > 9 ? 12 : 6), h - 3);
        cr.showText(`${dom}`);
    }

    cr.setDash([5, 4], 0);
    cr.setLineWidth(1.5);
    cr.setSourceRGBA(...fg, 0.55);
    cr.moveTo(x(0), y(0));
    for (const day of days)
        cr.lineTo(x(day.dom), y(day.target));
    cr.stroke();
    cr.setDash([], 0);

    if (actual.length) {
        cr.moveTo(x(0), y(0));
        actual.forEach((value, i) => cr.lineTo(x(i + 1), y(value)));
        cr.setSourceRGBA(...ACCENT, 1);
        cr.setLineWidth(2);
        cr.strokePreserve();
        cr.lineTo(x(actual.length), y(0));
        cr.closePath();
        cr.setSourceRGBA(...ACCENT, 0.18);
        cr.fill();

        cr.setSourceRGBA(...ACCENT, 1);
        cr.arc(x(actual.length), y(total), 3.5, 0, 2 * Math.PI);
        cr.fill();
    }
    cr.$dispose();
}

function drawBucketLabels(cr, buckets, left, slot, w, h, fg) {
    const labelEvery = Math.ceil(buckets.length / 6);
    cr.setSourceRGBA(...fg, 0.6);
    buckets.forEach((bucket, i) => {
        if ((buckets.length - 1 - i) % labelEvery !== 0)
            return;
        const width = cr.textExtents(bucket.label).width;
        const x = left + (i + 0.5) * slot - width / 2;
        cr.moveTo(Math.min(Math.max(x, left), w - width), h - 3);
        cr.showText(bucket.label);
    });
}

// Running spend across the visible buckets against the running paced allowance.
function drawCumulative(area, buckets, unit) {
    const cr = area.get_context();
    const [w, h] = area.get_surface_size();
    const fg = foreground(area);
    const left = 38, right = 8, top = 8, bottom = 16;
    const plotW = w - left - right, plotH = h - top - bottom;
    const slot = plotW / Math.max(buckets.length, 1);

    let spent = 0, plan = 0;
    const points = buckets.map(bucket => {
        spent += bucket.spent;
        plan += bucket.plan;
        return [spent, plan];
    });
    const peak = Math.max(spent, plan) || 1;
    const yMax = peak * 1.1;
    const x = i => left + (i + 1) * slot;
    const y = value => top + plotH - (value / yMax) * plotH;

    cr.setFontSize(10);
    drawBucketLabels(cr, buckets, left, slot, w, h, fg);
    cr.setSourceRGBA(...fg, 0.6);
    cr.moveTo(0, y(peak) + 3);
    cr.showText(amount(peak, unit, 0));
    cr.moveTo(0, y(0) + 3);
    cr.showText(amount(0, unit, 0));

    cr.setSourceRGBA(...fg, 0.25);
    cr.setLineWidth(1);
    cr.moveTo(left, y(0));
    cr.lineTo(w - right, y(0));
    cr.stroke();

    cr.setDash([5, 4], 0);
    cr.setLineWidth(1.5);
    cr.setSourceRGBA(...fg, 0.55);
    cr.moveTo(left, y(0));
    points.forEach(([, planned], i) => cr.lineTo(x(i), y(planned)));
    cr.stroke();
    cr.setDash([], 0);

    if (points.length) {
        cr.moveTo(left, y(0));
        points.forEach(([value], i) => cr.lineTo(x(i), y(value)));
        cr.setSourceRGBA(...ACCENT, 1);
        cr.setLineWidth(2);
        cr.strokePreserve();
        cr.lineTo(x(points.length - 1), y(0));
        cr.closePath();
        cr.setSourceRGBA(...ACCENT, 0.18);
        cr.fill();

        cr.setSourceRGBA(...(spent > plan ? BAD : GOOD), 1);
        cr.arc(x(points.length - 1), y(spent), 3.5, 0, 2 * Math.PI);
        cr.fill();
    }
    cr.$dispose();
}

// One bar per bucket, with a tick on each showing its paced allowance.
function drawHistory(area, buckets, unit) {
    const cr = area.get_context();
    const [w, h] = area.get_surface_size();
    const fg = foreground(area);
    const left = 38, right = 8, top = 8, bottom = 16;
    const plotW = w - left - right, plotH = h - top - bottom;
    const slot = plotW / Math.max(buckets.length, 1);
    const gap = Math.min(slot * 0.15, 3);
    const peak = Math.max(...buckets.map(b => Math.max(b.spent, b.plan)), 0) || 1;
    const yMax = peak * 1.1;
    const y = value => top + plotH - (value / yMax) * plotH;

    cr.setFontSize(10);
    drawBucketLabels(cr, buckets, left, slot, w, h, fg);
    buckets.forEach((bucket, i) => {
        const x = left + i * slot;
        if (bucket.plan === 0) {
            cr.setSourceRGBA(...fg, 0.07);
            cr.rectangle(x, top, slot, plotH);
            cr.fill();
        }
        if (bucket.spent > 0) {
            const color = bucket.plan === 0 ? ACCENT : bucket.spent > bucket.plan ? BAD : GOOD;
            cr.setSourceRGBA(...color, 0.85);
            const barH = Math.max((bucket.spent / yMax) * plotH, 1);
            roundedRect(cr, x + gap, top + plotH - barH, slot - 2 * gap, barH, 2);
            cr.fill();
        }
        if (bucket.plan > 0) {
            cr.setSourceRGBA(...fg, 0.75);
            cr.setLineWidth(1.5);
            cr.moveTo(x + gap / 2, y(bucket.plan));
            cr.lineTo(x + slot - gap / 2, y(bucket.plan));
            cr.stroke();
        }
    });

    cr.setSourceRGBA(...fg, 0.25);
    cr.setLineWidth(1);
    cr.moveTo(left, y(0));
    cr.lineTo(w - right, y(0));
    cr.stroke();
    cr.setSourceRGBA(...fg, 0.6);
    cr.moveTo(0, y(peak) + 3);
    cr.showText(amount(peak, unit, 0));
    cr.moveTo(0, y(0) + 3);
    cr.showText(amount(0, unit, 0));
    cr.$dispose();
}

const Indicator = GObject.registerClass(
class Indicator extends PanelMenu.Button {
    _init(extensionPath) {
        super._init(0.5, 'Claude spend tracker');
        this._script = GLib.build_filenamev([extensionPath, 'token_tracker.py']);
        this._editor = GLib.build_filenamev([extensionPath, 'calendar_editor.py']);
        this._running = false;
        this._pendingUnits = null;
        this._timeoutId = 0;
        this._history = null;
        this._window = DEFAULT_WINDOW;
        this._mode = 0;
        this._offset = 0;
        this._scroll = 0;

        this._panelBox = new St.BoxLayout({
            style_class: 'tt-panel',
            y_align: Clutter.ActorAlign.CENTER,
        });
        this.add_child(this._panelBox);
        this._panel = {ratio: 0, status: 'neutral', text: '…'};
        this._panelIcon = new St.DrawingArea({width: 16, height: 16, y_align: Clutter.ActorAlign.CENTER});
        this._panelIcon.connect('repaint', area => drawIcon(area, this._panel.status));
        this._panelBar = new St.DrawingArea({width: 44, height: 16, y_align: Clutter.ActorAlign.CENTER});
        this._panelBar.connect('repaint', area => drawDayBar(area, this._panel));
        this._panelLabel = new St.Label({style_class: 'tt-panel-part', y_align: Clutter.ActorAlign.CENTER});
        // Without ellipsizing the label keeps its full width on a crowded panel.
        this._panelLabel.clutter_text.ellipsize = Pango.EllipsizeMode.NONE;
        for (const child of [this._panelIcon, this._panelBar, this._panelLabel])
            this._panelBox.add_child(child);
        this._setPanel(this._panel);

        const item = new PopupMenu.PopupBaseMenuItem({reactive: false, can_focus: false});
        this._body = new St.BoxLayout({vertical: true, style_class: 'tt-body', x_expand: true});
        item.add_child(this._body);
        this.menu.addMenuItem(item);
        this._modelsItem = new PopupMenu.PopupSubMenuMenuItem('By model');
        this.menu.addMenuItem(this._modelsItem);
        this.menu.addAction('Edit budget, holidays and vacation…', () => this._openEditor());

        this.menu.connect('open-state-changed', (_menu, open) => {
            if (open)
                this.refresh();
        });
        this.refresh();
    }

    // Runs the tracker; a units change made mid-run is applied by a follow-up run.
    refresh() {
        if (this._running)
            return;
        this._running = true;
        const units = this._pendingUnits;
        this._pendingUnits = null;
        let delay = RETRY_SECONDS;
        try {
            const proc = Gio.Subprocess.new(
                ['python3', this._script, ...units ? ['--set-units', units] : []],
                Gio.SubprocessFlags.STDOUT_PIPE | Gio.SubprocessFlags.STDERR_PIPE);
            proc.communicate_utf8_async(null, null, (p, result) => {
                if (this._destroyed)
                    return;
                try {
                    const [, stdout, stderr] = p.communicate_utf8_finish(result);
                    if (!p.get_successful())
                        throw new Error(stderr.trim().split('\n').pop() || 'tracker failed');
                    const report = JSON.parse(stdout);
                    delay = report.refresh_seconds;
                    this._render(report);
                } catch (e) {
                    this._renderError(e.message);
                }
                this._running = false;
                if (this._pendingUnits)
                    this.refresh();
                else
                    this._schedule(delay);
            });
        } catch (e) {
            this._renderError(e.message);
            this._running = false;
            this._schedule(delay);
        }
    }

    _schedule(seconds) {
        if (this._timeoutId)
            GLib.source_remove(this._timeoutId);
        this._timeoutId = GLib.timeout_add_seconds(GLib.PRIORITY_DEFAULT, seconds, () => {
            this._timeoutId = 0;
            this.refresh();
            return GLib.SOURCE_REMOVE;
        });
    }

    _setPanel(panel) {
        this._panel = panel;
        this._panelLabel.text = panel.text;
        this._panelIcon.queue_repaint();
        this._panelBar.queue_repaint();
    }

    _label(text, styleClass, props = {}) {
        return new St.Label({text, style_class: styleClass, ...props});
    }

    _row(label, value, status) {
        const row = new St.BoxLayout({style_class: 'tt-row', x_expand: true});
        row.add_child(this._label(label, 'tt-dim', {x_expand: true}));
        row.add_child(this._label(value, `tt-${status}`));
        return row;
    }

    _chart(height, draw) {
        const area = new St.DrawingArea({width: CHART_WIDTH, height, style_class: 'tt-chart'});
        area.connect('repaint', draw);
        return area;
    }

    _render(report) {
        this._setPanel(report.panel);

        const body = this._body;
        body.destroy_all_children();
        const time = GLib.DateTime.new_now_local().format('%H:%M:%S');
        const header = new St.BoxLayout({style_class: 'tt-controls', x_expand: true});
        header.add_child(this._label(report.title, 'tt-title', {x_expand: true}));
        header.add_child(this._label(`Updated ${time}`, 'tt-dim', {y_align: Clutter.ActorAlign.CENTER}));
        for (const {key, name} of UNITS) {
            const button = this._button(name, () => {
                this._pendingUnits = key;
                this.refresh();
            });
            button.y_align = Clutter.ActorAlign.CENTER;
            if ((report.unit.suffix === '%') === (key === 'percent'))
                button.add_style_class_name('tt-btn-active');
            header.add_child(button);
        }
        body.add_child(header);
        body.add_child(this._label(report.subtitle, 'tt-dim'));
        body.add_child(this._chart(18, area => drawProgress(area, report.progress)));

        const cards = new St.BoxLayout({style_class: 'tt-cards', x_expand: true});
        for (const track of report.tracks) {
            const card = new St.BoxLayout({vertical: true, style_class: 'tt-card', x_expand: true});
            card.add_child(this._label(track.title, 'tt-dim'));
            card.add_child(this._label(track.allowance, 'tt-card-value'));
            card.add_child(this._label(track.today, 'tt-dim'));
            card.add_child(this._label(track.verdict, `tt-verdict tt-${track.status}`));
            cards.add_child(card);
        }
        body.add_child(cards);

        const stats = new St.BoxLayout({style_class: 'tt-stats', x_expand: true});
        for (const [label, value, status] of report.month_rows) {
            const stat = new St.BoxLayout({vertical: true, x_expand: true});
            stat.add_child(this._label(label, 'tt-dim'));
            stat.add_child(this._label(value, `tt-verdict tt-${status}`));
            stats.add_child(stat);
        }
        body.add_child(stats);

        body.add_child(this._label('Cumulative spend vs even pace', 'tt-heading'));
        body.add_child(this._chart(84, area => drawBurnup(area, report.chart, report.unit)));
        this._history = report.history;
        this._unit = report.unit;
        const heading = new St.BoxLayout({style_class: 'tt-controls', x_expand: true});
        heading.add_child(this._label('History', 'tt-heading', {x_expand: true}));
        this._modeButtons = HISTORY_MODES.map((mode, i) => {
            const button = this._button(mode.name, () => {
                this._mode = i;
                this._updateHistory();
            });
            heading.add_child(button);
            return button;
        });
        body.add_child(heading);
        body.add_child(this._historyControls());
        this._historySummary = this._label('', 'tt-dim');
        body.add_child(this._historySummary);
        this._historyArea = this._chart(84, area => HISTORY_MODES[this._mode].draw(area, this._visibleBuckets(), this._unit));
        this._historyArea.reactive = true;
        this._historyArea.connect('scroll-event', (_area, event) => this._onScroll(event));
        body.add_child(this._historyArea);
        this._updateHistory();

        const models = this._modelsItem.menu;
        models.removeAll();
        const rows = [
            ...report.models.map(([model, cost]) => [model, cost, 'neutral']),
            ...report.unpriced.map(model => [model, 'no price set', 'bad']),
        ];
        for (const [model, value, status] of rows) {
            const item = new PopupMenu.PopupMenuItem(model, {reactive: false});
            item.add_child(this._label(value, `tt-${status}`, {
                x_expand: true,
                x_align: Clutter.ActorAlign.END,
            }));
            models.addMenuItem(item);
        }
    }

    _button(text, onClick) {
        const button = new St.Button({label: text, style_class: 'tt-btn', can_focus: true});
        button.connect('clicked', onClick);
        return button;
    }

    _historyControls() {
        const row = new St.BoxLayout({style_class: 'tt-controls', x_expand: true});
        this._olderButton = this._button('‹', () => this._pan(WINDOWS[this._window].count));
        row.add_child(this._olderButton);
        const windows = new St.BoxLayout({
            style_class: 'tt-controls',
            x_expand: true,
            x_align: Clutter.ActorAlign.CENTER,
        });
        this._windowButtons = WINDOWS.map((window, i) => {
            const button = this._button(window.name, () => this._setWindow(i));
            windows.add_child(button);
            return button;
        });
        row.add_child(windows);
        this._newerButton = this._button('›', () => this._pan(-WINDOWS[this._window].count));
        row.add_child(this._newerButton);
        return row;
    }

    _maxOffset() {
        const {kind, count} = WINDOWS[this._window];
        return Math.max(this._history[kind].length - count, 0);
    }

    _visibleBuckets() {
        const {kind, count} = WINDOWS[this._window];
        const all = this._history[kind];
        const end = all.length - this._offset;
        return all.slice(Math.max(end - count, 0), end);
    }

    // Moves the window back in time by a number of buckets; negative moves forward.
    _pan(buckets) {
        this._offset = Math.min(Math.max(this._offset + buckets, 0), this._maxOffset());
        this._updateHistory();
    }

    // Switches window size while keeping the same end date in view.
    _setWindow(index) {
        const visible = this._visibleBuckets();
        const endDate = visible.length ? visible[visible.length - 1].end : null;
        this._window = index;
        const all = this._history[WINDOWS[index].kind];
        this._offset = endDate ? all.filter(bucket => bucket.start > endDate).length : 0;
        this._updateHistory();
    }

    _onScroll(event) {
        let step = 0;
        switch (event.get_scroll_direction()) {
        case Clutter.ScrollDirection.UP:
        case Clutter.ScrollDirection.LEFT:
            step = 1;
            break;
        case Clutter.ScrollDirection.DOWN:
        case Clutter.ScrollDirection.RIGHT:
            step = -1;
            break;
        case Clutter.ScrollDirection.SMOOTH: {
            const [dx, dy] = event.get_scroll_delta();
            this._scroll -= Math.abs(dx) > Math.abs(dy) ? dx : dy;
            step = Math.trunc(this._scroll / SCROLL_STEP);
            this._scroll -= step * SCROLL_STEP;
            break;
        }
        }
        if (step)
            this._pan(step);
        return Clutter.EVENT_STOP;
    }

    _updateHistory() {
        this._offset = Math.min(this._offset, this._maxOffset());
        const visible = this._visibleBuckets();
        const mark = (buttons, active) => buttons.forEach((button, i) => {
            if (i === active)
                button.add_style_class_name('tt-btn-active');
            else
                button.remove_style_class_name('tt-btn-active');
        });
        mark(this._windowButtons, this._window);
        mark(this._modeButtons, this._mode);
        this._olderButton.reactive = this._offset < this._maxOffset();
        this._newerButton.reactive = this._offset > 0;
        this._olderButton.opacity = this._olderButton.reactive ? 255 : 90;
        this._newerButton.opacity = this._newerButton.reactive ? 255 : 90;

        const spent = visible.reduce((sum, bucket) => sum + bucket.spent, 0);
        const plan = visible.reduce((sum, bucket) => sum + bucket.plan, 0);
        const delta = spent - plan;
        const verdict = `${amount(delta, this._unit)} ${delta > 0 ? 'over' : 'under'} pace`;
        const range = visible.length ? `${visible[0].from} – ${visible[visible.length - 1].to}` : '';
        this._historySummary.text = `${range}  ·  ${amount(spent, this._unit)} spent  ·  ${verdict}`;
        this._historyArea.queue_repaint();
    }

    _renderError(message) {
        this._setPanel({ratio: 0, status: 'bad', text: '⚠'});
        this._body.destroy_all_children();
        this._body.add_child(this._label(`Tracker error: ${message}`, 'tt-bad'));
    }

    // Opens the calendar editor and refreshes once it is closed.
    _openEditor() {
        try {
            const launcher = new Gio.SubprocessLauncher({flags: Gio.SubprocessFlags.NONE});
            launcher.set_environ(global.create_app_launch_context(0, -1).get_environment());
            const proc = launcher.spawnv(['python3', this._editor]);
            proc.wait_async(null, () => {
                if (!this._destroyed)
                    this.refresh();
            });
        } catch (e) {
            Main.notifyError('Claude spend tracker', e.message);
        }
    }

    destroy() {
        this._destroyed = true;
        if (this._timeoutId)
            GLib.source_remove(this._timeoutId);
        this._timeoutId = 0;
        super.destroy();
    }
});

export default class TokenTrackerExtension extends Extension {
    enable() {
        this._indicator = new Indicator(this.path);
        Main.panel.addToStatusArea(this.uuid, this._indicator);
    }

    disable() {
        this._indicator?.destroy();
        this._indicator = null;
    }
}
