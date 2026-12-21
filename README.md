# Huntr: cyber job map (checkpoint 1)

Finds entry-level US cybersecurity postings, removes the ones you can't take, and shows the rest on a 3D map grouped into zones (SOC, AppSec, Cloud, Identity, GRC and so on). Every job links straight to the employer's own application page.

## Run it on Windows

1. Install Python 3.9 or newer from python.org (tick "Add python.exe to PATH"). Nothing else is needed: the aggregator uses only the standard library and the 3D library is bundled in `portal/vendor`.
2. Double-click `run.bat`. It collects fresh postings (about a minute) and opens `portal/index.html` in your browser.
3. To only look at the last results without refreshing, open `portal/index.html` directly.

The first time you run it, `run.bat` also creates a Windows task called **huntr scan** that refreshes the postings at 8 AM and 8 PM in the background (no window, about a minute of CPU; if the PC was off it runs as soon as it's back on). The 8 PM scan also commits the day's results (`data/state.json`, `data/jobs.json`, `portal/data.js`) and pushes them to GitHub, so every device that pulls gets them. The scan log is in `data/scan.log`; refresh the portal page to see new results. If the PC is off all evening, that day's results are pushed the next time a scan or `run.bat` runs. To push results by hand: `py scheduled_scan.py --commit`. To remove the task: `Unregister-ScheduledTask -TaskName "huntr scan" -Confirm:$false` in PowerShell.

Everything runs on your PC: GitHub only stores the code and the daily results (no GitHub Actions).

### Setting up another device

1. Install Python 3.9+ and Git, then `git clone https://github.com/AR423/huntr` and sign in to GitHub when Git asks (needed for the evening push).
2. Copy these private files from your main PC; they are never on GitHub: `config/secrets.json` (JSearch key) and the `config/resume/` folder (master resume, zone wording, template), and `data/applications.json` (your application table).
3. Double-click `run.bat`. If two devices both run the evening scan, the later one pulls first and its newer results win.

## Where the jobs come from

| Source | How | Why |
|---|---|---|
| SimplifyJobs New-Grad list (GitHub) | Structured JSON, refreshed daily | Curated new-grad roles with citizenship and sponsorship flags |
| Greenhouse, Lever, Ashby employer boards | Public, unauthenticated job feeds | Freshest data and the employer's real apply link |

Employer boards are found automatically from links in the SimplifyJobs, vanshb03, speedyapply and jobright GitHub lists (about 1,900 boards), plus the security companies listed in `config/companies.json`. Add any company there by its board slug.

## LinkedIn and Google Jobs (JSearch)

* **JSearch** returns Google for Jobs results, which include LinkedIn, Indeed and employer postings, through a licensed API. To turn it on, get a free key (200 requests a month) at openwebninja.com, then create `config/secrets.json` containing `{"jsearch_api_key": "YOUR_KEY"}`. If your key comes from RapidAPI instead, set `"provider": "rapidapi"` under `jsearch` in `config/profile.json`. huntr spreads 180 requests evenly over the month. `secrets.json` is git-ignored, so the key never goes to GitHub.
* **LinkedIn public search** is a logged-out search that only runs on your PC. If LinkedIn blocks it, it pauses for 1, 2, 4 and then 7 days. If LinkedIn refuses the very first request twice, the search switches itself off.
* Every lead is looked up on the employer's own job board. When it's found there, you get the direct apply link and a badge saying where else it was advertised. When it isn't found and the only link is a job board, the job is flagged "Only on job boards" and ranked lower. Staffing-agency posts are dropped.

## What gets filtered out (config/profile.json)

* Not a cyber role, or a physical-security / chip "SoC" role
* Senior, Staff, Lead, Principal, Manager, Architect, III/IV titles
* More than `max_years_required` (2) years in the required qualifications
* US citizenship, security clearance, Public Trust, polygraph
* ITAR / export control / "U.S. person"
* "Will not sponsor now or in the future" (turn off with `exclude_no_sponsorship: false`)
* Located outside the US
* Older than `max_age_days` (60)

Every excluded posting and the sentence that excluded it are written to `data/excluded.json`, so you can check the filters aren't too strict.

Softer issues are kept but flagged in the portal: DoD 8570/8140, defense contractors, "must be authorized to work" with no sponsorship clause, staffing/C2C wording, "II" titles.

## Using the portal

* **My skills**: type your skills and certs. Jobs that ask for them rank higher and get bigger dots; matching skills are highlighted in each posting.
* **Zones**: click a zone's big dot to show only that zone. Yellow lines join postings with similar descriptions.
* **Save / Dismiss**: kept in your browser, so dismissed jobs drop out of view next time.
* **Applied**: adds the job to the **Applications** table (button in the top bar) with today's date. Change its status there to In process, Accepted or Rejected. The table is saved in `data/applications.json` on your PC and never goes to GitHub, so back it up or copy it yourself. It needs huntr running (`run.bat`); jobs marked while it is off are added the next time you open the portal.
* **List**: the same results as a ranked list.

## Resumes for each job (checkpoint 4)

Open a job in the portal and click **Tailor my resume**. You get two one-page resumes in your resume's layout, both built only from what is in your resume and CV:

* **Ready-made zone resume**: one per zone (SOC, GRC, Cloud and so on), with hand-picked projects in the best order and a summary and bullets reworded for that kind of role. Ready instantly, no API key or cost. Saved in `output/resumes/zones/`.
* **Tailored to this posting**: starts from the zone's wording, then scores every project, bullet, skill and course against the posting, keeps the best four projects in order of relevance, reorders skills and coursework, names the role in the summary and trims to one page. Free and offline too. Saved in `output/resumes/`.

Every reworded line is fact-checked against your master resume: a line that adds a number, tool or skill that isn't in your resume or CV is thrown out and your original line is kept. The portal lists each changed line next to the original. When Word or LibreOffice is installed a PDF is made too and the page count is checked.

Setup and files:

1. `run.bat` installs the packages in `requirements.txt` and opens the portal at http://127.0.0.1:8765 (a small local server; close its window to stop it). Opening `portal/index.html` directly still lets you download the ready-made zone resumes, but not tailor to a posting.
2. Your content is in `config/resume/master_resume.json` (from your resume and CV), the zone picks and wording in `config/resume/zones.json`, and the layout in `config/resume/template.docx`. All three are git-ignored because they hold your details. To add a project, add it to `master_resume.json`; nothing else is ever used.
3. Optional: with a Claude API key (`"anthropic_api_key"` in `config/secrets.json`) a checkbox appears to also reword lines for the exact posting. It costs a few cents per resume and is off unless you add a key.

Command line: `py tailor.py JOB_KEY` (key from `data/jobs.json`), `py tailor.py --text posting.txt --company X --title Y`, or `py tailor.py --zones` to rebuild the zone resumes.

## Next checkpoints

* Workday tenants (banks, healthcare, big enterprises run most SOC hiring there)
* Employer sponsorship history from DOL LCA data, to rank by real H-1B record
* Resume upload for gap analysis per job
* Android app on top of the same data
