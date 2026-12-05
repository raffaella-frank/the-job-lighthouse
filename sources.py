"""Jobquellen: LinkedIn/Indeed (via jobspy), StepStone, Arbeitsagentur, eigene Seiten."""
from __future__ import annotations

import json
import os
import random
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
import xml.etree.ElementTree as ET
from datetime import date, datetime
from email.utils import parsedate_to_datetime
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup

from filters import Job, make_key

UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                    "(KHTML, like Gecko) Chrome/130.0 Safari/537.36"}


_progress = None  # wird von der Webseite gesetzt, um den Fortschritt anzuzeigen


_progress_thread = None  # der Thread, der die Suche gestartet hat (bei der Webseite: Streamlits Skript-Thread)
_linkedin = None  # die laufende LinkedIn-Hintergrundsuche (ihr Fortschritt wird mit angezeigt)


def set_progress(fn) -> None:
    global _progress, _progress_thread
    _progress, _progress_thread = fn, threading.current_thread()


def _log(msg: str) -> None:
    print(f"  {msg}", flush=True)
    # die Webseite darf nur aus dem Thread aktualisiert werden, der die Suche gestartet hat –
    # nicht aus den Hilfs-Threads, die parallel suchen
    if _progress and threading.current_thread() is _progress_thread:
        relay_linkedin(_linkedin)
        _progress(msg)


# ----------------------------------------------------------------------------
# Stellen aus der letzten Suche: nicht noch einmal öffnen (Schalter "Full check" in der Suchleiste)
# ----------------------------------------------------------------------------
_known: dict[str, dict] = {}


def set_known(jobs: dict[str, dict]) -> None:
    global _known
    _known = jobs


def reuse_known(job: Job) -> bool:
    """Steht die Stelle schon in der letzten Suche? Dann deren Ergebnis übernehmen statt sie zu öffnen:
    Treffer -> mit dem gespeicherten Text neu geprüft; Aussortierte -> bleiben aussortiert."""
    prev = _known.get(make_key(job.title, job.company))
    if not prev:
        return False
    if prev.get("excluded"):
        if prev["excluded"].startswith("not checked"):  # wurde damals gar nicht geprüft -> jetzt prüfen
            return False
        job.reused_excluded = prev["excluded"]
    job.description = prev.get("description") or job.description
    job.posted = job.posted or _to_date(prev.get("posted"))
    job.deadline = job.deadline or _to_date(prev.get("deadline"))
    job.reused = True
    return True


def _to_date(v) -> date | None:
    if v is None or (isinstance(v, float) and v != v):  # NaN
        return None
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    try:
        return datetime.fromisoformat(str(v)[:19].replace("Z", "")).date()
    except ValueError:
        return None


def _s(v) -> str:
    return "" if v is None or (isinstance(v, float) and v != v) else str(v)


# ----------------------------------------------------------------------------
# LinkedIn / Indeed über python-jobspy
# ----------------------------------------------------------------------------
GERMAN_SPEAKING = {"germany", "austria", "switzerland"}


def jobspy_tasks(cfg: dict) -> list[tuple[str, str, str, str]]:
    """Jeder Suchbegriff einzeln (kein OR) – Länder und Wunschorte; deutsche Begriffe nur in DE/AT/CH."""
    tasks = []
    for loc in cfg["locations"]:
        terms = cfg.get("search_terms", []) + (cfg.get("search_terms_de", []) if loc["indeed"] in GERMAN_SPEAKING else [])
        tasks += [(loc["name"], loc.get("indeed_location", loc["linkedin"]), loc["indeed"], t) for t in terms]
    for city in cfg.get("preferred_locations", []):
        country = city.get("indeed") or city.get("country", "germany").lower()
        terms = cfg.get("city_search_terms", []) + (cfg.get("city_search_terms_de", []) if country in GERMAN_SPEAKING else [])
        where = f"{city.get('search', city['name'])}, {city.get('country', '')}".strip(", ")
        tasks += [(city["name"], where, country, t) for t in terms]
    return tasks


def _jobspy_search(site: str, task, cfg: dict, results_wanted: int) -> list[Job]:
    """Eine Suche bei Indeed (nur die Trefferliste) oder Glassdoor (liefert die Anzeigentexte schnell mit)."""
    from jobspy import scrape_jobs

    name, location, country, query = task
    if site == "glassdoor":  # versteht nur "Berlin", nicht "Berlin, Germany"
        location = location.split(",")[0].strip()
    df = scrape_jobs(
        site_name=[site], search_term=query, location=location, country_indeed=country,
        results_wanted=results_wanted, hours_old=24 * cfg["max_age_days"],
        fetch_description=site == "glassdoor", description_format="markdown", verbose=0)
    return [Job(title=_s(r.get("title")), company=_s(r.get("company")), location=_s(r.get("location")),
                url=_s(r.get("job_url")), source=_s(r.get("site")), search_location=name,
                description=_s(r.get("description")), posted=_to_date(r.get("date_posted")), found_by=[query],
                salary=_portal_salary(r), worktime=_PORTAL_WORKTIME.get(_s(r.get("job_type")).split(",")[0], ""))
            for _, r in df.iterrows()]


_PORTAL_WORKTIME = {"fulltime": "Full time", "parttime": "Part time"}


def _portal_salary(r) -> str:
    """Gehaltsangabe, die Indeed als eigene Felder mitliefert (falls die Anzeige selbst keine nennt)."""
    lo, hi = r.get("min_amount"), r.get("max_amount")
    vals = [f"{v:,.0f}".replace(",", ".") for v in (lo, hi) if isinstance(v, (int, float)) and v == v and v > 0]
    if not vals:
        return ""
    period = {"yearly": " / year", "monthly": " / month", "hourly": " / hour", "weekly": " / week",
              "daily": " / day"}.get(_s(r.get("interval")).lower(), "")
    return f"{_s(r.get('currency')) or '€'} {'–'.join(dict.fromkeys(vals))}{period}"


