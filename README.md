# Alcovia Assistant Tool Layer

A FastAPI service exposing eight permission-checked tools over the supplied synthetic data. No UI and no model are needed.

## Run

Requires Python 3.10+.

```bash
python -m pip install -r requirements.txt
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

- `GET /tools`: tool descriptions and argument schemas
- `POST /tools/<name>`: run a tool with `{"caller_id", "role", "args"}`
- `POST /reset`: restore the original data and clear the action log
- Tests: `python -m pytest -q`

Every tool outcome returns HTTP 200 with `{"ok": true, "data": ...}` or `{"ok": false, "error": {"code": ..., "message": ...}}`.

## What I found in the data

- **Odd records:** `ST015` has no roadmap. `S006` is `scheduled` but already past. `S009` is cancelled. `S068` is scheduled inside the winter break (`F016`). `S007` is stored in UTC.
- **Duplicates:** `S057` appears twice, identical.
- **Formats:** progress dates mix `YYYY-MM-DD` and `DD/MM/YYYY`. `ST011`'s name has a leading space and lowercase letters.
- **Relationships:** `ST008` has two parents and `P004` has two children.
- **Internal text:** sessions carry an `internal_note`.
- **Conflicting facts:** `F002` vs `F017` (rescheduling), `F003` vs `F018` (refunds), and `ST002`'s roadmap vs its progress log.

## Decisions

- **Privacy.** Access requires both records to agree (parent and student, or coach and student). An unknown student and someone else's student both return `forbidden`, so IDs cannot be probed. An unknown caller, or a caller whose ID does not match the stated role, is `forbidden`. A role other than `teen`, `parent` or `coach` is `invalid_request`. Only `summary_for_family` is returned, never `internal_note` (`null` when blank).
- **Sessions.** "Upcoming" uses `meta.json` `now` and excludes cancelled sessions. `S057` is returned once. Conflicting duplicates return `needs_clarification`. `S006` and `S068` are returned with a `conflict` note for human review, so one bad record does not hide the list.
- **Progress.** Dates are returned as `YYYY-MM-DD`. Filters are inclusive.
- **FAQs.** The newer entry wins. Entries with the same question are deduplicated, so `F002` and `F003` are not returned. `F020` and `F021` (`internal`) are coach-only. No match returns an empty list. The `ST002` roadmap/progress conflict is returned as it is, not reconciled.
- **Rescheduling** (rules from `F017`). A request is refused unless all of these hold:
  - the session is `scheduled` and in the future, with at least 12 hours' notice;
  - the new time is timezone-aware, in the future, different, and not 30 Dec to 3 Jan;
  - it does not overlap the student's or mentor's other scheduled sessions;
  - the student has fewer than 3 reschedules this calendar month.

  A session already inside the break may be moved out of it. Refused calls change and log nothing.
- **Actions.** Successful calls are appended to `actions_log.jsonl` with sequential IDs (`T-0001`, `FB-0001`) that restart on `/reset`. Nothing is sent to anyone.

## Assumptions and limits

- Teens, parents and coaches may all reschedule, escalate and log feedback for students they can access.
- Repeated identical escalations or feedback are allowed and logged separately. A coach may escalate to themselves.
- The monthly limit counts only reschedules made through this service.
- Data is held in memory. The original JSON files are never changed.