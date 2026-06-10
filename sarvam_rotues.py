

import os
import io
import base64
import tempfile
import subprocess

from fastapi import APIRouter, UploadFile, File, Form
from fastapi.responses import StreamingResponse
from sarvamai import SarvamAI

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from sarvamai import AsyncSarvamAI
import time
import io
import tempfile

import torch
import torchaudio
import soundfile as sf

from dotenv import load_dotenv

load_dotenv()

api_key = os.getenv("SARVAM_API_KEY")

from silero_vad import (
    load_silero_vad,
    get_speech_timestamps,
)

vad_model = load_silero_vad()




router = APIRouter()

client = SarvamAI(api_subscription_key=api_key)

client_async = AsyncSarvamAI(api_subscription_key=api_key)

MODES = ["transcribe", "translate", "verbatim", "translit", "codemix"]


# ──────────────────────────────────────────────
# Audio splitting
# ──────────────────────────────────────────────


def detect_audio_format(content: bytes):
    if content.startswith(b'RIFF'):
        return ".wav"
    elif content.startswith(b'ID3') or content[:2] == b'\xff\xfb':
        return ".mp3"
    elif content.startswith(b'\x1A\x45\xDF\xA3'):
        return ".webm"
    elif content.startswith(b'OggS'):
        return ".ogg"
    elif content[4:8] == b'ftyp':
        return ".mp4"
    else:
        return None


import subprocess
import os
def split_audio_to_chunks(audio_bytes: bytes, filename: str, tmpdir: str) -> list[str]:
    import subprocess
    import os

    ext = detect_audio_format(audio_bytes)

    if not ext:
        raise ValueError("Unsupported or corrupted audio format")

    input_path = os.path.join(tmpdir, f"input{ext}")

    with open(input_path, "wb") as f:
        f.write(audio_bytes)

    if os.path.getsize(input_path) < 1000:
        raise ValueError("Audio too small or invalid")

    chunk_pattern = os.path.join(tmpdir, "chunk_%03d.wav")

    ffmpeg_cmd = [
        "ffmpeg",
        "-y",
        "-loglevel", "error",
        "-i", input_path,
        "-f", "segment",
        "-segment_time", "25",
        "-acodec", "pcm_s16le",
        "-ar", "16000",
        "-ac", "1",
        chunk_pattern,
    ]

    result = subprocess.run(
        ffmpeg_cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )

    if result.returncode != 0:
        print("FFMPEG ERROR:", result.stderr)
        raise RuntimeError("Invalid audio input (ffmpeg failed)")

    chunks = sorted(
        os.path.join(tmpdir, f)
        for f in os.listdir(tmpdir)
        if f.startswith("chunk_") and f.endswith(".wav")
    )

    if not chunks:
        raise RuntimeError("No chunks created")

    return chunks


# ──────────────────────────────────────────────
# ASR helpers
# ──────────────────────────────────────────────




