#!/usr/bin/env python3
"""Generate a synthetic JLF programme season in the S3 Bronze layout.

Why this exists
    Real JLF data covers one month and ten test children. That is not enough
    to prove the selection logic: none of the hard cases (repeat honours,
    ties, age boundaries, anomalies) ever occur in it. This script writes a
    five-month season for every branch, with planted cases whose correct
    outcome is known in advance. dbt golden tests (dbt/tests/synthetic/)
    check each outcome.

Layout (identical to S3 Bronze, so the same dbt models read it)
    <out>/seeds/dim_branches.csv        fictional branches, one per parish
    <out>/bronze/event_type=checkin/dt=YYYY-MM-DD/<event_id>.json
    <out>/bronze/event_type=checkout/dt=YYYY-MM-DD/<event_id>.json
    <out>/bronze/children_dim/<child_id>.json
    <out>/bronze/monthly_honorees/<child_id>_<month>.json
    <out>/manifest.json

Determinism
    The same --seed always produces the same files, so test results are
    repeatable. Planted children have readable IDs (SYN-...); background
    children have seeded UUIDs.

Background data is shaped so that it never triggers a planted outcome:
    - each branch logs 1 to 3 background sessions a day, every day, so no
      SPIKE (needs 5+ sessions and 3x the average) and no SILENCE;
    - one session per child per day, so no CHILD_CONCENTRATION;
    - at most 12 visit days per child per month, so the maximum background
      score is 90, below every planted winner.

All names, IDs and titles are fictional. No real child data is used.

Usage
    python3 tools/synthetic/generate.py --out synthetic_data
"""

from __future__ import annotations

import argparse
import csv
import json
import random
import shutil
import uuid
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

SEASON_START = date(2026, 2, 1)
SEASON_END = date(2026, 6, 30)

# Planted anomaly dates. The golden tests refer to the same dates.
SPIKE_DATE = date(2026, 4, 15)
CONCENTRATION_DATE = date(2026, 5, 12)
SILENCE_FROM = date(2026, 6, 21)

BACKGROUND_CHILDREN_PER_BRANCH = 14
MAX_BACKGROUND_VISIT_DAYS = 12
PARISHES = [
    ("Kingston", "Surrey"), ("St. Andrew", "Surrey"), ("St. Thomas", "Surrey"),
    ("Portland", "Surrey"), ("St. Mary", "Middlesex"), ("St. Ann", "Middlesex"),
    ("Trelawny", "Cornwall"), ("St. James", "Cornwall"), ("Hanover", "Cornwall"),
    ("Westmoreland", "Cornwall"), ("St. Elizabeth", "Cornwall"),
    ("Manchester", "Middlesex"), ("Clarendon", "Middlesex"), ("St. Catherine", "Middlesex"),
]

GENRES = ["Fiction", "Non-Fiction", "Fantasy", "Science",
          "Biography", "History", "Poetry", "Mystery"]

# Invented titles, six per genre. Each title has one fixed genre.
TITLE_WORDS = ["Mango", "Harbour", "Blue Mountain", "River", "Hummingbird",
               "Market", "Lighthouse", "Cane Field", "Rainy Season", "Kite"]
CATALOGUE = [
    (f"The {TITLE_WORDS[(g * 6 + i) % len(TITLE_WORDS)]} {suffix}", genre)
    for g, genre in enumerate(GENRES)
    for i, suffix in enumerate(["Book", "Story", "Guide", "Journal", "Tales", "Notes"])
]


@dataclass
class Child:
    child_id: str
    branch_id: str
    parish: str
    date_of_birth: str
    planted: bool = False
    visits_by_month: dict = field(default_factory=dict)


@dataclass
class Session:
    child: Child
    branch_id: str
    checked_in_at: datetime
    minutes: int
    books: list
    auto_checkout: bool = False


def iso(ts: datetime) -> str:
    return ts.astimezone(timezone.utc).isoformat()


def month_key(d: date) -> str:
    return d.strftime("%Y-%m")


def days(start: date, end: date):
    d = start
    while d <= end:
        yield d
        d += timedelta(days=1)


def synthetic_branches() -> list[dict]:
    """One fictional branch per parish. Synthetic runs use these instead of the
    real dim_branches seed, so real and synthetic data never mix."""
    return [{"branch_id": f"SYN-BR-{i:02d}", "branch_name": f"{parish} Synthetic Branch",
             "parish": parish, "county": county}
            for i, (parish, county) in enumerate(PARISHES, start=1)]


