from grok_llm import generate_question
import json


async def generate_next_question(
    session: dict,
    user_text: str
) -> str:

    resume_data = session.get("resume_data", {})
    history = session.get("history", [])

    prompt = f"""
You are a professional technical interviewer.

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
6. When every the candidate is struggling, ask an easier question to keep them engaged.
7. when feel the candidate is doing well, ask a harder question to challenge them.
8. When you feel all the topics are covered mentioned in the resume then say thank you for attending the interview, and we will get back to you shortly.
7. Do not repeat questions.
8. Keep the interview conversational.
9. Return only the next interview question.

"""

    response = await generate_question(prompt)

    return response.strip()




import json
import os
from datetime import datetime


async def evaluate_answer(
    candidate_name: str,
    question: str,
    answer: str
) -> dict:

    prompt = f"""
You are an expert technical interviewer.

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

    response = await generate_question(prompt)

    try:
        result = json.loads(response.strip())
    except Exception:
        result = {
            "score": 1,
            "feedback": "Evaluation failed."
        }

    evaluation_record = {
        "question": question,
        "answer": answer,
        "score": result.get("score", 1),
        "feedback": result.get("feedback", ""),
        "evaluated_at": datetime.utcnow().isoformat()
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
        existing_data = {
            "candidate_name": candidate_name,
            "evaluations": []
        }

    existing_data["evaluations"].append(evaluation_record)

    with open(file_path, "w", encoding="utf-8") as f:
        json.dump(
            existing_data,
            f,
            indent=4,
            ensure_ascii=False
        )

    return evaluation_record







import json
import os
from datetime import datetime


async def evaluate_final_interview(
    candidate_name: str,
    history: list
) -> dict:

    prompt = f"""
You are a senior technical interviewer.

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

    response = await generate_question(prompt)

    try:
        result = json.loads(response.strip())
    except Exception:
        result = {
            "overall_score": 1,
            "technical_score": 1,
            "communication_score": 1,
            "problem_solving_score": 1,
            "strengths": [],
            "weaknesses": [],
            "recommendation": "Reject",
            "summary": "Evaluation failed."
        }

    os.makedirs("candidate_results", exist_ok=True)

    file_path = f"candidate_results/{candidate_name}_final_result.json"

    final_result = {
        "candidate_name": candidate_name,
        "evaluated_at": datetime.utcnow().isoformat(),
        **result
    }

    with open(file_path, "w", encoding="utf-8") as f:
        json.dump(
            final_result,
            f,
            indent=4,
            ensure_ascii=False
        )

    return final_result