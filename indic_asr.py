
# import os
# import torch
# import torchaudio
# import numpy as np
# import tempfile
# import subprocess
# import soundfile as sf
# import noisereduce as nr
# import unicodedata
# import time
# import re
# import asyncio
# import logging
# import GPUtil

# from fastapi import UploadFile, File, Form, HTTPException, APIRouter
# from transformers import AutoModel
# from silero_vad import load_silero_vad, get_speech_timestamps
# from dotenv import load_dotenv

# router = APIRouter()

# load_dotenv()

# logger = logging.getLogger(__name__)

# # -----------------------------
# # CONFIG
# # -----------------------------
# TARGET_SR = 16000
# MODEL_NAME = "ai4bharat/indic-conformer-600m-multilingual"

# device = torch.device("cuda" if torch.cuda.is_available() else "cpu")

# # GPU request lock (CRITICAL for multi-requests)
# gpu_lock = asyncio.Lock()

# token = os.getenv("HF_TOKEN")

# model = AutoModel.from_pretrained(
#     MODEL_NAME,
#     trust_remote_code=True,
#     token=token
# ).to(device)

# model.eval()


# def check_gpu_memory(min_free_mb=5000):
#     try:
#         if device.type != "cuda":
#             return True

#         gpus = GPUtil.getGPUs()
#         if not gpus:
#             return True

#         free_memory = gpus[0].memoryFree

#         if free_memory < min_free_mb:
#             logger.warning(f"Low GPU memory: {free_memory}MB")
#             return False

#         return True
#     except Exception:
#         return True


# # -----------------------------
# # AUDIO UTILS
# # -----------------------------
# def load_audio(audio_path):
#     waveform, sr = torchaudio.load(audio_path)
#     return waveform, sr


# def resample_audio(waveform, sr):
#     if sr != TARGET_SR:
#         resampler = torchaudio.transforms.Resample(sr, TARGET_SR)
#         waveform = resampler(waveform)
#     return waveform


# # -----------------------------
# # VAD
# # -----------------------------
# vad_model = load_silero_vad()

# def remove_silence(waveform):
#     speech_timestamps = get_speech_timestamps(
#         waveform,
#         vad_model,
#         sampling_rate=TARGET_SR
#     )

#     if not speech_timestamps:
#         return waveform

#     segments = [waveform[:, ts['start']:ts['end']] for ts in speech_timestamps]
#     return torch.cat(segments, dim=1)


# # -----------------------------
# # AUDIO PROCESSING
# # -----------------------------
# def reduce_noise(waveform):
#     audio_np = waveform.squeeze().cpu().numpy()
#     reduced = nr.reduce_noise(y=audio_np, sr=TARGET_SR)
#     return torch.tensor(reduced).unsqueeze(0)


# def speech_enhance(waveform, gain=1.5):
#     waveform = waveform * gain
#     return torch.clamp(waveform, -1.0, 1.0)


# def normalize_audio(waveform):
#     max_val = torch.max(torch.abs(waveform))
#     if max_val > 0:
#         waveform = waveform / max_val
#     return waveform


# # -----------------------------
# # FEATURE EXTRACTION
# # -----------------------------
# mel_extractor = torchaudio.transforms.MelSpectrogram(
#     sample_rate=TARGET_SR,
#     n_mels=80
# )

# def extract_features(waveform):
#     mel = mel_extractor(waveform)
#     return torch.log(mel + 1e-9)


# # -----------------------------
# # SAVE / DELETE
# # -----------------------------
# AUDIO_SAVE_FOLDER = "./processed_audio"

# def save_audio(waveform, filename):
#     os.makedirs(AUDIO_SAVE_FOLDER, exist_ok=True)
#     path = os.path.join(AUDIO_SAVE_FOLDER, filename)
#     torchaudio.save(path, waveform.cpu(), TARGET_SR)
#     return path


# # -----------------------------
# # PREPROCESS
# # -----------------------------
# def preprocess_audio(audio_path):
#     waveform, sr = load_audio(audio_path)
#     waveform = resample_audio(waveform, sr)
#     waveform = reduce_noise(waveform)
#     waveform = remove_silence(waveform)
#     waveform = speech_enhance(waveform)
#     waveform = normalize_audio(waveform)

#     processed_path = save_audio(waveform, "clean_audio.wav")
#     return processed_path


