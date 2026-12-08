"""What you said, matched to a control: an option by name or number, on or off, an amount,
a date, a time, a colour, an email address.
English and Portuguese. Pure Python, so it can be tested on its own."""
from __future__ import annotations

import datetime as dt
import difflib
import re
import unicodedata


def normalize(t: str) -> str:
    t = unicodedata.normalize("NFKD", t.lower())
    t = "".join(c for c in t if not unicodedata.combining(c))
    return " ".join(re.sub(r"[^\w\s]", " ", t).split())


_WORDS = {w: n for n, ws in enumerate((
    "zero", "one um uma first primeiro primeira", "two dois duas second segundo segunda",
    "three tres third terceiro terceira", "four quatro fourth quarto quarta", "five cinco fifth quinto quinta",
    "six seis sixth sexto sexta", "seven sete seventh setimo setima", "eight oito eighth oitavo oitava",
    "nine nove ninth nono nona", "ten dez tenth decimo decima", "eleven onze eleventh", "twelve doze twelfth",
    "thirteen treze thirteenth", "fourteen catorze quatorze fourteenth", "fifteen quinze fifteenth",
    "sixteen dezasseis dezesseis sixteenth", "seventeen dezassete dezessete seventeenth", "eighteen dezoito eighteenth",
    "nineteen dezanove dezenove nineteenth", "twenty vinte twentieth")) for w in ws.split()}
_WORDS.update({w: n for n, ws in {30: "thirty trinta thirtieth", 40: "forty quarenta", 50: "fifty cinquenta", 60: "sixty sessenta",
                                  70: "seventy setenta", 80: "eighty oitenta", 90: "ninety noventa",
                                  100: "hundred cem"}.items() for w in ws.split()})
_ASK = re.compile(r"^(?:(?:please|por favor|choose|pick|select|escolhe|escolher|seleciona|quero|i want|the|o|a|os|as) )+"
                  r"|(?: (?:please|por favor))+$")
_NUMBER = re.compile(r"^(?:number|numero|option|opcao) ")


def _digits(t: str) -> str:
    """"twenty five" / "vinte e cinco" -> "25"."""
    out = []
    for w in t.split():
        n = int(w) if w.isascii() and w.isdigit() else _WORDS.get(w)
        tens = len(out) > 1 and out[-1] == "e" and out[-2] in ("20", "30", "40", "50", "60", "70", "80", "90")
        if n is not None and 0 < n < 10 and not w.isdigit() and (tens or out and out[-1] in (
                "20", "30", "40", "50", "60", "70", "80", "90")):
            if tens:
                out.pop()
            out[-1] = str(int(out[-1]) + n)
        else:
            out.append(w if n is None else str(n))
    return " ".join(out)


def option(text: str, names: list[str], exact=False) -> int | None:
    """Index of the option that was meant, or None. A name comes before a number, so "ten"
    picks "10" from a list of sizes; "number ten" is always the tenth. exact: the options
    do something (a menu), so nothing is picked on a guess."""
    t = re.sub(r"\b(\d+)(?:st|nd|rd|th|o|a)\b", r"\1", normalize(text))      # "the 2nd one", "o 2º"
    numbered = bool(_NUMBER.match(_ASK.sub("", t)))
    t = _digits(_ASK.sub("", t) or t)
    plain = [_digits(normalize(n)) for n in names]
    if not numbered:
        same = [i for i, n in enumerate(plain) if n and n == t]
        if same:
            return same[0] if len(same) == 1 else None
    m = re.fullmatch(r"(?:(?:number|numero|option|opcao) )?(\d+)(?: (?:option|one|1|opcao))?", t)
    if m:
        return int(m[1]) - 1 if 1 <= int(m[1]) <= len(names) else None
    if exact or numbered or len(t) < 2:
        return None
    for test in (lambda n: n.startswith(t + " "), lambda n: f" {t} " in f" {n} ", lambda n: len(n) > 2 and f" {n} " in f" {t} "):
        hit = [i for i, n in enumerate(plain) if n and test(n)]
        if hit:
            return hit[0] if len(hit) == 1 else None
    near = sorted(((difflib.SequenceMatcher(None, t, n).ratio(), i) for i, n in enumerate(plain) if n), reverse=True)
    if near and near[0][0] >= 0.75 and (len(near) < 2 or near[0][0] - near[1][0] > 0.1):
        return near[0][1]
    return None


