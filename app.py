"""Job Radar – web page (Streamlit). Start with start.bat (Windows) or: python -m streamlit run app.py"""
from __future__ import annotations

import base64
import json
import uuid
import re
import threading
import time
from datetime import date, datetime, timedelta

import pandas as pd
import streamlit as st

from filters import LANGUAGES, default_title_words, extract_salary, extract_worktime
from job_search import (HERE, config_exists, count_steps, estimate_minutes, finish_sounds, load_config,
                        play_finish_sound, prepare_config, run_search, save_config, update_highscore)
from setup_defaults import COUNTRIES, DEFAULT_EXCLUDE, DEFAULT_LANGUAGES, make_config

APP_NAME = "The Job Lighthouse"  # shown as "Job Lighthouse – <field>", e.g. "Job Lighthouse – Remote Sensing"
HEADER_IMAGE = HERE / "assets" / "job_lighthouse.png"

st.set_page_config(page_title=APP_NAME,
                   page_icon=str(HEADER_IMAGE) if HEADER_IMAGE.exists() else ":material/radar:", layout="wide",
                   initial_sidebar_state="collapsed",
                   menu_items={"About": f"**{APP_NAME}** – automated job search and application tracking.  \n"
                                        "© 2026 Raffaella Frank · MIT License"})

STATUS_PATH = HERE / "status.json"
STATUS_OPTIONS = ["⚪ open", "⭐ to apply", "✉️ applied", "💬 interview", "❌ rejected", "🚮 not relevant"]
NEW_STATUS = STATUS_OPTIONS[0]
# older German status names -> current names
STATUS_ALIASES = {"offen": "open", "interessant": "to apply", "interesting": "to apply", "beworben": "applied", "Gespräch": "interview",
                  "abgesagt": "rejected", "nicht relevant": "not relevant"}
SOURCE_LABELS = {"linkedin": "LinkedIn", "indeed": "Indeed", "glassdoor": "Glassdoor", "stepstone": "StepStone",
                 "arbeitsagentur": "Arbeitsagentur", "custom_pages": "Own pages"}
SECTION_ICONS = {"Search terms": "search", "Search mode": "manage_search", "Relevance keywords": "label", "Requirements": "checklist",
                 "Language": "translate", "Locations": "location_on", "Sources & pages": "public",
                 "General": "settings"}
TITLE_MARK = "#jobtitle:"

st.markdown("""
<style>
.block-container {padding-top: 2.2rem; max-width: 1500px;}
.hero {background: linear-gradient(115deg, #0B2545 0%, #13315C 50%, #0E7490 100%);
       border-radius: 12px; padding: 20px 28px; margin-bottom: .6rem;
       display: flex; align-items: center; gap: 18px;}
.hero img {height: 84px; width: auto;}
.hero .ms {font-family: 'Material Symbols Rounded'; font-size: 42px; color: #9FD8E8; line-height: 1;}
.hero h1 {color: #FFFFFF; font-size: 1.75rem; margin: 0; padding: 0; font-weight: 650; letter-spacing: -.01em;}
.hero h1 .sub {color: #A9CFE0; font-weight: 400;}
.hero p {color: #C3DCE8; font-size: .95rem; margin: .2rem 0 0 0;}
.credit {text-align: center; color: #8A9BAE; font-size: .78rem; margin: 2.5rem 0 .5rem 0;}
[data-testid="stMultiSelectTagsContainer"] {flex-wrap: wrap !important; overflow: visible !important; row-gap: 4px;}
[data-testid="stMultiSelect"] [role="group"] {max-height: none !important; height: auto !important;}
[data-testid="stMetricValue"] {font-size: 1.6rem;}
[data-testid="stTab"] {padding: .55rem 1.3rem !important;}
[data-testid="stTab"] p {font-size: 1.15rem !important; font-weight: 600;}
[data-testid="stButtonGroup"] button {min-height: 2.9rem; padding: .5rem 1.15rem;
    border: 1px solid #C5D3E0; box-shadow: 0 1px 2px rgba(20, 33, 61, .06);}
[data-testid="stButtonGroup"] button p {font-size: 1.02rem !important; font-weight: 600;}
[data-testid="stButtonGroup"] button:hover {border-color: #0E7490;}
.intro {color: #4A5B6D; margin: -.2rem 0 .9rem 0;}
</style>
""", unsafe_allow_html=True)