# Länder, für die es Glassdoor nicht gibt (dort wird es übersprungen)
GLASSDOOR_MISSING = {"denmark", "sweden", "norway", "belgium", "finland", "poland", "czech republic", "portugal"}


def jobspy_sites(cfg: dict) -> list[str]:
    return [s for s in ("indeed", "glassdoor") if cfg["sources"].get(s)]


def jobspy_site_tasks(cfg: dict) -> list[tuple[str, tuple]]:
    """(Portal, Suche) – Glassdoor nur in Ländern, in denen es das gibt."""
    return [(site, t) for site in jobspy_sites(cfg) for t in jobspy_tasks(cfg)
            if not (site == "glassdoor" and t[2] in GLASSDOOR_MISSING)]


def fetch_jobspy(cfg: dict, stats: dict) -> list[Job]:
    """Indeed und Glassdoor: Trefferlisten holen, mehrere Suchen gleichzeitig.
    LinkedIn läuft getrennt davon im Hintergrund (start_linkedin), weil es zu schnelle Anfragen sperrt."""
    tasks = jobspy_site_tasks(cfg)
    if not tasks:
        return []

    def search(site, task):
        found = _jobspy_search(site, task, cfg, cfg["results_per_query"])
        time.sleep(cfg["pause_seconds"])
        return found

    jobs: list[Job] = []
    counts = {s: 0 for s in jobspy_sites(cfg)}
    with ThreadPoolExecutor(max_workers=cfg.get("parallel_searches", 3)) as pool:
        futures = {pool.submit(search, site, t): (site, t) for site, t in tasks}
        for fut in as_completed(futures):
            site, (name, _, _, query) = futures[fut]
            try:
                found = fut.result()
                jobs += found
                counts[site] += len(found)
            except Exception as e:  # einzelne Fehler sollen den Lauf nicht abbrechen
                stats.setdefault("errors", []).append(f"{site} {name} / {query}: {e}")
            _log(f"[{site}] {name}: {query}")
    for site, n in counts.items():
        stats[site.capitalize()] = n
    return jobs


def linkedin_tasks(cfg: dict) -> list[tuple[str, str, str, str]]:
    """Wie jobspy_tasks – mit "linkedin_boolean" aber nur EINE Suche pro Land/Stadt, in der alle Begriffe
    mit OR verknüpft sind ("remote sensing" OR "Fernerkundung" OR …)."""
    tasks = jobspy_tasks(cfg)
    if not cfg.get("linkedin_boolean"):
        return tasks
    grouped: dict[tuple, list[str]] = {}
    for name, location, country, query in tasks:
        grouped.setdefault((name, location, country), []).append(query.strip().strip('"'))
    return [(name, location, country, " OR ".join(f'"{t}"' for t in dict.fromkeys(terms)))
            for (name, location, country), terms in grouped.items()]


def linkedin_results_wanted(cfg: dict) -> int:
    return int(cfg.get("linkedin_boolean_results", 100)) if cfg.get("linkedin_boolean") else cfg["results_per_query"]


# ----------------------------------------------------------------------------
# LinkedIn: eine Suche nach der anderen, im Hintergrund – jede Seite bei Bedarf wiederholt
# ----------------------------------------------------------------------------
LINKEDIN_LIST = "https://www.linkedin.com/jobs-guest/jobs/api/seeMoreJobPostings/search"


def _linkedin_cards(html: str, name: str, query: str) -> list[Job]:
    """Die Stellen einer LinkedIn-Ergebnisseite (je ~10 Karten)."""
    jobs = []
    for card in BeautifulSoup(html, "html.parser").select("div.base-search-card"):
        link = card.select_one("a.base-card__full-link")
        title = card.select_one(".base-search-card__title")
        if not (link and link.get("href") and title):
            continue
        job_id = link["href"].split("?")[0].rstrip("/").split("-")[-1]
        company = card.select_one(".base-search-card__subtitle")
        where = card.select_one(".job-search-card__location")
        when = card.select_one("time[datetime]")
        jobs.append(Job(title=title.get_text(strip=True), company=company.get_text(strip=True) if company else "",
                        location=where.get_text(strip=True) if where else "",
                        url=f"https://www.linkedin.com/jobs/view/{job_id}", source="linkedin", search_location=name,
                        posted=_to_date(when["datetime"]) if when else None, found_by=[query]))
    return jobs


