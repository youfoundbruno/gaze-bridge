"""Big helpers for the hand: a calendar, a clock, colours, a number pad and slider steps. Each
is a grid of cells to pinch. Pure Python (the names come from the Mac's own region settings)."""
from __future__ import annotations

import calendar
import datetime as dt

from . import spoken

KINDS = {"date", "time", "datetime", "month", "week", "number", "color", "slider"}
EN = dict(months=[calendar.month_name[i] for i in range(1, 13)], days=["M", "T", "W", "T", "F", "S", "S"], first=0, h24=True,
          day_first=True, point=".")


def region() -> dict:
    """Month and day names, first day of the week, 12 or 24 hours, as set on this Mac."""
    from Foundation import NSCalendar, NSDateFormatter, NSLocale
    loc = NSLocale.autoupdatingCurrentLocale()
    f, cal = NSDateFormatter.alloc().init(), NSCalendar.autoupdatingCurrentCalendar()
    f.setLocale_(loc)
    days = [str(x) for x in f.veryShortStandaloneWeekdaySymbols()]           # Sunday first
    order = str(NSDateFormatter.dateFormatFromTemplate_options_locale_("dM", 0, loc))
    return dict(months=[str(x).capitalize() for x in f.standaloneMonthSymbols()], days=days[1:] + days[:1],
                first=(int(cal.firstWeekday()) - 2) % 7,
                h24="a" not in str(NSDateFormatter.dateFormatFromTemplate_options_locale_("j", 0, loc)),
                day_first=order.find("d") < order.find("M"), point=str(loc.decimalSeparator() or "."))


def cell(name, act=None, span=1, **kw):
    return dict(name=str(name), act=act, span=span, on=False, more=False, **kw)


def plain(v: float) -> str:
    return str(int(v)) if float(v).is_integer() else f"{v:.6f}".rstrip("0")


def shown(kind: str, value, r=EN) -> str:
    """A value the way it's written here, for the answer."""
    if not isinstance(value, str):
        return plain(round(value, 2)).replace(".", r["point"])
    if kind == "color":
        return next((en for en, _, h in spoken.COLORS if h == value), value)
    day, _, t = value.partition("T") if "T" in value else ("", "", value) if kind == "time" else (value, "", "")
    if t and not r["h24"]:
        h = int(t[:2])
        t = f"{(h - 1) % 12 + 1}:{t[3:]} {'AM' if h < 12 else 'PM'}"
    if kind in ("date", "datetime"):
        y, m, d = day.split("-")
        name = r["months"][int(m) - 1]
        day = f"{int(d)} {name} {int(y)}" if r["day_first"] else f"{name} {int(d)}, {int(y)}"
    elif kind == "month":
        day = f"{r['months'][int(day[5:]) - 1]} {int(day[:4])}"
    return ", ".join(x for x in (day, t) if x)


