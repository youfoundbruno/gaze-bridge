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


def _plain(t: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", t) if not unicodedata.combining(c))


def _digits(t: str, zeros=False) -> str:
    """"twenty five" / "vinte e cinco" -> "25". zeros: "0958" stays 0958, as in a phone number."""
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
            out.append(w if n is None or zeros and w.isdigit() else str(n))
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
_SIGNS = ((r"arroba|at sign|at symbol|sinal de arroba", "@"), (r"underscore|under score|underline|traço baixo|traco baixo|sublinhado", "_"),
          (r"dot|ponto|period|full stop|point", "."), (r"dash|hyphen|hifen|hífen|traço|traco|minus", "-"),
          (r"forward slash|slash|barra", "/"), (r"plus|mais", "+"))
_MAIL = r"g ?mail|hot ?mail|outlook|i ?cloud|yahoo|live|proton|sapo|me\.com"
_ENDS = r"com|org|net|edu|gov|info|io|app|dev|ai|me|tv|eu|pt|uk|co|br|es|fr|de|it|nl|us|ca"


def _letters(t: str) -> str:
    """Spelled out: "b-r-u-n-o", "B. R. U.", "b as in bravo" -> the letters together."""
    t = re.sub(r"(?i)\b([a-z]) (?:as in|like|de|como em) [^\W\d]{2,}", r"\1", t)
    return re.sub(r"(?i)(?<![\w])(?:[^\W_][\s,.-]+){2,}[^\W_](?![\w])", lambda m: re.sub(r"[\s,.-]+", "", m[0]), t)


def _signs(t: str, what: str) -> str:
    """"ana dot silva at example dot com" -> "ana.silva@example.com": no spaces, no accents."""
    t = " " + re.sub(r"[,;!?]", " ", _letters(t.lower())).strip().rstrip(".") + " "
    for words, sign in _SIGNS:
        if what == "url" and sign in "@+":
            continue
        t = re.sub(rf"\s(?:{words})(?=[\s.])", f" {sign} ", t)
    if what in ("email", "user") and "@" not in t:
        cut = [m.start() for m in re.finditer(r"\sat(?=\s)", t)]     # the last "at": "look at me at gmail dot com"
        t = t[:cut[-1]] + " @ " + t[cut[-1] + 3:] if cut else re.sub(rf"\s(?:add|ad|et|hat)\s(?={_MAIL})", " @ ", t)
    return re.sub(r"\.{2,}", ".", re.sub(r"\s+", "", _plain(t)))


def _phone(t: str) -> str | None:
    t = re.sub(r"\b(?:plus|mais)\b", "+", re.sub(r"[,.;-]", " ", _plain(t.lower())))
    t = re.sub(r"\b(?:oh|o)\b", "0", re.sub(r"\bmeia\b", "6", t))
    t = re.sub(r"\b(double|triple)\s+(\w+)", lambda m: " ".join([m[2]] * (2 if m[1] == "double" else 3)), t)
    t = re.sub(r"\+\s+", "+", _digits(t, zeros=True))
    return re.sub(r"(?<=\b\d) (?=\d\b)", "", t) if re.fullmatch(r"[+\d\s()]+", t) and sum(c.isdigit() for c in t) >= 3 else None


def written(text: str, what: str | None, one_line=True, sure=False, more=False) -> str:
    """Dictated text the way its field wants it: "ana at example dot com" in an email field
    becomes ana@example.com. Left as it was said when it doesn't fit.
    sure: the field takes nothing else, so a piece of it counts too ("dot com"). more: it has text already."""
    short = text.strip()
    if one_line and re.fullmatch(r"[^.!?]+\.", short) and len(short.split()) <= 6:
        short = short[:-1]                 # a name or a city, not a sentence
    if what in ("email", "url", "user"):
        t = _signs(short, what)
        if what != "url" and re.fullmatch(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+", t):
            return t
        if what == "email" and _phone(short):              # "Email or phone"
            return _phone(short)
        if what == "url" and re.fullmatch(r"(?:https?://)?[\w-]+(?:\.[\w-]+)+(?:/\S*)?", t):
            return t if more or t.startswith("http") else "https://" + t
        if sure and len(short.split()) <= 12 and (what != "url" or re.search(r"[./_-]", t)):
            return t
    if what == "tel":
        t = _phone(short)
        if t:
            return t
        t = re.sub(r"\s", "", _digits(normalize(short), zeros=True))
        if more and t.isdigit():
            return t                       # the last digit or two
    if what == "code":
        t = re.sub(r"\s+(?:dash|hyphen|hifen|traco|minus)\s+", "-", re.sub(r"[,.;]", " ", _plain(short.lower())))
        t = " ".join("-".join(_digits(p, zeros=True) for p in w.split("-")) for w in re.sub(r"\b(?:oh)\b", "0", t).split())
        t = _digits(t, zeros=True)
        if re.fullmatch(r"[\d\s-]+", t) or re.fullmatch(r"(?:(?:[a-z]|\d+)[\s-]*)+", t) and re.search(r"\b[a-z]\b", t):
            return re.sub(r"\s+", "", t).upper()
    if what == "amount":
        t = re.sub(r"\s*(?:€|\$|£|%|\b(?:euros?|dollars?|pounds?|percent|por cento|reais|anos?|years?(?: old)?)\b)\s*", " ", _plain(short.lower())).strip()
        t = re.sub(r"(\w)\s+(?:point|dot|ponto)\s+(?=\w)", r"\1 . ", re.sub(r"(\w)\s+(?:comma|virgula)\s+(?=\w)", r"\1 , ", t))
        t = re.sub(r"\s*([.,])\s*", r"\1", _digits(t, zeros=True))
        if re.fullmatch(r"\d+(?:[.,]\d+)*", t):
            return t
    # anywhere else, only what can't mean anything else
    t = re.sub(rf"(?i)(?<=\w) (?:dot|ponto) ({_ENDS})\b(?! \w)", lambda m: "." + m[1].lower(), short)
    t = re.sub(r"(?i)([\w.+-]+) (?:arroba|at sign|at symbol) ([\w-]+(?:\.[\w-]+)+)", lambda m: f"{m[1]}@{m[2]}".lower(), t)
    if one_line and re.fullmatch(r"(?i)(?:spell |soletra )?(?:[^\W\d_][\s,.-]+){3,}[^\W\d_]\.?", t):
        return _letters(re.sub(r"(?i)^(?:spell|soletra) ", "", t)).rstrip(".").capitalize()
    return t


# ---------------------------------------------------------------- said in a text field
_THAT = r"(?: (?:that|this|it|isso|isto))"
EDITS = (("next_field", r"(?:go to (?:the )?)?next field|(?:vai para o |ir para o )?(?:proximo campo|campo seguinte|seguinte campo)"),
         ("clear", r"(?:clear|empty|erase)(?: the| this)? field|clear (?:that|this|it)|(?:limpa|apaga)r? (?:o |este )?campo|limpa (?:isto|isso|tudo)"),
         ("scratch", rf"(?:scratch|delete|undo|erase){_THAT}|(?:apaga|desfaz){_THAT}"),
         ("line", r"new line|next line|nova linha|linha nova"),
         ("paragraph", r"new paragraph|novo paragrafo"),
         ("select_all", r"select (?:all|everything)|seleciona(?:r)? tudo"),
         ("copy", rf"copy(?: all)?{_THAT}|copia{_THAT}"),
         ("paste", rf"paste (?:here|it|that|this)|cola (?:aqui|isso|isto)"))


def edit(text: str) -> str | None:
    """"Next field", "clear the field", "scratch that": something to do, not words to write."""
    t = re.sub(r"^(?:please|por favor) | (?:please|por favor)$", "", normalize(text))
    return next((name for name, rx in EDITS if re.fullmatch(rx, t)), None)


# ---------------------------------------------------------------- fixing what's already there
_ALL = r"(?:everything|it all|all of it|the (?:whole )?(?:text|field)|tudo|o texto todo|o campo)"
_OVER = re.compile(rf"(?:no[,.]? |não[,.]? )?(?:start over|start again|(?:começa|comece|começar) (?:de novo|outra vez)|recomeça|recomece|"
                   rf"(?:replace|change) {_ALL} (?:with|by|to)|(?:substitui|substitua|troca|troque|muda|mude) {_ALL} (?:por|para))\b[\s,.:;…-]*(.*)", re.I | re.S)
_SWAP = re.compile(r"(?:no[,.]? |não[,.]? )?(?:please |por favor )?(?:change|replace|swap|correct|muda|mude|troca|troque|substitui|substitua|corrige|corrija) (.+)", re.I | re.S)
_TO = re.compile(r",? (?:to|with|by|into|for|para|por) ", re.I)
_DROP = re.compile(r"(?:please |por favor )?(?:delete|remove|erase|take out|apaga|apague|remove|remova|tira|tire|elimina|elimine) (.+)", re.I | re.S)
_LAST = re.compile(r"(?:the )?last word|(?:a )?[úu]ltima palavra", re.I)


def _fold(text: str) -> str:
    """Small letters without accents, one for one, so places in it are places in the text."""
    return "".join((unicodedata.normalize("NFD", c)[0].lower() or c)[:1] for c in text)


def find(what: str, text: str, near: int | None = None):
    """(start, end) of these words in the text, the ones nearest to the cursor, or None."""
    for ends in (" \t\n\"'“”", " \t\n.,;:!?\"'“”"):          # "U.S.", then "Lisbon."
        words = _fold(what.strip(ends)).split()
        rx = r"\s+".join(map(re.escape, words))
        hits = [m.span() for m in re.finditer(rf"(?<!\w){rx}(?!\w)", _fold(text))] if words else []
        if hits:
            return min(hits, key=lambda s: abs(s[1] - (len(text) if near is None else near)))
    return None


def is_fix(said: str) -> bool:
    return any(rx.fullmatch(said.strip()) for rx in (_OVER, _SWAP, _DROP))


def fix(said: str, text: str, what: str | None = None, near: int | None = None):
    """"Change Lisbon to Porto", "delete Lisbon", "start over, Ana": (start, end, new words) in the
    text that's there. (None, None, words) when those words aren't in it, or None when it's no fix.
    what: the kind of field, so "gmail dot com" is found in an email address."""
    said = said.strip()
    if not text.strip():
        return None
    m = _OVER.fullmatch(said)
    if m:
        return 0, len(text), m[1].strip()

    def at(words):
        return find(words, text, near) or (find(written(words, what, sure=True, more=True), text, near) if what else None)
    m = _SWAP.fullmatch(said)
    if m:
        cuts = [(m[1][:t.start()], m[1][t.end():].strip()) for t in _TO.finditer(m[1])]
        for old, new in reversed(cuts):
            if at(old) and new:
                return *at(old), new if new[-1:] != "." or new.count(".") > 1 else new[:-1]
        return (None, None, cuts[0][0].strip()) if cuts else None
    m = _DROP.fullmatch(said)
    if m:
        if _LAST.fullmatch(m[1].strip(" .")):
            w = re.search(r"\s*\S+\s*$", text)
            return w.start(), w.end(), ""
        hit = at(m[1])
        if not hit:
            return None, None, m[1].strip(" .")
        a, b = hit
        if a and text[a - 1] == " " and (b == len(text) or not text[b].isalnum()):
            a -= 1                         # don't leave two spaces
        elif text[b:b + 1] == " ":
            b += 1
        return a, b, ""
    return None


# ---------------------------------------------------------------- said to selected text
_IT = r"(?:it|this|that|the (?:text|selection)|isto|isso|o texto|a sele[cç][aã]o)"
ON_SELECTION = (("copy", rf"copy(?: {_IT})?|(?:copia|copie|copiar)(?: {_IT})?"),
                ("cut", rf"cut(?: {_IT})?|(?:corta|corte|cortar)(?: {_IT})?"),
                ("paste", rf"paste(?: {_IT}| here| over {_IT})?|(?:cola|cole|colar)(?: {_IT}| aqui)?"),
                ("delete", rf"(?:delete|remove|erase)(?: {_IT})?|(?:apaga|apague|apagar|remove|remova|elimina)(?: {_IT})?"),
                ("search", rf"(?:search|google|look up|search for)(?: {_IT})?(?: up)?(?: (?:on|in) (?:the web|google))?|(?:pesquisa|pesquise|pesquisar|procura|procure)(?: {_IT})?(?: na (?:web|internet)| no google)?"),
                ("more", r"(?:more|right click|more options)|(?:mais|botao direito|mais opcoes)"))
_REPLACE = re.compile(rf"(?:replace|change|muda|mude|troca|troque|substitui|substitua)(?: {_IT})? (?:with|by|to|por|para)\b[\s:]*(.+)", re.I | re.S)
_HOW = (r"(?:a (?:bit|little) |much |um pouco |muito )?(?:more |less |mais |menos )?(?:shorter|longer|simpler|clearer|nicer|friendlier|better|short|simple|clear|formal|informal|"
        r"polite|casual|friendly|professional|direct|concise|bold|upper ?case|lower ?case|plural|singular|a (?:bullet )?list|"
        r"curto|curta|longo|longa|simples|claro|clara|formais|informais|educado|educada|simpatico|simpatica|profissional|direto|direta|"
        r"maiusculas|minusculas|uma lista)")
REWRITE = re.compile(rf"(?:please |por favor |can you |podes |pode )?(?:(?:make|turn|put|write) {_IT} (?:in |into |sound )?{_HOW}\b.*"
                     rf"|(?:torna|torne|poe|ponha|faz|faca|deixa|deixe)(?: {_IT})? (?:em )?{_HOW}\b.*"
                     rf"|(?:translate|traduz|traduza|traduzir)\b.*"
                     rf"|(?:rewrite|rephrase|reword|shorten|simplify|summari[sz]e|proofread|expand|reescreve|reescreva|encurta|encurte|simplifica|simplifique|resume|resuma)(?: {_IT})?(?: (?:in|to|into|as|so|for|em|para|num|numa)\b.*)?"
                     rf"|(?:fix|correct|check|corrige|corrija|corrigir)(?: {_IT}$| (?:the |a |os? |as? )?(?:spelling|grammar|typos?|mistakes?|errors?|punctuation|ortografia|gramatica|erros?|pontuacao))(?: .*)?)")


def about_selection(said: str):
    """What to do with the selected text: ("copy", None), ("replace", words), ("rewrite", request),
    or ("words", words) when it isn't a command."""
    t = re.sub(r"^(?:please|por favor) | (?:please|por favor)$", "", normalize(said))
    for name, rx in ON_SELECTION:
        if re.fullmatch(rx, t):
            return name, None
    m = _REPLACE.fullmatch(said.strip())
    if m:
        return "replace", m[1].strip()
    return ("rewrite", said.strip()) if REWRITE.fullmatch(t) else ("words", said.strip())


def in_place_of(new: str, old: str) -> str:
    """New words for the selected ones: no full stop or capital they didn't have."""
    new, was = new.strip(), old.strip()
    if new[-1:] == "." and was[-1:] not in ".!?" and not re.search(r"[.!?]\s", new):
        new = new[:-1]
    first = new.split(" ")[0] if new else ""
    if was[:1].islower() and first[1:].islower() and first != "I":
        new = new[0].lower() + new[1:]
    lead, tail = old[:len(old) - len(old.lstrip())], old[len(old.rstrip()):]
    return lead + new + tail if was else new