class LinkedInSearch(threading.Thread):
    """Fragt LinkedIn einzeln nacheinander ab, während die anderen Quellen parallel laufen.

    LinkedIn antwortet immer wieder zufällig mit „429 – too many requests“ (gemessen: etwa jede
    5. Anfrage), ein zweiter Versuch ein paar Sekunden später klappt aber fast immer. Deshalb wird
    jede Ergebnisseite bis zu 3x wiederholt (nach 5, 15, 45 s) statt die ganze Suche abzubrechen.
    Bleibt LinkedIn länger gesperrt oder ist das Zeitlimit erreicht, werden die restlichen
    LinkedIn-Suchen übersprungen (steht dann unter „Info & errors“)."""

    def __init__(self, cfg: dict, stats: dict):
        super().__init__(daemon=True)
        self.cfg, self.stats = cfg, stats
        self.tasks = linkedin_tasks(cfg)
        self.wanted = linkedin_results_wanted(cfg)
        self.jobs: list[Job] = []
        self.messages: list[str] = []  # Fortschritt – die Webseite zeigt ihn vom Haupt-Thread aus an
        self.lock = threading.Lock()
        self.session = requests.Session()
        self.session.headers.update({**UA, "Accept-Language": "en-US,en;q=0.9"})

    def note(self, msg: str) -> None:
        print(f"  {msg}", flush=True)
        with self.lock:
            self.messages.append(msg)

    def take_messages(self) -> list[str]:
        with self.lock:
            msgs, self.messages = self.messages, []
        return msgs

    def error(self, msg: str) -> None:
        self.stats.setdefault("errors", []).append(msg)

    def page(self, params: dict) -> str | None:
        """Eine Ergebnisseite; None = auch nach den Wiederholungen gesperrt."""
        for wait in [*self.cfg.get("linkedin_retry_seconds", [5, 15, 45]), None]:
            r = self.session.get(LINKEDIN_LIST, params=params, timeout=30)
            if r.status_code == 200:
                return r.text
            if wait is None:
                return None
            self.retries += 1
            time.sleep(wait)

    def search(self, location: str, query: str, name: str) -> tuple[list[Job], bool]:
        """Alle Seiten einer Suche. Gibt die Stellen zurück und ob LinkedIn zwischendurch gesperrt blieb."""
        cfg, found, seen = self.cfg, [], set()
        params = {"keywords": query, "location": location, "distance": 50,
                  "f_TPR": f"r{cfg['max_age_days'] * 86400}", "start": 0}
        while len(found) < self.wanted and params["start"] < 1000:
            html = self.page(params)
            if html is None:
                return found, True
            cards = [j for j in _linkedin_cards(html, name, query) if j.url not in seen]
            if not cards:
                break
            seen.update(j.url for j in cards)
            found += cards
            params["start"] += 10
            time.sleep(random.uniform(*cfg.get("linkedin_page_pause", [2, 4])))
        return found[: self.wanted], False

    def run(self) -> None:
        cfg, self.retries = self.cfg, 0
        deadline = time.time() + cfg.get("linkedin_search_minutes", 90) * 60
        blocked_in_row = 0
        try:
            for i, (name, location, _, query) in enumerate(self.tasks):
                if blocked_in_row >= 3 or time.time() > deadline:
                    skipped = len(self.tasks) - i
                    reason = "LinkedIn keeps blocking" if blocked_in_row >= 3 else "time limit reached"
                    self.error(f"linkedin: {reason} – the last {skipped} LinkedIn searches were skipped "
                               f"(all other sources were searched)")
                    for _ in range(skipped):  # Fortschrittsbalken trotzdem vollmachen
                        self.note(f"[linkedin] skipped – {reason}")
                    break
                try:
                    found, blocked = self.search(location, query, name)
                except requests.RequestException as e:
                    found, blocked = [], False
                    self.error(f"linkedin {name} / {query}: {e}")
                if blocked:
                    blocked_in_row += 1
                    self.error(f"linkedin {name} / {query}: blocked (429) – only {len(found)} postings loaded")
                    time.sleep(60)  # LinkedIn eine Minute Ruhe gönnen
                else:
                    blocked_in_row = 0
                self.jobs += found
                self.note(f"[linkedin] {name}: {query} ({len(found)})")
        finally:
            self.stats["LinkedIn"] = len(self.jobs)
            self.stats["LinkedIn retries (429)"] = self.retries


def start_linkedin(cfg: dict, stats: dict) -> LinkedInSearch | None:
    if not cfg["sources"].get("linkedin"):
        return None
    global _linkedin
    search = _linkedin = LinkedInSearch(cfg, stats)
    search.start()
    return search


def finish_linkedin(search: LinkedInSearch | None) -> list[Job]:
    """Auf die LinkedIn-Suche warten und dabei ihren Fortschritt anzeigen."""
    global _linkedin
    if search is None:
        return []
    while True:
        alive = search.is_alive()
        relay_linkedin(search)
        if not alive:
            _linkedin = None
            return search.jobs
        search.join(timeout=1)


def relay_linkedin(search: LinkedInSearch | None) -> None:
    """Fortschritt der LinkedIn-Suche an die Webseite weitergeben (nur aus dem Haupt-Thread erlaubt)."""
    if search is None:
        return
    for msg in search.take_messages():
        if _progress and threading.current_thread() is _progress_thread:
            _progress(msg)


def _linkedin_description(url: str) -> str | None:
    """Anzeigentext von LinkedIn. None = blockiert/fehlgeschlagen (nach 2 Wiederholungen)."""
    for attempt in range(3):
        r = requests.get(url, headers={**UA, "Accept-Language": "en-US,en;q=0.9"}, timeout=30)
        if r.status_code == 429:          # zu viele Anfragen -> kurz warten und nochmal
            time.sleep(6 * (attempt + 1))
            continue
        box = BeautifulSoup(r.text, "html.parser").select_one("div.show-more-less-html__markup") \
            or BeautifulSoup(r.text, "html.parser").select_one("div.description__text")
        return box.get_text("\n", strip=True) if box else None
    return None


def fill_linkedin_descriptions(jobs: list[Job], jf, cfg: dict, stats: dict) -> None:
    """LinkedIn-Anzeigentexte nachladen – in sinnvoller Reihenfolge und mit Zeitlimit.

    LinkedIn verträgt nur ~1 Abruf pro Sekunde. Deshalb zuerst die vielversprechendsten Anzeigen:
    Fernerkundungs-Wort im Titel > schwaches Wort (GIS …) im Titel > Wunschort >
    über mehrere bzw. spezifische Suchbegriffe gefunden. Was im Zeitlimit nicht mehr drankommt,
    wird als „nicht geprüft“ markiert (nicht stillschweigend aussortiert)."""
    todo = [j for j in jobs if "linkedin" in j.source and len(j.description) < 300 and not jf.precheck_title(j.title)
            and not reuse_known(j)]
    if not todo:
        return

    def priority(j: Job):
        specific = sum(bool(jf.strong.hits(q)) for q in j.found_by)  # z.B. "remote sensing" statt "GIS"
        return (not jf.strong.hits(j.title), not jf.weak.hits(j.title), not jf.match_preferred(j),
                -specific, -len(j.found_by))

    todo.sort(key=priority)
    budget = cfg.get("linkedin_text_minutes", 12) * 60
    deadline = time.time() + budget
    _log(f"[linkedin-texts] loading up to {len(todo)} posting texts (max. {budget // 60:.0f} min) …")

    def load(job: Job) -> str:
        if time.time() > deadline:
            job.text_missing = True
            return "zeit"
        text = _linkedin_description(job.url)
        time.sleep(1.0)
        if text is None:
            job.text_missing = True
            return "fehler"
        job.description = text
        return "ok"

    counts = {"ok": 0, "zeit": 0, "fehler": 0}
    steps = 20  # für den Fortschrittsbalken: 20 Zwischenschritte
    with ThreadPoolExecutor(max_workers=2) as pool:
        for i, res in enumerate(pool.map(load, todo), 1):
            counts[res] += 1
            if i * steps // len(todo) > (i - 1) * steps // len(todo):
                _log(f"[linkedin-texts] {i}/{len(todo)} checked ({counts['ok']} loaded)")
    stats["LinkedIn texts"] = (f"{counts['ok']} loaded, {counts['zeit']} skipped (time limit), "
                               f"{counts['fehler']} blocked/failed")


