
import json
from copy import deepcopy
from pathlib import Path


# Project directory and data file locations
PROJECT_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = PROJECT_DIR / "data"

# Action log location
ACTIONS_LOG_PATH = PROJECT_DIR / "actions_log.jsonl"

# All dataset files provided by Alcovia
DATA_FILES = [
    "students.json",
    "parents.json",
    "coaches.json",
    "roadmaps.json",
    "sessions.json",
    "progress_logs.json",
    "faqs.json",
    "meta.json",
    "sample_calls.json",
]


def load_data():
    """
    Load all JSON files into a single dictionary.
    """

    loaded_data = {}

    expected_types = {
        "students": list,
        "parents": list,
        "coaches": list,
        "roadmaps": list,
        "sessions": list,
        "progress_logs": list,
        "faqs": list,
        "meta": dict,
        "sample_calls": list,
    }

    for filename in DATA_FILES:
        file_path = DATA_DIR / filename

        if not file_path.exists():
            raise FileNotFoundError(
                f"Required dataset file not found: {file_path}"
            )

        try:
            with open(file_path, "r", encoding="utf-8") as file:
                content = json.load(file)

        except json.JSONDecodeError as error:
            raise ValueError(
                f"Invalid JSON in {filename}: {error}"
            ) from error

        key = Path(filename).stem

        if not isinstance(content, expected_types[key]):
            raise ValueError(
                f"Unexpected data structure in {filename}"
            )

        loaded_data[key] = content

    return loaded_data


# Preserve the original dataset for the reset endpoint.
ORIGINAL_DATA = load_data()

# Working dataset used by all backend tools.
DATA = deepcopy(ORIGINAL_DATA)


def append_action(action):
    """
    Append a successful action to the JSONL action log.
    """

    with open(
        ACTIONS_LOG_PATH,
        "a",
        encoding="utf-8"
    ) as file:
        file.write(
            json.dumps(action, ensure_ascii=False) + "\n"
        )


def clear_actions_log():
    """
    Clear the action log.
    """

    ACTIONS_LOG_PATH.write_text("", encoding="utf-8")


def reset_data():
    """
    Restore the original dataset and clear action history.
    """

    DATA.clear()
    DATA.update(deepcopy(ORIGINAL_DATA))

    clear_actions_log()
