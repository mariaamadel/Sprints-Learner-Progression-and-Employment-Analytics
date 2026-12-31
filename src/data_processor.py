#!/usr/bin/env python3
"""
data_processor.py - Sprints learner progression pipeline.

Reads the raw LMS export, cleans it with an object-oriented pipeline, computes an
Employer Readiness Score per learner, and loads the result into a SQLite star
schema.

Standard library only: csv, sqlite3, os, sys, datetime. No pandas, no third-party
libraries, as the brief requires.

Run:  python3 src/data_processor.py
"""
from __future__ import annotations

import csv
import os
import sqlite3
import sys
from datetime import date, datetime

RAW_PATH = os.path.join("data", "sprints_raw_learner_logs.csv")
DB_PATH = os.path.join("data", "sprints_analytics.db")

STATUS_KEYWORDS = ("matched", "unmatched", "pending", "dropped", "tbd")


# ---------------------------------------------------------------------------
# 1. OOP foundation: a base processor and a subclass that overrides it
# ---------------------------------------------------------------------------
class DataProcessor:
    """Base class for anything that turns a raw row into a clean record.

    `clean_record` is declared here and left unimplemented on purpose: the base
    class fixes the interface every processor must satisfy, and each subclass
    supplies the logic for its own source system.
    """

    source_name = "generic"

    def clean_record(self, row):
        """Return a cleaned dict for one raw row. Subclasses override this."""
        raise NotImplementedError(
            "%s must implement clean_record()" % type(self).__name__
        )

    def process(self, rows):
        """Clean a batch, skipping (and counting) the rows that cannot be fixed."""
        clean, rejected = [], 0
        for row in rows:
            try:
                clean.append(self.clean_record(row))
            except (ValueError, KeyError, TypeError) as error:
                rejected += 1
                print("  [skip] %s" % error)
        return clean, rejected


class LMSDataProcessor(DataProcessor):
    """Processor for the Sprints LMS export.

    This is the polymorphism the brief asks for: the same `clean_record` call
    does different work depending on which processor is holding the row.
    """

    source_name = "sprints_lms"

    @staticmethod
    def _to_float(value, field, low=0.0, high=100.0):
        """Parse a number that may arrive as text, a percentage, or blank."""
        if value is None:
            raise ValueError("%s is missing" % field)
        text = str(value).strip()
        if text == "":
            raise ValueError("%s is blank" % field)
        # Values such as "1090 mins" carry a unit; keep the number.
        text = "".join(ch for ch in text if ch.isdigit() or ch in ".-%")
        if text.endswith("%"):
            number = float(text[:-1])
        else:
            number = float(text)
            # An attendance rate written as 0.95 means 95 per cent.
            if field == "attendance_rate" and number <= 1.0:
                number *= 100.0
        if not (low <= number <= high):
            raise ValueError("%s out of range: %s" % (field, text))
        return number

    @staticmethod
    def _clean_cohort(value):
        """'Cairo-Data-01' and 'Cairo_Data_01' are the same cohort."""
        text = str(value or "").strip()
        if not text:
            raise ValueError("cohort_id is blank")
        # "Cairo-Data-01", "cairo data 01" and "CAIRO_DATA_01" are one cohort.
        parts = [part for part in text.replace("-", "_").replace(" ", "_").split("_") if part]
        return "_".join(part.capitalize() for part in parts)

    @staticmethod
    def _clean_status(value):
        """Split 'Matched, Fawry' into a status and an employer name."""
        text = str(value or "").strip()
        if not text:
            return "Unknown", None
        if "," in text:
            status, employer = [part.strip() for part in text.split(",", 1)]
            return status.title(), employer
        lowered = text.lower()
        if any(keyword in lowered for keyword in STATUS_KEYWORDS):
            return text.title(), None
        return "Unknown", text

    def clean_record(self, row):
        learner_id = str(row.get("learner_id") or "").strip()
        if not learner_id:
            raise ValueError("learner_id is blank")

        gaps = []

        def optional(field, low=0.0, high=100.0):
            """A blank score is a data gap, not a reason to drop the learner."""
            try:
                return self._to_float(row.get(field), field, low=low, high=high)
            except ValueError:
                gaps.append(field)
                return 0.0

        assignment = optional("assignment_score")
        quiz = optional("quiz_score")
        attendance = optional("attendance_rate")
        engagement = optional("platform_engagement_time", low=0.0, high=100000.0)
        status, employer = self._clean_status(row.get("employer_match_status"))

        return {
            "learner_id": learner_id,
            "cohort_id": self._clean_cohort(row.get("cohort_id")),
            "assignment_score": assignment,
            "quiz_score": quiz,
            "attendance_rate": attendance,
            "engagement_minutes": engagement,
            "match_status": status,
            "employer": employer,
            "data_gaps": gaps,
        }