# ----------------------------------------------------------------------------
# Bundesagentur für Arbeit (offizielle, kostenlose API)
# ----------------------------------------------------------------------------
BA_API = "https://rest.arbeitsagentur.de/jobboerse/jobsuche-service/pc/v6/jobs"
BA_DETAIL = "https://www.arbeitsagentur.de/jobsuche/jobdetail/"


def _ba_description(refnr: str) -> str:
    """Beschreibung steht als JSON im HTML der Detailseite."""
    r = requests.get(BA_DETAIL + refnr, headers=UA, timeout=30)
    m = re.search(r'"stellenangebotsBeschreibung"\s*:\s*"((?:[^"\\]|\\.)*)"', r.text)
    return json.loads(f'"{m.group(1)}"') if m else ""


def fetch_arbeitsagentur(cfg: dict, stats: dict, precheck) -> list[Job]:
    if not cfg["sources"].get("arbeitsagentur"):
        return []
    seen: dict[str, dict] = {}
    for term in cfg["arbeitsagentur_terms"]:
        _log(f"[arbeitsagentur] {term}")
        for page in range(1, 4):
            try:
                r = requests.get(BA_API, headers={"X-API-Key": "jobboerse-jobsuche", **UA}, timeout=30, params={
                    "was": term, "angebotsart": 1, "veroeffentlichtseit": 2 * cfg["max_age_days"],
                    "size": 100, "page": page})
                r.raise_for_status()
                items = r.json().get("ergebnisliste", [])
            except Exception as e:
                stats.setdefault("errors", []).append(f"arbeitsagentur {term}: {e}")
                break
            for it in items:
                seen.setdefault(it["referenznummer"], it)
            if len(items) < 100:
                break
    jobs = []
    _log(f"[arbeitsagentur] loading {len(seen)} job descriptions …")
    for refnr, it in seen.items():
        loc = (it.get("stellenlokationen") or [{}])[0].get("adresse", {})
        job = Job(
            title=it.get("stellenangebotsTitel", ""), company=it.get("firma", ""),
            location=", ".join(x for x in (loc.get("ort"), loc.get("region", "").title()) if x),
            url=BA_DETAIL + refnr, source="arbeitsagentur", search_location="Deutschland",
            posted=_to_date((it.get("veroeffentlichungszeitraum") or {}).get("von")),
        )
        if not precheck(job.title) and not reuse_known(job):  # Text nur laden, wenn nötig
            try:
                job.description = _ba_description(refnr)
                time.sleep(0.5)
            except Exception as e:
                stats.setdefault("errors", []).append(f"arbeitsagentur detail {refnr}: {e}")
        jobs.append(job)
    stats["Arbeitsagentur"] = len(jobs)
    return jobs


# ----------------------------------------------------------------------------
# StepStone (Hauptquelle, technisch eine Listenseite wie die eigenen Seiten)
# ----------------------------------------------------------------------------
STEPSTONE_PAGE = {"name": "StepStone", "type": "html", "url": "https://www.stepstone.de/jobs/{q}",
                  "link_pattern": r"/stellenangebote--.+--\d+-inline\.html", "location": "Deutschland"}


def fetch_stepstone(cfg: dict, stats: dict, precheck) -> list[Job]:
    terms = cfg.get("stepstone_terms") or []
    if not (cfg["sources"].get("stepstone") and terms):
        return []
    # StepStone-Adressen brauchen Kleinbuchstaben und Bindestriche: "Remote Sensing" -> "remote-sensing"
    page = {**STEPSTONE_PAGE, "queries": [re.sub(r"\s+", "-", t.strip().lower()) for t in terms],
            "max_links": cfg.get("stepstone_max_links", 60)}
    jobs = _process_page(page, stats, precheck)
    for j in jobs:
        j.source = "stepstone"
    stats["StepStone"] = len(jobs)
    _log(f"[stepstone] {len(jobs)} postings loaded")
    return jobs


# ----------------------------------------------------------------------------
# Eigene Seiten – Typen:
#   html      (Standard) Liste mit Links -> jede Anzeige öffnen
#   rss       RSS/Atom-Feed (wird auch automatisch erkannt)
#   workday   Karriereseiten auf myworkdayjobs.com
#   bamboohr  Karriereseiten auf bamboohr.com
#   sections  alle Anzeigen stehen auf einer Seite, getrennt durch Überschriften
# In der URL kann {q} stehen -> wird für jeden Eintrag in "queries" ersetzt.
# ----------------------------------------------------------------------------
JOBLIKE = re.compile(r"m/w/d|w/m/d|f/m/d|m/f/d|f/m/x|d/m/w|\(all genders?\)|stelle|position|mitarbeiter|scientist|"
                     r"researcher|analyst|specialist|spezialist|wissenschaftl|doktorand|phd|developer|"
                     r"entwickler|expert|officer|consultant|berater|manager|vacanc", re.I)


def _html_to_text(html: str) -> str:
    return re.sub(r"\n{3,}", "\n\n", BeautifulSoup(html or "", "html.parser").get_text("\n", strip=True))