LANG_MAP = {

    # ── Sarvam native (canonical targets) ─────────────────────
    "hi_in": "hi-IN",
    "bn_in": "bn-IN",
    "kn_in": "kn-IN",
    "ml_in": "ml-IN",
    "mr_in": "mr-IN",
    "od_in": "od-IN",
    "pa_in": "pa-IN",
    "ta_in": "ta-IN",
    "te_in": "te-IN",
    "en_in": "en-IN",
    "gu_in": "gu-IN",
    "as_in": "as-IN",
    "ur_in": "ur-IN",
    "ne_in": "ne-IN",
    "kok_in": "kok-IN",
    "ks_in": "ks-IN",
    "sd_in": "sd-IN",
    "sa_in": "sa-IN",
    "sat_in": "sat-IN",
    "mni_in": "mni-IN",
    "brx_in": "brx-IN",
    "mai_in": "mai-IN",
    "doi_in": "doi-IN",

    # ── ISO 639-1 (IndicConformer / Bhasini) ─────────────────
    "hi": "hi-IN",
    "bn": "bn-IN",
    "kn": "kn-IN",
    "ml": "ml-IN",
    "mr": "mr-IN",
    "or": "od-IN",   # IMPORTANT: or → od-IN
    "pa": "pa-IN",
    "ta": "ta-IN",
    "te": "te-IN",
    "en": "en-IN",
    "gu": "gu-IN",
    "as": "as-IN",
    "ur": "ur-IN",
    "ne": "ne-IN",
    "ks": "ks-IN",
    "sd": "sd-IN",
    "sa": "sa-IN",

    # Extended ISO (not strictly 2-letter but used)
    "sat": "sat-IN",
    "mni": "mni-IN",
    "brx": "brx-IN",
    "mai": "mai-IN",
    "doi": "doi-IN",
    "kok": "kok-IN",

    # ── ISO 639-2 (3-letter) ────────────────────────────────
    "hin": "hi-IN",
    "ben": "bn-IN",
    "kan": "kn-IN",
    "mal": "ml-IN",
    "mar": "mr-IN",
    "ori": "od-IN",
    "pan": "pa-IN",
    "tam": "ta-IN",
    "tel": "te-IN",
    "eng": "en-IN",
    "guj": "gu-IN",
    "asm": "as-IN",
    "urd": "ur-IN",
    "nep": "ne-IN",
    "kas": "ks-IN",
    "san": "sa-IN",

    # ── FLORES-200 (IndicTrans2) ────────────────────────────
    "eng_latn": "en-IN",
    "hin_deva": "hi-IN",
    "ben_beng": "bn-IN",
    "kan_knda": "kn-IN",
    "mal_mlym": "ml-IN",
    "mar_deva": "mr-IN",
    "ory_orya": "od-IN",
    "pan_guru": "pa-IN",
    "tam_taml": "ta-IN",
    "tel_telu": "te-IN",
    "guj_gujr": "gu-IN",
    "asm_beng": "as-IN",
    "urd_arab": "ur-IN",
    "npi_deva": "ne-IN",
    "kas_arab": "ks-IN",
    "kas_deva": "ks-IN",
    "san_deva": "sa-IN",
    "sat_olck": "sat-IN",
    "mni_beng": "mni-IN",
    "mni_mtei": "mni-IN",
    "snd_arab": "sd-IN",
    "snd_deva": "sd-IN",
    "mai_deva": "mai-IN",
    "doi_deva": "doi-IN",
    "brx_deva": "brx-IN",
    "kok_deva": "kok-IN",
    "gom_deva": "kok-IN",

    # ── Full names ──────────────────────────────────────────
    "hindi": "hi-IN",
    "bengali": "bn-IN",
    "bangla": "bn-IN",
    "kannada": "kn-IN",
    "malayalam": "ml-IN",
    "marathi": "mr-IN",
    "odia": "od-IN",
    "oriya": "od-IN",
    "punjabi": "pa-IN",
    "tamil": "ta-IN",
    "telugu": "te-IN",
    "english": "en-IN",
    "gujarati": "gu-IN",
    "assamese": "as-IN",
    "urdu": "ur-IN",
    "nepali": "ne-IN",
    "kashmiri": "ks-IN",
    "sanskrit": "sa-IN",
    "sindhi": "sd-IN",
    "santali": "sat-IN",
    "manipuri": "mni-IN",
    "bodo": "brx-IN",
    "maithili": "mai-IN",
    "dogri": "doi-IN",
    "konkani": "kok-IN",
}



def normalize_lang(lang_code: str, fallback: str = "en-IN") -> str:
    if not lang_code:
        return fallback

    key = (
        lang_code.strip()
        .lower()
        .replace("-", "_")
        .replace(" ", "_")
        .replace(".", "_")
    )

    result = LANG_MAP.get(key)

    if result is None:
        print(f"[LangNorm] Unknown code: '{lang_code}' → fallback '{fallback}'")
        return fallback

    return result



def remove_silence_with_vad(audio_bytes: bytes) -> bytes | None:
    with tempfile.NamedTemporaryFile(suffix=".wav") as temp_audio:
        temp_audio.write(audio_bytes)
        temp_audio.flush()

        waveform, sample_rate = torchaudio.load(temp_audio.name)

        if waveform.shape[0] > 1:
            waveform = waveform.mean(dim=0, keepdim=True)

        waveform = waveform.squeeze(0)

        if sample_rate != 16000:
            resampler = torchaudio.transforms.Resample(
                orig_freq=sample_rate,
                new_freq=16000
            )

            waveform = resampler(waveform)
            sample_rate = 16000

        speech_timestamps = get_speech_timestamps(
            waveform,
            vad_model,
            sampling_rate=sample_rate,
        )

        if not speech_timestamps:
            return None

        speech_chunks = []

        for ts in speech_timestamps:
            start = ts["start"]
            end = ts["end"]

            speech_chunks.append(
                waveform[start:end]
            )

        final_waveform = torch.cat(speech_chunks)

        output_buffer = io.BytesIO()

        sf.write(
            output_buffer,
            final_waveform.numpy(),
            sample_rate,
            format="WAV",
        )

        return output_buffer.getvalue()