def switch(text: str, now: bool) -> bool | None:
    """On or off, or None if that isn't what was said."""
    t = _ASK.sub("", normalize(text))
    if re.fullmatch(r"(?:turn (?:it )?|switch (?:it )?)?off|no|nao|uncheck(?: it)?|disable|desliga(?:r|do)?|desativa(?:r)?|"
                    r"desmarca(?:r)?", t):
        return False
    if re.fullmatch(r"(?:turn (?:it )?|switch (?:it )?)?on|yes|sim|check(?: it)?|enable|liga(?:r|do)?|ativa(?:r)?|"
                    r"marca(?:r)?", t):
        return True
    return not now if re.fullmatch(r"toggle|switch|change|muda(?:r)?|troca(?:r)?|alterna(?:r)?", t) else None


def amount(text: str, now: float, lo: float, hi: float) -> float | None:
    """A slider's new value: "40", "40 percent", "half", "maximum", "a bit more"."""
    percent = "%" in text or re.search(r"\b(percent|por cento)\b", normalize(text))
    number = re.fullmatch(r"\D*?(-?\d+(?:[.,]\d+)?)\D*", text)
    t = _digits(re.sub(r"\b(?:one |a )?hundred\b|\bcem\b", "100", normalize(text)))
    v = float(number[1].replace(",", ".")) if number else next((float(w) for w in t.split() if w.isdigit()), None)
    if NEGATED.search(t):
        return None
    if re.search(r"\b(max|maximum|maximo|full|tudo)\b", t):
        return hi
    if re.search(r"\b(min|minimum|minimo)\b", t):
        return lo
    if re.search(r"\b(half|middle|metade|meio)\b", t):
        return (lo + hi) / 2
    step = (hi - lo) * (0.05 if re.search(r"\b(bit|little|pouco)\b", t) else 0.15)
    sign = 1 if re.search(r"\b(more|up|higher|louder|increase|mais|sobe|aumenta)\b", t) else \
        -1 if re.search(r"\b(less|down|lower|quieter|decrease|menos|desce|baixa|diminui)\b", t) else 0
    if v is None:
        return min(hi, max(lo, now + sign * step)) if sign else None
    if sign and not re.search(r"\b(to|para|ate)\b", t):      # "10 more"
        v = now + sign * (v / 100 * (hi - lo) if percent or hi - lo <= 1 else v)
    elif percent or (lo == 0 and hi <= 1 < v):               # 0 to 1 inside, shown as 0 to 100 %
        v = lo + v / 100 * (hi - lo)
    return v if lo <= v <= hi else None


NEGATED = re.compile(r"\b(don t|dont|do not|not|never|nao|nunca)\b")


# ---------------------------------------------------------------- several at once
def several(text: str, names: list[str]) -> list[int] | None:
    """"Cheese and olives" -> the options meant, or None unless every part is one."""
    i = option(text, names, exact=True)
    if i is not None:
        return [i]
    parts = [p for p in re.split(r"\s*(?:,|;|\+|&|\band\b|\be\b)\s*", text.lower().strip(" .")) if p]
    got = [option(p, names) for p in parts]
    return list(dict.fromkeys(got)) if got and None not in got else None


# ---------------------------------------------------------------- numbers
def number(text: str, now: float | None = None, lo=None, hi=None) -> float | None:
    """A number for a number field: "12", "minus 3", "1,500", "2.5", "two more"."""
    t = normalize(text)
    if NEGATED.search(t):
        return None
    found = re.findall(r"\d+(?:[.,]\d+)*", text)
    if len(found) > 1:
        return None
    if found:
        s = found[0]
        v = float(re.sub(r"[.,]", "", s)) if re.fullmatch(r"\d{1,3}(?:[.,]\d{3})+", s) else \
            float(s.replace(",", ".")) if re.fullmatch(r"\d+(?:[.,]\d+)?", s) else None
        if v is None:
            return None
    else:
        words = [w for w in _digits(t).split() if w.isdigit()]
        if len(words) > 1:
            return None
        v = float(words[0]) if words else None
    sign = 1 if re.search(r"\b(more|plus|up|add|increase|mais|aumenta|soma)\b", t) else \
        -1 if re.search(r"\b(less|fewer|down|decrease|menos|diminui|tira)\b", t) else 0
    if sign:
        v = (now or 0) + sign * (1 if v is None else v)
    elif v is not None and re.search(r"(?:^|\s)[-−]\d|\b(minus|negative|negativo)\b", text.lower()):
        v = -v
    if v is None or (lo is not None and v < lo) or (hi is not None and v > hi):
        return None
    return v