def _jsonld_jobposting(soup: BeautifulSoup) -> dict:
    """schema.org/JobPosting – viele Karriereseiten liefern Titel, Datum und Frist so maschinenlesbar mit."""
    for tag in soup.find_all("script", type="application/ld+json"):
        try:
            data = json.loads(tag.string or "")
        except (json.JSONDecodeError, TypeError):
            continue
        stack = data if isinstance(data, list) else [data]
        while stack:
            d = stack.pop()
            if isinstance(d, dict):
                if d.get("@type") == "JobPosting":
                    return d
                stack.extend(v for v in d.values() if isinstance(v, (dict, list)))  # z.B. @graph, mainEntity
            elif isinstance(d, list):
                stack.extend(d)
    return {}


def _fetch_detail(job: Job, title_from_h1: bool = False, content_selector: str | None = None) -> None:
    """content_selector: CSS-Selektor für den eigentlichen Anzeigentext, wenn die Seite drumherum viel
    themenbezogenes Menü hat (sonst gäbe es Fehltreffer, z.B. bei space-careers.com)."""
    r = requests.get(job.url, headers=UA, timeout=30)
    soup = BeautifulSoup(r.text, "html.parser")
    ld = _jsonld_jobposting(soup)
    if title_from_h1 and (h1 := soup.find("h1")) and len(h1.get_text(strip=True)) > 5:
        job.title = " ".join(h1.get_text(" ", strip=True).split())  # Linktext der Liste taugt nicht als Titel
    meta = soup.find("meta", attrs={"name": "description"}) or soup.find("meta", attrs={"property": "og:description"})
    meta_text = (meta.get("content") or "").strip() if meta else ""
    for tag in soup(["script", "style", "nav", "header", "footer", "noscript", "form"]):
        tag.decompose()
    clean = lambda el: re.sub(r"\n{3,}", "\n\n", el.get_text("\n", strip=True)) if el else ""
    page_text = clean(soup.select_one(content_selector) if content_selector else None) \
        or clean(soup.find("main") or soup.find("article"))
    if len(page_text) < 400:  # Seiten ohne <main>/<article> (z.B. ESA, GAF, space-careers)
        page_text = clean(soup.body or soup)
    ld_text = _html_to_text(ld.get("description", ""))
    # Reihenfolge: strukturierte Daten > Seitentext > Meta-Beschreibung (z.B. EUMETSAT/onlyfy)
    job.description = max([ld_text if len(ld_text) > 300 else "", page_text, meta_text if len(meta_text) > 300 else ""],
                          key=lambda t: (len(t) > 300, t is ld_text, len(t)))
    if ld:
        job.title = ld.get("title") or job.title
        org = ld.get("hiringOrganization")
        if isinstance(org, dict) and org.get("name"):
            job.company = org["name"]
        job.posted = job.posted or _to_date(ld.get("datePosted"))
        if valid := _to_date(ld.get("validThrough")):
            job.notes.append(f"posting valid until {valid:%d.%m.%Y}")
            job.deadline = job.deadline or valid
        locs = ld.get("jobLocation")
        locs = locs if isinstance(locs, list) else [locs]
        cities = [l.get("address", {}).get("addressLocality") for l in locs if isinstance(l, dict)
                  and isinstance(l.get("address"), dict)]
        if any(cities):
            job.location = ", ".join(dict.fromkeys(c for c in cities if c))


def _title_from_url(url: str) -> str:
    slug = url.rstrip("/").split("/")[-1].split("?")[0]
    return re.sub(r"[-_]+", " ", slug).strip()


def _html_entries(page: dict, url: str, html: str) -> list[dict]:
    soup = BeautifulSoup(html, "html.parser")
    if base := soup.find("base", href=True):
        url = urljoin(url, base["href"])
    pattern = re.compile(page["link_pattern"]) if page.get("link_pattern") else None
    # row_selector: der Titel steht nicht im Link, sondern in der Zeile drumherum (z.B. Statistik Austria:
    # "958 | Mitarbeiter:in im Controlling | Stellenbeschreibung | Bewerben")
    rows = {id(r) for r in soup.select(page["row_selector"])} if page.get("row_selector") else None
    titles: dict[str, str] = {}
    for a in soup.find_all("a", href=True):
        link = urljoin(url, a["href"]).split("#")[0]
        text = " ".join(a.get_text(" ", strip=True).split())[:200]
        if rows is not None and (row := next((r for r in a.parents if id(r) in rows), None)):
            text = row.get_text(" ", strip=True)
            for other in row.find_all("a"):
                text = text.replace(other.get_text(" ", strip=True), " ")
            text = re.sub(r"^\d+\s+", "", " ".join(text.split()))[:200]  # führende Referenznummer weg
        if pattern:
            if not pattern.search(link):
                continue
        elif not (8 <= len(text) <= 200 and JOBLIKE.search(text)):
            continue
        if len(text) > len(titles.get(link, "")):
            titles[link] = text
        else:
            titles.setdefault(link, text)
    # id_regex + link_template: die Liste wird erst im Browser gebaut, die Stellen-Nummern stehen aber in den
    # eingebetteten Daten (z.B. TU Wien: "Id": 272941 -> https://jobs.tuwien.ac.at/Job/272941)
    if page.get("id_regex") and page.get("link_template"):
        for job_id in dict.fromkeys(re.findall(page["id_regex"], html)):
            titles.setdefault(page["link_template"].format(id=job_id), "")
    urls = set(titles)
    entries = [{"title": t if len(t) >= 8 else _title_from_url(l), "url": l, "posted": None, "description": ""}
               for l, t in titles.items()]
    if pattern and not entries:  # Links stecken nur im Skript/Attribut -> direkt im HTML suchen
        for m in re.finditer(r'(?:https?://[^"\'\s<>\\]+)?/[^"\'\s<>\\]+', html):
            try:
                link = urljoin(url, m.group(0).replace("&amp;", "&"))
            except ValueError:  # z.B. "Invalid IPv6 URL" bei Skript-Schnipseln – einfach überspringen
                continue
            if pattern.search(link) and link not in urls:
                urls.add(link)
                entries.append({"title": _title_from_url(link), "url": link, "posted": None, "description": ""})
    return entries