# ---------------------------------------------------------------------------
# 2. Ingestion and the scoring algorithm
# ---------------------------------------------------------------------------
class LearnerIngestor:
    """Reads the raw CSV and keeps one best record per learner.

    If a learner appears twice (a retake, or a second export), the record with
    the higher assignment score wins - the retake overrides the original, but
    only upwards.
    """

    def __init__(self, path, processor=None):
        self.path = path
        self.processor = processor or LMSDataProcessor()
        self.raw_count = 0
        self.rejected = 0
        self.overridden = 0
        self.learners = {}          # dict: learner_id -> clean record

    def read_rows(self):
        """Read the CSV into a list of dicts, raising a clear error if missing."""
        if not os.path.exists(self.path):
            raise FileNotFoundError(
                "The LMS export was not found at %s" % self.path
            )
        with open(self.path, "r", encoding="utf-8", newline="") as handle:
            rows = list(csv.DictReader(handle))
        self.raw_count = len(rows)
        return rows

    def ingest(self):
        rows = self.read_rows()
        clean, self.rejected = self.processor.process(rows)
        for record in clean:
            key = record["learner_id"]
            existing = self.learners.get(key)
            if existing is None:
                self.learners[key] = record
            elif record["assignment_score"] > existing["assignment_score"]:
                self.learners[key] = record
                self.overridden += 1
        return self.learners


def employer_readiness_score(record):
    """Weighted score, 0-100.

    Weights: assignment 40%, quiz 30%, attendance 20%, engagement 10%.

    The parentheses are load-bearing. Python evaluates multiplication before
    addition, so the weights must sit inside the products, and the engagement
    term is normalised against a 2,400-minute ceiling before it is weighted.
    """
    engagement_component = min(record["engagement_minutes"] / 2400.0, 1.0) * 100.0
    score = (
        (record["assignment_score"] * 0.40)
        + (record["quiz_score"] * 0.30)
        + (record["attendance_rate"] * 0.20)
        + (engagement_component * 0.10)
    )
    return float(round(score, 2))


def study_group(score):
    """Bucket learners into study groups with the modulus operator.

    floor(score) % 3 gives three groups, and the same learner always lands in
    the same group for the same score.
    """
    remainder = int(score) % 3
    return {0: "Group A", 1: "Group B", 2: "Group C"}[remainder]


def risk_flag(record, score):
    """A learner is at risk if any single signal is weak, not just the average."""
    reasons = []
    if record["attendance_rate"] < 70:
        reasons.append("attendance below 70%")
    if record["assignment_score"] < 60:
        reasons.append("assignment score below 60")
    if record["engagement_minutes"] < 400:
        reasons.append("engagement below 400 minutes")
    if record["match_status"] == "Dropped Out":
        reasons.append("marked dropped out")
    if record.get("data_gaps"):
        reasons.append("missing " + ", ".join(record["data_gaps"]))
    return "; ".join(reasons) if reasons else None


# ---------------------------------------------------------------------------
# 3. SQLite persistence - star schema
# ---------------------------------------------------------------------------
SCHEMA = """
DROP TABLE IF EXISTS fact_learner_performance;
DROP TABLE IF EXISTS dim_learners;
DROP TABLE IF EXISTS dim_cohorts;
DROP TABLE IF EXISTS dim_assignment_types;
DROP TABLE IF EXISTS dim_dates;

CREATE TABLE dim_cohorts (
    cohort_key   INTEGER PRIMARY KEY,
    cohort_id    TEXT NOT NULL UNIQUE,
    city         TEXT NOT NULL,
    programme    TEXT NOT NULL,
    start_month  TEXT NOT NULL
);

CREATE TABLE dim_learners (
    learner_key  INTEGER PRIMARY KEY,
    learner_id   TEXT NOT NULL UNIQUE
);

CREATE TABLE dim_assignment_types (
    type_key     INTEGER PRIMARY KEY,
    type_name    TEXT NOT NULL UNIQUE,
    weight_pct   REAL NOT NULL
);

CREATE TABLE dim_dates (
    date_key     INTEGER PRIMARY KEY,
    full_date    TEXT NOT NULL,
    year         INTEGER NOT NULL,
    month        INTEGER NOT NULL,
    month_name   TEXT NOT NULL
);

CREATE TABLE fact_learner_performance (
    performance_key   INTEGER PRIMARY KEY,
    learner_key       INTEGER NOT NULL REFERENCES dim_learners (learner_key),
    cohort_key        INTEGER NOT NULL REFERENCES dim_cohorts (cohort_key),
    date_key          INTEGER NOT NULL REFERENCES dim_dates (date_key),
    assignment_score  REAL NOT NULL,
    quiz_score        REAL NOT NULL,
    attendance_rate   REAL NOT NULL,
    engagement_minutes REAL NOT NULL,
    readiness_score   REAL NOT NULL,
    study_group       TEXT NOT NULL,
    match_status      TEXT NOT NULL,
    employer          TEXT,
    risk_reason       TEXT
);
"""


