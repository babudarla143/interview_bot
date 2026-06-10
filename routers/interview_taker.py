from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from typing import Optional, Dict
from datetime import datetime
import asyncio
import json
import uuid
import os
import random
from pathlib import Path
import re

from question_generator import generate_next_question, evaluate_answer
from read_resume import load_latest_resume_json, delete_latest_resume_json
from sarvam_rotues import translate_and_generate_tts_sarvam
from baaani_routes import translate_and_generate_tts
from sarvam_rotues import translate_text as sarvam_translate_text
from baaani_routes import translate_text as baaani_translate_text

router = APIRouter()

SESSIONS_DIR = "sessions"
os.makedirs(SESSIONS_DIR, exist_ok=True)

SESSIONS: Dict[str, dict] = {}
SESSION_LOCKS: Dict[str, asyncio.Lock] = {}

GLOBAL_LOCK = asyncio.Lock()


# ---------------------------------------------------------------------------
# Request schema
# ---------------------------------------------------------------------------

class ChatRequest(BaseModel):
    session_id: Optional[str] = None
    lang_code: str
    text: str


async def gen_audio(text: str, lang_code: str):

    fallback_text = text
    fallback_audio = ""

    try:
        if lang_code in {"en", "en-IN"}:
            result = await translate_and_generate_tts_sarvam(
                text=text,
                target_lang=lang_code,
                source_lang="en"
            )
        else:
            result = await translate_and_generate_tts(
                text=text,
                target_lang=lang_code,
                source_lang="en"
            )

        if result and result.get("success"):
            return (
                result.get("translated_text", fallback_text),
                result.get("audio_base64", fallback_audio)
            )

        return fallback_text, fallback_audio

    except Exception as e:
        print(f"Baaani TTS failed: {e}")
        return fallback_text, fallback_audio
    
    
# ---------------------------------------------------------------------------
# Welcome / introduction content
# ---------------------------------------------------------------------------

INTRODUCTION_QUESTIONS = [
    "Could you please introduce yourself and tell me about yourself?",
    "To begin, could you briefly introduce yourself?",
    "Can you walk me through your background and experience?",
    "Please tell me a little about yourself and your professional journey.",
    "Could you provide a brief introduction about yourself?",
    "Let's start with an introduction. Please tell me about yourself.",
    "Can you share some information about yourself and your career so far?",
    "Please introduce yourself and highlight your key experiences.",
    "I'd like to know more about you. Could you introduce yourself?",
    "Could you tell me about your educational and professional background?",
    "Please give me a brief overview of your profile.",
    "Can you describe your background and what brings you here today?",
    "Let's get started. Could you tell me about yourself?",
    "Could you walk me through your resume and background?",
    "Please share a brief introduction and your relevant experience.",
    "Can you tell me about your journey and experience so far?",
    "Could you introduce yourself and summarize your key skills?",
    "I'd appreciate it if you could start by introducing yourself.",
    "Please tell me about yourself, including your recent experience.",
    "Could you provide a short introduction and explain your background?"
]

WELCOME_MESSAGES = [
    "I hope you are doing well today. Thank you for joining this interview.",
    "Welcome, and thank you for taking the time to speak with us today.",
    "It's a pleasure to meet you. Let's begin the interview.",
    "Thank you for being here today. We can now get started.",
    "Welcome to the interview session. I hope you're having a great day.",
    "I'm glad to have you here today. Let's get started.",
    "Thank you for joining us. We'll begin with a few introductory questions.",
    "Welcome aboard. Let's start by getting to know you better.",
    "I appreciate your time today. Let's begin the interview.",
    "Thank you for attending this interview. Let's get started."
]


def generate_welcome_question() -> str:
    """
    Builds a time-aware greeting with a random welcome + introduction question.
    """

    current_hour = datetime.now().hour

    if 5 <= current_hour < 12:
        greeting = "Good Morning"
    elif 12 <= current_hour < 17:
        greeting = "Good Afternoon"
    elif 17 <= current_hour < 21:
        greeting = "Good Evening"
    else:
        greeting = "Good Night"

    welcome_message = random.choice(WELCOME_MESSAGES)
    introduction_question = random.choice(INTRODUCTION_QUESTIONS)

    return f"{greeting}. {welcome_message} {introduction_question}"


# ---------------------------------------------------------------------------
# Session persistence helpers
# ---------------------------------------------------------------------------

def session_file(session_id: str) -> str:
    return os.path.join(SESSIONS_DIR, f"{session_id}.json")


async def save_session(session_id: str) -> None:
    if session_id not in SESSIONS:
        return

    with open(session_file(session_id), "w", encoding="utf-8") as f:
        json.dump(SESSIONS[session_id], f, ensure_ascii=False, indent=4)