class Generator:
    def __init__(self, branches: list[dict], seed: int):
        self.rng = random.Random(seed)
        self.branches = branches
        self.children: list[Child] = []
        self.sessions: list[Session] = []
        self.honours: list[dict] = []

    # ---------- helpers ----------

    def new_uuid(self) -> str:
        return str(uuid.UUID(int=self.rng.getrandbits(128), version=4))

    def pick_books(self, count: int, genres: list[str] | None = None, offset: int = 0) -> list[dict]:
        """Pick books. With genres given, cycle through them starting at offset,
        so consecutive sessions cover different genres."""
        books, used = [], set()
        for i in range(count):
            # A session never logs the same title twice.
            if genres:
                genre = genres[(offset + i) % len(genres)]
                title = self.rng.choice([t for t, g in CATALOGUE if g == genre and t not in used])
            else:
                title, genre = self.rng.choice([(t, g) for t, g in CATALOGUE if t not in used])
            used.add(title)
            books.append({"book_title": title, "book_genre": genre, "notes": None})
        return books

    def add_session(self, child: Child, branch_id: str, day: date, hour: int,
                    minute: int, minutes: int, books: list, auto: bool = False):
        start = datetime(day.year, day.month, day.day, hour, minute, tzinfo=timezone.utc)
        self.sessions.append(Session(child, branch_id, start, minutes, books, auto))
        visits = child.visits_by_month.setdefault(month_key(day), set())
        visits.add(day)

    # ---------- background ----------

    def build_background(self):
        for b in self.branches:
            for _ in range(BACKGROUND_CHILDREN_PER_BRANCH):
                # Ages 7 to 15 during the season: no child near the under-6 cut-off.
                dob = date(2011, 1, 1) + timedelta(days=self.rng.randint(0, 365 * 7))
                self.children.append(Child(self.new_uuid(), b["branch_id"], b["parish"], dob.isoformat()))

    def background_sessions(self):
        pools = {b["branch_id"]: [c for c in self.children
                                  if c.branch_id == b["branch_id"] and not c.planted]
                 for b in self.branches}
        spike_branch = self.branches[4]["branch_id"]
        silence_branch = self.branches[5]["branch_id"]
        conc_branch = self.branches[6]["branch_id"]

        for day in days(SEASON_START, SEASON_END):
            for b in self.branches:
                bid = b["branch_id"]
                if bid == silence_branch and day >= SILENCE_FROM:
                    continue  # planted SILENCE
                if bid == spike_branch and day == SPIKE_DATE:
                    n = 12  # planted SPIKE
                elif bid == conc_branch and day == CONCENTRATION_DATE:
                    n = 2   # planted CHILD_CONCENTRATION adds 3 more sessions
                else:
                    n = self.rng.randint(1, 3)
                mk = month_key(day)
                eligible = [c for c in pools[bid]
                            if len(c.visits_by_month.get(mk, ())) < MAX_BACKGROUND_VISIT_DAYS]
                if bid == spike_branch and day == SPIKE_DATE:
                    eligible = pools[bid]  # spike day ignores the visit cap
                for child in self.rng.sample(eligible, min(n, len(eligible))):
                    roll = self.rng.random()
                    book_count = 0 if roll < 0.10 else (1 if roll < 0.70 else 2)
                    self.add_session(
                        child, bid, day,
                        hour=self.rng.randint(14, 19), minute=self.rng.randint(0, 59),
                        minutes=self.rng.randint(20, 90),
                        books=self.pick_books(book_count),
                        auto=self.rng.random() < 0.05,
                    )

    # ---------- planted cases ----------

    def planted_child(self, child_id: str, branch_index: int, dob: str) -> Child:
        b = self.branches[branch_index]
        c = Child(child_id, b["branch_id"], b["parish"], dob, planted=True)
        self.children.append(c)
        return c

    def plant_cases(self):
        # Repeat-eligibility window and runner-up selection (same parish, Primary).
        repeat = self.planted_child("SYN-REPEAT", 0, "2016-05-10")
        runner = self.planted_child("SYN-RUNNERUP", 0, "2017-08-20")
        month_starts = [date(2026, m, 1) for m in range(2, 7)]
        for start in month_starts:
            for d in range(18):  # 18 visit days, 2 books each, 6 genres: score 100
                self.add_session(repeat, repeat.branch_id, start + timedelta(days=d),
                                 10, 0, 45, self.pick_books(2, GENRES[:6], offset=d * 2))
            for d in range(16):  # 16 visit days, 1 book each, 5 genres: score 94
                self.add_session(runner, runner.branch_id, start + timedelta(days=d),
                                 11, 0, 40, self.pick_books(1, GENRES[:5], offset=d))
        self.honours.append({"child": repeat, "month": "2026-02-01", "score": "100.0"})

        # Tie: identical activity in May 2026 (Secondary). Same books, same times.
        tie_a = self.planted_child("SYN-TIE-A", 1, "2012-01-05")
        tie_b = self.planted_child("SYN-TIE-B", 1, "2011-06-30")
        tie_books = [self.pick_books(2 if d < 4 else 1, GENRES[:5], offset=d) for d in range(14)]
        for child in (tie_a, tie_b):
            for d in range(14):  # 14 days, 18 books, 5 genres: score 92
                self.add_session(child, child.branch_id, date(2026, 5, 1) + timedelta(days=d),
                                 12, 0, 30, [dict(b) for b in tie_books[d]])

        # Two past honours: must appear once in April, ineligible.
        double = self.planted_child("SYN-DOUBLE", 2, "2015-02-02")
        for d in range(8):
            self.add_session(double, double.branch_id, date(2026, 4, 2) + timedelta(days=d),
                             13, 0, 35, self.pick_books(1))
        self.honours.append({"child": double, "month": "2026-01-01", "score": "88.0"})
        self.honours.append({"child": double, "month": "2026-03-01", "score": "91.0"})

        # Age boundary: born 15 March 2014. 11 on 1 March 2026, 12 on 1 April 2026.
        boundary = self.planted_child("SYN-BOUNDARY", 3, "2014-03-15")
        for start in (date(2026, 3, 2), date(2026, 4, 2)):
            for d in range(6):
                self.add_session(boundary, boundary.branch_id, start + timedelta(days=d),
                                 13, 30, 30, self.pick_books(1))

        # Child concentration: three separate sessions on one day.
        conc = self.planted_child("SYN-CONC", 6, "2013-07-07")
        for hour in (12, 13, 14):
            self.add_session(conc, conc.branch_id, CONCENTRATION_DATE, hour, 0, 25, self.pick_books(1))

    # ---------- output ----------

    def write(self, out: Path, seed: int):
        seeds = out / "seeds"
        seeds.mkdir(parents=True, exist_ok=True)
        with (seeds / "dim_branches.csv").open("w", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=["branch_id", "branch_name", "parish", "county"])
            writer.writeheader()
            writer.writerows(self.branches)

        bronze = out / "bronze"
        if bronze.exists():
            shutil.rmtree(bronze)
        (bronze / "children_dim").mkdir(parents=True)
        (bronze / "monthly_honorees").mkdir(parents=True)

        for c in self.children:
            (bronze / "children_dim" / f"{c.child_id}.json").write_text(json.dumps(
                {"child_id": c.child_id, "parish": c.parish, "date_of_birth": c.date_of_birth}))

        for h in self.honours:
            c = h["child"]
            (bronze / "monthly_honorees" / f"{c.child_id}_{h['month']}.json").write_text(json.dumps({
                "child_id": c.child_id, "parish": c.parish, "score_month": h["month"],
                "total_score": h["score"], "age_bracket": None,
                "approved_by": "synthetic-admin", "approved_at": f"{h['month']}T12:00:00+00:00"}))

        events = 0
        librarian_by_branch = {b["branch_id"]: self.new_uuid() for b in self.branches}
        duplicate_written = False
        for s in sorted(self.sessions, key=lambda s: (s.checked_in_at, s.child.child_id)):
            session_id = self.new_uuid()
            checked_out = s.checked_in_at + timedelta(minutes=s.minutes)
            payload = {
                "session_id": session_id,
                "child_id": s.child.child_id,
                "branch_id": s.branch_id,
                "librarian_id": librarian_by_branch[s.branch_id],
                "client_id": f"syn-client-{s.branch_id[:8]}",
                "checked_in_at": iso(s.checked_in_at),
                "checked_out_at": None,
                "minutes_read": None,
                "books": [],
            }
            # About a third of background events use the older payload without
            # parish and date of birth, so the model's children_dim fallback is exercised.
            if s.child.planted or self.rng.random() > 0.33:
                payload["parish"] = s.child.parish
                payload["date_of_birth"] = s.child.date_of_birth

            events += self._write_event(bronze, "checkin", s.checked_in_at, payload)
            checkout = dict(payload, checked_out_at=iso(checked_out), minutes_read=s.minutes,
                            books=s.books, auto_checkout=s.auto_checkout)
            events += self._write_event(bronze, "checkout", checked_out, checkout)

            # One retried delivery: same session, new event ID. fact_sessions must dedupe it.
            if not duplicate_written and not s.child.planted and s.books:
                events += self._write_event(bronze, "checkout", checked_out, checkout)
                duplicate_written = True

        manifest = {
            "seed": seed,
            "season": [SEASON_START.isoformat(), SEASON_END.isoformat()],
            "anomaly_as_of": SEASON_END.isoformat(),
            "branches": len(self.branches),
            "children": len(self.children),
            "sessions": len(self.sessions),
            "events_written": events,
            "honours": len(self.honours),
            "planted": sorted(c.child_id for c in self.children if c.planted),
        }
        (out / "manifest.json").write_text(json.dumps(manifest, indent=2))
        return manifest

    def _write_event(self, bronze: Path, event_type: str, ts: datetime, payload: dict) -> int:
        event_id = self.new_uuid()
        dt = ts.date().isoformat()
        folder = bronze / f"event_type={event_type}" / f"dt={dt}"
        folder.mkdir(parents=True, exist_ok=True)
        envelope = {
            "event_id": event_id, "event_type": event_type, "event_timestamp": iso(ts),
            "source_system": "jlf-synthetic", "schema_version": "1.0", "partition_date": dt,
        }
        (folder / f"{event_id}.json").write_text(json.dumps({"envelope": envelope, "payload": payload}))
        return 1


def main():
    here = Path(__file__).resolve()
    repo = here.parents[2]
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", type=Path, default=repo / "synthetic_data")
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()

    gen = Generator(synthetic_branches(), args.seed)
    gen.build_background()
    gen.plant_cases()          # planted children exist before background sampling,
    gen.background_sessions()  # but background pools exclude them
    manifest = gen.write(args.out, args.seed)
    print(json.dumps(manifest, indent=2))


if __name__ == "__main__":
    main()