def load(learners, db_path=DB_PATH):
    """Create the schema, insert the rows one by one, and commit."""
    os.makedirs(os.path.dirname(db_path) or ".", exist_ok=True)
    connection = sqlite3.connect(db_path)
    cursor = connection.cursor()
    try:
        cursor.executescript(SCHEMA)

        cohorts = {}
        for record in learners.values():
            cohort_id = record["cohort_id"]
            if cohort_id not in cohorts:
                parts = (cohort_id.split("_") + ["Unknown", "Programme", "00"])[:3]
                city, programme, month = parts
                cohorts[cohort_id] = len(cohorts) + 1
                cursor.execute(
                    "INSERT INTO dim_cohorts (cohort_key, cohort_id, city, programme, start_month) "
                    "VALUES (?, ?, ?, ?, ?)",
                    (cohorts[cohort_id], cohort_id, city.title(), programme.title(), month),
                )

        for key, (name, weight) in enumerate(
            (("Assignment", 40.0), ("Quiz", 30.0), ("Attendance", 20.0), ("Engagement", 10.0)), start=1
        ):
            cursor.execute(
                "INSERT INTO dim_assignment_types (type_key, type_name, weight_pct) VALUES (?, ?, ?)",
                (key, name, weight),
            )

        today = date.today()
        cursor.execute(
            "INSERT OR IGNORE INTO dim_dates (date_key, full_date, year, month, month_name) "
            "VALUES (?, ?, ?, ?, ?)",
            (int(today.strftime("%Y%m%d")), today.isoformat(), today.year, today.month,
             today.strftime("%B")),
        )

        inserted = 0
        for index, record in enumerate(sorted(learners.values(), key=lambda r: r["learner_id"]), start=1):
            cursor.execute(
                "INSERT INTO dim_learners (learner_key, learner_id) VALUES (?, ?)",
                (index, record["learner_id"]),
            )
            score = employer_readiness_score(record)
            cursor.execute(
                "INSERT INTO fact_learner_performance (performance_key, learner_key, cohort_key, "
                "date_key, assignment_score, quiz_score, attendance_rate, engagement_minutes, "
                "readiness_score, study_group, match_status, employer, risk_reason) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    index, index, cohorts[record["cohort_id"]], int(today.strftime("%Y%m%d")),
                    record["assignment_score"], record["quiz_score"], record["attendance_rate"],
                    record["engagement_minutes"], score, study_group(score),
                    record["match_status"], record["employer"], risk_flag(record, score),
                ),
            )
            inserted += 1

        connection.commit()
        return inserted
    except sqlite3.Error as error:
        connection.rollback()
        print("Database error, rolled back: %s" % error)
        raise
    finally:
        cursor.close()
        connection.close()


def main():
    print("Sprints learner pipeline")
    print("-" * 58)
    ingestor = LearnerIngestor(RAW_PATH, LMSDataProcessor())
    try:
        learners = ingestor.ingest()
    except FileNotFoundError as error:
        print("ERROR: %s" % error)
        return 1

    print("raw rows read      : %d" % ingestor.raw_count)
    print("rejected rows      : %d" % ingestor.rejected)
    print("learners kept      : %d" % len(learners))
    print("retakes overridden : %d" % ingestor.overridden)

    scores = sorted((employer_readiness_score(r) for r in learners.values()), reverse=True)
    print("readiness score    : top %.2f, median %.2f, bottom %.2f"
          % (scores[0], scores[len(scores)//2], scores[-1]))

    inserted = load(learners)
    print("rows loaded        : %d into %s" % (inserted, DB_PATH))
    return 0


if __name__ == "__main__":
    sys.exit(main())
