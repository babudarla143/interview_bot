import json
from pathlib import Path
from filelock import FileLock

BASE_DIR = Path("shared_state")
SESSIONS_DIR = BASE_DIR / "sessions"

SESSIONS_DIR.mkdir(
    parents=True,
    exist_ok=True
)


def create_session(
    session_id: str,
    mobile_number: str
):

    file_path = (
        SESSIONS_DIR /
        f"{session_id}.json"
    )

    lock = FileLock(
        str(file_path) + ".lock"
    )

    with lock:

        data = {
            "session_id": session_id,
            "mobile_number": mobile_number
        }

        with open(
            file_path,
            "w",
            encoding="utf-8"
        ) as f:

            json.dump(
                data,
                f,
                ensure_ascii=False,
                indent=4
            )


def get_session(
    session_id: str
):

    file_path = (
        SESSIONS_DIR /
        f"{session_id}.json"
    )

    if not file_path.exists():
        return None

    lock = FileLock(
        str(file_path) + ".lock"
    )

    with lock:

        with open(
            file_path,
            "r",
            encoding="utf-8"
        ) as f:

            return json.load(f)


def update_session(
    session_id: str,
    updates: dict
):

    file_path = (
        SESSIONS_DIR /
        f"{session_id}.json"
    )

    lock = FileLock(
        str(file_path) + ".lock"
    )

    with lock:

        data = {}

        if file_path.exists():

            with open(
                file_path,
                "r",
                encoding="utf-8"
            ) as f:

                data = json.load(f)

        data.update(updates)

        with open(
            file_path,
            "w",
            encoding="utf-8"
        ) as f:

            json.dump(
                data,
                f,
                ensure_ascii=False,
                indent=4
            )


def delete_session(
    session_id: str
):

    file_path = (
        SESSIONS_DIR /
        f"{session_id}.json"
    )

    if file_path.exists():
        file_path.unlink()