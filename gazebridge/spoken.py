"""What you said, matched to a control: an option by name or number, on or off, an amount.
English and Portuguese. Pure Python, so it can be tested on its own."""
from __future__ import annotations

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
    "nine nove ninth nono nona", "ten dez tenth decimo decima", "eleven onze", "twelve doze", "thirteen treze",
    "fourteen catorze quatorze", "fifteen quinze", "sixteen dezasseis dezesseis", "seventeen dezassete dezessete",
    "eighteen dezoito", "nineteen dezanove dezenove", "twenty vinte")) for w in ws.split()}
_WORDS.update({w: n for n, ws in {30: "thirty trinta", 40: "forty quarenta", 50: "fifty cinquenta", 60: "sixty sessenta",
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
    t = normalize(text)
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
    t = _digits(normalize(text))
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