def text_to_text_translit(text: str, lang: str = "od-IN") -> str:
    response = client.text.transliterate(
        input=text,
        source_language_code=lang,
        target_language_code="od-IN"
    )

    return response.transliterated_text



def _transcribe_chunk(file_path: str, mode: str = "transcribe", lang: str = None) -> str | None:
    try:
        with open(file_path, "rb") as f:
            params = {
                "file": f,
                "model": "saaras:v3",
                "mode": mode,
            }

            if lang:
                params["language_code"] = lang

            res = client.speech_to_text.transcribe(**params)
            return res.transcript

    except Exception as e:
        print(f"Chunk transcription failed [{mode}]: {e}")
        return None


# def transcribe_long_audio(audio_bytes: bytes, filename: str, lang: str = None) -> str:
#     with tempfile.TemporaryDirectory() as tmpdir:
#         chunks = split_audio_to_chunks(audio_bytes, filename, tmpdir)
#         lang = normalize_lang(lang)

#         transcripts = []
#         for chunk in chunks:
#             text = _transcribe_chunk(chunk, lang=lang)
#             if text:
#                 transcripts.append(text)

#         return " ".join(transcripts)




def transcribe_long_audio(
    audio_bytes: bytes,
    filename: str,
    lang: str = None,
) -> str:

    vad_audio = remove_silence_with_vad(audio_bytes)

    if vad_audio is None:
        return ""

    with tempfile.TemporaryDirectory() as tmpdir:
        chunks = split_audio_to_chunks(
            vad_audio,
            filename,
            tmpdir,
        )
        lang = normalize_lang(lang)
        
        transcripts = []
        for chunk in chunks:
            text = _transcribe_chunk(chunk,lang=lang,)
            if text:
                transcripts.append(text)

        return " ".join(transcripts)




def speech_to_text_all_modes(audio_bytes: bytes, lang: str = None) -> dict:
    """Transcribe long audio in all available modes."""
    
    if lang:
        lang = normalize_lang(lang)
        
    with tempfile.TemporaryDirectory() as tmpdir:
        chunks = split_audio_to_chunks(audio_bytes, tmpdir)
        results = {mode: [] for mode in MODES}

        for chunk in chunks:
            for mode in MODES:
                text = _transcribe_chunk(chunk, mode=mode, lang=lang)
                if text:
                    results[mode].append(text)

    return {mode: " ".join(texts) for mode, texts in results.items()}


# ──────────────────────────────────────────────
# Translation helper
# ──────────────────────────────────────────────


def translate_text(text: str, target_lang: str = "hi-IN", source_lang: str = None) -> str:
    """Translate text using Sarvam translate API."""
    try:
        # Resolve friendly names → BCP-47 codes
        target_lang = normalize_lang(target_lang)
        if source_lang:
            source_lang = normalize_lang(source_lang)
            
        if source_lang and source_lang == target_lang:
            return text  

        params = {
            "input": text,
            "target_language_code": target_lang,
            "model": "sarvam-translate:v1",
            "speaker_gender": "Female",
        }
        if source_lang:
            params["source_language_code"] = source_lang

        res = client.text.translate(**params)
        return res.translated_text
    except Exception as e:
        raise RuntimeError(f"Translation failed: {e}") from e

# ──────────────────────────────────────────────
# TTS helpers
# ──────────────────────────────────────────────

# bulbul:v3 — full speaker list (30+)
# Male (default: shubh): shubh, aditya, rahul, rohan, amit, dev, ratan,
#                        varun, manan, sumit, kabir, aayan, ashutosh,
#                        advait, anand, tarun, sunny, mani, gokul,
#                        vijay, mohit, rehan, soham
# Female: ritu, priya, neha, pooja, simran, kavya, ishita, shreya,
#         roopa, amelia, sophia, suhani


# One sensible default speaker per language

SPEAKERS = {
    "en-IN": "ishita",      
    "hi-IN": "ritu",     
    # "te-IN": "neha",     
    "mr-IN": "ritu",      
    # "od-IN": "pooja", 
    "od-IN": "ritu", 
    "te-IN": "ishita",         
    # "bn-IN": "simran",    
    # "ta-IN": "ishita",    
    # "gu-IN": "pooja",     
    # "kn-IN": "kavya",     
    # "ml-IN": "neha",      
    # "pa-IN": "shubh",     
}