def _section_entries(page: dict, url: str, html: str) -> list[dict]:
    soup = BeautifulSoup(html, "html.parser")
    keep = re.compile(page.get("section_pattern", "Bewerbung|Stelle|Aufgaben|apply|position"), re.I)
    entries = []
    for i, h in enumerate(soup.find_all(page.get("section_tag", "h3"))):
        parts = []
        for sib in h.find_next_siblings():
            if sib.name == h.name:
                break
            parts.append(sib.get_text("\n", strip=True))
        text = "\n".join(parts)
        if keep.search(text):
            entries.append({"title": h.get_text(" ", strip=True), "url": f"{url}#stelle-{i}",
                            "posted": None, "description": text})
    return entries


def _workday_entries(page: dict) -> list[dict]:
    m = re.match(r"(https://([^.]+)\.[^/]+)/(?:[a-z]{2}-[A-Z]{2}/)?([^/?]+)", page["url"])
    base, tenant, site = m.groups()
    api = f"{base}/wday/cxs/{tenant}/{site}"
    entries, offset = [], 0
    while True:
        r = requests.post(f"{api}/jobs", json={"appliedFacets": {}, "limit": 20, "offset": offset,
                                               "searchText": page.get("search", "")},
                          headers={**UA, "Accept": "application/json"}, timeout=30)
        r.raise_for_status()
        data = r.json()
        for p in data.get("jobPostings", []):
            entries.append({"title": p["title"], "url": f"{page['url'].rstrip('/')}{p['externalPath']}",
                            "api": f"{api}{p['externalPath']}", "posted": None, "description": "",
                            "location": p.get("locationsText", "")})
        offset += 20
        if offset >= data.get("total", 0) or offset >= 200:
            return entries


def _workday_detail(job: Job, api_url: str) -> None:
    info = requests.get(api_url, headers={**UA, "Accept": "application/json"}, timeout=30).json().get("jobPostingInfo", {})
    job.description = _html_to_text(info.get("jobDescription", ""))
    job.posted = _to_date(info.get("startDate"))
    job.location = info.get("location") or job.location


def _bamboo_entries(page: dict) -> list[dict]:
    base = re.match(r"https://[^/]+", page["url"]).group(0)
    data = requests.get(f"{base}/careers/list", headers={**UA, "Accept": "application/json"}, timeout=30).json()
    entries = []
    for p in data.get("result", []):
        loc = p.get("location") or {}
        detail = requests.get(f"{base}/careers/{p['id']}/detail", headers={**UA, "Accept": "application/json"},
                              timeout=30).json().get("result", {}).get("jobOpening", {})
        entries.append({"title": p.get("jobOpeningName", ""), "url": f"{base}/careers/{p['id']}",
                        "posted": _to_date(detail.get("datePosted")),
                        "description": _html_to_text(detail.get("description", "")),
                        "location": ", ".join(x for x in (loc.get("city"), (loc.get("addressCountry") or "")) if x)})
    return entries


def _greenhouse_entries(page: dict) -> list[dict]:
    """Greenhouse-Stellenbörse, z.B. Planet (board: planetlabs). department_ids filtert inkl. Unterabteilungen."""
    import html as htmllib
    api = f"https://boards-api.greenhouse.io/v1/boards/{page['board']}"
    wanted = set()
    for dep in page.get("department_ids") or []:
        d = requests.get(f"{api}/departments/{dep}", headers=UA, timeout=30).json()
        wanted |= {int(dep), *d.get("child_ids", [])}
    jobs = requests.get(f"{api}/jobs?content=true", headers=UA, timeout=60).json().get("jobs", [])
    entries = []
    for j in jobs:
        if wanted and not wanted & {d["id"] for d in j.get("departments", [])}:
            continue
        entries.append({"title": j["title"], "url": j["absolute_url"], "location": (j.get("location") or {}).get("name", ""),
                        "posted": _to_date(j.get("first_published") or j.get("updated_at")),
                        "description": _html_to_text(htmllib.unescape(j.get("content", "")))})
    return entries


def _recruitee_entries(page: dict) -> list[dict]:
    """Recruitee-Stellenbörse, z.B. VITO (url: https://jobs.vito.be)."""
    data = requests.get(page["url"].rstrip("/") + "/api/offers/", headers=UA, timeout=30).json()
    return [{"title": o["title"], "url": o["careers_url"], "location": o.get("location", ""),
             "posted": _to_date(o.get("published_at")),
             "description": _html_to_text((o.get("description") or "") + (o.get("requirements") or ""))}
            for o in data.get("offers", [])]


def _prospective_entries(page: dict) -> list[dict]:
    """Schweizer Bundesverwaltung (jobs.admin.ch, u.a. BAFU, swisstopo, Agroscope) – Suche je Begriff."""
    entries = {}
    for q in page.get("queries") or [""]:
        params = {"lang": "de", "offset": 0, "limit": 100, "q": q}
        if page.get("filter"):
            params["f"] = page["filter"]
        data = requests.get(f"https://ohws.prospective.ch/public/v1/medium/{page.get('medium', '1000624')}/jobs",
                            params=params, headers={**UA, "Accept": "application/json"}, timeout=30).json()
        for j in data.get("jobs", []):
            attrs = j.get("attributes") or {}
            unit = next((v[0] for k, v in attrs.items() if k.startswith("verwaltungseinheit_") and v), "")
            entries[j["id"]] = {"title": j["title"], "url": j["links"]["directlink"], "posted": _to_date(j.get("start_date")),
                                "deadline": _to_date(j.get("end_date")), "description": "", "company": unit,
                                "location": ", ".join(attrs.get("arbeitsort", []))}
    return list(entries.values())


def _odata_date(v) -> date | None:
    m = re.search(r"/Date\((\d+)\)/", v or "")
    return datetime.utcfromtimestamp(int(m.group(1)) / 1000).date() if m else None


