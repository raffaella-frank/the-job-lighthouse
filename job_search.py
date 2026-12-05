"""Job Radar – search logic, plus a command-line entry point without the web page.

Web page:        start.bat   (see app.py)
Command line:
    python job_search.py            # full run (results appear on the web page)
    python job_search.py --quick    # short test run (1 country, 1 search term)
    python job_search.py --only arbeitsagentur,linkedin
"""
from __future__ import annotations

import argparse
import copy
import json
import os
from dataclasses import asdict
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Callable

import yaml

import sources
from filters import Job, JobFilter, make_key
from sources import fetch_arbeitsagentur, fetch_custom_pages, fetch_jobspy, fetch_stepstone

HERE = Path(__file__).resolve().parent
CONFIG_PATH = HERE / "config.yaml"


# ----------------------------------------------------------------------------
# Konfiguration
# ----------------------------------------------------------------------------
def config_exists() -> bool:
    """False beim allerersten Start – dann zeigt die Webseite den Einrichtungs-Fragebogen."""
    return CONFIG_PATH.exists()


def load_config() -> dict:
    return yaml.safe_load(CONFIG_PATH.read_text(encoding="utf-8"))


def save_config(cfg: dict) -> None:
    CONFIG_PATH.write_text(yaml.safe_dump(cfg, allow_unicode=True, sort_keys=False, width=200), encoding="utf-8")


def prepare_config(cfg: dict, quick=False, only: str | None = None) -> dict:
    """Arbeitskopie: deaktivierte Länder/Orte/Seiten raus, Testmodus anwenden."""
    cfg = copy.deepcopy(cfg)
    active = lambda items: [x for x in items or [] if x.get("enabled", True)]
    cfg["locations"] = active(cfg.get("locations"))
    cfg["preferred_locations"] = active(cfg.get("preferred_locations"))
    cfg["custom_pages"] = active(cfg.get("custom_pages"))
    if cfg.get("same_terms_everywhere"):
        apply_global_terms(cfg)
    if only:
        wanted = {s.strip() for s in only.split(",")}
        cfg["sources"] = {k: (k in wanted) for k in cfg["sources"]}
    if quick:
        cfg["locations"] = cfg["locations"][:1]
        cfg["search_terms"] = cfg.get("search_terms", [])[:1]
        cfg["search_terms_de"] = cfg.get("search_terms_de", [])[:1]
        cfg["city_search_terms"] = cfg.get("city_search_terms", [])[:1]
        cfg["city_search_terms_de"] = []
        cfg["preferred_locations"] = cfg["preferred_locations"][:1]
        cfg["stepstone_terms"] = cfg.get("stepstone_terms", [])[:1]
        cfg["arbeitsagentur_terms"] = cfg.get("arbeitsagentur_terms", [])[:2]
        cfg["custom_pages"] = cfg["custom_pages"][:2]
        cfg["results_per_query"] = 10
    return cfg


def apply_global_terms(cfg: dict) -> None:
    """„Gleiche Suchbegriffe überall“: die gemeinsamen Begriffe ersetzen die einzelnen Listen.
    Die einzelnen Listen bleiben in der config.yaml gespeichert – beim Zurückschalten sind sie wieder da.
    Deutsche Begriffe kommen nur in Deutschland, Österreich, der Schweiz und bei deutschen Portalen dazu.
    Eigene Seiten nutzen die gemeinsamen Begriffe nur, wenn bei ihnen „global terms“ angehakt ist
    (manche Seiten brauchen als Suchbegriff etwas anderes, z.B. Seitenzahlen)."""
    en, de = list(cfg.get("global_terms", [])), list(cfg.get("global_terms_de", []))
    plain = lambda terms: list(dict.fromkeys(t.replace('"', "").strip() for t in terms))  # "…" nur für LinkedIn/Indeed
    cfg["search_terms"], cfg["search_terms_de"] = en, de
    cfg["city_search_terms"], cfg["city_search_terms_de"] = en, de
    cfg["stepstone_terms"] = cfg["arbeitsagentur_terms"] = plain(de + en)
    for page in cfg["custom_pages"]:
        if page.get("use_global_terms"):
            page["queries"] = plain(en + de)


def count_steps(cfg: dict) -> int:
    """Ungefähre Zahl der Suchschritte – für den Fortschrittsbalken."""
    src = cfg["sources"]
    n = 0
    n += len(sources.jobspy_site_tasks(cfg)) + (len(sources.linkedin_tasks(cfg)) if src.get("linkedin") else 0)
    if src.get("linkedin"):
        n += 1  # "waiting for the remaining LinkedIn searches"
    if src.get("arbeitsagentur"):
        n += len(cfg.get("arbeitsagentur_terms", [])) + 1
    if src.get("stepstone") and cfg.get("stepstone_terms"):
        n += 1
    if src.get("custom_pages"):
        n += len(cfg["custom_pages"])
    if src.get("linkedin"):
        n += 21  # LinkedIn-Texte (20 Zwischenschritte)
    return n + 2  # Filtern


