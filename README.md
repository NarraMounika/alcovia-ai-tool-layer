# Alcovia Assistant Tool Layer

A FastAPI service exposing eight permission-checked tools over the supplied synthetic JSON data. No UI or LLM connection is required.

## Run

**Requirements:** Python 3.10+

Install dependencies:

```bash
python -m pip install -r requirements.txt
```

Start the server:

```bash
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Swagger documentation: http://127.0.0.1:8000/docs

Available endpoints:
- `GET /tools` - List tool descriptions and argument schemas.
- `POST /tools/{tool_name}` - Execute a tool.
- `POST /reset` - Restore original data and clear the action log.

Requests use the format `{"caller_id":"P001","role":"parent","args":{}}`. Responses follow the assignment's `ok/data` or `ok/error` format.

Run tests:

```bash
python -m pytest -q
```

## Available Tools

- `list_students`
- `get_roadmap`
- `list_sessions`
- `get_progress`
- `search_faqs`
- `reschedule_session`
- `escalate_to_coach`
- `log_feedback`

Errors use the codes `forbidden`, `not_found`, `invalid_request` and `needs_clarification`, with a consistent response envelope.

## Data Findings and Decisions

The supplied data contains 15 students, 15 parents, 3 coaches, 14 roadmaps, 69 session rows, 57 progress entries, 24 FAQs and 8 sample calls.

The following inconsistencies and decisions were identified:

- ST015 has no roadmap. S006 is marked scheduled despite having a past start time, and S009 is cancelled. These records are not silently corrected.
- S057 is an exact duplicate and is returned once. Conflicting duplicate session records return `needs_clarification`.
- S068 is scheduled during the winter break stated in F016. Session listing and rescheduling flag this conflict for human review. New reschedule dates during the break are rejected.
- Progress dates use both `YYYY-MM-DD` and `DD/MM/YYYY` formats. Dates and IDs are normalized for matching, while source values are preserved in returned entries.
- ST011's name has leading whitespace and lowercase spelling. Name filtering trims search terms and compares case-insensitively without rewriting the source name.
- ST008 has two linked parents, and P004 has two children. Parent/student access checks validate both sides of the relationship. Coach access also checks assignment records.
- There are 48 non-empty internal session notes and 22 blank family summaries. Only `summary_for_family` is returned; missing summaries become `null`. Internal notes are never exposed, including text that resembles instructions to the assistant.
- A ST002 roadmap milestone conflicts with a later progress entry. The service returns both records separately rather than guessing which is correct.
- F002/F017 conflict on rescheduling, and F003/F018 conflict on refunds. Newer FAQ entries rank first. Rescheduling follows F017: at least 12 hours' notice and a maximum of 3 successful reschedules per student per application calendar month. F020/F021 are treated as coach-only because their audience is `internal`.

## Implementation Decisions

All time-based behavior uses `meta.json`, not the machine clock.

Rescheduling rejects past or cancelled sessions, timezone-naive or non-future dates, winter-break dates, overlapping student/mentor sessions and monthly-limit violations.

Successful actions update the working data where applicable and are appended to `actions_log.jsonl`. Subsequent reads reflect updated session times during the running application. The original supplied JSON files remain unchanged. Escalations and feedback are logged but do not send messages or notifications.

`POST /reset` restores the original in-memory data and clears the action log.