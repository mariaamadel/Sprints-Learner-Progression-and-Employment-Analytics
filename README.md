Sprints learner progression and employment analytics: a Python pipeline that cleans raw LMS logs into a SQLite star schema, with SQL insight queries and a tactical Excel view.

# Sprints Learner Progression & Employment Analytics System

Sprints Data Analysis track, Sprint 4 - graduation project. Sprints' learner progression data sits in raw LMS
exports: nothing joins a learner to their cohort, their scores or their employment outcome, so cohort health is
invisible until a cohort ends and top talent is found by asking tutors. This is the automated pipeline that
turns those exports into a queryable system.

## What is in here

| File | What it is |
| --- | --- |
| `src/data_processor.py` | The pipeline. OOP with a `DataProcessor` base class and an `LMSDataProcessor` subclass that overrides `clean_record`; per-row `try`/`except`; the weighted Employer Readiness Score with explicit operator precedence; modulus bucketing into study groups; SQLite loading with row-by-row inserts and a commit. Standard library only. |
| `src/sql_queries.sql` | Eight analysis queries: cohort health, employer outcomes, top talent for hiring partners, at-risk learners in the Cairo and Riyadh cohorts, at-risk share per cohort, study-group balance, score-band distribution, and a referential-integrity check that returns 0 orphans. |
| `data/sprints_analytics.db` | The populated SQLite database: `fact_learner_performance` plus `dim_learners`, `dim_cohorts`, `dim_dates`, `dim_assignment_types`. 5,136 learners across 4 cohorts. |
| `data/sprints_raw_learner_logs.csv` | The client's raw export, unmodified. |
| `dashboards/sprints_tactical_dashboard.xlsx` | The internal tactical view for the Success Team: cohort KPIs with conditional formatting and a chart, plus a 500-row at-risk triage list. |
| `docs/sprints_methodology_report.pdf` | The written report: problem, approach, the scoring algorithm and its precedence, the star schema, findings and limitations. |
| `docs/sprints_final_presentation.pptx` | The 8-slide deck for Sprints management. |
| `dashboards/Sprints_Learner_Analytics/` | The Power BI Project (PBIP): the semantic model in TMDL over the SQLite star schema - five tables, three relationships, the seven DAX measures - plus a report definition stub. Open `Sprints_Learner_Analytics.pbip` in Power BI Desktop. |

## How to run it

```bash
python3 src/data_processor.py
```

Python 3.8+, standard library only - no pandas, no third-party packages. It reads
`data/sprints_raw_learner_logs.csv`, rebuilds `data/sprints_analytics.db` from scratch, and prints the run
counts. Expect:

```
raw rows read      : 5200
rejected rows      : 20
learners kept      : 5136
readiness score    : top 96.25, median 79.47, bottom 0.00
rows loaded        : 5136 into data/sprints_analytics.db
```

To query the database:

```bash
sqlite3 data/sprints_analytics.db < src/sql_queries.sql
```

## What the pipeline does to the data

| Problem in the export | Rule applied |
| --- | --- |
| 20 rows with no `learner_id` | rejected and counted; a learner with no identity cannot be tracked |
| Blank scores (183 assignment, 132 quiz, 119 attendance, 55 engagement) | set to 0 and the missing field named in that learner's risk reason - the learner is kept, not deleted |
| Units inside numbers (`1090 mins`) | stripped to the number |
| Attendance as `0.95` or `98%` | both read as a percentage |
| Cohort typed four ways (`Cairo_Data_01`, `Cairo-Data-01`, `cairo data 01`, `CAIRO_DATA_01`) | normalised to one of 4 cohorts |
| `Matched, Fawry` mixing status and employer | split into `match_status` and `employer` |
| Retakes (same learner twice) | higher assignment score wins; the override only moves upwards |

## Results

5,136 learners, 1,423 matched to an employer, 813 carrying at least one at-risk signal (15.8%), average
readiness 77.7. Cohort averages sit between 77.2 and 78.2, so the useful differences are inside a cohort, not
between cohorts - which is why the at-risk list, not the cohort average, is the operational tool.

## The Power BI deliverable

`sprints_executive_dashboard.pbix` is **not** included. That binary can only be produced by Power BI Desktop,
and a fabricated one would fail to open for the reviewer. The PBIP folder in `dashboards/` is the open,
text-based equivalent: Desktop opens `Sprints_Learner_Analytics.pbip` directly, the model is fully defined in
TMDL against the SQLite file (five tables, three relationships, seven measures including `Avg Readiness`,
`At Risk %` and `Placement Rate %`), and the report page is built from the design in the methodology report.
The TMDL was hand-authored rather than exported from Desktop, so it is complete and readable but has not been
verified to open cleanly.

The 3-5 minute recorded walkthrough is **provided separately**, not omitted.