# ---------------------------------------------------------------- dates and times
_MONTHS = {w: n for n, ws in enumerate((
    "january jan janeiro", "february feb fevereiro fev", "march mar marco", "april apr abril abr", "may maio mai",
    "june jun junho", "july jul julho", "august aug agosto ago", "september sep sept setembro set",
    "october oct outubro out", "november nov novembro", "december dec dezembro dez"), 1) for w in ws.split()}
_DAYS = {w: n for n, ws in enumerate((
    "monday segunda", "tuesday terca", "wednesday quarta", "thursday quinta", "friday sexta", "saturday sabado",
    "sunday domingo")) for w in ws.split()}


def _make(y, m, d):
    try:
        return dt.date(y, m, d)
    except ValueError:
        return None


def _add_months(day, n):
    k = day.year * 12 + day.month - 1 + n
    y, m = k // 12, k % 12 + 1
    return next(x for x in (_make(y, m, d) for d in range(day.day, 27, -1)) if x) if day.day > 28 else dt.date(y, m, day.day)


def date(text: str, today: dt.date, day_first=True) -> dt.date | None:
    """"Tomorrow", "next Friday", "20 December", "the 5th", "in two weeks", "20/12/2026"."""
    m = re.search(r"\b(\d{4})-(\d{1,2})-(\d{1,2})\b", text)
    if m:
        return _make(int(m[1]), int(m[2]), int(m[3]))
    m = re.search(r"\b(\d{1,2})[/.-](\d{1,2})[/.-](\d{4})\b", text)
    if m:
        a, b, y = map(int, m.groups())
        d, mo = (a, b) if day_first or a > 12 else (b, a)
        return _make(y, mo, d) or _make(y, d, mo)
    t = normalize(text)
    if NEGATED.search(t):
        return None
    for words, n in (("day after tomorrow|depois de amanha", 2), ("tomorrow|amanha", 1), ("today|hoje", 0), ("yesterday|ontem", -1)):
        if re.search(rf"\b(?:{words})\b", t):
            return today + dt.timedelta(n)
    words = [w for w in t.split() if w not in ("feira", "the", "of", "de", "do", "da", "o", "a", "on", "em", "no", "na", "dia", "day")
             or w in ("day",) and re.search(r"\bin \w+ day\b", t)]
    nums = _digits(re.sub(r"\b(\d+)(?:st|nd|rd|th|o|a)\b", r"\1", " ".join(words)))
    m = re.search(r"\b(?:in|daqui|dentro) (?:a )?(\d+) (day|week|month|year|dia|semana|mes|ano)", nums)
    if m:
        n, unit = int(m[1]), m[2]
        if n > 1200:
            return None
        return today + dt.timedelta(n * (7 if unit in ("week", "semana") else 1)) if unit in ("day", "week", "dia", "semana") \
            else _add_months(today, n * (12 if unit in ("year", "ano") else 1))
    month = next(((i, _MONTHS[w]) for i, w in enumerate(nums.split()) if w in _MONTHS), None)
    got = [int(w) for w in nums.split() if w.isdigit()]
    year = next((n for n in got if 1000 <= n <= 9999), None)
    day = next((n for n in got if 1 <= n <= 31), None)
    if month:
        if day is None:
            return None
        if year:
            return _make(year, month[1], day)
        # the next one: "5 January" said in December is next year's
        return next((x for x in (_make(today.year + k, month[1], day) for k in range(9)) if x and x >= today), None)
    named = next((_DAYS[w] for w in words if w in _DAYS), None)
    if named is not None and not re.search(r"\d", t):
        return today + dt.timedelta((named - today.weekday() - 1) % 7 + 1)
    if day and len(got) == 1:
        for k in range(12):
            first = _add_months(today.replace(day=1), k)
            x = _make(first.year, first.month, day)
            if x and x >= today:
                return x
    return None


def month(text: str, today: dt.date) -> tuple[int, int] | None:
    m = re.search(r"\b(\d{4})-(\d{1,2})\b", text)
    if m and 1 <= int(m[2]) <= 12:
        return int(m[1]), int(m[2])
    t = normalize(text)
    if re.search(r"\b(next month|proximo mes|mes que vem)\b", t) or re.search(r"\b(this month|este mes)\b", t):
        x = _add_months(today.replace(day=1), 1 if re.search(r"\b(next|proximo|vem)\b", t) else 0)
        return x.year, x.month
    mo = next((_MONTHS[w] for w in t.split() if w in _MONTHS), None)
    y = re.search(r"\b(\d{4})\b", t)
    return (int(y[1]) if y else today.year + (mo < today.month), mo) if mo else None