def _jobboerse_at_entries(page: dict) -> list[dict]:
    """Österreichische Bundesverwaltung (jobboerse.gv.at). Volltextsuche je Begriff (nur ganze Wörter)."""
    base, entries = "https://bund.jobboerse.gv.at", {}
    for q in page.get("queries") or []:
        r = requests.get(f"{base}/sap/opu/odata/sap/ZGW_EREC_JOBSUCHE_SRV/Jobs",
                         params={"$format": "json", "$filter": f"Volltext eq '{q}'"},
                         headers={**UA, "Accept": "application/json"}, timeout=30)
        for j in r.json()["d"]["results"]:
            text = "\n\n".join(_html_to_text(j.get(k) or "") for k in ("Preamble", "Tasks", "Requirements", "Payment"))
            entries[j["PinstGuid"]] = {"title": j["PostingHeader"].strip(), "url": base + (j.get("Pdflink") or j["UrlWizzard"]),
                                       "posted": _odata_date(j.get("PublishedBegda")), "deadline": _odata_date(j.get("EndDate")),
                                       "description": text, "company": j.get("RessortTxt", ""),
                                       "location": j.get("Zzdienstort") or j.get("RegioTxt", "")}
    return list(entries.values())


def _bite_entries(page: dict) -> list[dict]:
    """b-ite Stellenbörse (z.B. LUBW). Braucht den öffentlichen 'key' der Seite."""
    data = requests.post("https://jobs.b-ite.com/api/v1/postings/search",
                         json={"key": page["key"], "channel": 0, "locale": "de", "page": {"num": 100}},
                         headers={**UA, "Accept": "application/json"}, timeout=30).json()
    return [{"title": j["title"], "url": j["url"], "posted": _to_date(j.get("activatedOn") or j.get("createdOn")),
             "deadline": _to_date(j.get("endsOn")), "description": ""} for j in data.get("jobPostings", [])]


JSON = {**UA, "Accept": "application/json"}


def _german_date(v) -> date | None:
    try:
        d = datetime.strptime(str(v or "")[:10], "%d.%m.%Y").date()
        return d if d.year > 1900 else None
    except ValueError:
        return None


def _karriere_nrw_entries(page: dict) -> list[dict]:
    """Stellenportal des Landes NRW (karriere.nrw: Bezirksregierungen, Landesämter, Hochschulen …)."""
    api, entries = "https://api.karriere.nrw/v1.0", {}
    for q in page.get("queries") or []:
        data = requests.get(f"{api}/search/", params={"query": q}, headers=JSON, timeout=30).json()
        for it in data.get("items", []):
            entries.setdefault(it["uuid"], {
                "title": it["title"], "url": f"https://karriere.nrw/stellenausschreibung/{it['uuid']}",
                "posted": _to_date(it.get("published")), "deadline": _to_date(it.get("deadline")), "description": "",
                "company": it.get("authority", ""), "location": it.get("location", ""),
                "api": f"{api}/combined-jobs/{it['uuid']}/"})
    return list(entries.values())


def _niedersachsen_entries(page: dict) -> list[dict]:
    """Stellenbörse des Landes Niedersachsen (karriere.niedersachsen.de) – liefert den Text gleich mit."""
    entries = {}
    for q in page.get("queries") or []:
        data = requests.get("https://webservice.jobboerse.niedersachsen.de/data/SearchStellen",
                            params={"suchwort": q}, headers=JSON, timeout=30).json()
        for j in data or []:
            text = _html_to_text(j.get("Beschreibung"))
            title = next((t.strip() for t in (j.get("Kurzbezeichnung"), j.get("Berufname"))
                          if t and t.strip() not in ("", "0")), text.split("\n")[0][:150])  # sonst: erste Textzeile
            entries.setdefault(j["StelleId"], {
                "title": title, "posted": None,
                "url": j.get("OnlineBewerbungsLink") or "https://karriere.niedersachsen.de/stellenausschreibungen",
                "deadline": _german_date(j.get("BewerbungBis")), "description": text,
                "company": j.get("DienststelleBezeichnung", ""),
                "location": j.get("DienststelleOrt") or j.get("Landkreis", "")})
    return list(entries.values())


HESSEN = "https://stellensuche.hessen.de/sap/opu/odata/sap/zer_cand_unreg_srv/PostingAbstractSet"


def _hessen_entries(page: dict) -> list[dict]:
    """Stellensuche des Landes Hessen (stellensuche.hessen.de)."""
    entries = {}
    for q in page.get("queries") or []:
        data = requests.get(HESSEN, params={"$format": "json", "$filter": f"Search eq '{q}'"},
                            headers=JSON, timeout=30).json()
        for j in data["d"]["results"]:
            dep = j.get("Department") or {}
            entries.setdefault(j["Guid"], {
                "title": j["Header"].strip(), "posted": _odata_date(j.get("DatePostingBegin")),
                "url": f"https://stellensuche.hessen.de/unreg/index.html#/Stellendetail/{j['Guid']}",
                "deadline": _odata_date(j.get("DateApplicationEnd")), "description": "",
                "company": dep.get("Name", ""), "location": dep.get("City") or j.get("RegionHTxt", ""),
                "api": f"{HESSEN}('{j['Guid']}')/ToDetail"})
    return list(entries.values())


def _api_detail(job: Job, kind: str, api_url: str) -> None:
    """Anzeigentext von den Portalen, die nur Daten (JSON) liefern."""
    d = requests.get(api_url, params={"$format": "json"} if kind == "hessen" else None, headers=JSON, timeout=30).json()
    if kind == "karriere_nrw":
        job.description = _html_to_text(d.get("stellenbeschreibung"))
    else:
        d = d["d"]
        job.description = "\n\n".join(_html_to_text(d.get(k)) for k in
                                       ("DescTask", "DescRequirement", "DescProject", "DescDepartment", "DescCompany")
                                       if d.get(k))


