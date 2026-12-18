"""HTTP API for the Alcovia assistant tool layer."""

import json
import logging
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from app.data_store import reset_data
from app.permissions import ToolError
from app.tools import (
    list_students,
    get_roadmap,
    list_sessions,
    get_progress,
    search_faqs,
    reschedule_session,
    escalate_to_coach,
    log_feedback,
)

logger = logging.getLogger(__name__)

app = FastAPI(
    title="Alcovia Assistant Tool Layer",
    description=(
        "A permission-checked HTTP service exposing the eight tools "
        "available to the Alcovia assistant."
    ),
    version="1.0.0",
)

# Shared error guidance for tool discovery.
ERROR_GUIDANCE = (
    " Possible errors: forbidden means the caller lacks permission; "
    "not_found means the requested record does not exist; "
    "invalid_request means the arguments violate the tool's requirements; "
    "needs_clarification means the data is conflicting or the request "
    "cannot safely be completed."
)

# The tool registry is the single source of truth for dispatch and discovery.
TOOL_REGISTRY: dict[str, dict[str, Any]] = {
    "list_students": {
        "function": list_students,
        "description": (
            "List only the students the authenticated caller is allowed to act for. "
            "A teen sees their own record, a parent sees linked children, and a coach "
            "sees assigned students. Optionally filter accessible students by name. "
            "Use this tool to identify the student_id before requesting student-specific data."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "name": {
                    "type": "string",
                    "description": "Optional case-insensitive substring of the student's name.",
                }
            },
            "additionalProperties": False,
        },
    },
    "get_roadmap": {
        "function": get_roadmap,
        "description": (
            "Retrieve the goals and milestones for one student. The caller must be "
            "the teen, a linked parent, or the student's assigned coach. A student "
            "without a roadmap returns not_found; do not infer or create missing goals."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "student_id": {
                    "type": "string",
                    "description": "The student's ID.",
                }
            },
            "required": ["student_id"],
            "additionalProperties": False,
        },
    },
    "list_sessions": {
        "function": list_sessions,
        "description": (
            "List a student's sessions. Set status to upcoming or past to filter "
            "by the fixed application time in meta.json; omit status to return all "
            "sessions. Upcoming results exclude cancelled sessions. Only the "
            "family-safe summary is returned; internal notes are never exposed."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "student_id": {
                    "type": "string",
                    "description": "The student's ID.",
                },
                "status": {
                    "type": "string",
                    "enum": ["upcoming", "past"],
                    "description": "Optional session time filter.",
                },
            },
            "required": ["student_id"],
            "additionalProperties": False,
        },
    },
    "get_progress": {
        "function": get_progress,
        "description": (
            "Retrieve progress entries for an authorized student. Optional from and to "
            "dates use YYYY-MM-DD and are inclusive. Results are ordered earliest first."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "student_id": {
                    "type": "string",
                    "description": "The student's ID.",
                },
                "from": {
                    "type": "string",
                    "format": "date",
                    "description": "Optional inclusive start date (YYYY-MM-DD).",
                },
                "to": {
                    "type": "string",
                    "format": "date",
                    "description": "Optional inclusive end date (YYYY-MM-DD).",
                },
            },
            "required": ["student_id"],
            "additionalProperties": False,
        },
    },
    "search_faqs": {
        "function": search_faqs,
        "description": (
            "Search the program FAQs for an answer to the caller's question. "
            "Only audience=all FAQs are visible to teens and parents; coaches may also "
            "see audience=internal FAQs. Relevant newer entries rank ahead of older "
            "conflicting entries. If no relevant result is returned, do not invent an answer."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "The question or search phrase.",
                }
            },
            "required": ["query"],
            "additionalProperties": False,
        },
    },
    "reschedule_session": {
        "function": reschedule_session,
        "description": (
            "Move an eligible scheduled session to a new timezone-aware ISO 8601 datetime. "
            "The caller must be authorized for the session's student. The session must be "
            "in the future, at least 12 hours' notice must remain, the new time must be future, "
            "and there must be no overlapping session for that student or mentor. The current "
            "implementation follows the newer FAQ F017 assumption: at most 3 reschedules per "
            "student in the application calendar month. Rescheduling dates during the winter "
            "break are not allowed. Successful changes are recorded; failed requests do not "
            "change the session."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "session_id": {
                    "type": "string",
                    "description": "The session to move.",
                },
                "new_datetime": {
                    "type": "string",
                    "format": "date-time",
                    "description": (
                        "New timezone-aware ISO 8601 start datetime, "
                        "e.g. 2026-12-28T17:30:00+05:30."
                    ),
                },
            },
            "required": ["session_id", "new_datetime"],
            "additionalProperties": False,
        },
    },
    "escalate_to_coach": {
        "function": escalate_to_coach,
        "description": (
            "Create an action-log task for the assigned coach about an authorized student's "
            "issue. This tool does not send a message or notification. Provide a concise reason "
            "and a useful summary. The returned task identifies the student's assigned coach."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "student_id": {
                    "type": "string",
                    "description": "The student's ID.",
                },
                "reason": {
                    "type": "string",
                    "description": "Short reason for the escalation.",
                },
                "summary": {
                    "type": "string",
                    "description": "Context the coach needs to understand the request.",
                },
            },
            "required": ["student_id", "reason", "summary"],
            "additionalProperties": False,
        },
    },
    "log_feedback": {
        "function": log_feedback,
        "description": (
            "Record feedback or a complaint for a student the caller is authorized to access. "
            "This tool only appends an action-log entry; it does not send a message or notification."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "student_id": {
                    "type": "string",
                    "description": "The student's ID.",
                },
                "text": {
                    "type": "string",
                    "description": "Feedback text to record.",
                },
            },
            "required": ["student_id", "text"],
            "additionalProperties": False,
        },
    },
}


