from grok_llm import generate_question
import json


async def generate_next_question(
    session: dict,
    user_text: str
) -> str:

    resume_data = session.get("resume_data", {})
    history = session.get("history", [])

    # Extract last answer score and recent Q&A context for depth tracking
    last_score = None
    recent_qa_pairs = []
    temp_pair = {}
    for entry in history:
        if entry.get("type") == "question":
            temp_pair = {"question": entry.get("text", "")}
        elif entry.get("type") == "answer":
            temp_pair["answer"] = entry.get("text", "")
            temp_pair["score"] = entry.get("score")
            recent_qa_pairs.append(temp_pair)
            temp_pair = {}

    if recent_qa_pairs:
        last_score = recent_qa_pairs[-1].get("score")

    # Pass only last 6 Q&A pairs to keep context focused
    recent_context = recent_qa_pairs[-6:] if len(recent_qa_pairs) > 6 else recent_qa_pairs

    prompt = f"""
You are a senior technical interviewer conducting a real job interview. Think and behave like an experienced human interviewer — curious, natural, and adaptive.

Candidate Resume:
{json.dumps(resume_data, indent=2)}

Recent Interview Q&A (last 6 exchanges with scores):
{json.dumps(recent_context, indent=2)}

Latest Candidate Answer:
{user_text}

Last Answer Score: {last_score if last_score is not None else "N/A"}

HOW A REAL INTERVIEWER THINKS:
- When someone answers WELL and shows they know a topic → you get curious and dig deeper. You ask about the specifics they just mentioned. This is natural — you want to understand how deep their knowledge goes.
- When someone gives a SHALLOW or WRONG answer → you don't push them there. You move on to give them a chance to shine elsewhere. Drilling a weak area wastes everyone's time.
- You never interrogate. You have a natural conversation. You react to what they say.

STRICT DECISION RULES:

1. Count how many of the last consecutive Q&A pairs were on the SAME topic (look at the recent context above).

2. Based on the LAST ANSWER SCORE and consecutive topic count:
   - Score 7–10 AND consecutive count < 3: The candidate knows this topic. Ask a DEEPER follow-up based specifically on what they just said. Probe the details they mentioned (e.g., if they said YOLO → ask about YOLO architecture or training approach; if they said RAG → ask about retrieval strategy or chunking).
   - Score 7–10 AND consecutive count >= 3: Topic well covered. Move to a NEW topic from the resume not yet explored.
   - Score 4–6 AND consecutive count < 2: Ask ONE clarifying follow-up to give them a chance to add more.
   - Score 4–6 AND consecutive count >= 2: They've had chances. Move to a new topic.
   - Score 1–3 (light, vague, or wrong): Don't dwell here. Move immediately to a different topic from the resume where they might do better.

3. Base follow-up questions directly on what the candidate just said — not generic topic questions. React to their specific words and details.

4. Cover resume topics broadly. Always be aware of which topics from the resume have NOT been touched yet and prioritize them after finishing a topic.

5. After 10–15 questions when all major resume topics are covered, close the interview warmly:
   "Thank you so much for your time today. It was great speaking with you. We will review your responses and get back to you shortly."

6. Do NOT repeat any question from the history.

7. Sound human: add a brief genuine acknowledgment before your question (e.g., "That's a good point.", "Interesting.", "I see.", "Nice.") — max 5 words, vary it, don't repeat the same phrase.

8. Return ONE thing only: brief acknowledgment (optional, ≤5 words) + the question. Nothing else.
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
You are a senior technical interviewer evaluating a candidate's answer as a real human would.

Question:
{question}

Candidate Answer:
{answer}

Score the answer on a 1–10 scale using these human benchmarks:
- 9–10: Excellent — complete, accurate, shows deep understanding, would impress in a real interview
- 7–8: Good — mostly correct and relevant, minor gaps or imprecision
- 5–6: Partial — correct direction but missing key details or depth
- 3–4: Weak — some relevant points but significant gaps or inaccuracies
- 1–2: Poor — mostly wrong, off-topic, or no meaningful answer

Return ONLY valid JSON in this format:

{{
    "score": 8,
    "feedback": "Good explanation of the concept. Missed mentioning X which is important in practice."
}}

Rules:
1. Be honest and calibrated — do not inflate scores. A 10 should be rare.
2. Feedback must be 1–2 sentences: what they got right and what was missing.
3. Return only JSON, no other text.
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