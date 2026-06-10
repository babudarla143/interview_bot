from groq import Groq
from dotenv import load_dotenv
import asyncio
import os

load_dotenv()

client = Groq(
    api_key=os.getenv("GROK_APIKEY")
)


async def generate_question(prompt: str) -> str:


    loop = asyncio.get_event_loop()

    response = await loop.run_in_executor(
        None,
        lambda: client.chat.completions.create(
            model="llama-3.3-70b-versatile",
            messages=[
                {
                    "role": "user",
                    "content": prompt
                }
            ],
            temperature=0.5,
            max_tokens=100
        )
    )

    return response.choices[0].message.content.strip()