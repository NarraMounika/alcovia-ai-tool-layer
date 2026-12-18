import json
import re

from copy import deepcopy
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from uuid import uuid4

from app.data_store import DATA, ACTIONS_LOG_PATH, append_action

from app.permissions import (
    authenticate_caller,
    get_accessible_students,
    require_student_access,
    normalize_id,
    ToolError
)


def parse_application_now():
    try:
        value = DATA["meta"]["now"]
        if not isinstance(value, str):
            raise ValueError("Application time must be a string.")
        now = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if now.tzinfo is None:
            raise ValueError("Application timezone is missing.")
        return now
    except (KeyError, ValueError, TypeError):
        raise ToolError(
            "needs_clarification",
            "Unable to determine application time."
        )


def is_winter_break(value):
    try:
        local_value = value.astimezone(ZoneInfo(DATA["meta"].get("timezone", "Asia/Kolkata")))
    except (KeyError, ValueError, TypeError):
        raise ToolError("needs_clarification", "Unable to verify the session timezone.")
    return (local_value.month == 12 and local_value.day >= 30) or (local_value.month == 1 and local_value.day <= 3)


def parse_stored_progress_date(value):
    if not isinstance(value, str):
        return None

    for fmt in ("%Y-%m-%d", "%d/%m/%Y"):
        try:
            return datetime.strptime(value, fmt).date()
        except ValueError:
            continue

    return None


FAQ_STOP_WORDS = {
    "a", "an", "the", "is", "are", "was", "were",
    "how", "what", "when", "where", "why", "who",
    "do", "does", "did", "can", "could", "would",
    "i", "me", "my", "we", "our", "you", "your",
    "of", "to", "for", "in", "on", "at", "with",
    "and", "or", "if", "it", "this", "that", "there",
    "be", "about", "please", "tell", "policy"
}


def faq_search_tokens(text):
    words = set(re.findall(r"[a-z0-9]+", text.casefold())) - FAQ_STOP_WORDS
    normalized = set()
    for word in words:
        if word.endswith("ies") and len(word) > 4:
            word = word[:-3] + "y"
        elif word.endswith("ing") and len(word) > 5:
            word = word[:-3]
        elif word.endswith("ed") and len(word) > 4:
            word = word[:-2]
        elif word.endswith("s") and len(word) > 4:
            word = word[:-1]
        normalized.add(word)
    return normalized


def read_action_log():
    if not ACTIONS_LOG_PATH.exists():
        return []

    records = []

    with open(ACTIONS_LOG_PATH, "r", encoding="utf-8") as file:
        for line_number, line in enumerate(file, start=1):
            if not line.strip():
                continue

            try:
                record = json.loads(line)
            except json.JSONDecodeError as error:
                raise ToolError(
                    "needs_clarification",
                    f"Invalid action log at line {line_number}."
                ) from error

            if not isinstance(record, dict):
                raise ToolError(
                    "needs_clarification",
                    "Action log contains an invalid record."
                )

            records.append(record)

    return records


def next_sequential_id(tool_name, prefix):
    count = sum(
        1 for record in read_action_log()
        if record.get("tool") == tool_name
    )
    return f"{prefix}-{count + 1:04d}"


def safe_require_student_access(caller, student_id):
    try:
        return require_student_access(caller, student_id)
    except ToolError as error:
        if error.code in {"not_found", "forbidden"}:
            raise ToolError(
                "forbidden",
                "You do not have access to this student."
            ) from error
        raise


def count_monthly_reschedules(student_id, now):
    count = 0

    for record in read_action_log():

        if record.get("tool") != "reschedule_session":
            continue

        if normalize_id(record.get("student_id")) != normalize_id(student_id):
            continue

        try:
            created_at = record.get("created_at")

            if not isinstance(created_at, str):
                raise ValueError("Missing action timestamp.")

            action_time = datetime.fromisoformat(
                created_at.replace("Z", "+00:00")
            )

            if action_time.tzinfo is None:
                raise ValueError("Missing timezone.")

            action_time = action_time.astimezone(now.tzinfo)

        except (ValueError, TypeError, AttributeError):
            raise ToolError(
                "needs_clarification",
                "Unable to verify previous rescheduling history."
            )

        if (
            action_time.year == now.year
            and action_time.month == now.month
        ):
            count += 1

    return count


