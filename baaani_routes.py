# from controllers.asr_bhashini import translate_text, pronounce_bhashini_and_generate
import os

from fastapi import APIRouter
from fastapi import UploadFile, File, Form, HTTPException
from fastapi.responses import JSONResponse
from fastapi import FastAPI, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
import requests
import base64
import io
import httpx


from fastapi import FastAPI, HTTPException
from pydantic import BaseModel
import requests
from fastapi import APIRouter
from pydantic import BaseModel
from dotenv import load_dotenv

load_dotenv()

router = APIRouter()

    
    
TTS_URL = os.getenv("TTS_URL", "http://183.82.109.218:8092/tts_base64")
class TTSRequest(BaseModel):
    text: str



@router.post("/tts")
async def text_to_speech(request: TTSRequest):
    try:
        async with httpx.AsyncClient(timeout=30) as client:
            response = await client.post(
                TTS_URL,
                json={"text": request.text}
            )

        response.raise_for_status()
        data = response.json()

        audio_base64 = data.get("audio") or data.get("audio_base64")

        if not audio_base64:
            raise HTTPException(
                status_code=500,
                detail=f"Unexpected response format: {data}"
            )

        audio_bytes = base64.b64decode(audio_base64)

        return {
            "success": True,
            "audio_base64": audio_base64,
            "content_type": "audio/wav",
            "size_bytes": len(audio_bytes)
        }

    except httpx.ConnectError:
        raise HTTPException(status_code=502, detail="Could not connect to TTS server")
    except httpx.TimeoutException:
        raise HTTPException(status_code=504, detail="TTS server timed out")
    except httpx.HTTPStatusError as e:
        raise HTTPException(status_code=e.response.status_code, detail=str(e))
    



    
    
    
    
    


# app = FastAPI()

EXTERNAL_API =  os.getenv("EXTERNAL_API", "http://183.82.109.218:8094/translate")


class TranslateRequest(BaseModel):
    text: str


def call_translate_api(text: str, retries: int = 3):
    try:
        response = requests.post(
            EXTERNAL_API,
            json={"text": text},
            timeout=600
        )

        response.raise_for_status()
        return response.json()

    except requests.exceptions.RequestException as e:
        if retries > 0:
            return call_translate_api(text, retries - 1)
        raise e


@router.post("/banni-translate")
def translate(req: TranslateRequest):
    if not req.text.strip():
        raise HTTPException(status_code=400, detail="Text cannot be empty")

    try:
        result = call_translate_api(req.text)

        return {
            "translatedText": result
        }

    except Exception as e:
        raise HTTPException(status_code=500, detail="Translation failed")
        
        
import httpx
from fastapi import HTTPException
from typing import Any, Optional
import asyncio

TRANSLATE_URL = os.getenv("TRANSLATE_URL", "http://183.82.109.218:8089/api/translate")  

_http_client: Optional[httpx.AsyncClient] = None


async def get_http_client() -> httpx.AsyncClient:
    """Get or create the shared HTTP client"""
    global _http_client
    if _http_client is None:
        _http_client = httpx.AsyncClient(
            timeout=httpx.Timeout(30.0, connect=5.0),
            limits=httpx.Limits(max_keepalive_connections=5, max_connections=10),
        )
    return _http_client


async def close_http_client():
    """Close the shared HTTP client (call on app shutdown)"""
    global _http_client
    if _http_client:
        await _http_client.aclose()
        _http_client = None


