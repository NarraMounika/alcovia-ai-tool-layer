
from app.data_store import DATA


class ToolError(Exception):
    """
    Custom exception for tool errors.

    The API will convert this into the required
    JSON error response.
    """

    def __init__(self, code, message):
        self.code = code
        self.message = message
        super().__init__(message)


def normalize_id(value):
    """
    Normalize IDs for case-insensitive comparison.
    """

    if not isinstance(value, str):
        return ""

    return value.strip().upper()


def authenticate_caller(caller_id, role):
    """
    Verify that the caller exists under the specified role.

    Supported roles: teen, parent, coach.
    """

    if not isinstance(caller_id, str) or not caller_id.strip():
        raise ToolError(
            "invalid_request",
            "A valid caller_id is required."
        )

    if not isinstance(role, str) or not role.strip():
        raise ToolError(
            "invalid_request",
            "A valid role is required."
        )

    role = role.strip().lower()
    caller_id = caller_id.strip()
    normalized_caller_id = normalize_id(caller_id)

    role_sources = {
        "teen": ("students", "student_id"),
        "parent": ("parents", "parent_id"),
        "coach": ("coaches", "coach_id"),
    }

    if role not in role_sources:
        raise ToolError(
            "invalid_request",
            "Role must be teen, parent or coach."
        )

    collection_name, id_field = role_sources[role]

    record = next(
        (
            item
            for item in DATA[collection_name]
            if normalize_id(item.get(id_field))
            == normalized_caller_id
        ),
        None
    )

    if record is None:
        raise ToolError(
            "forbidden",
            "Caller identity could not be verified for this role."
        )

    return {
        "caller_id": caller_id,
        "role": role,
        "record": record
    }


def can_access_student(caller, student):
    """
    Check whether the authenticated caller can access
    the given student's information.

    Both sides of parent/coach relationships must agree.
    This follows the principle of least privilege.
    """

    caller_id = normalize_id(caller["caller_id"])
    role = caller["role"]
    record = caller["record"]

    student_id = normalize_id(student.get("student_id"))

    if role == "teen":
        return caller_id == student_id

    if role == "parent":
        parent_student_ids = {
            normalize_id(sid)
            for sid in record.get("student_ids", [])
        }

        student_parent_ids = {
            normalize_id(pid)
            for pid in student.get("parent_ids", [])
        }

        return (
            student_id in parent_student_ids
            and caller_id in student_parent_ids
        )

    if role == "coach":
        coach_student_ids = {
            normalize_id(sid)
            for sid in record.get("student_ids", [])
        }

        return (
            student_id in coach_student_ids
            and normalize_id(student.get("coach_id")) == caller_id
        )

    return False


def get_accessible_students(caller):
    """
    Return only students the caller is authorized to access.
    """

    return [
        student
        for student in DATA["students"]
        if can_access_student(caller, student)
    ]


def require_student_access(caller, student_id):
    """
    Find a student and verify that the caller can access them.

    Returns the student record when authorized.
    """

    if not isinstance(student_id, str) or not student_id.strip():
        raise ToolError(
            "invalid_request",
            "A valid student_id is required."
        )

    normalized_student_id = normalize_id(student_id)

    student = next(
        (
            item
            for item in DATA["students"]
            if normalize_id(item.get("student_id"))
            == normalized_student_id
        ),
        None
    )

    if student is None:
        raise ToolError(
            "not_found",
            "Student not found."
        )

    if not can_access_student(caller, student):
        raise ToolError(
            "forbidden",
            "You are not allowed to access this student."
        )

    return student


def require_session_access(caller, session):
    """
    Verify access to a session through its associated student.
    """

    return require_student_access(
        caller,
        session.get("student_id")
    )