def list_students(caller_id, role, args):
    if not isinstance(args, dict):
        raise ToolError(
            "invalid_request",
            "Arguments must be a JSON object."
        )

    unknown_args = set(args.keys()) - {"name"}

    if unknown_args:
        raise ToolError(
            "invalid_request",
            "Unsupported arguments: " + ", ".join(sorted(unknown_args))
        )

    name_filter = args.get("name")

    if name_filter is not None:
        if not isinstance(name_filter, str) or not name_filter.strip():
            raise ToolError(
                "invalid_request",
                "Name must be a non-empty string."
            )

    caller = authenticate_caller(caller_id, role)

    students = get_accessible_students(caller)

    if name_filter is not None:
        search_term = name_filter.strip().casefold()

        students = [
            student
            for student in students
            if search_term in student.get("name", "").casefold()
        ]

    result = []

    for student in students:
        result.append({
            "student_id": student["student_id"],
            "name": student["name"],
            "grade": student["grade"],
            "coach_id": student["coach_id"],
            "status": student["status"]
        })

    return {
        "students": result
    }


def get_roadmap(caller_id, role, args):
    if not isinstance(args, dict):
        raise ToolError(
            "invalid_request",
            "Arguments must be a JSON object."
        )

    unknown_args = set(args.keys()) - {"student_id"}

    if unknown_args:
        raise ToolError(
            "invalid_request",
            "Unsupported arguments: " + ", ".join(sorted(unknown_args))
        )

    student_id = args.get("student_id")

    if not isinstance(student_id, str) or not student_id.strip():
        raise ToolError(
            "invalid_request",
            "A valid student_id is required."
        )

    caller = authenticate_caller(caller_id, role)

    student = safe_require_student_access(caller, student_id)

    normalized_student_id = normalize_id(student["student_id"])

    roadmap = next(
        (
            item
            for item in DATA["roadmaps"]
            if normalize_id(item.get("student_id"))
            == normalized_student_id
        ),
        None
    )

    if roadmap is None:
        raise ToolError(
            "not_found",
            "No roadmap found for this student."
        )

    return {
        "student_id": roadmap["student_id"],
        "updated_at": roadmap["updated_at"],
        "goals": deepcopy(roadmap["goals"])
    }