def _tts_convert(text: str, lang: str, pace: float = 1.0):
    lang = normalize_lang(lang)
    print(f"=====================> Normalized language: ======================> '{lang}'")

    if lang not in SPEAKERS:
        raise ValueError(f"Unsupported language: {lang}")

    return client.text_to_speech.convert(
        text=text,
        model="bulbul:v3",
        target_language_code=lang,
        speaker=SPEAKERS[lang],
        pace=pace,                  
        speech_sample_rate=16000,
        enable_preprocessing=True,
    )



async def _tts_convert_async(text: str, lang: str, pace: float = 1.0):
    """Asynchronous TTS conversion (using AsyncSarvamAI client)"""
    lang = normalize_lang(lang)

    if lang not in SPEAKERS:
        raise ValueError(f"Unsupported language: {lang}")

    return await client_async.text_to_speech.convert(
        text=text,
        model="bulbul:v3",
        target_language_code=lang,
        speaker=SPEAKERS[lang],
        pace=pace,
        speech_sample_rate=16000,
        enable_preprocessing=True,
    )



def generate_tts_audio_bytes(text: str, lang: str = "en-IN") -> bytes:
    res = _tts_convert(text, lang, pace=0.9)
    if not res.audios:
        raise RuntimeError("TTS returned no audio")
    return base64.b64decode(res.audios[0])


def generate_tts_base64(text: str, lang: str = "en-IN") -> str:
    res = _tts_convert(text, lang, pace=1.0)
    if not res.audios:
        raise RuntimeError("TTS returned no audio")
    return res.audios[0]



from typing import Any, Optional

# async def translate_and_generate_tts_sarvam(
#     text: str,
#     target_lang: str,
#     source_lang: Optional[str] = None
# ) -> dict[str, Any]:
#     start_time = time.time()
#     print(" starting  sarvam tts and transulation Time taken:", time.time() - start_time, "seconds")

#     target_lang = normalize_lang(target_lang)
#     if source_lang:
#         source_lang = normalize_lang(source_lang)

#     translated_text = text

#     try:

#         if text.strip() and source_lang != target_lang:
#             try:
#                 params = {
#                     "input": text,
#                     "target_language_code": target_lang,
#                     "model": "sarvam-translate:v1",
#                     "speaker_gender": "Female",
#                 }

#                 # Only include if meaningful
#                 if source_lang:
#                     params["source_language_code"] = source_lang

#                 res = await client_async.text.translate(**params)

#                 if res and getattr(res, "translated_text", None):
#                     translated_text = res.translated_text

#             except Exception as e:
#                 print(f"[Sarvam Translation Warning] {e}")

#         # 🔊 TTS always runs on final text
#         print(" before  sarvam tts Time taken:", time.time() - start_time, "seconds")
#         tts_res = await _tts_convert_async(translated_text, target_lang, pace=0.9)

#         if not tts_res or not tts_res.audios:
#             raise ValueError("TTS returned no audio")

#         print(" after  sarvam tts Time taken:", time.time() - start_time, "seconds")
#         return {
#             "success": True,
#             "original_text": text,
#             "translated_text": translated_text,
#             "audio_base64": tts_res.audios[0]
#         }

#     except Exception as e:
#         print(f"[Sarvam Error] {e}")
#         import traceback
#         traceback.print_exc()

#         return {
#             "success": False,
#             "original_text": text,
#             "translated_text": text,
#             "audio_base64": ""
#         }




import asyncio
import time
from typing import Optional, Any

# GLOBAL LIMIT (tune based on API limits)
MAX_CONCURRENT_REQUESTS = 100
semaphore = asyncio.Semaphore(MAX_CONCURRENT_REQUESTS)

TRANSLATE_TIMEOUT = 300000
TTS_TIMEOUT = 600000
MAX_RETRIES = 3


async def _retry(coro_func, *args, retries=MAX_RETRIES, timeout=None, **kwargs):
    last_exception = None

    for attempt in range(retries + 1):
        try:
            if timeout:
                return await asyncio.wait_for(coro_func(*args, **kwargs), timeout=timeout)
            return await coro_func(*args, **kwargs)

        except Exception as e:
            last_exception = e
            if attempt < retries:
                await asyncio.sleep(0.2 * (attempt + 1))
            else:
                raise last_exception


