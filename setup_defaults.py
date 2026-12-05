"""Builds the initial settings (config.yaml) from the answers of the first-run setup questionnaire."""
from __future__ import annotations

# Country name -> how LinkedIn and Indeed (jobspy) expect it
COUNTRIES = {
    "Germany": "germany", "Austria": "austria", "Switzerland": "switzerland", "Netherlands": "netherlands",
    "Belgium": "belgium", "Luxembourg": "luxembourg", "France": "france", "Spain": "spain", "Italy": "italy",
    "Portugal": "portugal", "Denmark": "denmark", "Sweden": "sweden", "Norway": "norway", "Finland": "finland",
    "Ireland": "ireland", "United Kingdom": "uk", "Poland": "poland", "Czech Republic": "czech republic",
    "USA": "usa", "Canada": "canada", "Australia": "australia",
}
GERMAN_SPEAKING = {"Germany", "Austria", "Switzerland"}

DEFAULT_EXCLUDE = ["senior", "principal", "head of", "director", "professor", "intern", "internship",
                   "working student", "werkstudent", "praktikum", "ausbildung", "master thesis", "masterarbeit"]
DEFAULT_LANGUAGES = ["en", "de"]


def _country_pages(countries: list[str], terms_en: list[str], terms_de: list[str]) -> list[dict]:
    """Search-based public job portals that work for any field (filled with the user's own search terms)."""
    pages = []
    if "Germany" in countries:
        pages.append({"name": "service.bund.de (German public sector)", "type": "rss",
                      "url": "https://www.service.bund.de/Content/DE/Stellen/Suche/Formular.html?nn=4642046&type=0"
                             "&resultsPerPage=100&sortOrder=dateOfIssue_dt+desc&jobsrss=true&templateQueryString={q}",
                      "queries": terms_de or terms_en, "location": "Germany", "max_links": 100})
    if "Netherlands" in countries:
        pages.append({"name": "AcademicTransfer (NL universities)", "type": "html",
                      "url": "https://www.academictransfer.com/en/jobs/?q={q}", "queries": terms_en,
                      "link_pattern": r"/en/jobs/\d+/", "location": "Netherlands", "max_links": 40})
    if "Switzerland" in countries:
        pages.append({"name": "Swiss federal administration", "type": "jobs_admin_ch",
                      "queries": terms_de + terms_en, "location": "Switzerland", "max_links": 80})
    if "Austria" in countries:
        pages.append({"name": "Austrian federal administration", "type": "jobboerse_at",
                      "queries": terms_de or terms_en, "location": "Austria"})
    return pages


def parse_city(text: str, countries: list[str]) -> dict | None:
    """'Berlin, Germany' -> preferred location. Without a country the first selected country is assumed."""
    parts = [p.strip() for p in text.split(",") if p.strip()]
    if not parts:
        return None
    country = parts[1] if len(parts) > 1 else (countries[0] if countries else "Germany")
    return {"name": parts[0], "country": country, "indeed": COUNTRIES.get(country, country.lower())}


def make_config(field: str, terms_en: list[str], terms_de: list[str], strong: list[str], weak: list[str],
                exclude: list[str], countries: list[str], cities: list[str], max_years: int,
                exclude_phd: bool, languages: list[str]) -> dict:
    german = any(c in GERMAN_SPEAKING for c in countries)
    # Keywords: lower case = matches anywhere, ignoring case; abbreviations in CAPITALS (e.g. GIS, PV) stay exact
    norm = lambda terms: list(dict.fromkeys(t.strip() if t.strip().isupper() else t.strip().lower()
                                            for t in terms if t.strip()))
    strong, weak = norm(strong), norm(weak)
    return {
        "field": field.strip() or "My",
        # search terms (what is typed into the job boards)
        "search_terms": terms_en,
        "search_terms_de": terms_de,
        "city_search_terms": terms_en[:2],
        "city_search_terms_de": terms_de[:1],
        "stepstone_terms": terms_de or terms_en,
        "arbeitsagentur_terms": terms_de + terms_en,
        # relevance keywords (what is looked for in the posting text)
        "strong_terms": strong,
        "weak_terms": weak,
        "profile_terms": [],
        "exclude_title_terms": exclude,
        "allowed_languages": languages,
        # requirements
        "max_years_experience": max_years,
        "exclude_if_phd_required": exclude_phd,
        "max_age_days": 14,
        "min_score_filter": 0,
        "min_score": 0,
        # locations
        "locations": [{"name": c, "linkedin": c, "indeed": COUNTRIES[c], "arbeitsagentur": c == "Germany"}
                      for c in countries if c in COUNTRIES],
        "preferred_bonus": 5,
        "preferred_locations": [p for p in (parse_city(c, countries) for c in cities) if p],
        # sources
        "sources": {"linkedin": True, "indeed": True, "stepstone": "Germany" in countries,
                    "arbeitsagentur": "Germany" in countries, "custom_pages": True},
        "results_per_query": 30,
        "pause_seconds": 3,
        "parallel_searches": 3,
        "linkedin_text_minutes": 12,
        "custom_pages": _country_pages(countries, terms_en, terms_de if german else []),
        # files
        "output_dir": "results",
        "seen_db": "seen_jobs.json",
    }
