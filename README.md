# Team reading list

A small web application for a team's shared bookshelf: books, members, loans and an overdue
report, with a JSON API and one HTML page at `/` (book list with author search, a borrow form
and the overdue table). Data is stored in SQLite (`reading_list.db` by default). It is built
entirely by DevFoundry agents, one reviewed task at a time, as an end-to-end trial of
DevFoundry (see `SPEC.md` once it exists).

## Install

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

## Run

```bash
.venv/bin/python -m reading_list
```

This starts the app with uvicorn on `http://127.0.0.1:8000` (the HTML page is at `/`, the
JSON API below lives on the same port). The database file is taken from the
`READING_LIST_DB` environment variable (default `reading_list.db`):

```bash
READING_LIST_DB=/tmp/my-library.db .venv/bin/python -m reading_list
```

## Test

```bash
bash check.sh
```

It installs `requirements.txt` into a fresh virtual environment and runs the test suite
with pytest.

To run the lint, use `.venv/bin/python -m ruff check .` from the project root.

## API

All request bodies are JSON. `204` responses have no body.

### `GET /`

Serves the HTML page.

```bash
curl -s http://127.0.0.1:8000/
```

```
HTTP/1.1 200 OK
content-type: text/html; charset=utf-8

<!doctype html>
<html lang="en">
  <head>
    <meta charset="utf-8">
    <title>Team reading list</title>
    ...
```

### `POST /books`

Create a book. `title` and `author` are required; `isbn` is optional and unique; `copies`
defaults to 1. Duplicate ISBNs get `409`, invalid input gets `422`.

```bash
curl -s -X POST http://127.0.0.1:8000/books \
  -H 'Content-Type: application/json' \
  -d '{"title": "Dune", "author": "Frank Herbert", "copies": 2}'
```

```json
{"id": 1, "title": "Dune", "author": "Frank Herbert", "isbn": null, "copies": 2}
```

(`HTTP/1.1 201 Created`)

### `POST /books/import`

Import books from a `text/csv` body. The first line must be the header
`title,author,isbn,copies` in that order; any other header, a body over 1 MiB,
or a body that is not UTF-8 answers `422` with a `detail`.

Each data row is checked like `POST /books`: `title` and `author` must not be
blank, and a non-blank `isbn` must be unique among the existing books and the
file's other rows. `copies` follows its own rule for import: it is empty (which
means 1) or ASCII digits only; leading zeros are allowed (`00000005` is 5), and
after the leading zeros are removed, a value longer than 7 digits, or a value
below 1 or above 1000000, is that row's error with exactly one message,
`"copies must be from 1 to 1000000"`. (`POST /books` has no cap on `copies`;
only the import rule above applies here.) If any row fails, nothing is
imported and the answer is `422` with `{"detail": "invalid rows", "errors":
[...]}`, one entry per failing row in row order, `row` counting data rows from 1.

Otherwise every row is inserted in one transaction and the answer is `201`
with `{"imported": count, "ids": [...]}` in file order.

```bash
curl -s -X POST http://127.0.0.1:8000/books/import \
  -H 'Content-Type: text/csv' \
  -d 'title,author,isbn,copies
Dune,Frank Herbert,9780441172719,2
Neuromancer,William Gibson,,
```

```json
{"imported": 2, "ids": [1, 2]}
```

### `GET /books`

List books ordered by title, each with an `available` count, a `rating` and a
`ratings` count. Query params:

- `q` — substring of the title or the author, case-insensitive after trimming;
  a blank `q` means no filter. `%` and `_` in `q` match literally, not as
  wildcards.
- `author` — exact match, case-insensitive. Applies together with `q` when both
  are given.
- `limit` — page size, 1 to 100 (default 50).
- `offset` — books to skip, 0 or more (default 0).

A `limit` or `offset` out of range or not an integer answers `422` with a
`detail`. The response header `X-Total-Count` carries the number of matching
books before paging.

```bash
curl -si 'http://127.0.0.1:8000/books?q=herbert'
```

```
HTTP/1.1 200 OK
content-type: application/json
x-total-count: 1

[{"id": 1, "title": "Dune", "author": "Frank Herbert", "isbn": null, "copies": 2, "available": 2, "rating": null, "ratings": 0}]
```

### `GET /books/{book_id}`

```bash
curl -s http://127.0.0.1:8000/books/1
```

```json
{"id": 1, "title": "Dune", "author": "Frank Herbert", "isbn": null, "copies": 2, "available": 2, "rating": 4.5, "ratings": 2}
```

Unknown id: `404`.

