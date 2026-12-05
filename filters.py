"""Regelbasierte Prüfung von Stellenanzeigen: Stichworte, Erfahrung, PhD, Datum, Deadline."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, timedelta

WORD = r"a-zA-Z0-9äöüÄÖÜß"


# ----------------------------------------------------------------------------
# Datenmodell
# ----------------------------------------------------------------------------
@dataclass
class Job:
    title: str
    company: str
    location: str
    url: str
    source: str
    search_location: str = ""
    description: str = ""
    posted: date | None = None
    # wird später befüllt
    key: str = ""
    first_seen: date | None = None
    is_new: bool = False
    preferred: str = ""         # Wunschort, falls zutreffend
    language: str = ""          # erkannte Sprache der Anzeige (de, en, nl, …)
    found_by: list[str] = field(default_factory=list)  # Suchbegriffe, über die die Anzeige gefunden wurde
    text_missing: bool = False  # Anzeigentext konnte nicht geladen werden (z.B. LinkedIn-Zeitlimit)
    deadline: date | None = None
    years_required: int | None = None
    years_note: str = ""
    phd_note: str = ""
    strong_hits: list[str] = field(default_factory=list)
    weak_hits: list[str] = field(default_factory=list)
    profile_hits: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    score: int = 0
    excluded: str = ""          # leer = Treffer, sonst Ausschlussgrund
    reused: bool = False        # aus der letzten Suche übernommen (nicht neu geöffnet)
    reused_excluded: str = ""   # damaliger Ausschlussgrund, wenn übernommen
    salary: str = ""            # z.B. "E 13 TV-L" oder "€ 50.000–60.000 / year"
    worktime: str = ""          # z.B. "Full time", "Part time (50%)", "Full or part time"
    # KI-Felder
    topic: str = ""
    summary: str = ""
    requirements: str = ""
    ai_fit: int | None = None
    ai_fit_reason: str = ""


def make_key(title: str, company: str) -> str:
    norm = lambda s: re.sub(r"[^a-z0-9äöüß]", "", (s or "").lower())
    # (m/w/d), (f/m/x) usw. entfernen, damit Duplikate erkannt werden
    # – auch Schreibweisen wie (f_m_x), (f m x), (w/m/d)
    title = re.sub(r"\((?:[mwfdx]\s*[/_ ]\s*){1,3}[mwfdx]\)|\b[mwfdx][/_][mwfdx][/_][mwfdx]\b", "", title or "",
                   flags=re.I)
    return f"{norm(title)}|{norm(company)}"


# ----------------------------------------------------------------------------
# Stichworte
# ----------------------------------------------------------------------------
def _term_regex(term: str) -> re.Pattern:
    if any(c.isupper() for c in term):  # z.B. "GIS", "SAR": exakt + ganzes Wort
        return re.compile(rf"(?<![{WORD}]){re.escape(term)}(?![{WORD}])")
    return re.compile(re.escape(term.lower()), re.I)  # Wortteil, egal ob groß/klein


class TermMatcher:
    def __init__(self, terms: list[str]):
        self.terms = [(t, _term_regex(t)) for t in terms]

    def hits(self, text: str) -> list[str]:
        return [t for t, rx in self.terms if rx.search(text)]


def _compact(s: str) -> str:
    return re.sub(r"[\s\-_]+", "", s.lower())


def title_excluded(title: str, exclude_terms: list[str]) -> str | None:
    low, comp = title.lower(), _compact(title)
    for term in exclude_terms:
        t = _compact(term)
        if len(t) <= 6:
            rx = r"[\s\-]*".join(map(re.escape, t))
            if re.search(rf"(?<![{WORD}]){rx}(?![{WORD}])", low):
                return term
        elif t in comp:
            return term
    return None


# ----------------------------------------------------------------------------
# Berufserfahrung
# ----------------------------------------------------------------------------
NUM_WORDS = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
    "nine": 9, "ten": 10, "ein": 1, "eins": 1, "einem": 1, "einjährige": 1, "zwei": 2, "drei": 3,
    "vier": 4, "fünf": 5, "sechs": 6, "sieben": 7, "acht": 8, "neun": 9, "zehn": 10,
}
NUM = r"(\d{1,2}|" + "|".join(NUM_WORDS) + r")"
MORE = r"(at least|minimum of|minimum|min\.|over|more than|mindestens|mind\.|über|mehr als)?\s*"
GAP = r"(?:[\w\-/,]+\s+){0,5}?"

EXPERIENCE_PATTERNS = [
    # "at least 3 years of relevant experience", "3-5 years experience", "5+ years' experience"
    re.compile(MORE + NUM + r"\s*\+?\s*(?:(?:-|–|to|or)\s*" + NUM + r"\s*\+?\s*)?(?:years?|yrs?)['’]?\s*(?:of\s+)?"
               + GAP + r"(?:work(?:ing)?\s+|professional\s+|relevant\s+|industry\s+)?experience", re.I),
    # "mindestens 3 Jahre Berufserfahrung", "2-3 Jahre einschlägige Erfahrung", "5-jährige Berufserfahrung"
    re.compile(MORE + NUM + r"\s*\+?\s*(?:(?:-|–|bis)\s*" + NUM + r"\s*)?(?:jahren?|jahre|-?jährige[rn]?)\s*"
               + GAP + r"(?:berufs|praxis|arbeits|projekt)?erfahrung", re.I),
    # "Berufserfahrung von mindestens 3 Jahren", "experience of at least 5 years"
    re.compile(r"(?:berufserfahrung|erfahrung|experience)\s*(?::|von|of)?\s*" + MORE + NUM
               + r"\s*\+?\s*(?:(?:-|–|bis|to)\s*" + NUM + r"\s*)?(?:jahren?|jahre|years?)", re.I),
]
VAGUE_EXPERIENCE = re.compile(
    r"mehrjährige[rn]?\s+(?:\w+\s+){0,2}(?:berufs)?erfahrung|langjährige[rn]?\s+(?:\w+\s+){0,2}erfahrung|"
    r"several years of|many years of|extensive (?:professional )?experience|proven track record", re.I)


def _to_int(s: str | None) -> int | None:
    if not s:
        return None
    s = s.lower()
    return int(s) if s.isdigit() else NUM_WORDS.get(s)


def extract_experience(text: str) -> tuple[int | None, str]:
    """Liefert (geforderte Mindestjahre, Fundstelle). Bei mehreren Angaben die höchste."""
    best, snippet = None, ""
    for rx in EXPERIENCE_PATTERNS:
        for m in rx.finditer(text):
            qualifier, low = m.group(1), _to_int(m.group(2))
            if low is None or low == 0 or low > 15:   # > 15 meist "Firma mit 25 Jahren Erfahrung"
                continue
            if qualifier and qualifier.lower() in ("over", "more than", "mehr als"):
                low += 1
            if best is None or low > best:
                best, snippet = low, m.group(0).strip()
    if best is None and (m := VAGUE_EXPERIENCE.search(text)):
        return None, f"unclear: \"{m.group(0).strip()}\""
    return best, snippet


# ----------------------------------------------------------------------------
# PhD
# ----------------------------------------------------------------------------
PHD = r"(?:ph\.?\s?d\.?|doctorate|doctoral degree|promotion|promoviert|dr\.\s?rer|doktor(?:grad|titel))"
PHD_REQUIRED = [
    re.compile(r"(?:completed|finished|hold a|have a|holding a|awarded)\s+(?:a\s+)?" + PHD, re.I),
    re.compile(r"(?:abgeschlossene|erfolgreich abgeschlossene)\s+promotion", re.I),
    re.compile(PHD + r"[^.;\n]{0,80}(?:is required|required|mandatory|is a must|essential|erforderlich|vorausgesetzt|zwingend|voraussetzung)", re.I),
    re.compile(r"(?:requirements?|voraussetzungen?|qualifications?)\s*:?\s*[^.;\n]{0,30}" + PHD, re.I),
]
PHD_SOFT = re.compile(r"master|m\.\s?sc|msc|diplom|plus|advantage|desirable|preferred|asset|wünschenswert|erwünscht|von vorteil|ideally|idealerweise|or equivalent|oder vergleichbar", re.I)
PHD_POSITION = re.compile(r"\b(?:ph\.?\s?d\.?\s*(?:position|candidate|student|researcher)|doktorand|doctoral (?:candidate|researcher|student)|promotionsstelle)", re.I)


# ----------------------------------------------------------------------------
# Gehalt und Arbeitszeit (nur zur Anzeige – es wird nichts danach aussortiert)
# ----------------------------------------------------------------------------
TARIFF = re.compile(r"\b(TVöD(?:[-\s](?:Bund|VKA|SuE))?|TV[-\s]?L\b|TV[-\s]?H\b|TV[-\s]?V\b|TV[-\s]?AVH|TV[-\s]?Ärzte|"
                    r"TV[-\s]?EntgO|AVR\b|Uni[-\s]?KV|[Kk]ollektivvertrag|CAO\b)")
TARIFF_GROUP = re.compile(r"\b(?:Entgelt-?gruppe|Entgeltgr\.|EG|E)\s?(\d{1,2})(?:\s?Ü)?"
                          r"(?:\s?(?:bis|-|–|/|oder)\s?(?:EG\s?|E\s?)?(\d{1,2}))?\b")
CIVIL = re.compile(r"\b(?:Besoldungsgruppe|BesGr\.?|Besoldung nach)\s?(?:der\s)?(?:Besoldungsgruppe\s)?([ABWR])\s?(\d{1,2})"
                   r"(?:\s?(?:bis|-|–|/|oder)\s?(?:[ABWR]\s?)?(\d{1,2}))?|"
                   r"\b([AW])\s?(\d{1,2})(?:\s?(?:bis|-|–)\s?(?:[AW]\s?)?(\d{1,2}))?\s?(?:BBesO|BBesG|LBesO|LBesG|[A-Z][a-zä]{0,6}BesG|"
                   r"Besoldungsordnung)")
UNI_KV = re.compile(r"\b(?:Verwendungsgruppe|Gehaltsgruppe)\s?([A-Z]{1,2}\s?\d[ab]?|[IVX]{1,4}|\d{1,2})\b")
NL_SCALE = re.compile(r"\b(?:salary\s)?scale\s(\d{1,2})\b(?=[^.\n]{0,60}(?:CAO|collective|max(?:imum)?|€|EUR))", re.I)
CUR = r"(?:€|EUR|Euro|CHF|DKK|SEK|NOK|£|GBP)"
NUM = r"\d{1,3}(?:[.,\s’']\d{3})+(?:[.,]\d{1,2})?|\d+(?:[.,]\d+)?\s?[kK]\b|\d{3,6}(?:[.,]\d{1,2})?"
MONEY = re.compile(rf"(?:{CUR}\s?(?:{NUM})|(?:{NUM})\s?{CUR})(?:\s?(?:-|–|—|to|bis|and|und)\s?(?:{CUR}\s?)?(?:{NUM})(?:\s?{CUR})?)?")
PAY_WORDS = re.compile(r"salary|Gehalt|Vergütung|Entgelt|Bezahlung|brutto|gross|annual|jährlich|Jahresgehalt|"
                       r"Monatsgehalt|\bpay\b|compensation|Lohn|løn|lön|lønn|remuneration|stipend|Bruttojahres|"
                       r"Mindest|per (?:year|month|annum)|pro (?:Jahr|Monat)|a year|/year|/month", re.I)
PERIOD = [(re.compile(r"per\s(?:year|annum)|pro\sJahr|p\.\s?a\.|/\s?(?:year|Jahr|yr)|jährlich|annual|yearly|"
                      r"im\sJahr|Jahres|a\syear|per\sår|om\såret|årligt?|jaarlijks|per\sjaar", re.I), " / year"),
          (re.compile(r"per\smonth|pro\sMonat|monatlich|/\s?(?:month|Monat|mo)\b|Monats|im\sMonat|a\smonth|"
                      r"per\s(?:måned|månad|maand)|om\s(?:måneden|månaden)|månedlig|monthly", re.I), " / month"),
          (re.compile(r"per\shour|pro\sStunde|/\s?(?:hour|Std|h)\b|Stundenlohn|hourly|i\stimen", re.I), " / hour")]


def _amount(s: str) -> float:
    s = s.strip()
    if s[-1:] in "kK":
        return float(s[:-1].strip().replace(",", ".")) * 1000
    s = re.sub(r"[.,\s’'](\d{3})(?!\d)", r"\1", s)  # Tausendertrennzeichen weg
    return float(s.replace(",", ".")) if re.fullmatch(r"\d+(?:[.,]\d+)?", s) else 0


def extract_salary(text: str) -> str:
    """Gehaltsspanne oder Tarif/Besoldung, falls in der Anzeige angegeben."""
    found, bare = [], ""
    for m in TARIFF.finditer(text):  # Tarif mit Entgeltgruppe in der Nähe: "E 13 TV-L", "Entgeltgruppe 11 TVöD"
        around = text[max(0, m.start() - 120): m.end() + 120]
        g = TARIFF_GROUP.search(around)
        name = re.sub(r"\s", "-", m.group(1)) if m.group(1).upper().startswith("TV") else m.group(1)
        if g:
            found.append(f"E {g.group(1)}" + (f"–{g.group(2)}" if g.group(2) else "") + f" {name}")
        elif (u := UNI_KV.search(around)) and name.upper().startswith(("UNI", "KOLLEKTIV")):
            found.append(f"{u.group(1)} ({name})")
        else:
            bare = name
        break
    if not any(f.startswith("E ") for f in found) and \
            (g := re.search(r"Entgelt-?gruppe\W{0,6}(?:EG|E)?\s?(\d{1,2})(?:\s?(?:bis|-|–)\s?(?:EG|E)?\s?(\d{1,2}))?", text)):
        found.append(f"E {g.group(1)}" + (f"–{g.group(2)}" if g.group(2) else "") + (f" {bare}" if bare else ""))
        bare = ""
    if not found and not bare and re.search(r"Haustarif", text):
        bare = "Haustarif"
    if (c := CIVIL.search(text)):
        grade, lo, hi = (c.group(1), c.group(2), c.group(3)) if c.group(1) else (c.group(4), c.group(5), c.group(6))
        found.append(f"{grade} {lo}" + (f"–{grade} {hi}" if hi else "") + " (Besoldung)")
    if not found and (u := UNI_KV.search(text)):
        found.append(f"{u.group(1)} (Uni-KV)")
    if (s := NL_SCALE.search(text)):
        found.append(f"scale {s.group(1)} (CAO)")
    for m in MONEY.finditer(text):  # Geldbeträge mit Gehalts-Wort in der Nähe
        before, after = text[max(0, m.start() - 90): m.start()], text[m.end(): m.end() + 60]
        if re.match(r"\s?(?:Mio|Mrd|million|billion|Milliarden|Millionen)", after, re.I):
            continue
        if not PAY_WORDS.search(before + " " + after):
            continue
        nums = [_amount(x) for x in re.findall(NUM, m.group(0))]
        period = next((label for rx, label in PERIOD if rx.search(after[:40]) or rx.search(before[-40:])), "")
        top = max(nums, default=0)
        if top < (12 if period == " / hour" else 1000):  # Jobticket, Zuschüsse u.ä.
            continue
        minimum = "min. " if re.search(r"(?:mindestens|mind\.|at least|minimum|Mindest\w*|ab|from)\s*(?:\w+\s){0,3}$",
                                       before[-40:], re.I) else ""
        if period == " / year" and top < 12000:  # z.B. "€3,204 … in the first year" ist ein Monatsgehalt
            period = " / month"
        amount = re.sub(r"\s?(?:-|–|—|\bto\b|\bbis\b|\band\b|\bund\b)\s?", "–", " ".join(m.group(0).split()))
        found.append(minimum + amount + period + (f" ({bare})" if bare else ""))
        bare = ""
        break
    if bare:
        found.append(bare)
    return "; ".join(dict.fromkeys(found))


FULL = re.compile(r"\b(?:Vollzeit|full[-\s]?time|fulltime|heltid|voltijd|fuldtid)", re.I)
PART = re.compile(r"\b(?:Teilzeit|part[-\s]?time|deltid|deeltijd)", re.I)
PART_POSSIBLE = re.compile(r"Möglichkeit (?:einer |der |zur |zu )?Teilzeit|Teilzeitmodell|in Teilzeit arbeiten|"
                           r"Teilzeitbeschäftigung (?:ist )?möglich|teilzeitfähig|teilzeitgeeignet|teilbar|auch in Teilzeit|Teilzeit\s(?:ist\s)?(?:grundsätzlich\s)?möglich|"
                           r"Teilzeitmöglichkeit|in Voll- oder Teilzeit|Voll- und Teilzeit|Voll-\s?/\s?Teilzeit|"
                           r"Vollzeit\s?(?:oder|und|bzw\.?|/)\s?Teilzeit|Teilzeit\s?(?:oder|und|bzw\.?|/)\s?Vollzeit|"
                           r"full[- ]time or part[- ]time|full- or part-time|part[- ]time (?:is )?possible|"
                           r"(?:option|possibility) (?:of|for) (?:working )?part[- ]time", re.I)
PCT_CONTEXT = re.compile(r"Teilzeit|part[-\s]?time|Beschäftigungsumfang|Stellenumfang|Arbeitszeit|Pensum|Anstellung|"
                         r"Beschäftigungsgrad|Umfang|FTE|VZÄ|employment|appointment|position|workload|Stelle\b|"
                         r"tjänstgöringsgrad|omfattning|Vollzeit|full[-\s]?time|deltid|heltid|working time|hours", re.I)
PCT_NOT = re.compile(r"remote|home|mobil|travel|Reise|Homeoffice|hybrid|Anteil|discount|Rabatt|Zuschuss|Bonus|"
                     r"pension|Rente|Altersvorsorge|contribution|Beitrag|Arbeitgeber|employer|Gehalt|salary|Urlaub|"
                     r"mailto|subject=", re.I)
PCT_SIGN = r"(?:%(?![0-9A-Fa-f]{2})|Prozent|percent)"  # nicht %20 aus Web-Adressen
PCT = re.compile(rf"(\d{{2,3}})\s?{PCT_SIGN}(?:\s?(?:-|–|bis|to)\s?(\d{{2,3}})\s?{PCT_SIGN})?|"
                 rf"(\d{{2,3}})\s?(?:-|–|bis|to)\s?(\d{{2,3}})\s?{PCT_SIGN}")
PART_EXPLICIT = re.compile(r"Teilzeitstelle|Teilzeit-Stelle|in Teilzeit\s?\(|Teilzeit mit|Teilzeit \d|"
                           r"part[- ]time (?:position|role|job|appointment|contract|employment|basis)|"
                           r"\bdeltid\b|deeltijd", re.I)
FTE = re.compile(r"\b(0[.,]\d{1,2}|1[.,]0)\s?(?:FTE|fte|VZÄ|Stelle)\b")
HOURS = re.compile(r"(?:(\d{2})\s?(?:-|–|bis|to)\s?)?(\d{2}(?:[.,]\d{1,2})?)\s?(?:Std\.?|Stunden|Wochenstunden|hours|h)\s?(?:/|pro|per|a|in der|"
                   r"wöchentlich|week|Woche|pw)", re.I)


def extract_worktime(text: str) -> str:
    """Vollzeit / Teilzeit (mit Prozent oder Stunden, wenn angegeben)."""
    pcts = []
    for m in PCT.finditer(text):
        around = text[max(0, m.start() - 60): m.end() + 40]
        if PCT_CONTEXT.search(around) and not PCT_NOT.search(around):
            vals = [int(v) for v in m.groups() if v]
            if all(10 <= v <= 100 for v in vals):
                pcts.append(vals)
    if not pcts and (f := FTE.search(text)):
        pcts.append([round(float(f.group(1).replace(",", ".")) * 100)])
    hours = lo_hours = None
    for h in HOURS.finditer(text):
        if 5 <= float(h.group(2).replace(",", ".")) <= 45:
            hours, lo_hours = float(h.group(2).replace(",", ".")), (int(h.group(1)) if h.group(1) else None)
            break
    h_text = f"{lo_hours}–{hours:g} h/week" if lo_hours else f"{hours:g} h/week" if hours else ""
    possible = bool(PART_POSSIBLE.search(text))
    full, part = bool(FULL.search(text)), bool(PART.search(text))

    if pcts:
        vals = pcts[0]
        if len(vals) == 2 and vals[0] != vals[1]:
            return f"{min(vals)}–{max(vals)}%"
        if vals[0] >= 100:
            return "Full time" + (" (part time possible)" if possible or part else "")
        return f"Part time ({vals[0]}%)"
    if hours is not None and (hours < 35 or (lo_hours and lo_hours < 35)) and not possible:
        return f"Part time ({h_text})"
    if possible or (full and part):
        return "Full or part time" if full or not possible else "Part time possible"
    if part:
        return "Part time" if PART_EXPLICIT.search(text) else "Part time possible"
    if full or (hours is not None and hours >= 35):
        return "Full time"
    return ""


def check_phd(title: str, text: str) -> tuple[bool, str]:
    """(PhD zwingend?, Hinweis)."""
    if PHD_POSITION.search(title):
        return False, "PhD position"
    sentences = re.split(r"(?<=[.;!?])\s+|\n+|•", text)
    soft = None
    for s in sentences:
        if not re.search(PHD, s, re.I):
            continue
        if any(rx.search(s) for rx in PHD_REQUIRED):
            if PHD_SOFT.search(s):
                soft = soft or "PhD desirable/optional"
            else:
                return True, s.strip()[:150]
        elif re.search(r"\bph\.?\s?d\b", s, re.I):
            soft = soft or "PhD mentioned"
    return False, soft or ""


# ----------------------------------------------------------------------------
# Datum / Deadline
# ----------------------------------------------------------------------------
MONTHS = {
    # en
    "january": 1, "february": 2, "march": 3, "april": 4, "may": 5, "june": 6, "july": 7, "august": 8,
    "september": 9, "october": 10, "november": 11, "december": 12,
    "jan": 1, "feb": 2, "mar": 3, "apr": 4, "jun": 6, "jul": 7, "aug": 8, "sep": 9, "sept": 9, "oct": 10, "nov": 11, "dec": 12,
    # de
    "januar": 1, "jänner": 1, "februar": 2, "märz": 3, "mai": 5, "juni": 6, "juli": 7, "oktober": 10, "dezember": 12,
    "okt": 10, "dez": 12,
    # nl / da / sv / no
    "januari": 1, "februari": 2, "maart": 3, "mei": 5, "augustus": 8, "mars": 3, "marts": 3, "maj": 5,
    "desember": 12,
}
MONTH_RX = "|".join(sorted((re.escape(m) for m in MONTHS), key=len, reverse=True))
DATE_PATTERNS = [
    (re.compile(r"(\d{4})-(\d{1,2})-(\d{1,2})"), "ymd"),
    (re.compile(r"(\d{1,2})\s*[./]\s*(\d{1,2})\s*[./]\s*(\d{4}|\d{2})\b"), "dmy"),
    (re.compile(r"(\d{1,2})(?:st|nd|rd|th)?\.?\s+(?:of\s+)?\b(" + MONTH_RX + r")\.?,?\s*(\d{4})?", re.I), "dMy"),
    (re.compile(r"\b(" + MONTH_RX + r")\.?\s+(\d{1,2})(?:st|nd|rd|th)?,?\s*(\d{4})?", re.I), "Mdy"),
]
DEADLINE_KEYWORDS = re.compile(
    r"deadline|closing date|apply (?:by|before|until|no later than)|applications? (?:must be|should be)?\s*(?:received|submitted)?\s*(?:by|before|until|no later than)|"
    r"application period|bewerbungsfrist|bewerbungsschluss|einsendeschluss|bewerbungen? (?:bitte )?bis|bis (?:zum|spätestens)|bis spätestens|"
    r"ansøgningsfrist|søknadsfrist|sista ansökningsdag|sista dag att söka|reageren (?:kan )?(?:tot|vóór|voor)|sluitingsdatum|uiterlijk",
    re.I)


def _mk_date(y, m, d, today: date) -> date | None:
    try:
        year = int(y) if y else today.year
        if year < 100:
            year += 2000
        dt = date(year, int(m), int(d))
    except (ValueError, TypeError):
        return None
    if not y and dt < today - timedelta(days=60):  # Jahr fehlt -> vermutlich nächstes Jahr
        dt = dt.replace(year=dt.year + 1)
    return dt


def parse_first_date(text: str, today: date) -> date | None:
    found = []
    for rx, kind in DATE_PATTERNS:
        m = rx.search(text)
        if not m:
            continue
        g = m.groups()
        if kind == "ymd":
            dt = _mk_date(g[0], g[1], g[2], today)
        elif kind == "dmy":
            dt = _mk_date(g[2], g[1], g[0], today)
        elif kind == "dMy":
            dt = _mk_date(g[2], MONTHS.get(g[1].lower().rstrip(".")), g[0], today)
        else:
            dt = _mk_date(g[2], MONTHS.get(g[0].lower().rstrip(".")), g[1], today)
        if dt:
            found.append((m.start(), dt))
    return min(found)[1] if found else None


def extract_deadline(text: str, today: date) -> date | None:
    for m in DEADLINE_KEYWORDS.finditer(text):
        window = text[m.end(): m.end() + 120]
        dt = parse_first_date(window, today)
        if dt and today - timedelta(days=365) < dt < today + timedelta(days=365):
            return dt
    return None


# ----------------------------------------------------------------------------
# Sprache der Anzeige (über typische kleine Wörter, ohne Zusatzpaket)
# ----------------------------------------------------------------------------
LANGUAGES = {"de": "German", "en": "English", "nl": "Dutch", "da": "Danish",
             "sv": "Swedish", "no": "Norwegian", "fr": "French", "it": "Italian", "es": "Spanish"}
STOPWORDS = {
    "en": "the and of to for with you our we are is will be your this that have from or at as an "
          "about which their they can who what experience work team",
    "de": "und der die das mit für sie wir ist von zu den des im auf eine einer oder bei ihre unsere "
          "als auch werden nicht sich ihr ihnen dem zur zum über",
    "nl": "het een voor met je jij wij zijn ons onze bij aan ook wordt naar jouw hebt deze dat wat "
          "heeft kun kunt maar niet wil binnen",
    "da": "og det af til med er på vi har som kan vores dig ikke eller skal hos jeg vil være "
          "også sammen arbejde",
    "sv": "och att som är för med på av till vi har kan vår våra dig inte eller ska hos också "
          "arbete vill",
    "no": "og det er som for med på av til vi har kan vår våre deg ikke eller skal hos også "
          "arbeid ønsker",
    "fr": "et le la les des du un une pour avec vous nous est sur dans au aux votre notre "
          "vos nos poste",
    "it": "il lo gli di del della dei delle che per con una sono nel nella alla anche questo come più "
          "essere ha hanno siamo nostro nostra lavoro esperienza",
    "es": "el los las del que y en para por es su sus nuestro nuestra nuestros experiencia trabajo equipo "
          "como más se al ofrecemos buscamos puesto empresa desarrollo",
}
STOPWORDS = {k: set(v.split()) for k, v in STOPWORDS.items()}


def language_scores(text: str) -> dict[str, float]:
    words = re.findall(r"[a-zäöüßåæøéèàáíóúñ]+", text.lower())
    if len(words) < 40:          # zu kurz für eine sichere Erkennung
        return {}
    return {lang: sum(w in sw for w in words) / len(words) for lang, sw in STOPWORDS.items()}


def language_allowed(scores: dict[str, float], allowed: list[str]) -> bool:
    """Erlaubt, wenn eine erlaubte Sprache mindestens halb so stark vertreten ist wie die häufigste
    (zweisprachige Anzeigen bleiben also drin)."""
    if not scores or not allowed:
        return True
    top = max(scores.values())
    return any(scores.get(l, 0) >= 0.5 * top for l in allowed)


# ----------------------------------------------------------------------------
# Titel-Vorfilter ("nur Stellen mit passendem Titel prüfen")
# ----------------------------------------------------------------------------
# Wörter, die als Titel oft gute Stellen tragen, auch wenn das Fachgebiet erst im Text steht
DEFAULT_TITLE_WORDS = ["researcher", "research", "PhD", "doctoral", "Doktorand", "postdoc", "scientist",
                       "wissenschaftlich", "trainee", "university assistant", "Universitätsassistent", "Praedoc",
                       "Prae-Doc", "predoc", "thesis", "ISR", "GEOINT", "machine learning", "Datenerhebung",
                       "ecologist", "ecology", "hydrogeolog", "hydrolog", "Klima", "climate", "geo*", "mapping",
                       "imagery", "Bildauswertung", "Kartograph", "Photogrammetrie", "LiDAR"]


TITLE_MISMATCH = "title doesn't match the title words"


def _title_stem(word: str) -> str:
    """Unscharf vergleichen: Wortanfang reicht ("data scientist" passt auch auf "Data Science",
    "Fernerkundung" auf "Fernerkundungsspezialist"). Kurze Wörter (GIS, ISR, EO) müssen ganz passen."""
    # mittellange Wörter ganz (sonst passt "landsat" -> "lands…" auf "Landschaft"), lange gekürzt
    return word if len(word) <= 7 else word[: max(5, round(len(word) * 0.6))]


class TitleGate:
    """Passt der Titel zu einem der Titelwörter? "wort*" = jedes Wort, das so anfängt (z.B. geo* -> Geotechnik)."""

    def __init__(self, words: list[str]):
        self.terms = []
        for w in words:
            parts = re.findall(r"[a-zäöüß0-9]+\*?", (w or "").lower())
            if parts:
                self.terms.append([(p[:-1], True) if p.endswith("*") else (_title_stem(p), len(p) > 4)
                                   for p in parts])

    def match(self, title: str) -> bool:
        words = re.findall(r"[a-zäöüß0-9]+", (title or "").lower())
        return any(all(any(w.startswith(p) if prefix else w == p for w in words) for p, prefix in parts)
                   for parts in self.terms)


def default_title_words(cfg: dict) -> list[str]:
    """Vorschlag für die Titelwörter: Suchbegriffe + starke Schlüsselwörter + typische Forschungs-Titel."""
    terms = (cfg.get("search_terms", []) + cfg.get("search_terms_de", []) + cfg.get("global_terms", [])
             + cfg.get("global_terms_de", []) + cfg.get("strong_terms", []) + DEFAULT_TITLE_WORDS)
    return list(dict.fromkeys(t.strip('" ') for t in terms if t.strip('" ')))


# ----------------------------------------------------------------------------
# Gesamtbewertung
# ----------------------------------------------------------------------------
class JobFilter:
    def __init__(self, cfg: dict, today: date):
        self.cfg = cfg
        self.today = today
        self.strong = TermMatcher(cfg["strong_terms"])
        self.weak = TermMatcher(cfg["weak_terms"])
        self.profile = TermMatcher(cfg.get("profile_terms", []))
        self.exclude_title = cfg.get("exclude_title_terms", [])
        self.title_gate = TitleGate(cfg.get("title_words") or default_title_words(cfg)) \
            if cfg.get("title_gate") else None
        self.preferred = [
            (p["name"], re.compile(r"(?<![" + WORD + r"])(?:" + "|".join(
                re.escape(n) for n in [p["name"], *p.get("aliases", [])]) + r")(?![" + WORD + r"])", re.I))
            for p in cfg.get("preferred_locations", [])]

    def match_preferred(self, job: Job) -> str:
        where = f"{job.location} {job.title}"
        return next((name for name, rx in self.preferred if rx.search(where)), "")

    def precheck_title(self, title: str) -> str | None:
        """Schneller Titel-Check, bevor Beschreibungen geladen werden."""
        term = title_excluded(title, self.exclude_title)
        if term:
            return f"title contains \"{term}\""
        if self.title_gate and not self.title_gate.match(title):
            return TITLE_MISMATCH  # wird nicht geöffnet und nicht unter "Filtered out" gezeigt
        return None

    def evaluate(self, job: Job) -> None:
        cfg, today = self.cfg, self.today
        text = f"{job.title}\n{job.description}"
        job.strong_hits = self.strong.hits(text)
        job.weak_hits = self.weak.hits(text)
        job.profile_hits = self.profile.hits(text)
        job.deadline = job.deadline or extract_deadline(job.description, today)
        job.years_required, job.years_note = extract_experience(job.description)
        phd_required, job.phd_note = check_phd(job.title, job.description)
        job.salary = extract_salary(text) or job.salary  # Angabe aus der Anzeige, sonst die des Portals (Indeed)
        job.worktime = extract_worktime(text) or job.worktime

        title_strong = self.strong.hits(job.title)
        job.preferred = self.match_preferred(job)
        job.score = (5 * len(title_strong) + 3 * len(job.strong_hits) + len(job.weak_hits)
                     + 2 * len(job.profile_hits) + (cfg.get("preferred_bonus", 8) if job.preferred else 0))
        strong_count = sum(len(rx.findall(text)) for t, rx in self.strong.terms if t in job.strong_hits)
        if strong_count == 1 and not title_strong:
            job.score -= 3
            job.notes.append(f"\"{job.strong_hits[0]}\" mentioned only once – maybe only in the company profile")
        if job.years_note.startswith("unclear"):
            job.notes.append("experience " + job.years_note)

        # ---- Ausschlussregeln (erste zutreffende gewinnt) ----
        if job.reused_excluded:  # schon in der letzten Suche aussortiert – Text dort nur gekürzt gespeichert
            job.excluded = job.reused_excluded
            return
        if reason := self.precheck_title(job.title):
            job.excluded = reason
            return

        scores = language_scores(job.description)
        if scores:
            job.language = max(scores, key=scores.get)
        if not language_allowed(scores, cfg.get("allowed_languages", [])):
            job.excluded = f"posting in {LANGUAGES.get(job.language, job.language)}"
            return

        if job.text_missing and not title_strong:
            job.excluded = ("not checked – posting text not loaded (LinkedIn: time limit or blocked; own pages: "
                            "posting only as PDF); no relevance keyword in the title")
            return
        if job.text_missing:
            job.notes.append("posting text not loaded – please check the requirements yourself")

        short_desc = len(job.description) < 300
        if not job.strong_hits:
            if job.weak_hits and short_desc:
                job.notes.append("description missing/short – please check relevance yourself")
            elif job.weak_hits:
                job.excluded = f"only {', '.join(job.weak_hits)} – no strong keyword in the text"
                return
            else:
                job.excluded = "no relevant keywords"
                return

        if job.years_required is not None and job.years_required > cfg["max_years_experience"]:
            job.excluded = f"{job.years_required} years of experience required (\"{job.years_note}\")"
            return

        if phd_required and cfg.get("exclude_if_phd_required", True):
            job.excluded = f"PhD required (\"{job.phd_note}\")"
            return

        self.check_dates(job)
        if not job.excluded and job.score < cfg.get("min_score_filter", 0):
            job.excluded = f"score {job.score} below minimum score {cfg['min_score_filter']}"

    def check_dates(self, job: Job) -> None:
        today, max_age = self.today, self.cfg["max_age_days"]
        if job.deadline:
            if job.deadline < today:
                job.excluded = f"application deadline passed ({job.deadline:%d.%m.%Y})"
            return  # Frist noch offen -> bleibt drin, egal wie alt
        ref = job.posted or job.first_seen
        if not job.posted:
            job.notes.append("publication date unknown – using the date it was first found")
        if ref and (today - ref).days > max_age:
            job.excluded = f"older than {max_age} days ({ref:%d.%m.%Y}) and no deadline found"