def list_sessions(caller_id, role, args):
    if not isinstance(args, dict):
        raise ToolError(
            "invalid_request",
            "Arguments must be a JSON object."
        )

    unknown_args = set(args.keys()) - {"student_id", "status"}

    if unknown_args:
        raise ToolError(
            "invalid_request",
            "Unsupported arguments: " + ", ".join(sorted(unknown_args))
        )

    student_id = args.get("student_id")
    status_filter = args.get("status")

    if not isinstance(student_id, str) or not student_id.strip():
        raise ToolError(
            "invalid_request",
            "A valid student_id is required."
        )

    if status_filter is not None:
        if not isinstance(status_filter, str):
            raise ToolError(
                "invalid_request",
                "Status must be upcoming or past."
            )

        status_filter = status_filter.strip().lower()

        if status_filter not in {"upcoming", "past"}:
            raise ToolError(
                "invalid_request",
                "Status must be upcoming or past."
            )

    caller = authenticate_caller(caller_id, role)

    student = safe_require_student_access(caller, student_id)

    actual_student_id = normalize_id(student["student_id"])

    now = parse_application_now()

    student_sessions = [
        session
        for session in DATA["sessions"]
        if normalize_id(session.get("student_id"))
        == actual_student_id
    ]

    unique_sessions = {}

    for session in student_sessions:
        session_id = normalize_id(session.get("session_id"))

        if not session_id:
            raise ToolError(
                "needs_clarification",
                "A session has no valid session ID."
            )

        existing = unique_sessions.get(session_id)

        if existing is not None:
            if existing != session:
                raise ToolError(
                    "needs_clarification",
                    "Conflicting records exist for a session."
                )

            continue

        unique_sessions[session_id] = session

    filtered_sessions = []

    for session in unique_sessions.values():
        try:
            start = datetime.fromisoformat(
                session["start"].replace("Z", "+00:00")
            )

            if start.tzinfo is None:
                raise ValueError("Session start has no timezone.")

        except (ValueError, TypeError, KeyError):
            raise ToolError(
                "needs_clarification",
                "A session has an invalid start date."
            )

        if status_filter == "upcoming":
            if start < now or session.get("status") == "cancelled":
                continue

        elif status_filter == "past":
            if start >= now:
                continue

        filtered_sessions.append((start, session))

    filtered_sessions.sort(key=lambda item: item[0])

    result = []

    for start, session in filtered_sessions:
        summary = session.get("summary_for_family")

        if not isinstance(summary, str) or not summary.strip():
            summary = None

        session_out = {
            "session_id": session["session_id"],
            "student_id": session["student_id"],
            "type": session["type"],
            "mentor_name": session["mentor_name"],
            "start": session["start"],
            "duration_min": session["duration_min"],
            "status": session["status"],
            "summary": summary
        }

        warnings = []
        if session.get("status") == "scheduled" and is_winter_break(start):
            warnings.append("Scheduled during winter break (30 Dec to 3 Jan); needs human review.")
        if session.get("status") == "scheduled" and start < now:
            warnings.append("Session start time is in the past but status is still marked scheduled.")

        if warnings:
            session_out["conflict"] = " ".join(warnings)

        result.append(session_out)

    return {
        "sessions": result
    }


def get_progress(caller_id, role, args):
    if not isinstance(args, dict):
        raise ToolError(
            "invalid_request",
            "Arguments must be a JSON object."
        )

    unknown_args = set(args.keys()) - {"student_id", "from", "to"}

    if unknown_args:
        raise ToolError(
            "invalid_request",
            "Unsupported arguments: " + ", ".join(sorted(unknown_args))
        )

    student_id = args.get("student_id")

    if not isinstance(student_id, str) or not student_id.strip():
        raise ToolError(
            "invalid_request",
            "A valid student_id is required."
        )

    def parse_request_date(value, field_name):
        if value is None:
            return None

        if not isinstance(value, str) or not value.strip():
            raise ToolError(
                "invalid_request",
                f"{field_name} must use YYYY-MM-DD format."
            )

        try:
            return datetime.strptime(value, "%Y-%m-%d").date()
        except ValueError:
            raise ToolError(
                "invalid_request",
                f"{field_name} must use YYYY-MM-DD format."
            )

    from_date = parse_request_date(args.get("from"), "from")
    to_date = parse_request_date(args.get("to"), "to")

    if from_date and to_date and from_date > to_date:
        raise ToolError(
            "invalid_request",
            "'from' date cannot be later than 'to' date."
        )

    caller = authenticate_caller(caller_id, role)

    student = safe_require_student_access(caller, student_id)

    actual_student_id = normalize_id(student["student_id"])

    student_logs = [
        log
        for log in DATA["progress_logs"]
        if normalize_id(log.get("student_id")) == actual_student_id
    ]

    entries = []

    for log in student_logs:
        parsed_date = parse_stored_progress_date(log.get("date"))

        if parsed_date is None:
            raise ToolError(
                "needs_clarification",
                f"Progress entry {log.get('log_id', 'unknown')} "
                "has an invalid date."
            )

        if from_date is not None and parsed_date < from_date:
            continue

        if to_date is not None and parsed_date > to_date:
            continue

        entries.append((
            parsed_date,
            {
                "log_id": log["log_id"],
                "student_id": log["student_id"],
                "date": parsed_date.isoformat(),
                "text": log["text"]
            }
        ))

    entries.sort(key=lambda item: (item[0], item[1]["log_id"]))

    return {
        "entries": [
            entry for parsed_date, entry in entries
        ]
    }


