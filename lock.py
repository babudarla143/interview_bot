import asyncio
from pathlib import Path

BASE_DIR = Path("shared_state")
SESSION_LOCKS_DIR = BASE_DIR / "session_locks"
REQUEST_LOCKS_DIR = BASE_DIR / "request_locks"

SESSION_LOCKS_DIR.mkdir(parents=True, exist_ok=True)
REQUEST_LOCKS_DIR.mkdir(parents=True, exist_ok=True)

# ── In-memory asyncio locks — one per session ─────────────────────────────
_SESSION_LOCKS: dict[str, asyncio.Lock] = {}
_REQUEST_LOCKS: dict[str, asyncio.Lock] = {}


def _get_session_lock(session_id: str) -> asyncio.Lock:
    if session_id not in _SESSION_LOCKS:
        _SESSION_LOCKS[session_id] = asyncio.Lock()
    return _SESSION_LOCKS[session_id]


def _get_request_lock(session_id: str) -> asyncio.Lock:
    if session_id not in _REQUEST_LOCKS:
        _REQUEST_LOCKS[session_id] = asyncio.Lock()
    return _REQUEST_LOCKS[session_id]


# ── Async acquire ──────────────────────────────────────────────────────────

async def acquire_session_lock_async(
    session_id: str,
    timeout: int = 60
):
    lock = _get_session_lock(session_id)
    try:
        await asyncio.wait_for(
            asyncio.shield(lock.acquire()),
            timeout=timeout
        )
    except asyncio.TimeoutError:
        raise TimeoutError(
            f"Session lock timeout for {session_id}"
        )
    return lock


async def acquire_request_lock_async(
    session_id: str,
    timeout: int = 10
):
    lock = _get_request_lock(session_id)
    try:
        await asyncio.wait_for(
            asyncio.shield(lock.acquire()),
            timeout=timeout
        )
    except asyncio.TimeoutError:
        raise TimeoutError(
            f"Request lock timeout for {session_id}"
        )
    return lock


# ── Release ────────────────────────────────────────────────────────────────

def release_session_lock(lock):
    try:
        if lock.locked():
            lock.release()
    except Exception:
        pass


def release_request_lock(lock):
    try:
        if lock.locked():
            lock.release()
    except Exception:
        pass


# ── Cleanup when session disconnects ──────────────────────────────────────

def cleanup_session_locks(session_id: str):
    _SESSION_LOCKS.pop(session_id, None)
    _REQUEST_LOCKS.pop(session_id, None)


# ── Sync versions — kept for any non-async callers ────────────────────────

def acquire_session_lock(session_id: str, timeout: int = 60):
    raise NotImplementedError(
        "Use acquire_session_lock_async inside async handlers"
    )


def acquire_request_lock(session_id: str, timeout: int = 10):
    raise NotImplementedError(
        "Use acquire_request_lock_async inside async handlers"
    )