async def translate_text(
    text: str, 
    lang: str, 
    src_lang: str = "en",
    timeout: float = 30.0,
    max_retries: int = 2
) -> dict:
    
    client = await get_http_client()
    last_error = None
    
    for attempt in range(max_retries + 1):
        try:
            response = await client.post(
                TRANSLATE_URL,
                json={
                    "text": text,
                    "src_lang": src_lang,
                    "tgt_lang": lang
                },
                timeout=timeout
            )
            
            response.raise_for_status()
            data = response.json()

            translated_text = data.get("translation", text)
            true_translation = data.get("True_translation", translated_text)

            if not translated_text:
                raise HTTPException(
                    status_code=500,
                    detail=f"Invalid translation response: {data}"
                )

            return {
                "translated_text": translated_text,
                "true_translation": true_translation
            }

        except httpx.ConnectError as e:
            last_error = HTTPException(
                status_code=502, 
                detail=f"Translation server not reachable: {TRANSLATE_URL}"
            )
            if attempt < max_retries:
                await asyncio.sleep(0.5 * (attempt + 1))  # Exponential backoff
                continue
                
        except httpx.TimeoutException as e:
            last_error = HTTPException(
                status_code=504, 
                detail=f"Translation timeout after {timeout}s"
            )
            if attempt < max_retries:
                await asyncio.sleep(0.5 * (attempt + 1))
                continue
                
        except httpx.HTTPStatusError as e:
            # Don't retry 4xx errors (client errors)
            if 400 <= e.response.status_code < 500:
                raise HTTPException(
                    status_code=e.response.status_code, 
                    detail=f"Translation API error: {e.response.text}"
                )
            # Retry 5xx errors (server errors)
            last_error = HTTPException(
                status_code=e.response.status_code, 
                detail=f"Translation API error: {e.response.text}"
            )
            if attempt < max_retries:
                await asyncio.sleep(0.5 * (attempt + 1))
                continue
                
        except Exception as e:
            raise HTTPException(
                status_code=500,
                detail=f"Translation failed: {str(e)}"
            )
    
    
    if last_error:
        raise last_error





#============================================= baani translation + TTS pipeline (sync version, to be replaced with async) ============================================


# import requests
# import base64
# import httpx
# from fastapi import HTTPException
# from typing import Any, Optional 


# TRANSLATE_URL = "http://183.82.109.218:8089/api/translate"
# TTS_URL = "http://183.82.109.218:8092/tts_base64"


# class TTSRequest(BaseModel):
#     text: str
#     lang: str
#     src_lang: str | None = "en"


# async def translate_and_generate_tts(
#     text: str, 
#     tgt_lang: str, 
#     src_lang: str = "en",
#     timeout: float = 180000.0
# ) -> dict[str, Any]:

#     try:
#         async with httpx.AsyncClient(timeout=timeout) as client:
#             # Step 1: Translation
#             response = await client.post(
#                 TRANSLATE_URL,
#                 json={
#                     "text": text,
#                     "src_lang": src_lang,
#                     "tgt_lang": tgt_lang
#                 }
#             )
#             response.raise_for_status()
#             data = response.json()

#             translated_text = data.get("translation", text)
#             print("=========== Translated Text ===========", translated_text)
#             tts_text = data.get("True_translation", translated_text)

#             # Step 2: TTS
#             tts_response = await client.post(
#                 TTS_URL,
#                 json={"text": tts_text}
#             )
#             tts_response.raise_for_status()
#             tts_data = tts_response.json()

#             audio_base64 = tts_data.get("audio") or tts_data.get("audio_base64")
#             print("=========== TTS Audio Preview ===========", audio_base64[:100] if audio_base64 else "No audio")

#             if not audio_base64:
#                 raise ValueError(f"TTS failed: {tts_data}")

#             return {
#                 "success": True,
#                 "translated_text": translated_text,
#                 "audio_base64": audio_base64
#             }

#     except Exception as e:
#         print(f"[Baani Error] {e}")
#         return {
#             "success": False,
#             "translated_text": text, 
#             "audio_base64": ""
#         }






import httpx
import asyncio
from typing import Any

TRANSLATE_URL = os.getenv("TRANSLATE_URL", "http://183.82.109.218:8089/api/translate")
TTS_URL = os.getenv("TTS_URL", "http://183.82.109.218:8092/tts_base64")

MAX_CONCURRENT = 50
MAX_RETRIES = 3
RETRY_BACKOFF = 2  # seconds

# Global client and semaphore
_client = None
semaphore = asyncio.Semaphore(MAX_CONCURRENT)


def get_client() -> httpx.AsyncClient:
    """Get or create the global HTTP client with optimized settings."""
    global _client
    if _client is None:
        _client = httpx.AsyncClient(
            timeout=httpx.Timeout(
                connect=10.0,
                read=180.0,
                write=30.0,
                pool=10.0
            ),
            limits=httpx.Limits(
                max_connections=100,
                max_keepalive_connections=50
            )
        )
    return _client


async def close_client():
    """Close the global HTTP client."""
    global _client
    if _client is not None:
        await _client.aclose()
        _client = None