`rating` is the average of the book's ratings rounded to one decimal (`null` while
there are no ratings); `ratings` is how many members have rated the book.

### `POST /books/{book_id}/ratings`

Rate a book. `member_id` is required and `stars` is required, an integer from 1 to 5.
The member may rate the book only after returning a loan of it; otherwise `409` with
`"member has not read this book"` and nothing is stored. `404` for an unknown book or
member, `422` for `stars` outside 1 to 5. The first rating answers `201`; rating the
same book again replaces the member's earlier rating and answers `200`.

```bash
curl -s -X POST http://127.0.0.1:8000/books/1/ratings \
  -H 'Content-Type: application/json' \
  -d '{"member_id": 1, "stars": 4}'
```

```json
{"id": 1, "book_id": 1, "member_id": 1, "stars": 4, "rated_on": "2026-01-10"}
```

(`HTTP/1.1 201 Created`; `HTTP/1.1 200 OK` when the rating replaced an earlier one)

### `PATCH /books/{book_id}`

Update any of `title`, `author`, `isbn`, `copies`. `422` with no fields, `409` for a
duplicate ISBN or lowering `copies` below the number of open loans and ready holds.

```bash
curl -s -X PATCH http://127.0.0.1:8000/books/1 \
  -H 'Content-Type: application/json' \
  -d '{"copies": 3}'
```

```json
{"id": 1, "title": "Dune", "author": "Frank Herbert", "isbn": null, "copies": 3, "available": 3, "rating": null, "ratings": 0}
```

### `DELETE /books/{book_id}`

`409` while the book has open loans, then `204`. The book's holds and ratings are
deleted in the same transaction.

```bash
curl -s -o /dev/null -w '%{http_code}' -X DELETE http://127.0.0.1:8000/books/1
```

```
204
```

### `POST /members`

Create a member. Email addresses are lowercased and must contain exactly one `@`;
duplicates get `409`.

```bash
curl -s -X POST http://127.0.0.1:8000/members \
  -H 'Content-Type: application/json' \
  -d '{"name": "Ada Lovelace", "email": "ada@example.com"}'
```

```json
{"id": 1, "name": "Ada Lovelace", "email": "ada@example.com"}
```

(`HTTP/1.1 201 Created`)

### `GET /members`

List members; `?q=` filters by substring of name or email.

```bash
curl -s 'http://127.0.0.1:8000/members?q=ada'
```

```json
[{"id": 1, "name": "Ada Lovelace", "email": "ada@example.com"}]
```

### `GET /members/{member_id}`

`unpaid_fines_cents` is the sum of the member's fines that are not paid yet.

```bash
curl -s http://127.0.0.1:8000/members/1
```

```json
{"id": 1, "name": "Ada Lovelace", "email": "ada@example.com", "unpaid_fines_cents": 0}
```

Unknown id: `404`.

### `GET /members/{member_id}/summary`

A member's summary: `loans_total` counts every loan of the member, `loans_open` the
loans not returned yet, `loans_overdue` the open loans whose `due_on` is before today,
`unpaid_fines_cents` exactly as `GET /members/{member_id}` gives it, `holds_waiting`
and `holds_ready` the member's holds in those states (a ready hold past its
`expires_on` is not counted as ready), and `ratings` the number of books the member
has rated. Unknown id: `404` with `{"detail": "member not found"}`.

```bash
curl -s http://127.0.0.1:8000/members/1/summary
```

```json
{"member_id": 1, "name": "Ada Lovelace", "loans_total": 3, "loans_open": 1, "loans_overdue": 1, "unpaid_fines_cents": 75, "holds_waiting": 0, "holds_ready": 1, "ratings": 2}
```

### `PATCH /members/{member_id}`

Update `name` and/or `email`.

```bash
curl -s -X PATCH http://127.0.0.1:8000/members/1 \
  -H 'Content-Type: application/json' \
  -d '{"name": "Ada"}'
```

```json
{"id": 1, "name": "Ada", "email": "ada@example.com"}
```

### `DELETE /members/{member_id}`

`409` while the member has open loans, then `204`. Each of the member's ready holds
passes its copy on to the next waiting hold of that book (as cancelling does), then all
the member's holds and ratings are deleted, in the same transaction.

### Fines

Returning a loan after its due date fines it 25 cents per whole day late, stored on the
loan as `fine_cents` (0 when returned on time, while the loan is open `fine_cents` is
null). A member's `GET` response shows the unpaid total in `unpaid_fines_cents`. A
member whose unpaid fines reach 500 cents is refused new loans (`409` with `"member
has unpaid fines"`) until they are paid.