async def load_session(session_id: str) -> Optional[dict]:
    if session_id in SESSIONS:
        return SESSIONS[session_id]

    path = session_file(session_id)
    if not os.path.exists(path):
        return None

    with open(path, "r", encoding="utf-8") as f:
        session = json.load(f)

    SESSIONS[session_id] = session
    return session


async def get_session_lock(session_id: str) -> asyncio.Lock:
    async with GLOBAL_LOCK:
        if session_id not in SESSION_LOCKS:
            SESSION_LOCKS[session_id] = asyncio.Lock()
        return SESSION_LOCKS[session_id]


async def return_to_audio(data: dict, lang_code: str) -> dict:
    question = data.get("question", "")

    translated_text, audio_base64 = await gen_audio(
        question,
        lang_code
    )
    
    ask = {
        "success": True,
        "sarvam_text": translated_text,
        "sarvam_audio_base64": audio_base64
    }

    data.update({
       "ask": ask
    })

    return data

# ---------------------------------------------------------------------------
# Session lifecycle
# ---------------------------------------------------------------------------

async def create_session(
    session_id: str,
    lang_code: str
) -> dict:

    # Load resume once — stored in session from this point forward
    try:
        resume_data = load_latest_resume_json()
    except FileNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e))

    first_question = generate_welcome_question()

    session = {
        "session_id": session_id,
        "created_at": datetime.utcnow().isoformat(),
        "lang_code": lang_code,
        "status": "active",
        "question_number": 1,
        "current_question": first_question,
        # Resume lives here — no further disk reads needed
        "resume_data": resume_data,
        "history": [
            {
                "id": 1,
                "type": "question",
                "text": first_question,
                "timestamp": datetime.utcnow().isoformat()
            }
        ]
    }

    SESSIONS[session_id] = session
    await save_session(session_id)

    # Remove the resume file so the next session gets a fresh one
    # try:
    #     deleted = delete_latest_resume_json()
    #     print(f"[session {session_id}] Resume loaded and file deleted: {deleted}")
    # except FileNotFoundError:
    #     pass  # Already gone — safe to ignore

    return session


async def add_history(
    session_id: str,
    message_type: str,
    text: str
) -> int:
    """Appends a question or answer entry to the session history."""

    session = SESSIONS.get(session_id)
    if not session:
        raise ValueError(f"Session {session_id} not found")

    if "history" not in session:
        session["history"] = []

    history_id = len(session["history"]) + 1

    session["history"].append(
        {
            "id": history_id,
            "type": message_type,
            "text": text,
            "timestamp": datetime.utcnow().isoformat()
        }
    )

    await save_session(session_id)
    return history_id


async def process_answer(
    session: dict,
    user_text: str
) -> str:

    current_question = session.get("current_question", "")

    evaluation = await evaluate_answer(
        candidate_name=session["session_id"],
        question=current_question,
        answer=user_text
    )

    session["history"].append(
        {
            "id": len(session["history"]) + 1,
            "type": "answer",
            "question": current_question,
            "text": user_text,
            "score": evaluation.get("score", 1),
            "feedback": evaluation.get("feedback", ""),
            "timestamp": datetime.utcnow().isoformat()
        }
    )

    print(f"Recorded answer for session {session['session_id']}")

    next_question = await generate_next_question(
        session,
        user_text
    )

    session["question_number"] += 1
    session["current_question"] = next_question
    session["status"] = "active"

    session["history"].append(
        {
            "id": len(session["history"]) + 1,
            "type": "question",
            "text": next_question,
            "timestamp": datetime.utcnow().isoformat()
        }
    )

    await save_session(session["session_id"])

    return next_question


@router.post("/chat")
async def interview(payload: ChatRequest):

    session_id = payload.session_id or str(uuid.uuid4())
    user_text = payload.text.strip()
    print(f"{session_id}] Received user text: {user_text}")
    
    user_text = sarvam_translate_text(user_text, payload.lang_code, "en")

    session_lock = await get_session_lock(session_id)

    async with session_lock:

        session = await load_session(session_id)

        # ── Brand-new session ──────────────────────────────────────────────
        if session is None:

            session = await create_session(
                session_id=session_id,
                lang_code=payload.lang_code
            )

            ret_data = {
                "success": True,
                "session_id": session_id,
                "question": session["current_question"],
                "question_number": 1,
                "status": "active"
            }
            return await return_to_audio(ret_data, payload.lang_code)



        await add_history(session_id, "answer", user_text)

        next_question = await process_answer(
            session=session,
            user_text=user_text
        )

        return_data = {
            "success": True,
            "session_id": session_id,
            "question": next_question,
            "question_number": session["question_number"],
            "status": session["status"]
        }
        return await return_to_audio(return_data, payload.lang_code)