def search_faqs(caller_id, role, args):
    if not isinstance(args, dict):
        raise ToolError(
            "invalid_request",
            "Arguments must be a JSON object."
        )

    unknown_args = set(args.keys()) - {"query"}

    if unknown_args:
        raise ToolError(
            "invalid_request",
            "Unsupported arguments: " + ", ".join(sorted(unknown_args))
        )

    query = args.get("query")

    if not isinstance(query, str) or not query.strip():
        raise ToolError(
            "invalid_request",
            "A non-empty search query is required."
        )

    caller = authenticate_caller(caller_id, role)

    query_tokens = faq_search_tokens(query)

    if not query_tokens:
        return {"results": []}

    accessible_faqs = []

    for faq in DATA["faqs"]:
        audience = str(faq.get("audience", "")).strip().lower()

        if audience == "all":
            accessible_faqs.append(faq)

        elif audience == "internal" and caller["role"] == "coach":
            accessible_faqs.append(faq)

    question_matches = []
    answer_matches = []

    for faq in accessible_faqs:
        question = faq.get("question", "")
        answer = faq.get("answer", "")
        category = faq.get("category", "")

        if not isinstance(question, str) or not isinstance(answer, str):
            continue

        question_tokens = faq_search_tokens(question)
        matched_question = query_tokens.intersection(question_tokens)
        if matched_question:
            relevance = len(matched_question) / len(query_tokens)
            if relevance >= 0.60:
                question_matches.append({
                    "faq": faq,
                    "relevance": relevance,
                    "matched_count": len(matched_question),
                })

        searchable_text = " ".join((answer, str(category)))
        answer_tokens = faq_search_tokens(searchable_text)
        matched_answer = query_tokens.intersection(answer_tokens)
        if matched_answer:
            relevance = len(matched_answer) / len(query_tokens)
            if relevance >= 0.60:
                answer_matches.append({
                    "faq": faq,
                    "relevance": relevance,
                    "matched_count": len(matched_answer),
                })

    ranked_results = question_matches if question_matches else answer_matches

    ranked_results.sort(
        key=lambda item: str(item["faq"].get("updated_at", "")),
        reverse=True
    )

    ranked_results.sort(
        key=lambda item: (
            item["relevance"],
            item["matched_count"]
        ),
        reverse=True
    )

    results = []
    seen_questions = set()

    for item in ranked_results:
        faq = item["faq"]
        question_key = " ".join(faq.get("question", "").strip().casefold().split())
        if question_key in seen_questions:
            continue
        seen_questions.add(question_key)

        results.append({
            "faq_id": faq["faq_id"],
            "question": faq["question"],
            "answer": faq["answer"],
            "updated_at": faq["updated_at"]
        })

    return {
        "results": results
    }