### `POST /members/{member_id}/fines/pay`

Marks all of the member's unpaid fines as paid. `404` for an unknown member, otherwise
`200` with the member (`unpaid_fines_cents` 0).

```bash
curl -s -X POST http://127.0.0.1:8000/members/1/fines/pay
```

```json
{"id": 1, "name": "Ada Lovelace", "email": "ada@example.com", "unpaid_fines_cents": 0}
```

```bash
curl -s -o /dev/null -w '%{http_code}' -X DELETE http://127.0.0.1:8000/members/1
```

```
204
```

### `POST /loans`

Borrow a copy. `days` (1–60) defaults to 14. `404` for an unknown book or member, `409`
with `"member has unpaid fines"` when the member's unpaid fines total 500 cents or more,
`409` with `"no copies available"` when every copy is out (checked and inserted atomically,
so concurrent borrows cannot lend more copies than exist), and `409` with `"member has
overdue loans"` when the member is already overdue. A refused borrow changes nothing.

```bash
curl -s -X POST http://127.0.0.1:8000/loans \
  -H 'Content-Type: application/json' \
  -d '{"book_id": 1, "member_id": 1, "days": 14}'
```

```json
{"id": 1, "book_id": 1, "member_id": 1, "loaned_on": "2026-01-10", "due_on": "2026-01-24", "returned_on": null, "renewals": 0}
```

(`HTTP/1.1 201 Created`)

### `POST /loans/{loan_id}/return`

`404` for an unknown loan, `409` if it is already returned.

```bash
curl -s -X POST http://127.0.0.1:8000/loans/1/return
```

```json
{"id": 1, "book_id": 1, "member_id": 1, "loaned_on": "2026-01-10", "due_on": "2026-01-24", "returned_on": "2026-01-20", "renewals": 0}
```

### `POST /loans/{loan_id}/renew`

Extend the due date by `days` (1–30, optional, defaults to 14), counted from the
current `due_on`. A loan can be renewed at most twice. `404` for an unknown loan,
`409` with `"loan already returned"`, `409` with `"loan renewed too many times"`
after 2 renewals, `409` with `"loan is overdue; return it instead"` when the loan
is past its due date, and `422` for a `days` outside 1–30.

```bash
curl -s -X POST http://127.0.0.1:8000/loans/1/renew \
  -H 'Content-Type: application/json' \
  -d '{"days": 7}'
```

```json
{"id": 1, "book_id": 1, "member_id": 1, "loaned_on": "2026-01-10", "due_on": "2026-01-31", "returned_on": null, "renewals": 1}
```

### `GET /loans`

List loans ordered by `loaned_on`, then id. Query params: `member_id`, `open` (`true` /
`false`).

```bash
curl -s 'http://127.0.0.1:8000/loans?member_id=1&open=true'
```

```json
[{"id": 1, "book_id": 1, "member_id": 1, "loaned_on": "2026-01-10", "due_on": "2026-01-24", "returned_on": null, "renewals": 0}]
```

### `GET /members/{member_id}/loans`

A member's loan history, newest `loaned_on` first, then id descending. Query param:
`status` (`open`, `returned` or `all`, default `all`). `404` for an unknown member,
`422` for another status.

```bash
curl -s 'http://127.0.0.1:8000/members/1/loans?status=all'
```

```json
[{"id": 1, "book_id": 1, "title": "Dune", "loaned_on": "2026-01-10", "due_on": "2026-01-24", "returned_on": null, "renewals": 0}]
```

### `POST /books/{book_id}/holds`

Place a hold for a member on a book that has no copy free. `404` for an unknown book
or member, `409` with `"a copy is available; borrow it"` when a copy is free, `409`
with `"member already holds this book"` for a second waiting or ready hold of the
same member on the same book, `409` with `"member has overdue loans"` when the
member is already overdue. `position` is the hold's place in the book's queue of
active holds, ready holds first.

```bash
curl -s -X POST http://127.0.0.1:8000/books/1/holds \
  -H 'Content-Type: application/json' \
  -d '{"member_id": 2}'
```

```json
{"id": 1, "book_id": 1, "member_id": 2, "placed_on": "2026-01-10", "ready_on": null, "expires_on": null, "state": "waiting", "position": 1}
```

(`HTTP/1.1 201 Created`)

### `DELETE /holds/{hold_id}`

Cancel a waiting or ready hold. `404` for an unknown hold, `409` with
`"hold is not active"` otherwise; then `204`. Cancelling a ready hold passes the
copy to the next waiting hold.