def week(text: str, today: dt.date, day_first=True) -> tuple[int, int] | None:
    """"Week 9", "next week", or any day in it."""
    t = _digits(normalize(text))
    if re.search(r"\b(next week|proxima semana|semana que vem|this week|esta semana)\b", t):
        return tuple((today + dt.timedelta(0 if re.search(r"\b(this|esta)\b", t) else 7)).isocalendar()[:2])
    m = re.search(r"\b(?:week|semana)(?: number| numero)? (\d{1,2})\b", t)
    if m:
        y = re.search(r"\b(\d{4})\b", t)
        y = int(y[1]) if y else today.isocalendar()[0] + (int(m[1]) < today.isocalendar()[1])
        return (y, int(m[1])) if 1 <= int(m[1]) <= dt.date(y, 12, 28).isocalendar()[1] else None
    d = date(text, today, day_first)
    return tuple(d.isocalendar()[:2]) if d else None


_PM = r"\b(?:p ?m|in the afternoon|in the evening|at night|tonight|da tarde|a tarde|da noite|a noite)\b"
_AM = r"\b(?:a ?m|in the morning|da manha|da madrugada)\b"


def clock(text: str, loose=True) -> tuple[int, int] | None:
    """"14:30", "half past two", "quarter to five", "9 pm", "três e meia", "noon". loose: a bare
    number is an hour (a time field); otherwise it needs "at", "pm" or minutes (a date and time)."""
    raw = re.sub(r"\b([ap])\.\s?m\b\.?", r"\1m", text.lower())
    m = re.search(r"\b(\d{1,2})\s?(?::|h)\s?(\d{2})\b", raw) or re.search(r"\b(\d{1,2})\.(\d{2})\s?(?:[ap]m)?\s*\.?$", raw)
    t = normalize(re.sub(r"(\d)([ap]m)\b", r"\1 \2", raw))
    pm, am = bool(re.search(_PM, t)), bool(re.search(_AM, t))
    h = mi = None
    if m:
        h, mi = int(m[1]), int(m[2])
    else:
        # "meia" is half, "e quinze" is and fifteen: the weekday and ordinal words don't matter here
        n = _digits(re.sub(r"\bquarto\b", "quarter", t))
        if re.search(r"\b(noon|midday|meio dia)\b", n):
            return 12, 30 if re.search(r"\be meia\b", n) else 0
        if re.search(r"\b(midnight|meia noite)\b", n):
            return 0, 30 if re.search(r"\be meia\b", n) else 0
        m = re.search(r"\b(half|quarter|\d+)(?: minutes)? (past|to) (\d+)\b", n)
        back = re.search(r"\b(quarter|\d+) para (?:as |a )?(\d+)\b", n)
        if m or back:
            part, h = (m[1], int(m[3])) if m else (back[1], int(back[2]))
            mi = {"half": 30, "quarter": 15}.get(part) or int(part) if part != "0" else 0
            if back or m[2] == "to":
                h, mi = (h - 1) % 24 if h != 1 else 12, 60 - mi
        else:
            m = re.search(r"\b(\d+)(?: horas?)? e (meia|quarter|um quarter|1 quarter|\d+)\b", n) or \
                re.search(r"\b(?:at |as )?(\d+) (\d{2})\b(?! ?\d)", n if loose or pm or am else "")
            if m:
                h = int(m[1])
                mi = 30 if m[2] == "meia" else 15 if "quarter" in m[2] else int(m[2])
            else:
                m = re.search(r"\b(?:at|as) (\d{1,2})\b", n) or re.search(r"\b(\d{1,2}) (?:o clock|horas?|h|[ap]m)\b", n) or \
                    re.search(r"\b(\d{1,2})h\b", n) or \
                    (re.search(r"\b(\d{1,2}) (?=in the|at night|da |a )", n) if pm or am else None) or \
                    (re.fullmatch(r"(\d{1,2})", n) if loose else None)
                if not m:
                    return None
                h, mi = int(m[1]), 0
    if pm and h < 12:
        h += 12
    elif am and h == 12:
        h = 0
    return (h, mi) if 0 <= h < 24 and 0 <= mi < 60 else None


