import json

from fastapi.testclient import TestClient

from app.data_store import ACTIONS_LOG_PATH, DATA, reset_data
from app.main import app

client = TestClient(app)


def read_actions():
    if not ACTIONS_LOG_PATH.exists():
        return []
    return [
        json.loads(line)
        for line in ACTIONS_LOG_PATH.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def test_tool_discovery_lists_all_eight_schemas():
    response = client.get("/tools")
    assert response.status_code == 200
    tools = response.json()
    expected = {
        "list_students", "get_roadmap", "list_sessions", "get_progress",
        "search_faqs", "reschedule_session", "escalate_to_coach", "log_feedback",
    }
    assert {tool["name"] for tool in tools} == expected
    for tool in tools:
        assert tool["description"]
        assert tool["parameters"]["type"] == "object"
        assert tool["parameters"]["additionalProperties"] is False


def test_tool_endpoint_documents_request_body_for_swagger():
    openapi = client.get("/openapi.json").json()
    operation = openapi["paths"]["/tools/{tool_name}"]["post"]
    request_body = operation["requestBody"]
    assert request_body["required"] is True
    schema = request_body["content"]["application/json"]["schema"]
    assert set(schema["required"]) == {"caller_id", "role", "args"}
    assert schema["properties"]["role"]["enum"] == ["teen", "parent", "coach"]


def test_all_eight_sample_calls_through_http_api():
    reset_data()
    for sample in DATA["sample_calls"]:
        response = client.post(f"/tools/{sample['tool']}", json=sample["request"])
        assert response.status_code == 200
        body = response.json()
        assert body["ok"] is True, (sample["tool"], body)
        assert "data" in body

        if sample["tool"] in {
            "list_students", "get_roadmap", "list_sessions",
            "get_progress", "search_faqs",
        }:
            assert body["data"] == sample["response"]["data"]

    assert len(read_actions()) == 3


def test_tool_error_uses_required_error_envelope():
    response = client.post(
        "/tools/get_roadmap",
        json={
            "caller_id": "P001",
            "role": "parent",
            "args": {"student_id": "ST002"},
        },
    )
    body = response.json()
    assert body == {
        "ok": False,
        "error": {
            "code": "forbidden",
            "message": "You do not have access to this student.",
        },
    }


def test_unknown_tool_returns_structured_not_found():
    response = client.post(
        "/tools/not_a_tool",
        json={"caller_id": "ST001", "role": "teen", "args": {}},
    )
    assert response.json()["ok"] is False
    assert response.json()["error"]["code"] == "not_found"


def test_invalid_request_envelope_for_missing_fields():
    response = client.post("/tools/list_students", json={"caller_id": "P001"})
    assert response.json()["ok"] is False
    assert response.json()["error"]["code"] == "invalid_request"


def test_invalid_json_returns_structured_error():
    response = client.post(
        "/tools/list_students",
        content="not valid json",
        headers={"content-type": "application/json"},
    )
    assert response.json()["ok"] is False
    assert response.json()["error"]["code"] == "invalid_request"


def test_parent_cannot_read_another_students_data_via_api():
    response = client.post(
        "/tools/get_progress",
        json={
            "caller_id": "P001",
            "role": "parent",
            "args": {"student_id": "ST012"},
        },
    )
    assert response.json()["error"]["code"] == "forbidden"


def test_session_api_does_not_expose_internal_notes():
    response = client.post(
        "/tools/list_sessions",
        json={
            "caller_id": "ST012",
            "role": "teen",
            "args": {"student_id": "ST012"},
        },
    )
    assert response.json()["ok"] is True
    for session in response.json()["data"]["sessions"]:
        assert "internal_note" not in session


def test_reset_restores_data_and_clears_action_log():
    moved = client.post(
        "/tools/reschedule_session",
        json={
            "caller_id": "P014",
            "role": "parent",
            "args": {
                "session_id": "S005",
                "new_datetime": "2026-12-28T17:30:00+05:30",
            },
        },
    )
    assert moved.json()["ok"] is True
    assert read_actions()

    reset_response = client.post("/reset")
    assert reset_response.json() == {"ok": True, "data": {}}
    assert read_actions() == []

    sessions = client.post(
        "/tools/list_sessions",
        json={
            "caller_id": "P014",
            "role": "parent",
            "args": {"student_id": "ST014"},
        },
    ).json()["data"]["sessions"]
    original = next(session for session in sessions if session["session_id"] == "S005")
    assert original["start"] == "2026-12-29T16:30:00+05:30"


def test_teen_cannot_access_another_students_roadmap():
    response = client.post(
        "/tools/get_roadmap",
        json={
            "caller_id": "ST001",
            "role": "teen",
            "args": {"student_id": "ST002"},
        },
    )
    assert response.json()["ok"] is False
    assert response.json()["error"]["code"] == "forbidden"


def test_parent_cannot_access_another_familys_student():
    response = client.post(
        "/tools/get_roadmap",
        json={
            "caller_id": "P001",
            "role": "parent",
            "args": {"student_id": "ST002"},
        },
    )
    assert response.json()["ok"] is False
    assert response.json()["error"]["code"] == "forbidden"


def test_unknown_and_unauthorized_student_return_same_error():
    unauthorized = client.post(
        "/tools/get_roadmap",
        json={
            "caller_id": "P001",
            "role": "parent",
            "args": {"student_id": "ST002"},
        },
    )
    unknown = client.post(
        "/tools/get_roadmap",
        json={
            "caller_id": "P001",
            "role": "parent",
            "args": {"student_id": "ST999"},
        },
    )
    assert unauthorized.json()["error"]["code"] == unknown.json()["error"]["code"] == "forbidden"
    assert unauthorized.json()["error"]["message"] == unknown.json()["error"]["message"]


def test_reschedule_does_not_reveal_unauthorized_session_existence():
    unauthorized = client.post(
        "/tools/reschedule_session",
        json={
            "caller_id": "P001",
            "role": "parent",
            "args": {
                "session_id": "S020",
                "new_datetime": "2027-02-01T16:00:00+05:30",
            },
        },
    )
    unknown = client.post(
        "/tools/reschedule_session",
        json={
            "caller_id": "P001",
            "role": "parent",
            "args": {
                "session_id": "S999",
                "new_datetime": "2027-02-01T16:00:00+05:30",
            },
        },
    )
    assert unauthorized.json()["ok"] is False
    assert unknown.json()["ok"] is False
    assert unauthorized.json()["error"]["code"] == unknown.json()["error"]["code"] == "forbidden"
    assert unauthorized.json()["error"]["message"] == unknown.json()["error"]["message"]