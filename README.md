<p align="center"><img src="assets/job_lighthouse.png" alt="The Job Lighthouse logo" width="160"></p>

# The Job Lighthouse

**One search instead of twenty browser tabs.** The Job Lighthouse searches LinkedIn, Indeed, Glassdoor,
StepStone, the German Federal Employment Agency, public-sector job portals and any career pages you add,
with your own search terms, countries and cities. It filters out what doesn't fit, ranks the rest by
relevance and shows everything in one table on a local web page. Then it helps you track the jobs you want
to apply for and the applications you have sent.

It runs entirely on your own computer: no account, no subscription, no server. Your settings and results
never leave your machine.

<!-- Screenshots: put images into a folder "screenshots" and uncomment these lines
<p align="center"><img src="screenshots/results.png" alt="Results table" width="800"></p>
-->

## Features

**Search**
- Many sources in one run: LinkedIn, Indeed, Glassdoor, StepStone, Arbeitsagentur (Germany) and your own
  list of career pages and job portals: university and company pages, RSS feeds, EURAXESS, Workday,
  Greenhouse, Recruitee and BambooHR boards, and several public-sector portals in Germany, Austria and
  Switzerland.
- Search terms in several languages, used per country (e.g. German terms in Germany, Austria and Switzerland).
- Preferred cities get their own extra searches and are highlighted in the results.
- Optional boolean mode for LinkedIn: all terms joined with OR, which makes a full run much faster.
- Runs in the background: you can keep using the app while it searches, with live progress and a time estimate.
- Known postings from the last run are taken over instead of being opened again, so repeated searches are faster.

**Filtering and ranking**
- Relevance score from your keywords (title and posting text), with supporting keywords that only count
  together with a main keyword.
- Excludes unwanted titles (e.g. "senior", "internship"), fuzzy title matching, language detection.
- Extracts deadlines, salary and working time from the posting text where available.
- Everything filtered out stays visible in a separate list, with the reason, so nothing is lost silently.

**Tracking**
- **Results:** mark jobs as *to apply*, *applied*, *interview*, *rejected* or *not relevant*; the status is kept
  across searches.
- **Horizon:** the jobs you want to apply for, sorted by deadline, with warnings for deadlines that have passed.
- **Logbook:** your sent applications and how they went.
- CSV export of every table, and an export of the best matches as a text file for an AI review
  (e.g. with Claude or another assistant, together with your CV).

**Setup**
- A short questionnaire on first start creates your search; everything can be changed later under *Settings*.
- Settings are saved automatically; the run-time estimate updates live while you change them.

## Installation (Windows)

1. Install **Python 3.10 or newer** from [python.org](https://www.python.org/downloads/) and tick
   *"Add python.exe to PATH"* during the installation.
2. Download this repository (green **Code** button → *Download ZIP*) and unzip it.
3. Double-click **`install.bat`**. It creates a private Python environment in the subfolder `.venv`, installs the
   required packages and puts a *The Job Lighthouse* shortcut on your desktop.
4. Start the app with the desktop shortcut (or `start.bat`). Your browser opens the page; keep the black window
   open while you use it.

**macOS / Linux:** create an environment and start the app by hand:

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/streamlit run app.py
```

`run_search.bat` runs a search without the web page, e.g. from the Windows Task Scheduler.

## Your data

Everything personal is stored as plain files in the program folder and is excluded from Git
(see `.gitignore`): `config.yaml` (your settings), `results/`, `status.json`, `horizon.json`,
`applications.json`, `seen_jobs.json` and `highscore.json`.

Optional: put `.wav` files into the folder `assets` to choose a sound that plays when a search has finished
(Windows).

## Built with

Python · [Streamlit](https://streamlit.io) · [python-jobspy](https://github.com/speedyapply/JobSpy) ·
pandas · Requests · Beautiful Soup

## Please note

This tool is meant for personal job searching. It reads publicly visible job listings, slowly and with pauses
between requests. Please respect the terms of use of the job sites you search, and don't use it for bulk
collection or commercial purposes. Job sites change their pages from time to time, so a source may stop
working until it is adapted.

## License

[MIT](LICENSE) © 2026 Raffaella Frank