# ----------------------------------------------------------------------------
# Helpers
# ----------------------------------------------------------------------------
def load_json(path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        return default


@st.cache_data
def header_image_html() -> str:
    """The lighthouse picture, embedded directly in the page (transparent PNG)."""
    if not HEADER_IMAGE.exists():
        return '<span class="ms">radar</span>'
    data = base64.b64encode(HEADER_IMAGE.read_bytes()).decode()
    return f'<img src="data:image/png;base64,{data}" alt="Lighthouse">'


def hero(title: str, subtitle: str) -> None:
    st.markdown(f'<div class="hero">{header_image_html()}<div><h1>{title}</h1><p>{subtitle}</p></div></div>',
                unsafe_allow_html=True)


def title_link(url: str, title: str) -> str:
    """The title itself becomes the link: it is appended as an anchor (#…), which the job site never sees,
    and the table shows exactly that part as the link text."""
    return f"{url}{TITLE_MARK}{' '.join((title or 'Posting').split())}"


def fmt_date(s) -> str:
    try:
        return date.fromisoformat(str(s)[:10]).strftime("%d.%m.%Y")
    except (ValueError, TypeError):
        return ""


def deadline_text(s) -> str:
    try:
        d = date.fromisoformat(str(s)[:10])
    except (ValueError, TypeError):
        return ""
    days = (d - date.today()).days
    return f"{d:%d.%m.%Y} ({'today' if days == 0 else f'in {days} d' if days > 0 else 'passed'})"


def clean(v):
    """Empty table cells (NaN/None/'') -> None."""
    if v is None or (isinstance(v, float) and v != v) or v == "":
        return None
    return v


def split_commas(v) -> list[str]:
    return [x.strip() for x in str(v or "").split(",") if x.strip()]


def table_to_records(df: pd.DataFrame, list_cols=(), bool_cols=()) -> list[dict]:
    out = []
    for row in df.to_dict("records"):
        rec = {}
        for k, v in row.items():
            if k in list_cols:
                if vals := split_commas(v):
                    rec[k] = vals
            elif k in bool_cols:
                rec[k] = bool(v) if clean(v) is not None else (k == "enabled")
            elif (v := clean(v)) is not None:
                rec[k] = v
        if rec.get("name"):
            out.append(rec)
    return out


def drop_marked(df: pd.DataFrame) -> pd.DataFrame:
    """Remove rows where "delete" is ticked."""
    return df[~df["remove"].fillna(False).astype(bool)].drop(columns="remove")


def records_to_table(records: list[dict], cols: list[str], list_cols=()) -> pd.DataFrame:
    rows = []
    for r in records or []:
        row = {c: r.get(c) for c in cols}
        row["enabled"] = r.get("enabled", True)
        if "remove" in cols:
            row["remove"] = False
        for c in list_cols:
            row[c] = ", ".join(r.get(c) or [])
        rows.append(row)
    return pd.DataFrame(rows, columns=cols)


def chips(label: str, values: list[str], key: str, help: str | None = None) -> list[str]:
    """Terms as clickable chips: x removes, typing + Enter adds."""
    values = [str(v) for v in values or []]
    return st.multiselect(label, options=values, default=values, accept_new_options=True, key=key,
                          help=help, placeholder="Type a term and press Enter")


def _norm(v):
    """For comparing settings: empty values (None, False, "", []) count as "not set"."""
    if isinstance(v, dict):
        return {k: _norm(x) for k, x in v.items() if x not in (None, False, "", [])}
    if isinstance(v, list):
        return [_norm(x) for x in v]
    return v


def autosave(cfg: dict, **updates) -> None:
    """Settings are saved as soon as something changes – no Save button needed."""
    changed = {k: v for k, v in updates.items() if _norm(cfg.get(k)) != _norm(v)}
    if not changed:
        return
    cfg.update(changed)
    save_config(cfg)
    for field_name, value in changed.items():  # these tables now show what is saved
        if field_name in TABLE_FIELDS:
            editor_saved(TABLE_FIELDS[field_name], value)
    signature = repr(sorted(changed.items()))
    if st.session_state.get("_last_autosave") != signature:  # (never loops, even if a value can't be stored 1:1)
        st.session_state["_last_autosave"] = signature
        st.session_state["saved"] = True
        st.rerun()  # so that the estimate in the search bar etc. shows the new settings


TABLE_FIELDS = {"locations": "locs", "preferred_locations": "prefs", "custom_pages": "pages"}


def editor_base(key: str, source, make) -> tuple[pd.DataFrame, str]:
    """The table a data_editor starts from, and the editor's key.

    Streamlit stores the edits as changes to this table, so it has to stay the same while you edit – rebuilding
    it from the just auto-saved settings would apply the edits twice. But if the saved data was changed
    elsewhere (another browser tab, a search, a script), the table is rebuilt from it; otherwise the next
    automatic save would bring the old state back."""
    bases = st.session_state.setdefault("_editor_bases", {})
    entry = bases.get(key)
    if entry is None or _norm(source) not in (entry["built_from"], entry["saved"]):
        ver = entry["ver"] + 1 if entry else 0
        entry = bases[key] = {"df": make(), "built_from": _norm(source), "saved": None, "ver": ver}
    return entry["df"], f"{key}_{entry['ver']}"


def editor_saved(key: str, value) -> None:
    """Remember what this page itself saved, so that it doesn't count as a change from elsewhere."""
    if entry := st.session_state.get("_editor_bases", {}).get(key):
        entry["saved"] = _norm(value)


def norm_status(v: str) -> str:
    """Map stored status values (with/without emoji, old German names) to the current options."""
    plain = re.sub(r"^[^A-Za-zÄÖÜäöüß]+", "", v or "").strip()
    plain = STATUS_ALIASES.get(plain, plain)
    return next((o for o in STATUS_OPTIONS if o.endswith(" " + plain)), NEW_STATUS)


# ----------------------------------------------------------------------------
# Horizon (jobs to apply for) and Logbook (applications) – stored as JSON, never cleaned up automatically
# ----------------------------------------------------------------------------
LOG_PATH = HERE / "applications.json"
LOG_STATUS = ["✉️ applied", "💬 interview", "🎉 offer", "❌ rejected", "↩️ withdrawn", "🤷 no reply"]
TO_LOG = {"applied", "interview"}  # setting one of these in Results puts the job into the logbook
LOG_COLS = ["id", "key", "Status", "Applied on", "Title", "Employer", "Location", "Link", "Deadline",
            "Next step", "Follow-up on", "Notes", "Source"]
LOG_DATES = ("Applied on", "Deadline", "Follow-up on")
HZ_PATH = HERE / "horizon.json"
HZ_STATUS = ["⭐ to apply", "✉️ applied"]  # "applied" moves the job on into the logbook
TO_HORIZON = {"to apply"}  # setting this in Results puts the job into the horizon
HZ_COLS = ["id", "key", "Status", "Added on", "Deadline", "Title", "Employer", "Location", "Link", "Salary",
           "Working time", "Notes", "Source"]
HZ_DATES = ("Added on", "Deadline")
TRACKERS = {"log": {"path": LOG_PATH, "status": LOG_STATUS, "cols": LOG_COLS, "dates": LOG_DATES},
            "horizon": {"path": HZ_PATH, "status": HZ_STATUS, "cols": HZ_COLS, "dates": HZ_DATES}}


def plain_status(v: str) -> str:
    return re.sub(r"^[^A-Za-zÄÖÜäöüß]+", "", v or "").strip()


def tracker_order(kind: str, entries: list[dict]) -> list[dict]:
    """Logbook: newest application first. Horizon: closest deadline first (no deadline at the end)."""
    if kind == "log":
        return sorted(entries, key=lambda e: e.get("Applied on") or "", reverse=True)
    newest_first = sorted(entries, key=lambda e: e.get("Added on") or "", reverse=True)
    return sorted(newest_first, key=lambda e: (not e.get("Deadline"), e.get("Deadline") or ""))


def load_tracker(kind: str) -> tuple[list[dict], set[str]]:
    data = load_json(TRACKERS[kind]["path"], {})
    return data.get("entries", []), set(data.get("removed", []))


def save_tracker(kind: str, entries: list[dict], removed: set[str]) -> None:
    TRACKERS[kind]["path"].write_text(json.dumps({"entries": tracker_order(kind, entries), "removed": sorted(removed)},
                                                 ensure_ascii=False, indent=1), encoding="utf-8")


def entry_from_job(kind: str, key: str, job: dict | None, status: str) -> dict:
    job = job or {}
    e = {"id": uuid.uuid4().hex[:10], "key": key, "Status": status, "Title": job.get("title", key.split("|")[0]),
         "Employer": job.get("company", ""), "Location": job.get("location", ""), "Link": job.get("url", ""),
         "Deadline": str(job["deadline"])[:10] if job.get("deadline") else "", "Notes": "",
         "Source": job.get("source", "")}
    if kind == "log":
        e.update({"Applied on": date.today().isoformat(), "Next step": "", "Follow-up on": ""})
    else:
        text = f"{job.get('title', '')}\n{job.get('description', '')}"
        e.update({"Added on": date.today().isoformat(), "Salary": job.get("salary") or extract_salary(text),
                  "Working time": job.get("worktime") or extract_worktime(text)})
    return e


def log_entry_from_horizon(e: dict, status: str = LOG_STATUS[0]) -> dict:
    """You applied: the horizon entry moves on into the logbook (with its notes and deadline)."""
    return {"id": e["id"], "key": e.get("key", ""), "Status": status, "Applied on": date.today().isoformat(),
            "Title": e.get("Title", ""), "Employer": e.get("Employer", ""), "Location": e.get("Location", ""),
            "Link": e.get("Link", ""), "Deadline": e.get("Deadline", ""), "Next step": "", "Follow-up on": "",
            "Notes": e.get("Notes", ""), "Source": e.get("Source", "")}


def move_to_log(moved: list[dict]) -> None:
    if not moved:
        return
    log, log_removed = load_tracker("log")
    known = {e.get("key") for e in log if e.get("key")}
    log += [log_entry_from_horizon(e) for e in moved if not e.get("key") or e["key"] not in known]
    save_tracker("log", log, log_removed)


def trackers_from_results(changed: dict[str, str], jobs: dict[str, dict]) -> None:
    """Status changed in Results: to apply → Horizon; applied/interview → Logbook (and out of the Horizon)."""
    hz, hz_removed = load_tracker("horizon")
    log, log_removed = load_tracker("log")
    in_hz = {e.get("key"): e for e in hz if e.get("key")}
    in_log = {e.get("key"): e for e in log if e.get("key")}
    dirty_hz = dirty_log = False
    for key, value in changed.items():
        name = plain_status(value)
        log_value = next((o for o in LOG_STATUS if plain_status(o) == name), None)
        if name in TO_HORIZON and key not in in_hz and key not in in_log:
            hz.append(entry_from_job("horizon", key, jobs.get(key), HZ_STATUS[0]))
            dirty_hz = True
        if key in in_log:
            if log_value and in_log[key]["Status"] != log_value:
                in_log[key]["Status"], dirty_log = log_value, True
        elif name in TO_LOG and key not in log_removed:
            log.append(log_entry_from_horizon(in_hz[key], log_value) if key in in_hz
                       else entry_from_job("log", key, jobs.get(key), log_value))
            dirty_log = True
        if name in TO_LOG and key in in_hz:
            hz = [e for e in hz if e.get("key") != key]
            dirty_hz = True
    if dirty_hz:
        save_tracker("horizon", hz, hz_removed)
    if dirty_log:
        save_tracker("log", log, log_removed)


def first_tracker_import(status: dict[str, str], jobs: dict[str, dict]) -> None:
    """The very first time: take over jobs that already have a matching status. Jobs that aren't in the last
    search any more still have their title and link in the list of seen jobs."""
    if all(t["path"].exists() for t in TRACKERS.values()):
        return
    seen = load_json(HERE / cfg_raw["seen_db"], {})
    jobs = {**{k: {"title": v.get("title", ""), "url": v.get("url", "")} for k, v in seen.items()}, **jobs}
    for kind, wanted, options in (("log", TO_LOG, LOG_STATUS), ("horizon", TO_HORIZON, HZ_STATUS)):
        if not TRACKERS[kind]["path"].exists():
            save_tracker(kind, [entry_from_job(kind, k, jobs.get(k), next(o for o in options
                                                                         if plain_status(o) == plain_status(v)))
                                for k, v in status.items() if plain_status(v) in wanted], set())


def tracker_table(kind: str, entries: list[dict]) -> pd.DataFrame:
    t, rows = TRACKERS[kind], []
    for e in tracker_order(kind, entries):
        row = {c: e.get(c, "") for c in t["cols"]}
        for c in t["dates"]:
            try:
                row[c] = date.fromisoformat(str(row[c])[:10]) if row[c] else None
            except ValueError:
                row[c] = None
        rows.append(row)
    return pd.DataFrame(rows, columns=t["cols"])


def blank(v) -> bool:
    try:
        return v is None or v == "" or bool(pd.isna(v))
    except (TypeError, ValueError):
        return False


def table_to_tracker(kind: str, df: pd.DataFrame, ver: str) -> list[dict]:
    t, new_ids, out = TRACKERS[kind], st.session_state.setdefault("_tracker_new_ids", {}), []
    for idx, row in zip(df.index, df.to_dict("records")):
        e = {c: ("" if blank(row.get(c)) else row.get(c)) for c in t["cols"]}
        if not (str(e["Title"]).strip() or str(e["Employer"]).strip()):
            continue  # empty new row
        e["id"] = e["id"] or new_ids.setdefault(f"{ver}-{idx}", uuid.uuid4().hex[:10])
        e["Status"] = e["Status"] or t["status"][0]
        for c in t["dates"]:
            e[c] = e[c].isoformat()[:10] if hasattr(e[c], "isoformat") else str(e[c] or "")[:10]
        out.append(e)
    return out


def tracker_page(kind: str, intro: str, column_config: dict) -> list[dict]:
    """Horizon / Logbook: editable table, saved automatically, kept sorted."""
    if msg := st.session_state.pop(f"_{kind}_msg", None):
        st.toast(msg, icon=":material/check_circle:")
    t = TRACKERS[kind]
    entries, removed = load_tracker(kind)
    st.markdown(f'<p class="intro">{intro}</p>', unsafe_allow_html=True)
    metrics = st.container()  # filled below, after the table – so new rows are counted right away
    base, base_key = editor_base(kind, entries, lambda: tracker_table(kind, entries))
    edited = st.data_editor(base, num_rows="dynamic", hide_index=True, width="stretch", key=base_key,
                            column_order=[c for c in t["cols"] if c not in ("id", "key")], column_config=column_config)
    new = table_to_tracker(kind, edited, base_key)
    if new != entries:
        old_by_id = {e["id"]: e for e in entries}
        gone = [e for e in entries if e["id"] not in {n["id"] for n in new}]
        removed |= {e["key"] for e in gone if e.get("key")}  # don't bring deleted ones back from Results
        status = load_json(STATUS_PATH, {})  # status changed here → also in Results (where that status exists)
        for e in new:
            before = old_by_id.get(e["id"])
            if e.get("key") and before and before["Status"] != e["Status"]:
                if match := next((o for o in STATUS_OPTIONS if plain_status(o) == plain_status(e["Status"])), None):
                    status[e["key"]] = match
        STATUS_PATH.write_text(json.dumps(status, ensure_ascii=False, indent=1), encoding="utf-8")
        moved = [e for e in new if kind == "horizon" and plain_status(e["Status"]) in TO_LOG]
        new = [e for e in new if e not in moved]
        save_tracker(kind, new, removed)
        move_to_log(moved)
        if moved or tracker_order(kind, new) != new:  # rebuild the table: sorted again / moved rows gone
            st.session_state[f"_{kind}_msg"] = (f"Moved to your logbook: {', '.join(e['Title'] for e in moved)}"
                                                if moved else "Saved")
            st.rerun()
        editor_saved(kind, new)
        st.toast("Saved", icon=":material/check_circle:")
    with metrics:
        counts = [(plain_status(o).capitalize(), sum(e["Status"] == o for e in new)) for o in t["status"]
                  if kind == "log" or o == t["status"][0]]
        if kind == "horizon":
            soon = (date.today() + timedelta(days=7)).isoformat()
            counts.append(("Deadline within 7 days", sum(bool(e.get("Deadline")) and e["Deadline"] <= soon for e in new)))
        for col, (label, n) in zip(st.columns(len(counts)), counts):
            col.metric(label, n, border=True)
    if new:
        csv = pd.DataFrame(new).drop(columns=["id", "key"])
        st.download_button(f"Download {'logbook' if kind == 'log' else 'horizon'} as CSV", icon=":material/download:",
                           data=csv.to_csv(index=False, sep=";"), file_name=f"{kind}_{date.today()}.csv",
                           mime="text/csv", key=f"csv_{kind}")
    return new


# ----------------------------------------------------------------------------
# Export for AI review: a text file to give to Claude (claude.ai project or Claude Code) – no API needed
# ----------------------------------------------------------------------------
PROFILE_FILES = ("my_profile.md", "my_profile.txt")  # older way: CV as a text file in the program folder
AI_MATCHER_URL = ""  # optional: link to your own AI page (e.g. a claude.ai artifact); empty = button hidden


def ai_matcher_button(key: str) -> None:
    if not AI_MATCHER_URL:
        return
    st.link_button("Open AI matcher", AI_MATCHER_URL, icon=":material/open_in_new:",
                   help="Opens your Job Matcher on claude.ai: drop the exported file there, add your CV and what you "
                        "are looking for (remembered), and Claude ranks every posting. Uses your claude.ai plan.")


def ai_review_export(jobs: list[dict], what: str) -> str:
    cv = next(((HERE / f).read_text(encoding="utf-8") for f in PROFILE_FILES if (HERE / f).exists()), "")
    profile = f"### My CV\n\n{cv.strip()}" if cv.strip() else ""
    lines = [f"# Job review – {what} ({date.today():%d.%m.%Y})", "",
             "Please assess these job postings for me, based on my profile below (my CV and what I am looking "
             "for in general). For each posting: how well it "
             "fits (1–10), the 2–3 strongest arguments for and against, whether it is realistic and worth applying, "
             "and what I should emphasise in the application. Finish with a ranking: where should I apply first "
             "(take the deadlines into account)?", "", "## My profile", "",
             profile or "(Attach your CV to this message – or use the Job Matcher page (\"Open AI matcher\" in "
                        "the app), which remembers your CV and wishes.)", ""]
    for i, j in enumerate(jobs, 1):
        meta = " · ".join(x for x in [j.get("employer"), j.get("location"),
                                       f"deadline {fmt_date(j['deadline'])}" if j.get("deadline") else "",
                                       j.get("salary"), j.get("worktime")] if x)
        text = re.sub(r"\n{3,}", "\n\n", (j.get("description") or "").strip())
        lines += [f"## {i}. {j['title']}", meta, j.get("url") or "", "",
                  text[:6000] if len(text) > 200 else "(Posting text not available – please open the link.)", ""]
    return "\n".join(lines)


def ai_review_button(jobs: list[dict], what: str, key: str) -> None:
    st.download_button(f"Export for AI review ({len(jobs)})", icon=":material/psychology:", key=key,
                       data=ai_review_export(jobs, what), file_name=f"ai_review_{key}_{date.today()}.md",
                       mime="text/markdown", disabled=not jobs,
                       help="A text file with the postings and an instruction for an AI: upload it to a claude.ai "
                            "project (with your CV), or ask Claude Code to review it. No API key or costs.")


def show_estimate(cfg: dict, **changes) -> None:
    """Live estimate of the run time with the current settings of this section."""
    new, old = estimate_minutes({**cfg, **changes}), estimate_minutes(cfg)
    diff = "" if new == old else f" (before: {old} min → {'saves' if new < old else 'adds'} {abs(new - old)} min)"
    st.info(f"Estimated duration of a full run with these settings: **approx. {new} min**{diff}",
            icon=":material/schedule:")


# ----------------------------------------------------------------------------
# First start: setup questionnaire
# ----------------------------------------------------------------------------
if not config_exists():
    hero(f"Welcome to {APP_NAME}", "One search across LinkedIn, Indeed, StepStone, public job portals and your "
                                   "own career pages – let's set it up in two minutes.")
    st.markdown('<p class="intro">Answer a few questions to create your first search. '
                'Everything can be changed later under <b>Settings</b>.</p>', unsafe_allow_html=True)
    with st.form("setup"):
        st.subheader("1 · Your field", icon=":material/work:")
        field = st.text_input("Which field are you looking for jobs in?", placeholder="e.g. Renewable Energy",
                              help=f"Used as the page title, e.g. \"{APP_NAME} – Renewable Energy\".")

        st.subheader("2 · Search terms", icon=":material/search:")
        st.caption("What should be typed into the search box of the job boards? Each term is searched separately, "
                   "so a few specific terms work better than many broad ones.")
        terms_en = st.multiselect("Search terms in English", [], accept_new_options=True,
                                  placeholder="e.g. wind energy, solar engineer … (type + Enter)")
        terms_de = st.multiselect("Search terms in German (optional – used in Germany, Austria, Switzerland)", [],
                                  accept_new_options=True, placeholder="e.g. Windenergie, Photovoltaik …")

        st.subheader("3 · Relevance keywords", icon=":material/label:")
        st.caption("What must appear in a job posting for it to count as a match? "
                   "If you leave this empty, your search terms are used.")
        strong = st.multiselect("Keywords (one match is enough)", [], accept_new_options=True,
                                placeholder="e.g. wind, photovoltaic, energy transition …")
        weak = st.multiselect("Supporting keywords (optional – only count together with a keyword above)", [],
                              accept_new_options=True, placeholder="e.g. GIS, data analysis …")
        exclude = st.multiselect("Exclude jobs with these words in the title", DEFAULT_EXCLUDE,
                                 default=DEFAULT_EXCLUDE, accept_new_options=True)

        st.subheader("4 · Where?", icon=":material/location_on:")
        countries = st.multiselect("Countries", list(COUNTRIES), default=["Germany"])
        cities = st.multiselect("Preferred cities (optional – searched extra and highlighted with ★)", [],
                                accept_new_options=True, placeholder="e.g. Berlin, Germany (type + Enter)")

        st.subheader("5 · Requirements", icon=":material/checklist:")
        c1, c2 = st.columns(2)
        max_years = c1.slider("Maximum years of experience required", 0, 10, 3,
                              help="Postings asking for more are filtered out. Postings that don't say stay in.")
        languages = c2.pills("Posting languages", list(LANGUAGES), selection_mode="multi",
                             default=DEFAULT_LANGUAGES, format_func=LANGUAGES.get)
        exclude_phd = st.toggle("Exclude jobs that require a completed PhD", True)

        if st.form_submit_button("Create my search", icon=":material/rocket_launch:", type="primary"):
            if not field.strip() or not (terms_en or terms_de) or not countries:
                st.error("Please enter at least a field, one search term and one country.")
            else:
                save_config(make_config(field, terms_en, terms_de, strong or terms_en + terms_de, weak, exclude,
                                        countries, cities, max_years, exclude_phd, list(languages)))
                st.rerun()
    st.stop()


# ----------------------------------------------------------------------------
# Header + search bar
# ----------------------------------------------------------------------------
cfg_raw = load_config()
FIELD = cfg_raw.get("field", "").strip()
TITLE = f'{APP_NAME} <span class="sub">– {FIELD}</span>' if FIELD else APP_NAME
if st.session_state.pop("saved", False):
    st.toast("Saved automatically – applies from the next search.", icon=":material/check_circle:")
results = load_json(HERE / cfg_raw["output_dir"] / "last_search.json", None)

last = (f"Last search: {datetime.fromisoformat(results['time']):%d.%m.%Y, %H:%M} · "
        f"{len(results['hits'])} matches") if results else "No search yet"
hero(TITLE, last)

# ----------------------------------------------------------------------------
# The search runs in the background: the page stays usable meanwhile (Horizon, Logbook, Settings …)
# ----------------------------------------------------------------------------
@st.cache_resource
def search_state() -> dict:
    """Shared by all browser tabs and survives page reloads (lives as long as the program runs)."""
    return {"running": False, "done": 0, "total": 1, "msg": "", "log": [], "error": None, "finished": None,
            "started": None}


def start_background_search(cfg: dict) -> None:
    state = search_state()
    state.update(running=True, done=0, total=count_steps(cfg), msg="Starting …", log=[], error=None,
                 started=time.time())

    def progress(msg: str) -> None:
        if msg.lstrip().startswith("["):
            state["done"] += 1
            state["log"].append(msg.strip())
        state["msg"] = msg.strip()

    def work() -> None:
        try:
            run_search(cfg, progress)
            play_finish_sound(cfg)
        except Exception as e:  # shown on the page instead of silently disappearing
            state["error"] = f"{type(e).__name__}: {e}"
        finally:
            state["running"], state["finished"] = False, time.time()

    threading.Thread(target=work, daemon=True, name="job-search").start()


SEARCH = search_state()
st.session_state.setdefault("_finish_seen", SEARCH["finished"])

with st.container(border=True):
    bar_cols = st.columns([1.3, 1.15, 1.15, 3.6], vertical_alignment="center")
    start = bar_cols[0].button("Searching …" if SEARCH["running"] else "Start search", icon=":material/search:",
                               type="primary", width="stretch", disabled=SEARCH["running"])
    quick = bar_cols[1].toggle("Test run (≈ 2 min)", help="1 country, 1 search term, 1 preferred city, 2 own pages")
    full_check = bar_cols[2].toggle(
        "Full check", help="Normally, postings that were already in the last search are not opened again – their "
                           "result is taken over (faster). Turn this on after changing your settings, or to start "
                           "fresh: then every posting is opened and checked again.")
    src = cfg_raw["sources"]
    n_pages = sum(p.get("enabled", True) for p in cfg_raw.get("custom_pages", []))
    badges = " ".join(f":{'green' if src.get(k) else 'gray'}-badge[{label}"
                      f"{f' ({n_pages})' if k == 'custom_pages' else ''}]" for k, label in SOURCE_LABELS.items())
    bar_cols[3].caption(f":material/schedule: Full run approx. **{estimate_minutes(cfg_raw)} min** · "
                        f"you can keep using the page while it searches  \nSources: {badges}")
    if not any(src.get(k) for k in SOURCE_LABELS):
        st.warning("**No source active** – the search would find nothing. Turn on at least one source under "
                   "Settings → Sources & pages.", icon=":material/warning:")

if start and not SEARCH["running"]:
    run_cfg = prepare_config(cfg_raw, quick=quick)
    run_cfg["reuse_known"] = not full_check
    start_background_search(run_cfg)
    st.rerun()


@st.fragment(run_every=2)
def search_progress() -> None:
    """Refreshes itself every 2 seconds; when the search is done, the whole page is reloaded once."""
    if SEARCH["running"]:
        with st.container(border=True):
            minutes = int((time.time() - SEARCH["started"]) // 60)
            st.subheader("Searching …", help="The search runs in the background – you can use Results, Settings, "
                                             "Horizon and Logbook meanwhile. The results refresh when it's done.")
            st.progress(min(SEARCH["done"] / max(SEARCH["total"], 1), 0.99),
                        text=f"{SEARCH['done']}/{SEARCH['total']} · {minutes} min · {SEARCH['msg']}")
            with st.expander("Progress details"):
                st.text("\n".join(SEARCH["log"][-300:]))
    elif SEARCH["finished"] != st.session_state["_finish_seen"]:
        st.session_state["_finish_seen"] = SEARCH["finished"]
        if SEARCH["error"]:
            st.session_state["_search_error"] = SEARCH["error"]
        st.rerun(scope="app")  # show the new results


search_progress()
if err := st.session_state.pop("_search_error", None):
    st.error(f"The search stopped with an error: {err}", icon=":material/error:")


tab_res, tab_set, tab_hz, tab_log = st.tabs([":material/table_view: Results", ":material/tune: Settings",
                                             ":material/wb_twilight: Horizon", ":material/sailing: Logbook"])

# ----------------------------------------------------------------------------
# Results
# ----------------------------------------------------------------------------
with tab_res:
    if not results:
        st.info("No search yet. Click **Start search** above – or try a **test run** first.", icon=":material/info:")
    else:
        hits, excl = results["hits"], results["excluded"]
        status = {k: norm_status(v) for k, v in load_json(STATUS_PATH, {}).items()}
        jobs_by_key = {j["key"]: j for j in results["excluded"] + results["hits"]}
        first_tracker_import(status, jobs_by_key)
        errors = results["stats"].get("errors", [])
        if not hits and not excl and errors:
            offline = any("NameResolution" in e or "Failed to resolve" in e for e in errors)
            st.error("**The last search did not load a single posting.** "
                     + ("The computer was probably offline. Please check the connection and search again."
                        if offline else "See \"Info & errors\" below."), icon=":material/wifi_off:")

        c = st.columns(5)
        c[0].metric("Matches", len(hits), border=True, icon=":material/work:")
        c[1].metric("New", sum(j["is_new"] for j in hits), border=True, icon=":material/fiber_new:")
        c[2].metric("In preferred cities", sum(bool(j["preferred"]) for j in hits), border=True,
                    icon=":material/star:")
        c[3].metric("Filtered out", len(excl), border=True, icon=":material/filter_alt_off:")
        record = update_highscore(hits)  # created from the last search on first use
        if record:
            current = max((j["score"] for j in hits), default=0)
            c[4].metric("High score", f"{current} / {record['score']}", border=True, icon=":material/trophy:",
                        help=f"Best score of this search / of all searches so far. The overall best was reached on "
                             f"{fmt_date(record['date'])} by \"{record['title']}\" ({record['company']}).")
        else:
            c[4].metric("High score", "–", border=True, icon=":material/trophy:")

        with st.container(border=True):
            f = st.columns(2)
            query = f[0].text_input("Search in title, employer, location", placeholder="e.g. Berlin, university, data",
                                    icon=":material/search:")
            hide = f[1].multiselect("Hide status", STATUS_OPTIONS[1:], default=[STATUS_OPTIONS[4]])  # rejected
            g = st.columns([1.4, 1.8, 3])
            only_new = g[0].toggle("Only new")
            only_pref = g[1].toggle("Only preferred cities")
            max_score = max((j["score"] for j in hits), default=0)

            def remember_min_score():  # keep the slider position for next time
                save_config({**cfg_raw, "min_score": st.session_state["min_score"]})

            min_score = g[2].slider(
                "Minimum score", 0, max(max_score, 1), min(int(cfg_raw.get("min_score", 0)), max(max_score, 1)),
                key="min_score", on_change=remember_min_score,
                help="Hides matches with a lower score (nothing is deleted). Score = points for keywords in "
                     "title/text and preferred city.")

        # salary / working time – older searches don't have these fields yet, then they are read from the
        # stored posting text (once per search, not on every click)
        if st.session_state.get("_pay_for") != results["time"]:
            st.session_state["_pay"] = {
                j["key"]: (j.get("salary") or extract_salary(f"{j['title']}\n{j['description']}"),
                           j.get("worktime") or extract_worktime(f"{j['title']}\n{j['description']}")) for j in hits}
            st.session_state["_pay_for"] = results["time"]
        pay = st.session_state["_pay"]

        rows, below = [], 0
        for j in hits:
            st_val = status.get(j["key"], NEW_STATUS)
            text = f"{j['title']} {j['company']} {j['location']}".lower()
            if (only_new and not j["is_new"]) or (only_pref and not j["preferred"]) or st_val in hide \
                    or (query and query.lower() not in text):
                continue
            if j["score"] < min_score:
                below += 1
                continue
            years = j["years_required"]
            rows.append({
                "key": j["key"], "Status": st_val, "New": "🆕" if j["is_new"] else "",
                "Score": j["score"], "Title": title_link(j["url"], j["title"]), "Employer": j["company"],
                "Location": f"★ {j['location'] or j['preferred']}" if j["preferred"] else j["location"],
                "Posted": fmt_date(j["posted"]) or f"({fmt_date(j['first_seen'])} found)",
                "Deadline": deadline_text(j["deadline"]),
                "Salary": pay[j["key"]][0] or "–",
                "Working time": pay[j["key"]][1] or "–",
                "Experience": f"{years} yrs" if years is not None else ("unclear" if j["years_note"] else "–"),
                "PhD": j["phd_note"], "Language": (j.get("language") or "").upper(),
                "Source": j["source"],
            })
        df = pd.DataFrame(rows)
        if not df.empty:
            df = df.sort_values("Score", ascending=False, kind="stable")
        if below:
            st.caption(f":material/filter_alt: {below} matches with a score below {min_score} are hidden – "
                       "move the \"Minimum score\" slider to the left to see them.")

        if df.empty:
            st.warning("No matches for these filters.")
        else:
            edited = st.data_editor(
                df, hide_index=True, width="stretch", height=min(80 + 35 * len(df), 720),
                disabled=[c for c in df.columns if c != "Status"],
                column_order=[c for c in df.columns if c != "key"],
                column_config={
                    "Status": st.column_config.SelectboxColumn(options=STATUS_OPTIONS, width=150, required=True),
                    "New": st.column_config.TextColumn(width=45),
                    "Score": st.column_config.NumberColumn(width=55),
                    "Title": st.column_config.LinkColumn(
                        width="large", alignment="left", display_text=TITLE_MARK + "(.*)$",
                        help="Click the title to open the posting"),
                    "Language": st.column_config.TextColumn(width=70),
                    "Location": st.column_config.TextColumn(help="★ = preferred city"),
                    "Salary": st.column_config.TextColumn(
                        help="Salary range or pay scale (e.g. E 13 TV-L = public-sector pay group 13), if the "
                             "posting states one"),
                    "Working time": st.column_config.TextColumn(
                        help="Full / part time as stated in the posting – \"Full or part time\" = both possible"),
                },
                key="results_table",
            )
            changed = {r["key"]: r["Status"] or NEW_STATUS for r in edited.to_dict("records")
                       if status.get(r["key"], NEW_STATUS) != (r["Status"] or NEW_STATUS)}
            if changed:
                status.update(changed)
                STATUS_PATH.write_text(json.dumps(status, ensure_ascii=False, indent=1), encoding="utf-8")
                trackers_from_results(changed, jobs_by_key)
                if any(plain_status(v) in TO_HORIZON for v in changed.values()):
                    st.toast("Added to your horizon", icon=":material/wb_twilight:")
                if any(plain_status(v) in TO_LOG for v in changed.values()):
                    st.toast("Added to your logbook", icon=":material/sailing:")

            csv = df.drop(columns="key").assign(
                Link=df["Title"].str.split(TITLE_MARK).str[0], Title=df["Title"].str.split(TITLE_MARK).str[1])
            d1, d2, d3, d4, _ = st.columns([1, 0.55, 1, 0.9, 1.3], vertical_alignment="bottom")
            d1.download_button("Download table as CSV", icon=":material/download:",
                               data=csv.to_csv(index=False, sep=";"), file_name=f"jobs_{date.today()}.csv",
                               mime="text/csv")
            by_key = {j["key"]: j for j in hits}
            n_ai = d2.number_input("Top", 5, 200, int(cfg_raw.get("ai_review_count", 30)), step=5,
                                   help="How many of the best visible results (table order, with your filters) "
                                        "go into the AI review export")
            autosave(cfg_raw, ai_review_count=int(n_ai))
            with d3:
                ai_review_button([{**by_key[k], "employer": by_key[k]["company"]} for k in df["key"][:int(n_ai)]],
                                 "best current matches", "results")
            with d4:
                ai_matcher_button("results")

        with st.expander(f"Filtered out ({len(excl)}) – to double-check", icon=":material/filter_alt_off:"):
            st.dataframe(
                pd.DataFrame([{"Reason": j["excluded"], "Title": title_link(j["url"], j["title"]),
                               "Employer": j["company"], "Location": j["location"], "Source": j["source"]}
                              for j in excl]),
                hide_index=True, width="stretch",
                column_config={"Title": st.column_config.LinkColumn(alignment="left",
                                                                    display_text=TITLE_MARK + "(.*)$")})

        with st.expander("Info & errors of the last search", icon=":material/info:"):
            for k, v in results["stats"].items():
                if k != "errors":
                    st.write(f"**{k}:** {v}")
            for err in errors:
                st.error(err, icon=":material/error:")


# ----------------------------------------------------------------------------
# Horizon + Logbook
# ----------------------------------------------------------------------------
LINK_COL = st.column_config.LinkColumn(display_text="open ↗", width=70, help="Double-click to enter or change the address")
with tab_hz:
    hz_entries = tracker_page(
        "horizon",
        "<b>Jobs you want to apply for.</b> Set a job to <b>to apply</b> under Results and it lands here – and stays, "
        "even if it doesn't show up in later searches. Set it to <b>applied</b> and it moves on into the Logbook. "
        "Jobs you found elsewhere: add them in the empty last row. Sorted by deadline, closest first. To delete a row: "
        "tick the box on its left, then the bin icon above the table.",
        {"Status": st.column_config.SelectboxColumn(options=HZ_STATUS, width=110, default=HZ_STATUS[0],
                                                    help="applied → moves the job into the Logbook"),
         "Added on": st.column_config.DateColumn(format="DD.MM.YYYY", default=date.today(), width=100),
         "Deadline": st.column_config.DateColumn(format="DD.MM.YYYY", width=100),
         "Title": st.column_config.TextColumn(width="large"), "Link": LINK_COL,
         "Notes": st.column_config.TextColumn(width="large"),
         "Source": st.column_config.TextColumn(default="own find", width=110)})
    known = {j["key"]: j for j in (results["hits"] + results["excluded"])} if results else {}
    h1, h2, _ = st.columns([1, 0.8, 3.2])
    with h1:
        ai_review_button([{"title": e["Title"], "employer": e.get("Employer"), "location": e.get("Location"),
                           "deadline": e.get("Deadline"), "salary": e.get("Salary"), "worktime": e.get("Working time"),
                           "url": e.get("Link"), "description": known.get(e.get("key"), {}).get("description", "")}
                          for e in hz_entries], "my horizon", "horizon")
    with h2:
        ai_matcher_button("horizon")
    today = date.today().isoformat()
    for e in hz_entries:
        if e.get("Deadline") and e["Deadline"] < today:
            st.warning(f"**Deadline passed:** {e['Title']} ({e['Employer']}) – {fmt_date(e['Deadline'])}",
                       icon=":material/event_busy:")

with tab_log:
    log_entries = tracker_page(
        "log",
        "<b>All your applications in one place.</b> Set a job to <b>applied</b> or <b>interview</b> under Results "
        "(or in the Horizon) and it lands here automatically. Jobs you found elsewhere: add them in the empty last "
        "row. Newest application first. Nothing is ever removed automatically – only when you delete a row yourself "
        "(tick the box on the left of the row, then the bin icon above the table).",
        {"Status": st.column_config.SelectboxColumn(options=LOG_STATUS, width=130, default=LOG_STATUS[0]),
         "Applied on": st.column_config.DateColumn(format="DD.MM.YYYY", default=date.today(), width=105),
         "Title": st.column_config.TextColumn(width="large"), "Link": LINK_COL,
         "Deadline": st.column_config.DateColumn(format="DD.MM.YYYY", width=100),
         "Next step": st.column_config.TextColumn(help="e.g. \"interview 12.11., 10:00\", \"send references\""),
         "Follow-up on": st.column_config.DateColumn(format="DD.MM.YYYY", width=105,
                                                     help="When do you want to ask again / check?"),
         "Notes": st.column_config.TextColumn(width="large"),
         "Source": st.column_config.TextColumn(default="own find", width=110)})
    for e in log_entries:
        if e.get("Follow-up on") and e["Follow-up on"] <= date.today().isoformat() \
                and plain_status(e["Status"]) in ("applied", "interview", "no reply"):
            st.info(f"**Follow-up due:** {e['Title']} ({e['Employer']}) – planned for {fmt_date(e['Follow-up on'])}",
                    icon=":material/notifications:")


# ----------------------------------------------------------------------------
# Settings
# ----------------------------------------------------------------------------
SECTIONS = list(SECTION_ICONS)

with tab_set:
    cfg = cfg_raw
    section = st.segmented_control("Choose a section", SECTIONS, default=SECTIONS[0], key="section",
                                   format_func=lambda x: f":material/{SECTION_ICONS[x]}: {x}",
                                   label_visibility="collapsed") or SECTIONS[0]

    with st.container(border=True):
        st.subheader(section, icon=f":material/{SECTION_ICONS[section]}:")
        st.caption(":material/cloud_done: Changes are saved automatically.")

        if section == "Search terms":
            st.markdown('<p class="intro"><b>What is typed into the search box of the job boards</b> – decides which '
                        'postings are loaded at all. Each term is searched <b>separately</b> and costs time (one '
                        'request per country). Broad terms like "GIS" bring many unrelated postings. Whether a '
                        'posting fits is then decided by the <b>relevance keywords</b>.</p>', unsafe_allow_html=True)
            same = st.segmented_control(
                "How do you want to choose your search terms?", ["same", "individual"],
                default="same" if cfg.get("same_terms_everywhere") else "individual", key="terms_mode",
                format_func={"same": ":material/select_all: Same terms for all sources",
                             "individual": ":material/tune: Individual terms per source"}.get) != "individual"
            if same:
                st.caption("One list for everything: LinkedIn and Indeed in all countries and preferred cities, "
                           "StepStone, Arbeitsagentur – and own pages where **global terms** is ticked "
                           "(Sources & pages). Your individual lists are kept and come back when you switch.")
                a, b = st.columns(2)
                with a:
                    g_en = chips("Search terms – all countries and sources",
                                 cfg.get("global_terms", cfg.get("search_terms", [])), "k_global")
                with b:
                    g_de = chips("Additional German terms – only Germany, Austria, Switzerland and German job boards",
                                 cfg.get("global_terms_de", cfg.get("search_terms_de", [])), "k_global_de")
                show_estimate(cfg, same_terms_everywhere=True, global_terms=g_en, global_terms_de=g_de)
                autosave(cfg, same_terms_everywhere=True, global_terms=g_en, global_terms_de=g_de)
            else:
                a, b = st.columns(2)
                with a:
                    st.subheader("LinkedIn & Indeed – countries")
                    terms = chips("In all countries", cfg.get("search_terms", []), "k_terms")
                    terms_de = chips("Only in Germany, Austria, Switzerland", cfg.get("search_terms_de", []), "k_terms_de")
                with b:
                    st.subheader("LinkedIn & Indeed – preferred cities")
                    city = chips("In all preferred cities", cfg.get("city_search_terms", []), "k_city")
                    city_de = chips("Only in preferred cities in DE/AT/CH", cfg.get("city_search_terms_de", []),
                                    "k_city_de")
                a, b = st.columns(2)
                with a:
                    st.subheader("StepStone (Germany)")
                    stepstone = chips("Search terms", cfg.get("stepstone_terms", []), "k_stepstone",
                                      help="Very general English terms return thousands of unrelated postings on "
                                           "StepStone – German specialist terms work better.")
                with b:
                    st.subheader("Arbeitsagentur (Germany)")
                    ba = chips("Search terms", cfg.get("arbeitsagentur_terms", []), "k_ba")
                st.caption("Own pages have their own search terms – see Sources & pages.")
                show_estimate(cfg, same_terms_everywhere=False, search_terms=terms, search_terms_de=terms_de,
                              city_search_terms=city, city_search_terms_de=city_de, stepstone_terms=stepstone)
                autosave(cfg, same_terms_everywhere=False, search_terms=terms, search_terms_de=terms_de,
                         city_search_terms=city, city_search_terms_de=city_de, arbeitsagentur_terms=ba,
                         stepstone_terms=stepstone)

        elif section == "Search mode":
            mode = st.segmented_control(
                "Which postings are checked for your relevance keywords?", ["all", "title"],
                default="title" if cfg.get("title_gate") else "all", key="search_mode",
                format_func={"all": ":material/select_all: All postings (thorough)",
                             "title": ":material/bolt: Only postings with a matching title (faster)"}.get)
            gate = mode == "title"
            title_words = cfg.get("title_words") or default_title_words(cfg)
            if gate:
                st.caption("Postings whose title contains none of these words are skipped right away: they are not "
                           "opened, not checked and not listed anywhere. Words match loosely (\"data scientist\" also "
                           "finds \"Data Science\", \"Fernerkundung\" also \"Fernerkundungsspezialist\"); short words "
                           "like GIS must match exactly; \"geo*\" = every word starting with geo.")
                title_words = chips("Title words", title_words, "k_title_words")
            else:
                st.caption("Every posting that isn't excluded by its title is opened and checked – finds the most, "
                           "but loads many posting texts (LinkedIn especially).")
            show_estimate(cfg, title_gate=gate, title_words=title_words)
            autosave(cfg, title_gate=gate, **({"title_words": title_words} if gate else {}))

        elif section == "Relevance keywords":
            st.markdown('<p class="intro"><b>What is looked for in the text of every loaded posting</b> – decides '
                        'whether it ends up in your matches or is filtered out. Costs no search time, so feel free '
                        'to add many. <b>lower case</b> = also as part of a word, ignoring case · <b>CAPITALS</b> = '
                        'exactly and only as a whole word (e.g. "GIS" does not match "logistics").</p>',
                        unsafe_allow_html=True)
            strong = chips(":material/check_circle: Keywords – one match is enough", cfg["strong_terms"], "k_strong")
            weak = chips(":material/radio_button_partial: Supporting keywords – only count together with a keyword",
                         cfg["weak_terms"], "k_weak")
            profile = chips(":material/star: Bonus keywords from your profile – push matches up",
                            cfg.get("profile_terms", []), "k_profile")
            exclude = chips(":material/block: Exclude if in the job title", cfg["exclude_title_terms"], "k_excl",
                            help="Short terms (up to 6 letters) only match whole words, longer ones also parts of words.")
            autosave(cfg, strong_terms=strong, weak_terms=weak, profile_terms=profile, exclude_title_terms=exclude)

        elif section == "Requirements":
            st.markdown('<p class="intro">When a job is filtered out.</p>', unsafe_allow_html=True)
            max_years = st.slider("Maximum years of experience required", 0, 10, int(cfg["max_years_experience"]),
                                  help="More required → filtered out. Not mentioned → stays in.")
            max_age = st.slider("Maximum age of the posting (days)", 1, 60, int(cfg["max_age_days"]),
                                help="Older → filtered out, unless the application deadline is still open.")
            phd = st.toggle("Exclude jobs that require a completed PhD", cfg.get("exclude_if_phd_required", True))
            min_score_rule = st.slider(
                "Minimum score – below this, jobs are filtered out (0 = off)", 0, 30, int(cfg.get("min_score_filter", 0)),
                help="Fixed rule for every search: matches with a lower score end up under \"Filtered out\". The "
                     "slider above the results table only hides them. Score: +5 per keyword in the title, +3 per "
                     "keyword in the text, +2 per bonus keyword, +1 per supporting keyword, + preferred-city bonus.")
            autosave(cfg, max_years_experience=max_years, max_age_days=max_age, exclude_if_phd_required=phd,
                     min_score_filter=min_score_rule)

        elif section == "Language":
            st.markdown('<p class="intro">Which languages a posting may be in. Others are filtered out. Bilingual '
                        'postings stay in if an allowed language is well represented. Very short postings are not '
                        'checked.</p>', unsafe_allow_html=True)
            langs = st.pills("Allowed languages", list(LANGUAGES), selection_mode="multi",
                             default=cfg.get("allowed_languages", DEFAULT_LANGUAGES), format_func=LANGUAGES.get)
            autosave(cfg, allowed_languages=list(langs))

        elif section == "Locations":
            st.markdown('<p class="intro">Untick <b>active</b> = skip for now · <b>delete</b>: tick the box at the '
                        'very left of a row (or several), then click the bin icon that appears above the table · add '
                        'new rows at the bottom of the table.</p>', unsafe_allow_html=True)

            def all_active(field_name: str, value: bool) -> None:
                cfg[field_name] = [{**r, "enabled": value} for r in cfg.get(field_name) or []]
                save_config(cfg)
                st.session_state["saved"] = True

            st.subheader("Countries")
            a, b, _ = st.columns([1, 1, 4])
            a.button("All active", icon=":material/check_box:", key="locs_all", on_click=all_active,
                     args=("locations", True), width="stretch")
            b.button("None active", icon=":material/check_box_outline_blank:", key="locs_none", on_click=all_active,
                     args=("locations", False), width="stretch")
            loc_cols = ["enabled", "name", "linkedin", "indeed", "indeed_location", "arbeitsagentur"]
            base, base_key = editor_base("locs", cfg["locations"], lambda: records_to_table(cfg["locations"], loc_cols))
            loc_df = st.data_editor(base, num_rows="dynamic", hide_index=True,
                                    width="stretch", key=base_key, column_config={
                                        "enabled": st.column_config.CheckboxColumn("active", default=True),
                                        "name": "Name", "linkedin": "LinkedIn location",
                                        "indeed": st.column_config.TextColumn(
                                            "Indeed country", help="English, lower case: germany, netherlands, uk …"),
                                        "indeed_location": "City (optional)",
                                        "arbeitsagentur": st.column_config.CheckboxColumn("Arbeitsagentur")})
            st.subheader("Preferred cities", icon=":material/star:")
            st.caption("Searched extra, highlighted with ★ and ranked higher. \"also counts\": other spellings or "
                       "places nearby.")
            a, b, _ = st.columns([1, 1, 4])
            a.button("All active", icon=":material/check_box:", key="prefs_all", on_click=all_active,
                     args=("preferred_locations", True), width="stretch")
            b.button("None active", icon=":material/check_box_outline_blank:", key="prefs_none", on_click=all_active,
                     args=("preferred_locations", False), width="stretch")
            pref_cols = ["enabled", "name", "country", "indeed", "aliases", "search"]
            base, base_key = editor_base("prefs", cfg.get("preferred_locations"),
                                         lambda: records_to_table(cfg.get("preferred_locations"), pref_cols, ["aliases"]))
            pref_df = st.data_editor(base, num_rows="dynamic", hide_index=True, width="stretch", key=base_key,
                                     column_config={
                                         "enabled": st.column_config.CheckboxColumn("active", default=True),
                                         "name": "City", "country": st.column_config.TextColumn("Country (English)"),
                                         "indeed": st.column_config.TextColumn("Indeed country"),
                                         "aliases": st.column_config.TextColumn("also counts (comma-separated)",
                                                                                width="large"),
                                         "search": st.column_config.TextColumn("Search name (if different)")})
            bonus = st.slider("Bonus points for preferred cities", 0, 30, int(cfg.get("preferred_bonus", 5)))
            locs = table_to_records(loc_df, bool_cols=("enabled", "arbeitsagentur"))
            prefs = table_to_records(pref_df, list_cols=("aliases",), bool_cols=("enabled",))
            show_estimate(cfg, locations=locs, preferred_locations=prefs)
            autosave(cfg, locations=locs, preferred_locations=prefs, preferred_bonus=bonus)

        elif section == "Sources & pages":
            st.subheader("Sources")
            src = dict(cfg["sources"])
            on = st.pills("Active sources", list(SOURCE_LABELS), selection_mode="multi", format_func=SOURCE_LABELS.get,
                          default=[k for k in SOURCE_LABELS if src.get(k)])
            a, b = st.columns(2)
            per_query = a.slider("Results per search request", 5, 100, int(cfg["results_per_query"]),
                                 help="Fewer = faster. LinkedIn sorts by relevance, the last results usually fit least.")
            pause = b.slider("Pause between requests (sec)", 0, 20, int(cfg["pause_seconds"]))
            li_bool = b.toggle(
                "LinkedIn: combine search terms (boolean OR)", cfg.get("linkedin_boolean", False),
                help="Instead of one LinkedIn search per term, one search per country/city with all terms joined "
                     "by OR – much faster. LinkedIn then returns the best matches over all terms together, so rare "
                     "terms can get fewer results. Indeed and Glassdoor are not affected.")
            li_bool_n = b.slider("LinkedIn results per combined search", 20, 200,
                                 int(cfg.get("linkedin_boolean_results", 100)), step=10, disabled=not li_bool,
                                 help="10 per page; the last ones usually fit least.")
            text_min = a.slider("Max. time for loading LinkedIn posting texts (min)", 2, 40,
                                int(cfg.get("linkedin_text_minutes", 12)),
                                help="LinkedIn only allows ~1 request per second. The most promising postings come "
                                     "first (keyword in the title, preferred city, specific search terms). Whatever "
                                     "is left appears under \"Filtered out\" as \"not checked\".")
            st.subheader("Own pages")
            st.caption("Career pages and job portals you want to watch. Type: html (list of links) · rss · workday · "
                       "bamboohr · greenhouse (board + departments) · recruitee · sections (everything on one page) "
                       "· jobs_admin_ch · jobboerse_at · bite · karriere_nrw · niedersachsen · hessen (state job portals, search "
                       "terms in \"Search terms for {q}\"). {q} in the URL is replaced by each search term in "
                       "\"Search terms for {q}\". See the README for how to add a page.")
            page_cols = ["enabled", "name", "type", "url", "link_pattern", "queries", "use_global_terms", "location", "max_links",
                         "board", "department_ids", "section_tag", "section_pattern"]
            base, base_key = editor_base("pages", cfg.get("custom_pages"),
                                         lambda: records_to_table(cfg.get("custom_pages"), page_cols,
                                                                  ["queries", "department_ids"]))
            pages_df = st.data_editor(base, num_rows="dynamic", hide_index=True, width="stretch", key=base_key,
                                      column_config={
                                          "enabled": st.column_config.CheckboxColumn("active", default=True),
                                          "name": "Name",
                                          "type": st.column_config.SelectboxColumn(
                                              "Type", default="html",
                                              options=["html", "rss", "workday", "bamboohr", "greenhouse", "recruitee",
                                                       "sections", "jobs_admin_ch", "jobboerse_at", "bite", "karriere_nrw",
                                                       "niedersachsen", "hessen", "metajob"]),
                                          "url": st.column_config.TextColumn("URL", width="large"),
                                          "link_pattern": st.column_config.TextColumn("Link pattern"),
                                          "queries": st.column_config.TextColumn("Search terms for {q}",
                                                                                 help="comma-separated"),
                                          "use_global_terms": st.column_config.CheckboxColumn(
                                              "global terms", default=False,
                                              help="Use the common search terms (Search terms → Same terms for all "
                                                   "sources) instead of this page's own terms. Leave unticked for "
                                                   "pages that need something special in {q}, e.g. page numbers."),
                                          "location": "Location",
                                          "max_links": st.column_config.NumberColumn("max. postings", min_value=1, step=1)})
            show_estimate(cfg, sources={**src, **{k: (k in on) for k in SOURCE_LABELS}}, results_per_query=per_query,
                          linkedin_text_minutes=text_min, linkedin_boolean=li_bool, linkedin_boolean_results=li_bool_n,
                          custom_pages=table_to_records(pages_df, list_cols=("queries", "department_ids"),
                                                        bool_cols=("enabled", "use_global_terms")))
            src.update({k: (k in on) for k in SOURCE_LABELS})
            pages = table_to_records(pages_df, list_cols=("queries", "department_ids"),
                                     bool_cols=("enabled", "use_global_terms"))
            # keep special settings the table doesn't show (e.g. access keys)
            old = {p["name"]: p for p in cfg.get("custom_pages", [])}
            for i, p in enumerate(pages):
                hidden = {k: v for k, v in old.get(p["name"], {}).items() if k not in page_cols}
                pages[i] = p = {**hidden, **p}
                if "max_links" in p:
                    p["max_links"] = int(p["max_links"])
            autosave(cfg, sources=src, results_per_query=per_query, pause_seconds=pause, custom_pages=pages,
                     linkedin_text_minutes=text_min, linkedin_boolean=li_bool, linkedin_boolean_results=li_bool_n)

        elif section == "General":
            field = st.text_input("Field (used as the page title)", cfg.get("field", ""),
                                  help=f"The page is called \"{APP_NAME} – <field>\".")
            st.subheader("Sound", icon=":material/volume_up:")
            sounds = [""] + finish_sounds()
            current = cfg.get("finish_sound", "ship_horn.wav")
            a, b = st.columns([3, 1], vertical_alignment="bottom")
            sound = a.selectbox("Sound when a search is finished", sounds,
                                index=sounds.index(current) if current in sounds else 0,
                                format_func=lambda s: s.rsplit(".", 1)[0].replace("_", " ").capitalize() if s
                                else "No sound",
                                help="To use your own sound, put a .wav file into the folder \"assets\" of the "
                                     "program – it then appears in this list.")
            if b.button("Play", icon=":material/play_arrow:", disabled=not sound):
                play_finish_sound({"finish_sound": sound})
            st.caption("To start over with the setup questionnaire, delete the file config.yaml in the program "
                       "folder and reload the page.")
            autosave(cfg, field=field.strip(), finish_sound=sound)


# ----------------------------------------------------------------------------
# Footer
# ----------------------------------------------------------------------------
st.markdown(f'<p class="credit">© 2026 Raffaella Frank · {APP_NAME}</p>', unsafe_allow_html=True)