def reschedule_session(caller_id, role, args):
    if not isinstance(args, dict):
        raise ToolError(
            "invalid_request",
            "Arguments must be a JSON object."
        )

    unknown_args = set(args.keys()) - {"session_id", "new_datetime"}

    if unknown_args:
        raise ToolError(
            "invalid_request",
            "Unsupported arguments: " + ", ".join(sorted(unknown_args))
        )

    session_id = args.get("session_id")
    new_datetime = args.get("new_datetime")

    if not isinstance(session_id, str) or not session_id.strip():
        raise ToolError(
            "invalid_request",
            "A valid session_id is required."
        )

    if not isinstance(new_datetime, str) or not new_datetime.strip():
        raise ToolError(
            "invalid_request",
            "A valid new_datetime is required."
        )

    caller = authenticate_caller(caller_id, role)

    matching_sessions = [
        session
        for session in DATA["sessions"]
        if normalize_id(session.get("session_id"))
        == normalize_id(session_id)
    ]

    if not matching_sessions:
        raise ToolError(
            "forbidden",
            "You do not have access to this student."
        )

    session = matching_sessions[0]

    if any(item != session for item in matching_sessions[1:]):
        raise ToolError(
            "needs_clarification",
            "Conflicting records exist for this session."
        )

    student = safe_require_student_access(
        caller,
        session.get("student_id")
    )

    student_id = student["student_id"]

    if session.get("status") != "scheduled":
        raise ToolError(
            "invalid_request",
            "Only scheduled sessions can be rescheduled."
        )

    now = parse_application_now()

    try:
        old_start = datetime.fromisoformat(
            session["start"].replace("Z", "+00:00")
        )

        if old_start.tzinfo is None:
            raise ValueError("Session timezone is missing.")

    except (KeyError, ValueError, TypeError):
        raise ToolError(
            "needs_clarification",
            "The original session date is invalid."
        )

    if old_start <= now:
        raise ToolError(
            "invalid_request",
            "A past session cannot be rescheduled."
        )

    if old_start - now < timedelta(hours=12):
        raise ToolError(
            "invalid_request",
            "Rescheduling requires at least 12 hours' notice."
        )

    try:
        new_start = datetime.fromisoformat(
            new_datetime.strip().replace("Z", "+00:00")
        )

        if new_start.tzinfo is None:
            raise ValueError("Timezone is required.")

    except (ValueError, TypeError):
        raise ToolError(
            "invalid_request",
            "new_datetime must be a valid timezone-aware ISO 8601 datetime."
        )

    if new_start <= now:
        raise ToolError(
            "invalid_request",
            "The new session time must be in the future."
        )

    if new_start == old_start:
        raise ToolError(
            "invalid_request",
            "The new time must differ from the current session time."
        )

    if is_winter_break(new_start):
        raise ToolError(
            "invalid_request",
            "No sessions can be scheduled during the winter break (30 December to 3 January)."
        )

    monthly_count = count_monthly_reschedules(student_id, now)

    if monthly_count >= 3:
        raise ToolError(
            "invalid_request",
            "The student has reached the monthly rescheduling limit."
        )

    duration = session.get("duration_min")

    if (
        not isinstance(duration, int)
        or isinstance(duration, bool)
        or duration <= 0
    ):
        raise ToolError(
            "needs_clarification",
            "Session duration is invalid."
        )

    new_end = new_start + timedelta(minutes=duration)

    mentor_id = normalize_id(session.get("mentor_id"))

    for other in DATA["sessions"]:

        if normalize_id(other.get("session_id")) == normalize_id(session_id):
            continue

        if other.get("status") != "scheduled":
            continue

        same_student = (
            normalize_id(other.get("student_id"))
            == normalize_id(student_id)
        )

        same_mentor = (
            bool(mentor_id)
            and normalize_id(other.get("mentor_id")) == mentor_id
        )

        if not (same_student or same_mentor):
            continue

        try:
            other_start = datetime.fromisoformat(
                other["start"].replace("Z", "+00:00")
            )

            if other_start.tzinfo is None:
                raise ValueError("Timezone missing.")

            other_duration = other["duration_min"]

            if (
                not isinstance(other_duration, int)
                or isinstance(other_duration, bool)
                or other_duration <= 0
            ):
                raise ValueError("Invalid duration.")

            other_end = other_start + timedelta(
                minutes=other_duration
            )

        except (KeyError, ValueError, TypeError):
            raise ToolError(
                "needs_clarification",
                "Unable to verify a potentially conflicting session."
            )

        if new_start < other_end and other_start < new_end:
            raise ToolError(
                "invalid_request",
                "The requested time conflicts with another scheduled session."
            )

    action_record = {
        "action_id": str(uuid4()),
        "tool": "reschedule_session",
        "caller_id": caller_id,
        "role": caller["role"],
        "student_id": student_id,
        "session_id": session["session_id"],
        "old_datetime": session["start"],
        "new_datetime": new_start.isoformat(),
        "created_at": now.isoformat()
    }

    try:
        append_action(action_record)
    except OSError as error:
        raise ToolError(
            "needs_clarification",
            "Unable to record the rescheduling action."
        ) from error

    for item in matching_sessions:
        item["start"] = new_start.isoformat()

    summary = session.get("summary_for_family")

    if not isinstance(summary, str) or not summary.strip():
        summary = None

    return {
        "session": {
            "session_id": session["session_id"],
            "student_id": session["student_id"],
            "type": session["type"],
            "mentor_name": session["mentor_name"],
            "start": session["start"],
            "duration_min": session["duration_min"],
            "status": session["status"],
            "summary": summary
        }
    }


