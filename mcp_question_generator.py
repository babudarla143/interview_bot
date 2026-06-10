from __future__ import annotations

import json
import os
from datetime import datetime
from typing import Any

from mcp_context import MCPClient, MCPContext

client = MCPClient()


def _build_interview_system_prompt() -> str:
    return (
        "You are a professional technical interviewer. "
        "Use resume details and conversation history to ask one clear, relevant interview question. "
        "Keep the tone conversational and do not repeat questions."
    )


def _build_evaluation_system_prompt() -> str:
    return (
        "You are an expert technical interviewer. "
        "Evaluate the candidate's answer using correctness, relevance, technical depth, and completeness. "
        "Respond only with valid JSON when asked for an evaluation."
    )


def _build_final_evaluation_system_prompt() -> str:
    return (
        "You are a senior technical interviewer. "
        "Evaluate the complete interview transcript and provide a concise summary, scores, strengths, weaknesses, and recommendation. "
        "Respond only with valid JSON."
    )


async def generate_next_question(session: dict, user_text: str) -> str:
    resume_data = session.get("resume_data", {})
    history = session.get("history", [])

    context = MCPContext()
    context.append_system(_build_interview_system_prompt())

    prompt = f"""
Candidate Resume:
{json.dumps(resume_data, indent=2)}

Interview History:
{json.dumps(history, indent=2)}

Latest Candidate Answer:
{user_text}

Rules:
1. Analyze the resume and ask questions based on the candidate's experience and skills.
2. Analyze previous answers and questions.
3. Ask only ONE question with medium and easy questions.
4. Ask a follow-up if the answer is incomplete.
5. Ask deeper technical questions when appropriate.
6. When the candidate is struggling, ask an easier question to keep them engaged.
7. When the candidate is doing well, ask a harder question to challenge them.
8. When you feel all the topics mentioned in the resume are covered, say thank you for attending the interview, and we will get back to you shortly.
9. Do not repeat questions.
10. Keep the interview conversational.
11. Return only the next interview question.
"""

    context.append_user(prompt)
    return await client.generate_text(context, max_tokens=200)


async def evaluate_answer(candidate_name: str, question: str, answer: str) -> dict[str, Any]:
    context = MCPContext()
    context.append_system(_build_evaluation_system_prompt())

    prompt = f"""
Question:
{question}

Candidate Answer:
{answer}

Evaluate the answer.

Return ONLY valid JSON in this format:

{{
    "score": 8,
    "feedback": "Good understanding of the concept with minor missing details."
}}

Rules:
1. Score between 1 and 10.
2. Consider correctness, relevance, technical depth, and completeness.
3. Feedback must be short.
4. Return only JSON.
"""

    context.append_user(prompt)
    response = await client.generate_text(context, max_tokens=200)

    try:
        result = json.loads(response.strip())
    except json.JSONDecodeError:
        result = {
            "score": 1,
            "feedback": "Evaluation failed."
        }

    evaluation_record = {
        "question": question,
        "answer": answer,
        "score": result.get("score", 1),
        "feedback": result.get("feedback", ""),
        "evaluated_at": datetime.utcnow().isoformat(),
    }

    os.makedirs("candidate_results", exist_ok=True)
    file_path = f"candidate_results/{candidate_name}.json"

    if os.path.exists(file_path):
        try:
            with open(file_path, "r", encoding="utf-8") as f:
                existing_data = json.load(f)
        except Exception:
            existing_data = {"candidate_name": candidate_name, "evaluations": []}
    else:
        existing_data = {"candidate_name": candidate_name, "evaluations": []}

    existing_data["evaluations"].append(evaluation_record)

    with open(file_path, "w", encoding="utf-8") as f:
        json.dump(existing_data, f, indent=4, ensure_ascii=False)

    return evaluation_record


async def evaluate_final_interview(candidate_name: str, history: list[dict[str, Any]]) -> dict[str, Any]:
    context = MCPContext()
    context.append_system(_build_final_evaluation_system_prompt())

    prompt = f"""
Interview Transcript:
{json.dumps(history, indent=2)}

Evaluate the COMPLETE interview.

Return ONLY valid JSON in the format:

{{
    "overall_score": 8,
    "technical_score": 8,
    "communication_score": 7,
    "problem_solving_score": 8,
    "strengths": [
        "Strong Python knowledge",
        "Good API design understanding"
    ],
    "weaknesses": [
        "Needs deeper database optimization knowledge"
    ],
    "recommendation": "Hire",
    "summary": "Candidate demonstrated solid technical skills and answered most questions correctly."
}}
"""

    context.append_user(prompt)
    response = await client.generate_text(context, max_tokens=250)

    try:
        result = json.loads(response.strip())
    except json.JSONDecodeError:
        result = {
            "overall_score": 1,
            "technical_score": 1,
            "communication_score": 1,
            "problem_solving_score": 1,
            "strengths": [],
            "weaknesses": [],
            "recommendation": "Reject",
            "summary": "Evaluation failed.",
        }

    final_result = {
        "candidate_name": candidate_name,
        "evaluated_at": datetime.utcnow().isoformat(),
        **result,
    }

    os.makedirs("candidate_results", exist_ok=True)
    file_path = f"candidate_results/{candidate_name}_final_result.json"

    with open(file_path, "w", encoding="utf-8") as f:
        json.dump(final_result, f, indent=4, ensure_ascii=False)

    return final_result