def _error_payload(code: str, message: str) -> dict[str, Any]:
    return {
        "ok": False,
        "error": {
            "code": code,
            "message": message,
        },
    }


def _error_response(code: str, message: str) -> JSONResponse:
    """Return the assignment's structured tool error envelope."""
    # Tool failures use the contract's error codes.
    # Keep HTTP 200 for handled tool outcomes so callers
    # always parse the same tool-response envelope.
    return JSONResponse(
        status_code=200,
        content=_error_payload(code, message),
    )


@app.get("/tools")
async def list_tool_descriptions() -> list[dict[str, Any]]:
    """Describe the tools and their argument JSON Schemas for the model."""
    return [
        {
            "name": name,
            "description": definition["description"] + ERROR_GUIDANCE,
            "parameters": definition["parameters"],
        }
        for name, definition in TOOL_REGISTRY.items()
    ]


@app.post(
    "/tools/{tool_name}",
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {
                "application/json": {
                    "schema": {
                        "type": "object",
                        "required": ["caller_id", "role", "args"],
                        "properties": {
                            "caller_id": {
                                "type": "string",
                                "description": "Authenticated caller ID from the logged-in app.",
                            },
                            "role": {
                                "type": "string",
                                "enum": ["teen", "parent", "coach"],
                                "description": "Authenticated caller role.",
                            },
                            "args": {
                                "type": "object",
                                "description": (
                                    "Arguments for the selected tool. See GET /tools "
                                    "for that tool's specific JSON Schema."
                                ),
                                "additionalProperties": True,
                            },
                        },
                        "additionalProperties": False,
                    },
                }
            },
        }
    },
)
async def call_tool(tool_name: str, request: Request) -> JSONResponse:
    """Validate a tool request, enforce tool rules, and wrap its result."""
    definition = TOOL_REGISTRY.get(tool_name)
    if definition is None:
        return _error_response("not_found", f"Unknown tool: {tool_name}.")

    try:
        payload = await request.json()
    except (json.JSONDecodeError, UnicodeDecodeError):
        return _error_response("invalid_request", "Request body must be valid JSON.")

    if not isinstance(payload, dict):
        return _error_response("invalid_request", "Request body must be a JSON object.")

    required_fields = {"caller_id", "role", "args"}
    missing_fields = required_fields - payload.keys()
    unknown_fields = payload.keys() - required_fields

    if missing_fields:
        return _error_response(
            "invalid_request",
            "Missing request fields: " + ", ".join(sorted(missing_fields)),
        )

    if unknown_fields:
        return _error_response(
            "invalid_request",
            "Unsupported request fields: " + ", ".join(sorted(unknown_fields)),
        )

    if not isinstance(payload["caller_id"], str) or not payload["caller_id"].strip():
        return _error_response(
            "invalid_request",
            "caller_id must be a non-empty string.",
        )

    if not isinstance(payload["role"], str) or not payload["role"].strip():
        return _error_response(
            "invalid_request",
            "role must be a non-empty string.",
        )

    if not isinstance(payload["args"], dict):
        return _error_response(
            "invalid_request",
            "args must be a JSON object.",
        )

    try:
        result = definition["function"](
            payload["caller_id"],
            payload["role"],
            payload["args"],
        )
        return JSONResponse(
            status_code=200,
            content={"ok": True, "data": result},
        )
    except ToolError as error:
        return _error_response(error.code, error.message)
    except Exception:
        logger.exception("Unexpected failure while executing tool %s", tool_name)
        return _error_response(
            "needs_clarification",
            "The tool could not complete this request safely.",
        )


@app.post("/reset")
async def reset_service_data() -> JSONResponse:
    """Restore the original synthetic dataset and clear the action log."""
    try:
        reset_data()
    except OSError:
        logger.exception("Could not reset the Alcovia tool data")
        return _error_response(
            "needs_clarification",
            "Unable to reset the service data.",
        )

    return JSONResponse(status_code=200, content={"ok": True, "data": {}})