# # -----------------------------
# # TEXT NORMALIZATION
# # -----------------------------
# def normalize_text_after_asr(text):
#     text = unicodedata.normalize("NFKC", text)
#     text = re.sub(r"[.,!?;:\"'()\-\[\]]", "", text)
#     text = re.sub(r"\s+", " ", text)
#     return text.strip()


# LANG_MAP = {
#     "en-IN": "en",
#     "en-US": "en",
#     "en-GB": "en",
#     "hi-IN": "hi",
#     "te-IN": "te",
#     "ta-IN": "ta",
#     "kn-IN": "kn",
#     "ml-IN": "ml",
#     "mr-IN": "mr",
#     "bn-IN": "bn",
#     "gu-IN": "gu",
#     "pa-IN": "pa",
#     "or-IN": "or"
# }




# # -----------------------------
# # API
# # -----------------------------
# @router.post("/indic-transcribe")
# async def transcribe(
#     file: UploadFile = File(...),
#     lang: str = Form(...)
# ):
#     start_time = time.time()
#     print("before indic asr  Time taken:", time.time() - start_time, "seconds")
    
    

#     input_path = None
#     converted_path = None
#     processed_audio_path = None

#     try:
#         content = await file.read()

#         if not content or len(content) < 1000:
#             raise HTTPException(status_code=400, detail="Invalid audio")

#         with tempfile.NamedTemporaryFile(delete=False, suffix=".webm") as tmp:
#             tmp.write(content)
#             input_path = tmp.name

#         converted_path = input_path + "_converted.wav"

#         subprocess.run([
#             "ffmpeg", "-y", "-loglevel", "error",
#             "-i", input_path,
#             "-ac", "1",
#             "-ar", "16000",
#             converted_path
#         ], check=True)

#         processed_audio_path = preprocess_audio(converted_path)

#         audio_np, _ = sf.read(processed_audio_path)

#         if len(audio_np.shape) > 1:
#             audio_np = audio_np.mean(axis=1)

#         audio_tensor = torch.tensor(audio_np, dtype=torch.float32).unsqueeze(0)

#         # -----------------------------
#         # GPU SAFE INFERENCE
#         # -----------------------------
#         if device.type == "cuda":
#             async with gpu_lock:
#                 if not check_gpu_memory():
#                     raise HTTPException(status_code=503, detail="GPU overloaded")

#                 audio_tensor = audio_tensor.to(device, non_blocking=True)

#                 with torch.no_grad():
#                     text = model(audio_tensor, lang=lang)

#                 # ---- REAL CLEANUP ----
#                 if isinstance(text, torch.Tensor):
#                     text = text.detach().cpu()

#                 del audio_tensor
#                 torch.cuda.empty_cache()
#                 torch.cuda.synchronize()
#         else:
#             with torch.no_grad():
#                 text = model(audio_tensor, lang=lang)

#         normalized_text = normalize_text_after_asr(text)
        
#         print(" after indic asr  Time taken:", time.time() - start_time, "seconds")

#         return {
#             "translation": {"asr": normalized_text},
#             "language": lang,
#         }

#     except Exception as e:
#         logger.error(str(e))
#         raise HTTPException(status_code=500, detail="Internal error")

#     finally:
#         for path in [input_path, converted_path, processed_audio_path]:
#             if path and os.path.exists(path):
#                 os.remove(path)




import os
import torch
import torchaudio
import tempfile
import subprocess
import soundfile as sf
import noisereduce as nr
import unicodedata
import time
import re
import asyncio
import logging
import GPUtil

from fastapi import UploadFile, File, HTTPException, APIRouter
from silero_vad import load_silero_vad, get_speech_timestamps
from dotenv import load_dotenv

import nemo.collections.asr as nemo_asr

router = APIRouter()

load_dotenv()

logger = logging.getLogger(__name__)

TARGET_SR = 16000

device = torch.device(
    "cuda" if torch.cuda.is_available() else "cpu"
)

gpu_lock = asyncio.Lock()

model = nemo_asr.models.EncDecCTCModelBPE.from_pretrained(
    model_name="nvidia/stt_en_fastconformer_ctc_large"
)

model.eval()

if torch.cuda.is_available():
    model = model.to(device)

vad_model = load_silero_vad()

AUDIO_SAVE_FOLDER = "./processed_audio"


def check_gpu_memory(min_free_mb=5000):
    try:
        if device.type != "cuda":
            return True

        gpus = GPUtil.getGPUs()

        if not gpus:
            return True

        return gpus[0].memoryFree > min_free_mb

    except Exception:
        return True


def load_audio(audio_path):
    waveform, sr = torchaudio.load(audio_path)
    return waveform, sr