async def translate_and_generate_tts_sarvam(
    text: str,
    target_lang: str,
    source_lang: Optional[str] = None
) -> dict[str, Any]:

    async with semaphore: 
        start_time = time.time()

        target_lang = normalize_lang(target_lang)
        if source_lang:
            source_lang = normalize_lang(source_lang)

        translated_text = text

        try:
            if text.strip() and source_lang and source_lang != target_lang:
                params = {
                    "input": text,
                    "target_language_code": target_lang,
                    "model": "sarvam-translate:v1",
                    "speaker_gender": "Female",
                    "source_language_code": source_lang,
                }
                print(" before  sarvam transulation Time taken:", time.time() - start_time, "seconds")

                try:
                    res = await _retry(
                        client_async.text.translate,
                        **params,
                        timeout=TRANSLATE_TIMEOUT
                    )

                    if res and getattr(res, "translated_text", None):
                        translated_text = res.translated_text
                        
                except Exception as e:
                    print(f"[Translation Failed] {e}")
                
                print(" after  sarvam transulation Time taken:", time.time() - start_time, "seconds")

            # 🔊 TTS
            print(" before  sarvam tts Time taken:", time.time() - start_time, "seconds")
            tts_res = await _retry(
                _tts_convert_async,
                translated_text,
                target_lang,
                pace=1.0,
                timeout=TTS_TIMEOUT
            )

            if not tts_res or not tts_res.audios:
                raise ValueError("TTS returned no audio")
            print(" after  sarvam tts Time taken:", time.time() - start_time, "seconds")

            return {
                "success": True,
                "original_text": text,
                "translated_text": translated_text,
                "audio_base64": tts_res.audios[0],
            }

        except Exception as e:
            print(f"[Sarvam Error] {e}")

            return {
                "success": False,
                "original_text": text,
                "translated_text": text,
                "audio_base64": "",
            }




# ──────────────────────────────────────────────
# Routes
# ──────────────────────────────────────────────

from fastapi import APIRouter, UploadFile, File, Form, HTTPException
import tempfile
import os

router = APIRouter()

@router.post("/sarvam-asr")
async def asr_api(
    file: UploadFile = File(...),
    lang: str = Form(None),
):
    start_time = time.time()
    print(" before  sarvam asr Time taken:", time.time() - start_time, "seconds")
    audio_bytes = await file.read()

    if not audio_bytes or len(audio_bytes) < 1000:
        raise HTTPException(status_code=400, detail="Invalid or empty audio file")

    try:
        transcript = transcribe_long_audio(
            audio_bytes=audio_bytes,
            filename=file.filename,
            lang=lang
        )
        print(" after  sarvam asr Time taken:", time.time() - start_time, "seconds")
        return {"transcript": transcript}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))
    


@router.post("/sarvam-asr-all-modes")
async def asr_all_modes_api(
    file: UploadFile = File(...),
    lang: str = Form(None),
):
    start_time = time.time()
    print(" before  sarvam asr Time taken:", time.time() - start_time, "seconds")
    audio_bytes = await file.read()
    results = speech_to_text_all_modes(audio_bytes, lang)
    print(" after asr Time taken:", time.time() - start_time, "seconds")
    return {"asr_results": results}


@router.post("/sarvam-translate")
async def translate_api(
    text: str = Form(...),
    target_lang: str = Form("hi-IN"),
    source_lang: str = Form(None),
):
    try:
        translated = translate_text(text, target_lang, source_lang)
        return {"translated_text": translated}
    except RuntimeError as e:
        return {"error": str(e)}


@router.post("/sarvam-tts-stream")
async def tts_stream_api(
    text: str = Form(...),
    lang: str = Form("en-IN"),
):
    try:
        audio_bytes = generate_tts_audio_bytes(text, lang)
    except Exception as e:
        return {"error": "TTS failed", "details": str(e)}

    return StreamingResponse(
        io.BytesIO(audio_bytes),
        media_type="audio/wav",
        headers={"Content-Disposition": "inline; filename=output.wav"},
    )


@router.post("/sarvam-tts-base64")
async def tts_base64_api(
    text: str = Form(...),
    lang: str = Form("en-IN"),
):
    try:
        audio_base64 = generate_tts_base64(text, lang)
        return {"audio_base64": audio_base64}
    except Exception as e:
        return {"error": "TTS failed", "details": str(e)}
    
    


# Request model
class SarvamTTSRequest(BaseModel):
    text: str
    target_lang: str   
    source_lang: str | None = None


@router.post("/trasulate-and-tts")
async def sarvam_tts_api(request: SarvamTTSRequest):
    try:
        result = translate_and_generate_tts_sarvam(
            text=request.text,
            target_lang=request.target_lang,
            source_lang=request.source_lang
        )

        return result

    except Exception as e:
        raise HTTPException(
            status_code=500,
            detail=f"Sarvam API failed: {str(e)}"
        )