def estimate_minutes(cfg: dict) -> int:
    """Geschätzte Dauer eines vollen Laufs. LinkedIn-Suchen laufen einzeln, parallel zu allen anderen
    Quellen; ~25 neue Anzeigen pro Suche, LinkedIn-Texte ~1 pro Sekunde, gedeckelt durch das Zeitlimit."""
    c = prepare_config(cfg)
    src, sec, linkedin_sec = c["sources"], 60.0, 0.0
    n, per = len(sources.jobspy_tasks(c)), c["results_per_query"]
    portal_tasks = len(sources.jobspy_site_tasks(c))  # Indeed + Glassdoor: gemessen ~2 s pro Suche + Pause, 3 gleichzeitig
    sec += portal_tasks * (2 + c["pause_seconds"]) / c.get("parallel_searches", 3)
    if src.get("linkedin"):
        # einzeln: 10 Anzeigen pro Seite, gemessen ~5 s pro Seite (Pause, Abruf, ab und zu Wiederholung)
        li_n, li_per = len(sources.linkedin_tasks(c)), sources.linkedin_results_wanted(c)
        linkedin_sec = min(li_n * 5.2 * -(-li_per // 10) * 0.85, c.get("linkedin_search_minutes", 90) * 60)
    if src.get("arbeitsagentur"):
        sec += 180
    if src.get("stepstone") and c.get("stepstone_terms"):
        sec += 20 + min(len(c["stepstone_terms"]) * 25, c.get("stepstone_max_links", 60)) * 1.5
    if src.get("custom_pages") and c["custom_pages"]:
        sec += 30 + 4 * len(c["custom_pages"])
    sec = max(sec, 60 + linkedin_sec)  # LinkedIn läuft parallel zu allem anderen
    if src.get("linkedin"):  # danach die LinkedIn-Anzeigentexte – bei "nur passende Titel" nur ~1/5 davon
        # bekannte Stellen der letzten Suche werden nicht neu geöffnet (~60 % weniger Texte)
        share = (0.2 if c.get("title_gate") else 1) * (0.4 if c.get("reuse_known", True) else 1)
        sec += min(li_n * 25 * li_per / 30 * share, c.get("linkedin_text_minutes", 12) * 60)
    return max(1, round(sec / 60))


# ----------------------------------------------------------------------------
# Suche
# ----------------------------------------------------------------------------
def dedupe(jobs: list[Job]) -> list[Job]:
    """Gleiche Stelle von mehreren Portalen -> eine Zeile (mit der längsten Beschreibung)."""
    by_key: dict[str, Job] = {}
    companies_by_title: dict[str, list[str]] = {}
    for j in jobs:
        if not j.title:
            continue
        j.key = make_key(j.title, j.company)
        title_k, comp_k = j.key.split("|")
        # gleicher Titel und Firmenname ist Anfang des anderen
        # ("Universität Rostock" vs. "Universität Rostock Zentr.UniVerwaltung")
        # bzw. bei einer der beiden Anzeigen fehlt der Arbeitgeber
        known = companies_by_title.setdefault(title_k, [])
        match = next((c for c in known if not comp_k or not c or c.startswith(comp_k) or comp_k.startswith(c)), None)
        if match is None:
            known.append(comp_k)
            by_key[j.key] = j
            continue
        j.key = f"{title_k}|{match}"
        old = by_key[j.key]
        best, other = (j, old) if len(j.description) > len(old.description) else (old, j)
        best.key = j.key
        best.posted = min(filter(None, (best.posted, other.posted)), default=None)
        best.found_by = list(dict.fromkeys(best.found_by + other.found_by))
        if other.source not in best.source:
            best.source += f", {other.source}"
        by_key[j.key] = best
    return list(by_key.values())


def _load_json(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def run_search(cfg: dict, progress: Callable[[str], None] | None = None) -> tuple[list[Job], list[Job], dict]:
    """Komplette Suche. cfg muss durch prepare_config gelaufen sein."""
    sources.set_progress(progress)
    today = date.today()
    jf = JobFilter(cfg, today)
    stats: dict = {}
    precheck = lambda title: jf.precheck_title(title)

    # bekannte Stellen der letzten Suche nicht neu öffnen (außer bei "Full check")
    last = _load_json(HERE / cfg["output_dir"] / "last_search.json") if cfg.get("reuse_known", True) else {}
    sources.set_known({j["key"]: j for j in last.get("excluded", []) + last.get("hits", [])})
    # LinkedIn läuft einzeln im Hintergrund (sonst sperrt es), alle anderen Quellen währenddessen
    linkedin = sources.start_linkedin(cfg, stats)
    jobs = (fetch_jobspy(cfg, stats) + fetch_arbeitsagentur(cfg, stats, precheck)
            + fetch_stepstone(cfg, stats, precheck) + fetch_custom_pages(cfg, stats, precheck))
    if linkedin and linkedin.is_alive():
        sources._log("[linkedin] the other sources are done – waiting for the remaining LinkedIn searches …")
    jobs += sources.finish_linkedin(linkedin)
    if jf.title_gate:  # Modus "nur passende Titel": der Rest wird weder geöffnet noch angezeigt
        kept = [j for j in jobs if jf.title_gate.match(j.title)]
        stats["skipped – title doesn't match"] = len(jobs) - len(kept)
        jobs = kept
    sources._log(f"[filter] merging {len(jobs)} postings …")
    jobs = dedupe(jobs)
    sources.fill_linkedin_descriptions(jobs, jf, cfg, stats)
    sources._log(f"[filter] checking {len(jobs)} unique postings …")
    stats["unique postings"] = len(jobs)
    stats["taken over from the last search (not opened again)"] = sum(j.reused for j in jobs)

    seen_path = HERE / cfg["seen_db"]
    seen = _load_json(seen_path)
    for j in jobs:
        entry = seen.get(j.key)
        j.is_new = entry is None
        j.first_seen = date.fromisoformat(entry["first_seen"]) if entry else today
        jf.evaluate(j)

    hits = [j for j in jobs if not j.excluded]
    sources._log(f"[filter] done: {len(hits)} matches")
    hits = sorted((j for j in jobs if not j.excluded), key=lambda j: (not j.is_new, not j.preferred, -j.score))
    excluded = [j for j in jobs if j.excluded]

    # Gedächtnis aktualisieren (Einträge > 180 Tage werden vergessen)
    for j in jobs:
        seen.setdefault(j.key, {"first_seen": today.isoformat(), "title": j.title, "url": j.url})
    cutoff = (today - timedelta(days=180)).isoformat()
    seen = {k: v for k, v in seen.items() if v["first_seen"] >= cutoff}
    seen_path.write_text(json.dumps(seen, ensure_ascii=False, indent=1), encoding="utf-8")

    save_results(hits, excluded, stats, cfg)
    sources.set_progress(None)
    return hits, excluded, stats


def save_results(hits: list[Job], excluded: list[Job], stats: dict, cfg: dict) -> Path:
    """Ergebnis als JSON – die Webseite zeigt immer die letzte Suche an."""
    out = HERE / cfg["output_dir"]
    out.mkdir(parents=True, exist_ok=True)
    path = out / "last_search.json"
    data = {"time": datetime.now().isoformat(timespec="minutes"), "stats": stats,
            "hits": [asdict(j) for j in hits],
            # bei Aussortierten reicht ein Textanfang – sonst wird die Datei riesig und die Seite langsam
            "excluded": [{**asdict(j), "description": j.description[:300]} for j in excluded]}
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    update_highscore([asdict(j) for j in hits])
    return path


SOUND_DIR = HERE / "assets"


def finish_sounds() -> list[str]:
    """Alle WAV-Dateien im Ordner assets – eigene Töne einfach dort hineinlegen."""
    return sorted((p.name for p in SOUND_DIR.glob("*.wav")), key=str.lower)


def play_finish_sound(cfg: dict, wait: bool = False) -> None:
    """Ton am Ende einer Suche (Windows). config "finish_sound": WAV-Datei aus assets, "" = kein Ton."""
    name = cfg.get("finish_sound", "ship_horn.wav")
    if not name or not (SOUND_DIR / name).exists():
        return
    try:
        import winsound
        winsound.PlaySound(str(SOUND_DIR / name), winsound.SND_FILENAME | (0 if wait else winsound.SND_ASYNC))
    except Exception:  # anderes Betriebssystem / kein Audiogerät – dann eben ohne Ton
        pass


HIGHSCORE_PATH = HERE / "highscore.json"


def update_highscore(hits: list[dict]) -> dict:
    """Höchsten jemals erreichten Score merken (nur überschreiben, wenn er übertroffen wird)."""
    record = _load_json(HIGHSCORE_PATH)
    best = max(hits, key=lambda j: j["score"], default=None)
    if best and best["score"] > record.get("score", -1):
        record = {"score": best["score"], "title": best["title"], "company": best["company"],
                  "url": best["url"], "date": date.today().isoformat()}
        HIGHSCORE_PATH.write_text(json.dumps(record, ensure_ascii=False, indent=1), encoding="utf-8")
    return record


# ----------------------------------------------------------------------------
# Aufruf ohne Webseite
# ----------------------------------------------------------------------------
def main() -> None:
    ap = argparse.ArgumentParser(description="Job Radar")
    ap.add_argument("--quick", action="store_true", help="short test run")
    ap.add_argument("--only", help="only these sources, e.g. arbeitsagentur,linkedin")
    args = ap.parse_args()
    if not config_exists():
        print("No settings yet – please start the web page once (start.bat) and complete the setup.")
        return

    cfg = prepare_config(load_config(), args.quick, args.only)
    print("Searching …")
    hits, excluded, stats = run_search(cfg)
    n_new = sum(j.is_new for j in hits)
    print(f"\nDone: {len(hits)} matching jobs ({n_new} new). See the results on the web page.")
    for err in stats.get("errors", [])[:10]:
        print("  Error:", err[:200])
    play_finish_sound(cfg, wait=True)


if __name__ == "__main__":
    main()