class Picker:
    def __init__(self, c: dict, region=EN, today: dt.date | None = None):
        self.c, self.kind, self.r, self.today = c, c["kind"], region, today or dt.date.today()
        self.day, self.hour, self.entry = None, None, ""
        v = c.get("value")
        if self.kind in ("date", "datetime", "month", "week") and isinstance(v, str):
            try:
                self.day = dt.date.fromisocalendar(int(v[:4]), int(v[6:]), 1) if self.kind == "week" else \
                    dt.date.fromisoformat((v + "-01")[:10])
            except ValueError:
                pass
        self.shown = (self.day or self.today).replace(day=1)
        self.mode = {"time": "hours", "month": "months", "number": "number", "color": "color", "slider": "slider"}.get(self.kind, "days")
        self.chosen = None
        self.now = v if isinstance(v, (int, float)) else None
        lo, hi = c.get("lo"), c.get("hi")
        self.few = self.kind == "number" and lo is not None and hi is not None and float(lo).is_integer() and 0 < hi - lo <= 40

    # ------------------------------------------------------------- what's on it
    def view(self) -> dict:
        cols, size, cells = getattr(self, "_" + self.mode)()
        return dict(options=cells, grid=dict(cols=cols, size=size))

    def _head(self, title, act, cols, far=False):
        side = [cell("«", ("move", -12)), cell("‹", ("move", -1))] if far else [cell("‹", ("move", -1))]
        back = [cell("›", ("move", 1)), cell("»", ("move", 12))] if far else [cell("›", ("move", 1))]
        return side + [cell(title, act, cols - len(side) * 2, bold=True)] + back

    def _days(self):
        s, r = self.shown, self.r
        out = self._head(f"{r['months'][s.month - 1]} {s.year}", ("mode", "years"), 7, far=True)
        out += [cell(r["days"][(r["first"] + i) % 7], dim=True) for i in range(7)]
        out += [cell("") for _ in range((s.weekday() - r["first"]) % 7)]
        for d in range(1, calendar.monthrange(s.year, s.month)[1] + 1):
            x = s.replace(day=d)
            out.append(dict(cell(d, ("day", x), today=x == self.today), on=x == self.day))
        return 7, (60, 50), out

    def _months(self):
        s = self.shown
        return 3, (130, 54), self._head(s.year, ("mode", "years"), 3) + [
            dict(cell(n, ("month", i + 1)), on=bool(self.day) and (self.day.year, self.day.month) == (s.year, i + 1))
            for i, n in enumerate(self.r["months"])]

    def _years(self):
        first = self.shown.year // 20 * 20
        return 5, (84, 52), self._head(f"{first} – {first + 19}", None, 5) + [
            dict(cell(y, ("year", y), today=y == self.today.year), on=bool(self.day) and self.day.year == y)
            for y in range(first, first + 20) if 1 <= y <= 9998]

    def _label(self, h):
        return f"{h:02d}" if self.r["h24"] else f"{(h - 1) % 12 + 1} {'AM' if h < 12 else 'PM'}"

    def _hours(self):
        return 6, (74, 52), [cell(self._label(h), ("hour", h)) for h in range(24)]

    def _minutes(self):
        h = f"{self.hour:02d}" if self.r["h24"] else str((self.hour - 1) % 12 + 1)
        return 4, (90, 54), [cell("‹", ("mode", "hours")), cell(self._label(self.hour), None, 3, bold=True)] + [
            cell(f"{h}:{m:02d}", ("minute", m)) for m in range(0, 60, 5)]

    def _color(self):
        return 6, (64, 60), [cell(en, ("value", h), swatch=h) for en, _, h in spoken.COLORS]

    def _number(self):
        if self.few:
            lo, hi = int(self.c["lo"]), int(self.c["hi"])
            return min(7, hi - lo + 1), (60, 52), [dict(cell(n, ("value", float(n))), on=self.now == n) for n in range(lo, hi + 1)]
        show = self.entry or ("" if self.now is None else plain(self.now).replace(".", self.r["point"]))
        rows = [cell(show or "0", None, 4, bold=True, dim=not self.entry)]
        for row, side in (("789", cell("⌫", ("back",))), ("456", cell("−", ("step", -1))), ("123", cell("+", ("step", 1)))):
            rows += [cell(n, ("digit", n)) for n in row] + [side]
        return 4, (76, 58), rows + [cell("+/−", ("sign",)), cell(0, ("digit", "0")), cell(self.r["point"], ("digit", self.r["point"])),
                                    cell("✓", ("enter",), accent=True)]

    def _slider(self):
        lo, hi = self.c["lo"], self.c["hi"]
        n = int(hi - lo) if float(hi - lo).is_integer() and 1 < hi - lo <= 10 else 10
        steps = [lo + (hi - lo) * i / n for i in range(n + 1)]
        near = min(range(n + 1), key=lambda i: abs(steps[i] - (lo if self.now is None else self.now)))
        return n + 1, (62, 58), [dict(cell(plain(v) if n < 10 or (hi - lo) == 10 else f"{i * 10}%", ("value", v)), on=i == near)
                                 for i, v in enumerate(steps)] + [
            cell("−", ("nudge", -1), (n + 1) // 2), cell("+", ("nudge", 1), n + 1 - (n + 1) // 2)]

    # ------------------------------------------------------------- pinching it
    def pick(self, i: int):
        """(value or None, stay open)."""
        act = self.view()["options"][i]["act"]
        if not act:
            return None, True
        do, v = act[0], act[-1]
        if do == "mode":
            self.mode = v
        elif do == "move":
            if self.mode == "days":
                y = self.shown.year + (self.shown.month - 1 + v) // 12
                if 1 <= y <= 9998:
                    self.shown = self.shown.replace(year=y, month=(self.shown.month - 1 + v) % 12 + 1)
            else:
                self.shown = self.shown.replace(year=min(9998, max(1, self.shown.year + v * (20 if self.mode == "years" else 1))))
        elif do == "year":
            self.shown, self.mode = self.shown.replace(year=v), "months"
        elif do == "month":
            self.shown, self.mode = self.shown.replace(month=v), "days"
            if self.kind == "month":
                return f"{self.shown.year:04d}-{v:02d}", False
        elif do == "day":
            if self.kind == "week":
                return "%04d-W%02d" % v.isocalendar()[:2], False
            if self.kind == "date":
                return v.isoformat(), False
            self.chosen, self.mode = v, "hours"
        elif do == "hour":
            self.hour, self.mode = v, "minutes"
        elif do == "minute":
            t = f"{self.hour:02d}:{v:02d}"
            return (t if self.kind == "time" else f"{self.chosen.isoformat()}T{t}"), False
        elif do == "value":
            return v, False
        elif do == "nudge":
            lo, hi = self.c["lo"], self.c["hi"]
            step = 1 if float(hi - lo).is_integer() and hi - lo <= 100 and hi - lo > 1 else (hi - lo) / 50
            self.now = min(hi, max(lo, (lo if self.now is None else self.now) + v * step))
            return self.now, True
        elif do == "digit":
            if len(self.entry) < 15 and not (v == self.r["point"] and v in self.entry):
                self.entry += v
        elif do == "back":
            self.entry = (self.entry or ("" if self.now is None else plain(self.now).replace(".", self.r["point"])))[:-1]
            self.now = None if not self.entry else self.now
        elif do == "sign":
            self.entry = self.entry[1:] if self.entry.startswith("-") else "-" + self.entry
        elif do in ("step", "enter"):
            n = self._typed()
            if do == "enter":
                return (n, False) if n is not None else (None, False)
            self.entry = plain((n or 0) + v).replace(".", self.r["point"])
        return None, True

    def _typed(self):
        try:
            return float(self.entry.replace(self.r["point"], ".")) if self.entry else self.now
        except ValueError:
            return self.now

    # ------------------------------------------------------------- saying it
    def say(self, text: str):
        """What was said as a value for this control, or None."""
        k, c, first = self.kind, self.c, self.r["day_first"]
        if k == "slider":
            return spoken.amount(text, c["value"] if self.now is None else self.now, c["lo"], c["hi"])
        if k == "number":
            return spoken.number(text, self.now, c.get("lo"), c.get("hi"))
        if k == "color":
            return spoken.colour(text)
        if k == "time":
            t = spoken.clock(text)
            return "%02d:%02d" % t if t else None
        if k == "month":
            m = spoken.month(text, self.today)
            return "%04d-%02d" % m if m else None
        if k == "week":
            w = spoken.week(text, self.today, first)
            return "%04d-W%02d" % w if w else None
        if k == "date":
            d = spoken.date(text, self.today, first)
            return d.isoformat() if d else None
        d, t = spoken.moment(text, self.today, first)
        if d and not t:                    # the day is clear: ask for the hour
            self.chosen, self.mode = d, "hours"
        elif t and (d or self.chosen):
            return "%sT%02d:%02d" % ((d or self.chosen).isoformat(), *t)
        elif self.chosen and (t := spoken.clock(text)):
            return "%sT%02d:%02d" % (self.chosen.isoformat(), *t)
        return None