async def _post_with_retry(url: str, json_data: dict, retries: int = MAX_RETRIES) -> httpx.Response:
    """Make POST request with retry logic."""
    client = get_client()
    last_exception = None

    for attempt in range(retries):
        try:
            response = await client.post(url, json=json_data)
            response.raise_for_status()
            return response

        except (httpx.TimeoutException, httpx.NetworkError) as e:
            last_exception = e
            if attempt < retries - 1:
                wait_time = RETRY_BACKOFF ** attempt
                print(f"[Retry {attempt + 1}/{retries}] {type(e).__name__}. Waiting {wait_time}s...")
                await asyncio.sleep(wait_time)
                continue
            
        except httpx.HTTPStatusError as e:
            # Don't retry 4xx errors (client errors)
            if 400 <= e.response.status_code < 500 and e.response.status_code != 429:
                raise
            
            last_exception = e
            if attempt < retries - 1:
                wait_time = RETRY_BACKOFF ** attempt
                print(f"[Retry {attempt + 1}/{retries}] HTTP {e.response.status_code}. Waiting {wait_time}s...")
                await asyncio.sleep(wait_time)
                continue

        except Exception:
            raise  # Don't retry unexpected errors

    raise last_exception


async def translate_and_generate_tts(
    text: str, 
    tgt_lang: str, 
    src_lang: str = "en"
) -> dict[str, Any]:
    
    if not text or not text.strip():
        return {
            "success": False,
            "translated_text": "",
            "audio_base64": ""
        }

    async with semaphore:
        try:
            # Step 1: Translation with retry
            response = await _post_with_retry(
                TRANSLATE_URL,
                {
                    "text": text,
                    "src_lang": src_lang,
                    "tgt_lang": tgt_lang
                }
            )
            data = response.json()

            translated_text = data.get("translation", text)
            print("=========== Translated Text ===========", translated_text)
            tts_text = data.get("True_translation", translated_text)

            
            # Step 2: TTS with retry
            tts_response = await _post_with_retry(
                TTS_URL,
                {"text": tts_text}
            )
            tts_data = tts_response.json()

            audio_base64 = tts_data.get("audio") or tts_data.get("audio_base64")
            print("=========== TTS Audio Preview ===========", audio_base64[:100] if audio_base64 else "No audio")

            if not audio_base64:
                raise ValueError(f"TTS failed: {tts_data}")

            return {
                "success": True,
                "translated_text": translated_text,
                "audio_base64": audio_base64
            }

        except httpx.TimeoutException as e:
            print(f"[Timeout Error] {e}")
            return {
                "success": False,
                "translated_text": text, 
                "audio_base64": ""
            }
        
        except httpx.HTTPStatusError as e:
            print(f"[HTTP Error] {e.response.status_code}: {e}")
            return {
                "success": False,
                "translated_text": text, 
                "audio_base64": ""
            }
        
        except Exception as e:
            print(f"[Baani Error] {e}")
            return {
                "success": False,
                "translated_text": text, 
                "audio_base64": ""
            }


async def batch_translate_and_tts(
    texts: list[str],
    tgt_lang: str,
    src_lang: str = "en"
) -> list[dict[str, Any]]:
    """
    Process multiple texts concurrently.
    
    Args:
        texts: List of source texts
        tgt_lang: Target language code
        src_lang: Source language code
        
    Returns:
        List of results (same format as translate_and_generate_tts)
    """
    tasks = [
        translate_and_generate_tts(text, tgt_lang, src_lang)
        for text in texts
    ]
    return await asyncio.gather(*tasks)




from pydantic import BaseModel

class MultilingualTTSRequest(BaseModel):
    text: str
    lang: str
    src_lang: str | None = "en"
    

@router.post("/multilingual-tts")
async def text_to_speech(request: MultilingualTTSRequest):
    return await translate_and_generate_tts(
        request.text,
        request.lang,
        request.src_lang
    )

    
class MultilingualTranslateRequest(BaseModel):
    text: str
    lang: str
    src_lang: str | None = "en"


@router.post("/multilingual-translate")
async def translate_api(request: MultilingualTranslateRequest):
    result = await translate_text(
        request.text,
        request.lang,
        request.src_lang
    )

    return {
        "success": True,
        "original_text": request.text,
        "source_lang": request.src_lang,
        "target_lang": request.lang,
        "translated_text": result["translated_text"],
        "true_translation": result["true_translation"]
    }