def escalate_to_coach(caller_id, role, args):
    if not isinstance(args, dict):
        raise ToolError(
            "invalid_request",
            "Arguments must be a JSON object."
        )

    unknown_args = set(args.keys()) - {
        "student_id", "reason", "summary"
    }

    if unknown_args:
        raise ToolError(
            "invalid_request",
            "Unsupported arguments: " + ", ".join(sorted(unknown_args))
        )

    student_id = args.get("student_id")
    reason = args.get("reason")
    summary = args.get("summary")

    if not isinstance(student_id, str) or not student_id.strip():
        raise ToolError("invalid_request", "A valid student_id is required.")

    if not isinstance(reason, str) or not reason.strip():
        raise ToolError("invalid_request", "A non-empty reason is required.")

    if not isinstance(summary, str) or not summary.strip():
        raise ToolError("invalid_request", "A non-empty summary is required.")

    caller = authenticate_caller(caller_id, role)

    student = safe_require_student_access(caller, student_id)

    actual_student_id = normalize_id(student["student_id"])
    coach_id = normalize_id(student.get("coach_id"))

    coach = next(
        (
            item for item in DATA["coaches"]
            if normalize_id(item.get("coach_id")) == coach_id
        ),
        None
    )

    if coach is None:
        raise ToolError(
            "needs_clarification",
            "The student's assigned coach could not be verified."
        )

    coach_student_ids = {
        normalize_id(sid)
        for sid in coach.get("student_ids", [])
    }

    if actual_student_id not in coach_student_ids:
        raise ToolError(
            "needs_clarification",
            "The coach and student assignment records do not match."
        )

    now = parse_application_now()

    task_id = next_sequential_id("escalate_to_coach", "T")

    action_record = {
        "action_id": str(uuid4()),
        "tool": "escalate_to_coach",
        "task_id": task_id,
        "caller_id": caller_id,
        "role": caller["role"],
        "student_id": student["student_id"],
        "coach_id": coach["coach_id"],
        "reason": reason.strip(),
        "summary": summary.strip(),
        "created_at": now.isoformat()
    }

    try:
        append_action(action_record)
    except OSError as error:
        raise ToolError(
            "needs_clarification",
            "Unable to record the escalation task."
        ) from error

    return {
        "task": {
            "task_id": task_id,
            "student_id": student["student_id"],
            "coach_id": coach["coach_id"],
            "reason": reason.strip()
        }
    }


def log_feedback(caller_id, role, args):
    if not isinstance(args, dict):
        raise ToolError(
            "invalid_request",
            "Arguments must be a JSON object."
        )

    unknown_args = set(args.keys()) - {"student_id", "text"}

    if unknown_args:
        raise ToolError(
            "invalid_request",
            "Unsupported arguments: " + ", ".join(sorted(unknown_args))
        )

    student_id = args.get("student_id")
    feedback_text = args.get("text")

    if not isinstance(student_id, str) or not student_id.strip():
        raise ToolError("invalid_request", "A valid student_id is required.")

    if not isinstance(feedback_text, str) or not feedback_text.strip():
        raise ToolError(
            "invalid_request",
            "Feedback text must be a non-empty string."
        )

    caller = authenticate_caller(caller_id, role)

    student = safe_require_student_access(caller, student_id)

    now = parse_application_now()

    feedback_id = next_sequential_id("log_feedback", "FB")

    action_record = {
        "action_id": str(uuid4()),
        "tool": "log_feedback",
        "feedback_id": feedback_id,
        "caller_id": caller_id,
        "role": caller["role"],
        "student_id": student["student_id"],
        "text": feedback_text.strip(),
        "created_at": now.isoformat()
    }

    try:
        append_action(action_record)
    except OSError as error:
        raise ToolError(
            "needs_clarification",
            "Unable to record feedback."
        ) from error

    return {
        "feedback": {
            "feedback_id": feedback_id,
            "student_id": student["student_id"]
        }
    }