```bash
curl -s -o /dev/null -w '%{http_code}' -X DELETE http://127.0.0.1:8000/holds/1
```

```
204
```

### `GET /books/{book_id}/holds`

The book's active holds (waiting and ready) in queue order, each with a
`position`. `404` for an unknown book.

```bash
curl -s http://127.0.0.1:8000/books/1/holds
```

```json
[{"id": 1, "book_id": 1, "member_id": 2, "placed_on": "2026-01-10", "ready_on": null, "expires_on": null, "state": "waiting", "position": 1}]
```

### `GET /members/{member_id}/holds`

A member's holds. Query param: `state` (`active` or `all`, default `active`);
`active` means waiting and ready. `404` for an unknown member, `422` for another
state.

```bash
curl -s 'http://127.0.0.1:8000/members/2/holds?state=all'
```

```json
[{"id": 1, "book_id": 1, "member_id": 2, "placed_on": "2026-01-10", "ready_on": "2026-01-10", "expires_on": "2026-01-13", "state": "ready"}]
```

When a loan is returned and the book has a waiting hold, the oldest waiting hold
becomes ready in the same transaction (`ready_on` = today, `expires_on` =
`ready_on` + 3 days). Each ready hold keeps one copy of the book for its member:
a member without a ready hold on the book may borrow while open loans plus ready
holds are below the copy count, and a member with a ready hold may borrow while
open loans are below the copy count; that borrow marks the hold fulfilled. A
refused borrow gets `409` `"copy is held for another member"` when the book has
ready holds, otherwise `409` `"no copies available"`. A ready hold past its
`expires_on` counts as expired: it is marked expired and the copy is passed to
the next waiting hold before any borrow is decided.

### `GET /reports/overdue`

Open loans whose due date is before today, most overdue first. Query params: `min_days`
(1+), and `format`, which accepts only `csv` (`text/csv` output); any other value
answers `422` with a `detail`. Without `format` the report is JSON.

```bash
curl -s http://127.0.0.1:8000/reports/overdue
```

```json
[{"loan_id": 1, "book_id": 1, "title": "Dune", "member_id": 1, "name": "Ada", "email": "ada@example.com", "due_on": "2026-01-24", "days_overdue": 3}]
```

```bash
curl -s 'http://127.0.0.1:8000/reports/overdue?format=csv'
```

```
loan_id,book_id,title,member_id,name,email,due_on,days_overdue
1,1,Dune,1,Ada,ada@example.com,2026-01-24,3
```

### `GET /reports/due-soon`

Open loans whose due date falls between today and today + `days` inclusive; overdue and
returned loans are not listed. Each entry carries `days_left`, the number of days from
today to the due date (0 on the due date). Entries are ordered by `due_on` ascending, then
`loan_id` ascending. Query params: `days` (0 to 30, default 3; a value out of range or not
an integer answers `422` with a `detail`) and `format`, which accepts only `csv`
(`text/csv` output with the same columns); any other value answers `422` with a `detail`.
Without `format` the report is JSON.

```bash
curl -s 'http://127.0.0.1:8000/reports/due-soon?days=3'
```

```json
[{"loan_id": 1, "book_id": 1, "title": "Dune", "member_id": 1, "name": "Ada", "email": "ada@example.com", "due_on": "2026-01-27", "days_left": 3}]
```

```bash
curl -s 'http://127.0.0.1:8000/reports/due-soon?days=3&format=csv'
```

```
loan_id,book_id,title,member_id,name,email,due_on,days_left
1,1,Dune,1,Ada,ada@example.com,2026-01-27,3
```

### `GET /reports/popular`

The most-borrowed books over a recent window. A loan counts when its `loaned_on` is
within the last `days` days, today included (`loaned_on >= today - (days - 1)`);
returned and open loans both count, and renewing a loan does not add a loan. Each
entry carries the book's `rating` exactly as `GET /books/{book_id}` gives it
(`null` while there are no ratings). Books are ordered by loan count descending,
then title, then id. Query params: `days` (1 to 365, default 30) and `limit` (1 to
50, default 10); a value out of range or not an integer answers `422` with a
`detail`. Books without a counted loan in the window are not listed.

```bash
curl -s 'http://127.0.0.1:8000/reports/popular?days=30&limit=10'
```

```json
[{"book_id": 1, "title": "Dune", "author": "Frank Herbert", "loans": 3, "rating": 4.5}, {"book_id": 2, "title": "Neuromancer", "author": "William Gibson", "loans": 1, "rating": null}]
```