def resample_audio(waveform, sr):
    if sr != TARGET_SR:
        waveform = torchaudio.functional.resample(
            waveform,
            sr,
            TARGET_SR
        )
    return waveform


def reduce_noise(waveform):
    audio_np = waveform.squeeze().cpu().numpy()

    reduced = nr.reduce_noise(
        y=audio_np,
        sr=TARGET_SR
    )

    return torch.tensor(
        reduced,
        dtype=torch.float32
    ).unsqueeze(0)


def remove_silence(waveform):
    audio = waveform.squeeze()

    speech_timestamps = get_speech_timestamps(
        audio,
        vad_model,
        sampling_rate=TARGET_SR,
        min_speech_duration_ms=200,
        min_silence_duration_ms=100,
        speech_pad_ms=50
    )

    if not speech_timestamps:
        return waveform

    chunks = []

    for ts in speech_timestamps:
        chunks.append(
            audio[
                ts["start"]:ts["end"]
            ]
        )

    speech_audio = torch.cat(chunks)

    return speech_audio.unsqueeze(0)


def speech_enhance(waveform, gain=1.5):
    waveform = waveform * gain
    return torch.clamp(
        waveform,
        -1.0,
        1.0
    )


def normalize_audio(waveform):
    max_val = torch.max(
        torch.abs(waveform)
    )

    if max_val > 0:
        waveform = waveform / max_val

    return waveform


def save_audio(waveform, filename):
    os.makedirs(
        AUDIO_SAVE_FOLDER,
        exist_ok=True
    )

    path = os.path.join(
        AUDIO_SAVE_FOLDER,
        filename
    )

    torchaudio.save(
        path,
        waveform.cpu(),
        TARGET_SR
    )

    return path


def preprocess_audio(audio_path):
    waveform, sr = load_audio(audio_path)

    waveform = resample_audio(
        waveform,
        sr
    )

    waveform = reduce_noise(
        waveform
    )

    waveform = remove_silence(
        waveform
    )

    waveform = speech_enhance(
        waveform
    )

    waveform = normalize_audio(
        waveform
    )

    processed_path = save_audio(
        waveform,
        "clean_audio.wav"
    )

    return processed_path


def normalize_text_after_asr(text):
    text = unicodedata.normalize(
        "NFKC",
        text
    )

    text = re.sub(
        r"[.,!?;:\"'()\-\[\]]",
        "",
        text
    )

    text = re.sub(
        r"\s+",
        " ",
        text
    )

    return text.strip()


@router.post("/fastconformer-transcribe")
async def transcribe(
    file: UploadFile = File(...)
):
    start_time = time.time()

    input_path = None
    converted_path = None
    processed_audio_path = None

    try:
        content = await file.read()

        if not content or len(content) < 1000:
            raise HTTPException(
                status_code=400,
                detail="Invalid audio"
            )

        with tempfile.NamedTemporaryFile(
            delete=False,
            suffix=".webm"
        ) as tmp:
            tmp.write(content)
            input_path = tmp.name

        converted_path = (
            input_path +
            "_converted.wav"
        )

        subprocess.run(
            [
                "ffmpeg",
                "-y",
                "-loglevel",
                "error",
                "-i",
                input_path,
                "-ac",
                "1",
                "-ar",
                "16000",
                converted_path
            ],
            check=True
        )

        processed_audio_path = preprocess_audio(
            converted_path
        )

        if device.type == "cuda":

            async with gpu_lock:

                if not check_gpu_memory():
                    raise HTTPException(
                        status_code=503,
                        detail="GPU overloaded"
                    )

                with torch.no_grad():

                    text = model.transcribe(
                        [processed_audio_path],
                        batch_size=1
                    )[0]

                torch.cuda.empty_cache()
                torch.cuda.synchronize()

        else:

            with torch.no_grad():

                text = model.transcribe(
                    [processed_audio_path],
                    batch_size=1
                )[0]

        normalized_text = (
            normalize_text_after_asr(
                text
            )
        )

        print(
            "FastConformer Time:",
            time.time() - start_time,
            "seconds"
        )

        return {
            "translation": {
                "asr": normalized_text
            },
            "language": "en"
        }

    except Exception as e:
        logger.exception(str(e))

        raise HTTPException(
            status_code=500,
            detail=str(e)
        )

    finally:

        for path in [
            input_path,
            converted_path,
            processed_audio_path
        ]:

            if (
                path and
                os.path.exists(path)
            ):
                os.remove(path)