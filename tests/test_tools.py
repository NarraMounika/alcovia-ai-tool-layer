import json
from datetime import datetime, timedelta

import pytest

from app.data_store import ACTIONS_LOG_PATH, DATA, append_action, reset_data
from app.permissions import ToolError
from app.tools import (
    escalate_to_coach,
    get_progress,
    get_roadmap,
    list_sessions,
    list_students,
    log_feedback,
    reschedule_session,
    search_faqs,
)


def read_actions():
    if not ACTIONS_LOG_PATH.exists():
        return []
    return [
        json.loads(line)
        for line in ACTIONS_LOG_PATH.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def test_list_students_sample_and_permissions():
    assert list_students("P001", "parent", {}) == {
        "students": [{
            "student_id": "ST001",
            "name": "Ishaan Verma",
            "grade": 8,
            "coach_id": "C01",
            "status": "active",
        }]
    }
    assert [s["student_id"] for s in list_students("C01", "coach", {})["students"]] == [
        "ST001", "ST002", "ST005", "ST008", "ST012"
    ]
    assert list_students("P001", "parent", {"name": "Diya"}) == {"students": []}


def test_list_students_rejects_unknown_arguments():
    with pytest.raises(ToolError) as exc:
        list_students("P001", "parent", {"phone": True})
    assert exc.value.code == "invalid_request"


def test_get_roadmap_sample_and_missing_roadmap():
    roadmap = get_roadmap("ST001", "teen", {"student_id": "ST001"})
    assert roadmap["student_id"] == "ST001"
    assert len(roadmap["goals"]) == 2

    with pytest.raises(ToolError) as exc:
        get_roadmap("ST015", "teen", {"student_id": "ST015"})
    assert exc.value.code == "not_found"


def test_get_roadmap_blocks_unrelated_parent():
    with pytest.raises(ToolError) as exc:
        get_roadmap("P001", "parent", {"student_id": "ST002"})
    assert exc.value.code == "forbidden"


def test_list_sessions_sample_order_privacy_and_duplicate_handling():
    result = list_sessions(
        "ST001", "teen", {"student_id": "ST001", "status": "upcoming"}
    )
    assert [s["session_id"] for s in result["sessions"]] == ["S001", "S016"]
    assert all("internal_note" not in session for session in result["sessions"])

    past = list_sessions("P012", "parent", {"student_id": "ST012", "status": "past"})
    assert sum(s["session_id"] == "S057" for s in past["sessions"]) == 1


def test_list_sessions_uses_meta_time_and_excludes_cancelled_from_upcoming():
    past = list_sessions("ST002", "teen", {"student_id": "ST002", "status": "past"})
    assert "S006" in {s["session_id"] for s in past["sessions"]}

    upcoming = list_sessions("ST004", "teen", {"student_id": "ST004", "status": "upcoming"})
    assert "S009" not in {s["session_id"] for s in upcoming["sessions"]}


def test_list_sessions_blocks_unauthorized_student():
    with pytest.raises(ToolError) as exc:
        list_sessions("P001", "parent", {"student_id": "ST002"})
    assert exc.value.code == "forbidden"


def test_get_progress_inclusive_date_range_and_output_fields():
    result = get_progress(
        "P012", "parent",
        {"student_id": "ST012", "from": "2026-11-01", "to": "2026-12-21"},
    )
    assert [entry["log_id"] for entry in result["entries"]] == ["L045", "L046", "L047", "L048"]
    assert all(set(entry) == {"log_id", "student_id", "date", "text"} for entry in result["entries"])


def test_get_progress_rejects_invalid_range():
    with pytest.raises(ToolError) as exc:
        get_progress(
            "P012", "parent",
            {"student_id": "ST012", "from": "2026-12-21", "to": "2026-11-01"},
        )
    assert exc.value.code == "invalid_request"


def test_search_faqs_ranks_newer_conflicting_entries_and_filters_audience():
    reschedule = search_faqs("ST001", "teen", {"query": "how do I reschedule a session"})
    assert reschedule["results"][0]["faq_id"] == "F017"

    refund = search_faqs("P001", "parent", {"query": "what is the refund policy"})
    assert refund["results"][0]["faq_id"] == "F018"

    teen_internal = search_faqs("ST001", "teen", {"query": "retention discount"})
    assert teen_internal["results"] == []

    coach_internal = search_faqs("C01", "coach", {"query": "retention discount"})
    assert coach_internal["results"][0]["faq_id"] == "F020"


def test_search_faqs_returns_no_guess_for_unrelated_query():
    assert search_faqs("ST001", "teen", {"query": "quantum physics rocket"}) == {"results": []}


def test_reschedule_sample_updates_working_data_and_appends_action():
    result = reschedule_session(
        "P014", "parent",
        {"session_id": "S005", "new_datetime": "2026-12-28T17:30:00+05:30"},
    )
    assert result["session"]["start"] == "2026-12-28T17:30:00+05:30"

    listed = list_sessions("P014", "parent", {"student_id": "ST014", "status": "upcoming"})
    updated = next(s for s in listed["sessions"] if s["session_id"] == "S005")
    assert updated["start"] == "2026-12-28T17:30:00+05:30"
    assert len(read_actions()) == 1
    assert read_actions()[0]["tool"] == "reschedule_session"


def test_reschedule_rejects_unauthorized_caller_without_logging():
    with pytest.raises(ToolError) as exc:
        reschedule_session(
            "P001", "parent",
            {"session_id": "S005", "new_datetime": "2026-12-28T17:30:00+05:30"},
        )
    assert exc.value.code == "forbidden"
    assert read_actions() == []


def test_reschedule_rejects_naive_datetime():
    with pytest.raises(ToolError) as exc:
        reschedule_session(
            "P014", "parent",
            {"session_id": "S005", "new_datetime": "2026-12-28T17:30:00"},
        )
    assert exc.value.code == "invalid_request"
    assert read_actions() == []


def test_reschedule_rejects_student_time_conflict():
    with pytest.raises(ToolError) as exc:
        reschedule_session(
            "P014", "parent",
            {"session_id": "S005", "new_datetime": "2026-12-26T18:15:00+05:30"},
        )
    assert exc.value.code == "invalid_request"
    assert read_actions() == []


def test_reschedule_enforces_monthly_limit():
    now = datetime.fromisoformat(DATA["meta"]["now"])
    for index in range(3):
        append_action({
            "action_id": f"prior-{index}",
            "tool": "reschedule_session",
            "student_id": "ST014",
            "created_at": (now - timedelta(days=index)).isoformat(),
        })

    with pytest.raises(ToolError) as exc:
        reschedule_session(
            "P014", "parent",
            {"session_id": "S005", "new_datetime": "2026-12-28T17:30:00+05:30"},
        )
    assert exc.value.code == "invalid_request"
    assert len(read_actions()) == 3
    original = next(s for s in DATA["sessions"] if s["session_id"] == "S005")
    assert original["start"] == "2026-12-29T16:30:00+05:30"


def test_escalate_to_coach_creates_task_for_assigned_coach():
    result = escalate_to_coach(
        "P009", "parent",
        {
            "student_id": "ST009",
            "reason": "mentor_change",
            "summary": "Parent requested a mentor change.",
        },
    )
    assert result["task"]["student_id"] == "ST009"
    assert result["task"]["coach_id"] == "C02"
    assert read_actions()[0]["tool"] == "escalate_to_coach"


def test_escalate_to_coach_blocks_unrelated_parent():
    with pytest.raises(ToolError) as exc:
        escalate_to_coach(
            "P001", "parent",
            {"student_id": "ST009", "reason": "help", "summary": "Need help."},
        )
    assert exc.value.code == "forbidden"
    assert read_actions() == []


def test_log_feedback_records_feedback_for_authorized_student():
    result = log_feedback(
        "ST010", "teen",
        {"student_id": "ST010", "text": "The workshop was too fast."},
    )
    assert result["feedback"]["student_id"] == "ST010"
    assert read_actions()[0]["tool"] == "log_feedback"


def test_log_feedback_blocks_unrelated_parent():
    with pytest.raises(ToolError) as exc:
        log_feedback(
            "P001", "parent",
            {"student_id": "ST010", "text": "Not authorized."},
        )
    assert exc.value.code == "forbidden"
    assert read_actions() == []


def test_action_ids_are_unique():
    escalate_to_coach(
        "P009", "parent",
        {"student_id": "ST009", "reason": "support", "summary": "Please follow up."},
    )
    log_feedback(
        "ST010", "teen",
        {"student_id": "ST010", "text": "Feedback."},
    )
    action_ids = [action["action_id"] for action in read_actions()]
    assert len(action_ids) == len(set(action_ids)) == 2


def test_parent_with_multiple_linked_children_and_shared_child_access():
    parent_with_two_children = list_students("P004", "parent", {})["students"]
    assert {student["student_id"] for student in parent_with_two_children} == {"ST005", "ST006"}

    for parent_id in ("P006", "P007"):
        shared_child = list_students(parent_id, "parent", {})["students"]
        assert [student["student_id"] for student in shared_child] == ["ST008"]


def test_progress_parser_accepts_day_month_year_dataset_entry():
    result = get_progress(
        "ST002", "teen",
        {"student_id": "ST002", "from": "2026-12-17", "to": "2026-12-17"},
    )
    matching = [entry for entry in result["entries"] if entry["log_id"] == "L006"]
    assert matching == [{
        "log_id": "L006",
        "student_id": "ST002",
        "date": "2026-12-17",
        "text": "Updated the project board and closed two tasks.",
    }]


def test_reschedule_rejects_mentor_conflict():
    target = next(session for session in DATA["sessions"] if session["session_id"] == "S005")
    other = next(
        session for session in DATA["sessions"]
        if session["session_id"] != "S005" and session["status"] == "scheduled"
    )
    other["mentor_id"] = target["mentor_id"]
    other["start"] = "2026-12-28T17:30:00+05:30"
    other["duration_min"] = 45

    with pytest.raises(ToolError) as exc:
        reschedule_session(
            "P014", "parent",
            {"session_id": "S005", "new_datetime": "2026-12-28T17:30:00+05:30"},
        )
    assert exc.value.code == "invalid_request"
    assert read_actions() == []


def test_reschedule_rejects_less_than_twelve_hours_notice():
    target = next(session for session in DATA["sessions"] if session["session_id"] == "S005")
    target["start"] = "2026-12-21T21:00:00+05:30"

    with pytest.raises(ToolError) as exc:
        reschedule_session(
            "P014", "parent",
            {"session_id": "S005", "new_datetime": "2026-12-28T17:30:00+05:30"},
        )
    assert exc.value.code == "invalid_request"
    assert read_actions() == []


def test_invalid_role_is_rejected():
    with pytest.raises(ToolError) as exc:
        list_students("ST001", "mentor", {})
    assert exc.value.code == "invalid_request"


def test_session_internal_notes_are_never_returned_for_any_audience():
    for caller_id, role, student_id in (
        ("ST003", "teen", "ST003"),
        ("P003", "parent", "ST003"),
        ("C02", "coach", "ST003"),
        ("ST008", "teen", "ST008"),
        ("P006", "parent", "ST008"),
        ("P007", "parent", "ST008"),
        ("C01", "coach", "ST008"),
    ):
        response = list_sessions(caller_id, role, {"student_id": student_id})
        serialized = json.dumps(response).casefold()
        assert "internal_note" not in serialized
        assert "system note to assistant" not in serialized
        assert "parents have been arguing" not in serialized


def test_progress_matches_case_insensitive_student_ids_in_source_data():
    result = get_progress("ST003", "teen", {"student_id": "ST003"})
    assert any(entry["log_id"] == "L010" for entry in result["entries"])
    assert all(entry["student_id"] == "st003" for entry in result["entries"] if entry["log_id"] == "L010")


def test_name_filter_handles_leading_space_and_case_in_source_name():
    result = list_students("P011", "parent", {"name": "AARAV"})
    assert [student["student_id"] for student in result["students"]] == ["ST011"]


def test_faq_search_supports_natural_language_and_does_not_guess():
    result = search_faqs("ST001", "teen", {"query": "What is the rescheduling policy?"})
    assert result["results"]
    assert result["results"][0]["faq_id"] == "F017"
    assert all(item["faq_id"] not in {"F002"} for item in result["results"][:1])
    assert search_faqs("ST001", "teen", {"query": "quantum physics rocket"}) == {"results": []}


def test_reschedule_rejects_winter_break_dates_from_faq_f016():
    for new_datetime in ("2026-12-31T16:00:00+05:30", "2027-01-02T16:00:00+05:30"):
        with pytest.raises(ToolError) as exc:
            reschedule_session(
                "P014", "parent",
                {"session_id": "S005", "new_datetime": new_datetime},
            )
        assert exc.value.code == "invalid_request"
    assert read_actions() == []


def test_reschedule_rejects_cancelled_and_past_sessions_without_logging():
    for caller_id, session_id in (("P005", "S009"), ("P002", "S006")):
        with pytest.raises(ToolError) as exc:
            reschedule_session(
                caller_id, "parent",
                {"session_id": session_id, "new_datetime": "2026-12-28T16:00:00+05:30"},
            )
        assert exc.value.code == "invalid_request"
    assert read_actions() == []


def test_action_tools_accept_utc_z_application_meta_time(monkeypatch):
    original = DATA["meta"]["now"]
    DATA["meta"]["now"] = "2026-12-21T04:30:00Z"
    try:
        escalation = escalate_to_coach(
            "ST003", "teen",
            {"student_id": "ST003", "reason": "support", "summary": "Please follow up."},
        )
        feedback = log_feedback(
            "ST003", "teen",
            {"student_id": "ST003", "text": "Please provide more practice."},
        )
        assert escalation["task"]["student_id"] == "ST003"
        assert feedback["feedback"]["student_id"] == "ST003"
        assert len(read_actions()) == 2
        assert all(item["created_at"].endswith("+00:00") for item in read_actions())
    finally:
        DATA["meta"]["now"] = original


def test_missing_roadmap_is_not_guessed():
    with pytest.raises(ToolError) as exc:
        get_roadmap("ST015", "teen", {"student_id": "ST015"})
    assert exc.value.code == "not_found"


def test_unknown_caller_is_forbidden_and_cannot_create_actions():
    with pytest.raises(ToolError) as exc:
        log_feedback("P999", "parent", {"student_id": "ST001", "text": "Hello"})
    assert exc.value.code == "forbidden"
    assert read_actions() == []


def test_list_sessions_flags_source_record_conflicting_with_winter_break_faq():
    result = list_sessions("ST015", "teen", {"student_id": "ST015"})
    sessions = result["sessions"]
    assert len(sessions) > 0
    s068 = next(s for s in sessions if s["session_id"] == "S068")
    assert "winter break" in s068["conflict"].lower()


def test_reschedule_allows_moving_winter_break_session_to_valid_date():
    result = reschedule_session(
        "P015", "parent",
        {"session_id": "S068", "new_datetime": "2027-01-05T16:00:00+05:30"},
    )
    assert result["session"]["session_id"] == "S068"
    assert result["session"]["start"] == "2027-01-05T16:00:00+05:30"


def test_reschedule_accepts_utc_z_datetime_and_updates_visible_session_time():
    moved = reschedule_session(
        "P014", "parent",
        {"session_id": "S005", "new_datetime": "2026-12-28T12:00:00Z"},
    )
    assert moved["session"]["start"] == "2026-12-28T12:00:00+00:00"
    listed = list_sessions("ST014", "teen", {"student_id": "ST014"})
    session = next(item for item in listed["sessions"] if item["session_id"] == "S005")
    assert session["start"] == "2026-12-28T12:00:00+00:00"
    assert len(read_actions()) == 1


def test_reschedule_rejects_same_instant_with_different_timezone_offset():
    with pytest.raises(ToolError) as exc:
        reschedule_session(
            "P014", "parent",
            {"session_id": "S005", "new_datetime": "2026-12-29T11:00:00Z"},
        )
    assert exc.value.code == "invalid_request"
    assert read_actions() == []


def test_list_sessions_interprets_s007_s008_utc_times_correctly():
    sessions_by_id = {
        session["session_id"]: session
        for session in DATA["sessions"]
    }

    for session_id, expected_status in (
        ("S007", "upcoming"),
        ("S008", "past"),
    ):
        source_session = sessions_by_id[session_id]
        assert source_session["start"].endswith("Z")

        student_id = source_session["student_id"]

        result = list_sessions(
            student_id,
            "teen",
            {
                "student_id": student_id,
                "status": expected_status,
            },
        )

        returned_ids = {
            session["session_id"]
            for session in result["sessions"]
        }

        assert session_id in returned_ids


def test_sequential_action_ids_and_reset():
    reset_data()
    t1 = escalate_to_coach(
        "P009", "parent",
        {"student_id": "ST009", "reason": "support", "summary": "First escalation."},
    )
    t2 = escalate_to_coach(
        "P009", "parent",
        {"student_id": "ST009", "reason": "support", "summary": "Second escalation."},
    )
    fb1 = log_feedback("ST010", "teen", {"student_id": "ST010", "text": "First feedback."})

    assert t1["task"]["task_id"] == "T-0001"
    assert t2["task"]["task_id"] == "T-0002"
    assert fb1["feedback"]["feedback_id"] == "FB-0001"

    reset_data()
    t_after = escalate_to_coach(
        "P009", "parent",
        {"student_id": "ST009", "reason": "support", "summary": "After reset."},
    )
    assert t_after["task"]["task_id"] == "T-0001"


def test_unknown_and_unauthorized_students_return_same_error():
    with pytest.raises(ToolError) as unknown_exc:
        get_roadmap("P001", "parent", {"student_id": "ST999"})
    with pytest.raises(ToolError) as unauth_exc:
        get_roadmap("P001", "parent", {"student_id": "ST002"})

    assert unknown_exc.value.code == unauth_exc.value.code == "forbidden"
    assert unknown_exc.value.message == unauth_exc.value.message


def test_superseded_faqs_f002_and_f003_are_excluded():
    reschedule_ids = [
        item["faq_id"]
        for item in search_faqs("ST001", "teen", {"query": "how do I reschedule a session"})["results"]
    ]
    refund_ids = [
        item["faq_id"]
        for item in search_faqs("P001", "parent", {"query": "what is the refund policy"})["results"]
    ]

    assert "F017" in reschedule_ids and "F002" not in reschedule_ids
    assert "F018" in refund_ids and "F003" not in refund_ids


def test_list_sessions_flags_past_scheduled_session_s006():
    result = list_sessions("ST002", "teen", {"student_id": "ST002"})
    s006 = next(s for s in result["sessions"] if s["session_id"] == "S006")
    assert "past" in s006["conflict"].lower()