def moment(text: str, today: dt.date, day_first=True) -> tuple[dt.date | None, tuple[int, int] | None]:
    """A date and a time in one sentence: "tomorrow at 3 pm". Either can be missing."""
    at = clock(text, loose=False)
    rest = re.sub(r"(?i)\b(?:at|às|as)\s+(?:half|quarter|\d|noon|mid|meia|meio|[a-zçêé]+\b).*$", "", text) if at else text
    rest = re.sub(r"(?i)\b\d{1,2}\s?(?:[:h]\s?\d{2}|h\b)?\s?(?:[ap]\.?m\b\.?)", "", rest)
    rest = re.sub(r"(?i)\b\d{1,2}\s?[:h]\s?\d{2}\b", "", rest) if at else rest
    return date(rest, today, day_first), at


# ---------------------------------------------------------------- colours
COLORS = [("red", "vermelho", "#ff3b30"), ("orange", "laranja", "#ff9500"), ("yellow", "amarelo", "#ffcc00"),
          ("green", "verde", "#34c759"), ("teal", "azul petroleo", "#30b0c7"), ("blue", "azul", "#007aff"),
          ("dark red", "vermelho escuro", "#8b0000"), ("brown", "castanho", "#8b5a2b"), ("gold", "dourado", "#d4af37"),
          ("dark green", "verde escuro", "#14532d"), ("cyan", "ciano", "#00e5ff"), ("dark blue", "azul escuro", "#0a2a66"),
          ("pink", "rosa", "#ff6fae"), ("peach", "pessego", "#ffcba4"), ("beige", "bege", "#f0e6d2"),
          ("light green", "verde claro", "#a8e6a1"), ("light blue", "azul claro", "#a9d6ff"), ("purple", "roxo", "#8e44ef"),
          ("white", "branco", "#ffffff"), ("light gray", "cinzento claro", "#d1d1d6"), ("gray", "cinzento", "#8e8e93"),
          ("dark gray", "cinzento escuro", "#3a3a3c"), ("black", "preto", "#000000"), ("violet", "violeta", "#c77dff")]


def colour(text: str) -> str | None:
    m = re.search(r"#\s?([0-9a-fA-F]{6})\b", text)
    if m:
        return "#" + m[1].lower()
    t = re.sub(r"\bgrey\b", "gray", _ASK.sub("", normalize(text)))
    t = re.sub(r"\bcinza\b", "cinzento", re.sub(r"\bmarrom\b", "castanho", t))
    return next((h for en, pt, h in COLORS if t in (en, pt)), None)


# ---------------------------------------------------------------- text of a certain kind
_SIGNS = ((r"arroba|at sign|at", "@"), (r"dot|ponto|period", "."), (r"underscore|underline", "_"),
          (r"dash|hyphen|hifen|hífen|traço|traco", "-"), (r"slash|barra", "/"), (r"plus|mais", "+"))


def written(text: str, what: str | None, one_line=True) -> str:
    """Dictated text the way its field wants it: "ana at example dot com" in an email field
    becomes ana@example.com. Left as it was said when it doesn't fit."""
    short = text.strip()
    if one_line and re.fullmatch(r"[^.!?]+\.", short) and len(short.split()) <= 6:
        short = short[:-1]                 # a name or a city, not a sentence
    if what in ("email", "url"):
        t = " " + short.lower().rstrip(".") + " "
        for words, sign in _SIGNS:
            if what == "url" and sign in "@+":
                continue
            t = re.sub(rf"\s(?:{words})(?=\s)", f" {sign} ", t)
        t = re.sub(r"\s+", "", t)
        if what == "email" and re.fullmatch(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+", t):
            return t
        if what == "url" and re.fullmatch(r"(?:https?://)?[\w-]+(?:\.[\w-]+)+(?:/\S*)?", t):
            return t if t.startswith("http") else "https://" + t
    if what == "tel":
        t = _digits(re.sub(r"\b(?:plus|mais)\b", "+", re.sub(r"[,.;-]", " ", short.lower())))
        t = re.sub(r"\+\s+", "+", t)
        if re.fullmatch(r"[+\d\s()]+", t) and sum(ch.isdigit() for ch in t) >= 3:
            return re.sub(r"(?<=\b\d) (?=\d\b)", "", t)
    return short
