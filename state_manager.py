import json

from pathlib import Path
from filelock import FileLock

BASE_DIR = Path("shared_state")

SPEAKING_DIR = (
    BASE_DIR / "speaking_state"
)

SPEAKING_DIR.mkdir(
    parents=True,
    exist_ok=True
)


def set_assistant_speaking(
    session_id: str,
    speaking: bool
):

    file_path = (
        SPEAKING_DIR /
        f"{session_id}.json"
    )

    lock = FileLock(
        str(file_path) + ".lock"
    )

    with lock:

        with open(
            file_path,
            "w",
            encoding="utf-8"
        ) as f:

            json.dump(
                {
                    "speaking": speaking
                },
                f,
                indent=4
            )


def is_assistant_speaking(
    session_id: str
):

    file_path = (
        SPEAKING_DIR /
        f"{session_id}.json"
    )

    if not file_path.exists():
        return False

    lock = FileLock(
        str(file_path) + ".lock"
    )

    with lock:

        with open(
            file_path,
            "r",
            encoding="utf-8"
        ) as f:

            data = json.load(f)

    return data.get(
        "speaking",
        False
    )


def clear_speaking_state(
    session_id: str
):

    file_path = (
        SPEAKING_DIR /
        f"{session_id}.json"
    )

    if file_path.exists():
        file_path.unlink()