def _metajob_entries(page: dict) -> list[dict]:
    """metajob.at (österreichische Job-Suchmaschine): die Treffer stehen als Daten in der Seite
    ({"a": Nummer, "c": Titel, "g": Textauszug, "i": Orte, "u": Firma}); der Link leitet zur Originalanzeige weiter."""
    entries, decoder = {}, json.JSONDecoder()
    for q in page.get("queries") or [""]:
        html = requests.get(f"https://www.metajob.at/{requests.utils.quote(q)}", headers=UA, timeout=30).text
        for m in re.finditer(r'\{"a":"[0-9a-z]{10,}"', html):
            try:
                item = decoder.raw_decode(html, m.start())[0]
            except ValueError:
                continue
            if "c" not in item:
                continue
            entries.setdefault(item["a"], {
                "title": BeautifulSoup(item["c"], "html.parser").get_text(" ", strip=True),
                "url": f"https://www.metajob.at/dres/jc?p={item['a']}", "posted": None, "description": "",
                "teaser": item.get("g", ""), "company": item.get("u", ""), "location": ", ".join(item.get("i") or [])})
    return list(entries.values())


def _process_page(page: dict, stats: dict, precheck) -> list[Job]:
    kind = page.get("type", "html")
    entries: list[dict] = []
    try:
        if kind == "workday":
            entries = _workday_entries(page)
        elif kind == "bamboohr":
            entries = _bamboo_entries(page)
        elif kind == "greenhouse":
            entries = _greenhouse_entries(page)
        elif kind == "recruitee":
            entries = _recruitee_entries(page)
        elif kind == "jobs_admin_ch":
            entries = _prospective_entries(page)
        elif kind == "jobboerse_at":
            entries = _jobboerse_at_entries(page)
        elif kind == "bite":
            entries = _bite_entries(page)
        elif kind == "karriere_nrw":
            entries = _karriere_nrw_entries(page)
        elif kind == "niedersachsen":
            entries = _niedersachsen_entries(page)
        elif kind == "hessen":
            entries = _hessen_entries(page)
        elif kind == "metajob":
            entries = _metajob_entries(page)
        else:
            for q in page.get("queries") or [""]:
                url = page["url"].replace("{q}", requests.utils.quote(q))
                r = requests.get(url, headers=UA, timeout=30)
                r.raise_for_status()
                if kind == "rss" or r.text.lstrip().startswith("<?xml") or "<rss" in r.text[:500]:
                    entries += _parse_feed(r.text)
                elif kind == "sections":
                    entries += _section_entries(page, url, r.text)
                else:
                    entries += _html_entries(page, url, r.text)
    except Exception as e:
        stats.setdefault("errors", []).append(f"page {page['name']}: {e}")
        return []

    jobs, seen_urls = [], set()
    for e in entries:
        if e["url"] in seen_urls or len(seen_urls) >= page.get("max_links", 40):
            continue
        seen_urls.add(e["url"])
        job = Job(title=e["title"], company=e.get("company") or page["name"],
                  location=e.get("location") or page.get("location", ""),
                  url=e["url"], source=f"page: {page['name']}", search_location=page.get("location", ""),
                  description=e["description"], posted=e["posted"], deadline=e.get("deadline"))
        # "fetch_detail": false = Anzeige nicht öffnen (z.B. wenn sie nur als PDF oder Formular existiert)
        if not page.get("fetch_detail", True):
            job.text_missing = len(job.description) < 300  # nur der Titel wird geprüft
        # title_from_h1: der richtige Titel steht erst auf der Anzeigenseite -> immer öffnen, danach prüfen
        elif (page.get("title_from_h1") or not precheck(job.title)) and len(job.description) < 300 \
                and not reuse_known(job):
            try:
                if kind == "workday":
                    _workday_detail(job, e["api"])
                elif kind in ("karriere_nrw", "hessen"):
                    _api_detail(job, kind, e["api"])
                else:
                    _fetch_detail(job, title_from_h1=page.get("title_from_h1", False),
                                  content_selector=page.get("content_selector"))
                    if kind == "metajob":  # Titel aus metajob behalten; ganze fremde Ergebnisseite statt Anzeige
                        job.title = e["title"]  # -> lieber metajobs kurzen Textauszug nehmen
                        if len(job.description) > 15000:
                            job.description = e.get("teaser", "")
                time.sleep(0.5)
            except Exception as ex:
                stats.setdefault("errors", []).append(f"page {page['name']} – {job.url}: {ex}")
        jobs.append(job)
    return jobs


def fetch_custom_pages(cfg: dict, stats: dict, precheck) -> list[Job]:
    """Alle eigenen Seiten gleichzeitig (verschiedene Server, also kein Sperr-Risiko)."""
    pages = cfg.get("custom_pages") or []
    if not (cfg["sources"].get("custom_pages") and pages):
        return []
    jobs = []
    with ThreadPoolExecutor(max_workers=6) as pool:
        futures = {pool.submit(_process_page, p, stats, precheck): p for p in pages}
        for fut in as_completed(futures):
            jobs += fut.result()
            _log(f"[page] {futures[fut]['name']}")
    stats["own pages"] = len(jobs)
    return jobs

def _parse_feed(xml_text: str) -> list[dict]:
    root = ET.fromstring(xml_text)
    out = []
    for item in root.iter():
        if item.tag.split("}")[-1] not in ("item", "entry"):
            continue
        get = lambda name: next((c for c in item if c.tag.split("}")[-1] == name), None)
        link_el = get("link")
        link = (link_el.text or link_el.get("href", "")) if link_el is not None else ""
        pub = get("pubDate") or get("published") or get("updated")
        posted = None
        if pub is not None and pub.text:
            try:
                posted = parsedate_to_datetime(pub.text).date()
            except (TypeError, ValueError):
                posted = _to_date(pub.text)
        desc = get("description") or get("summary") or get("content")
        title = get("title")
        out.append({"title": (title.text or "") if title is not None else "", "url": link.strip(),
                    "posted": posted, "description": _html_to_text(desc.text) if desc is not None else ""})
    return out
