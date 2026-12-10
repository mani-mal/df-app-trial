# Agent guidance

## Project

Team reading list: a FastAPI + SQLite web application for a shared bookshelf (books,
members, loans, holds, ratings, fines, and an overdue report). Python 3, no build step.
The application package is `reading_list/`, the tests are in `tests/`, and the sample
seed data lives in `tests/fixtures/`.

## Commands

- Install: `python3 -m venv .venv && .venv/bin/pip install -r requirements.txt`
- Run: `.venv/bin/python -m reading_list` — serves on `http://127.0.0.1:8000`; the
  database path comes from `READING_LIST_DB` (default `reading_list.db`)
- Test: `bash check.sh` — installs `requirements.txt` into a fresh virtual environment
  and runs the suite with `pytest -q`; for a quicker run on an existing venv use
  `.venv/bin/python -m pytest -q`
- Lint: `.venv/bin/python -m ruff check .` (line length 100, rules E, F, W, I)
- Seed sample data: `.venv/bin/python -m reading_list.seed [db_path]` — the path
  defaults to `READING_LIST_DB`, then `reading_list.db` (the same default as the app)

## Seed data

`tests/fixtures/` holds the sample data: `books.json` (title, author, isbn, copies) and
`members.json` (name, email). `reading_list/seed.py` loads both files into a SQLite
database, creating the schema if needed. Seeding is idempotent: books that already
exist (same title and author, or same ISBN) and members whose email already exists are
skipped. `tests/test_seed.py` exercises the seeder against a temporary database.

```bash
.venv/bin/python -m reading_list.seed /tmp/demo.db
```

## Conventions

- Dates are ISO-8601 strings; "today" always comes from `reading_list/clock.py`.
- All database access goes through `reading_list/db.py` (plain sqlite3). Route
  handlers in `reading_list/app.py` call into it and map its sentinel return values
  and `ValueError`s to HTTP status codes; do not issue SQL from the routes.
- Tests build an isolated database per test and drive the API with `httpx`; follow
  the existing test style when adding tests.
- `check.sh`, the DevFoundry configuration, and CI definitions are protected: never
  modify them to make a check pass.
- Do not commit `*.db` files or virtual environments (both are git-ignored).
