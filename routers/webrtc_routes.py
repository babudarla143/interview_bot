
 
import asyncio
import base64
import io
import json
import logging
import os
import subprocess
import tempfile
import wave
from datetime import datetime, timezone
 
import numpy as np
import torch
from fastapi import APIRouter, BackgroundTasks, WebSocket, WebSocketDisconnect
from silero_vad import load_silero_vad, VADIterator
 
# from sarvam_rotues import asr_api
# from indic_asr import transcribe as asr_api
from sarvam_rotues import asr_api
from .interview_taker import ChatRequest
from .interview_taker import interview as _ai_booking_internal
 
from session_manager import create_session, get_session
from lock import (
    acquire_session_lock_async,
    acquire_request_lock_async,
    release_session_lock,
    release_request_lock,
    cleanup_session_locks,
)
from state_manager import (
    is_assistant_speaking,
    set_assistant_speaking,
    clear_speaking_state,
)
 
logger = logging.getLogger(__name__)
router = APIRouter()
 

_SILERO_MODEL = load_silero_vad()
ACTIVE_SESSIONS: dict[str, dict] = {}
MAX_CONCURRENT_SESSIONS = 100
 

VAD_SAMPLE_RATE   = 8000
VAD_CHUNK_SAMPLES = 256          
MAX_SPEECH_SECONDS = 30
MAX_SPEECH_SAMPLES = VAD_SAMPLE_RATE * MAX_SPEECH_SECONDS
 

END_CALL_PHRASES = [
    "କୃଷି ସମୃଦ୍ଧି ହେଲ୍ପଲାଇନ୍ କୁ କଲ୍ କରିଥିବାରୁ ଧନ୍ୟବାଦ",
    "କ୍ଷମା କରିବେ, ମୁଁ ବୁଝିପାରିଲି ନାହିଁ",
    "କ୍ଷମା କରିବେ, ଆପଣଙ୍କ ବୁକିଂ ପ୍ରକ୍ରିୟାକରଣ ସମୟରେ ଏକ ସମସ୍ୟା ହୋଇଥିଲା",
    "କ୍ଷମା କରିବେ, ଆମେ ବର୍ତ୍ତମାନ କେବଳ ଆପଣଙ୍କ ଗାଈର 18 ଘଣ୍ଟା ଉତ୍ତାପ ଅବଧି ସମୟରେ ବୁକିଂ ଗ୍ରହଣ କରୁଛୁ",
    "thank you for attending the interview, and we will get back to you shortly",
    "इंटरव्यू में भाग लेने के लिए धन्यवाद। हम जल्द ही आपसे संपर्क करेंगे।",
    "ఇంటర్వ్యూకు హాజరైనందుకు ధన్యవాదాలు. మేము త్వరలోనే మిమ్మల్ని సంప్రదిస్తాము.",
    "ସାକ୍ଷାତ୍କାରରେ ଯୋଗଦେଇଥିବା ପାଇଁ ଧନ୍ୟବାଦ। ଆମେ ଶୀଘ୍ର ଆପଣଙ୍କ ସହିତ ଯୋଗାଯୋଗ କରିବୁ।",
]

# Pending confirm-booking calls keyed by stream_sid
SESSION_PENDING_CONFIRM: dict[str, dict] = {}

def _check_end_call(text: str) -> bool:
    """Return True when the AI response is a farewell / error that should hang up."""
    return any(phrase in text for phrase in END_CALL_PHRASES)

def _extract_response(
    ask: dict,
    fallback_text: str = "",
    fallback_audio: str = "",
) -> tuple[str, str]:
    text  = ask.get("sarvam_text")       or ask.get("bhashini_text")       or fallback_text
    audio = ask.get("sarvam_audio_base64") or ask.get("bhashini_audio_base64") or fallback_audio
    return text, audio
 
 

def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _now_ms() -> str:
    return str(int(datetime.now(timezone.utc).timestamp() * 1000))

class StreamingVAD:
    def __init__(self, sample_rate: int = VAD_SAMPLE_RATE, min_silence_duration_ms: int = 500):
        self.sample_rate = sample_rate
        self.vad = VADIterator(
            _SILERO_MODEL,
            sampling_rate=sample_rate,
            min_silence_duration_ms=min_silence_duration_ms,
        )
        self.audio_buffer: list[np.ndarray] = []
        self._window: list[np.ndarray] = []
        self._window_len = 0
 
    def process_chunk(self, audio_bytes: bytes) -> dict | None:
        try:
            chunk = (
                np.frombuffer(audio_bytes, dtype=np.int16)
                .astype(np.float32)
                / 32768.0
            )
            if len(chunk) == 0:
                return None
 
            self._window.append(chunk)
            self._window_len += len(chunk)
 
            result = None
 
            while self._window_len >= VAD_CHUNK_SAMPLES:
                merged   = np.concatenate(self._window)
                window    = merged[:VAD_CHUNK_SAMPLES]
                remainder = merged[VAD_CHUNK_SAMPLES:]
 
                self._window     = [remainder] if len(remainder) > 0 else []
                self._window_len = len(remainder)

                event = self.vad(torch.from_numpy(window))

                if event is None:
                    if self.audio_buffer:
                        self.audio_buffer.append(window)
                    continue

                if "start" in event:
                    self.audio_buffer = [window]
                    result = {"event": "speech_started"}

                elif "end" in event:
                    self.audio_buffer.append(window)
                    merged_audio   = np.concatenate(self.audio_buffer)
                    self.audio_buffer = []
                    result = {
                        "event": "speech_ended",
                        "audio": (merged_audio * 32767).astype(np.int16).tobytes(),
                    }
                    break

            # Safety valve
            total_samples = sum(len(a) for a in self.audio_buffer)
            if total_samples > MAX_SPEECH_SAMPLES:
                logger.warning("VAD buffer exceeded %ds — force-flushing", MAX_SPEECH_SECONDS)
                merged_audio      = np.concatenate(self.audio_buffer)
                self.audio_buffer = []
                self.vad.reset_states()
                result = {
                    "event": "speech_ended",
                    "audio": (merged_audio * 32767).astype(np.int16).tobytes(),
                }
 
            return result
 
        except Exception:
            logger.exception("VAD processing error for chunk of %d bytes", len(audio_bytes))
            return None
 
    def reset(self):
        self.audio_buffer = []
        self._window      = []
        self._window_len  = 0
        self.vad.reset_states()
 


class MemoryUploadFile:
    def __init__(self, audio_bytes: bytes, sample_rate: int = VAD_SAMPLE_RATE):
        self.filename      = "stream.wav"
        self.sample_rate   = sample_rate
        self._raw_bytes    = audio_bytes
        self._audio_bytes: bytes | None = None
 
    @staticmethod
    def _detect_format(audio_bytes: bytes) -> str:
        if len(audio_bytes) < 4:
            return "unknown"
        if audio_bytes[:4] == b"RIFF":
            return "wav"
        if audio_bytes[:3] == b"ID3":
            return "mp3"
        if audio_bytes[:2] in (b"\xff\xfb", b"\xff\xf3", b"\xff\xf2", b"\xff\xe3"):
            return "mp3"
        if audio_bytes[:4] == b"OggS":
            return "ogg"
        if audio_bytes[:4] == b"fLaC":
            return "flac"
        if audio_bytes[:4] == b"\x1a\x45\xdf\xa3":
            return "webm"
        if len(audio_bytes) >= 8 and audio_bytes[4:8] in (b"ftyp", b"moov", b"mdat"):
            return "mp4"
        if audio_bytes[:2] in (b"\xff\xf1", b"\xff\xf9"):
            return "aac"
        return "pcm"
 
    @staticmethod
    def _pcm_to_wav(pcm_bytes: bytes, sample_rate: int) -> bytes:
        buffer = io.BytesIO()
        with wave.open(buffer, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(sample_rate)
            wf.writeframes(pcm_bytes)
        return buffer.getvalue()
 
    @staticmethod
    def _convert_via_ffmpeg(audio_bytes: bytes, input_format: str, sample_rate: int) -> bytes:
        suffix = f".{input_format}"
        with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as tmp_in:
            tmp_in.write(audio_bytes)
            tmp_in_path = tmp_in.name
 
        tmp_out_path = tmp_in_path.replace(suffix, "_out.wav")
        proc = subprocess.Popen(
            ["ffmpeg", "-y", "-i", tmp_in_path,
             "-ar", str(sample_rate), "-ac", "1", "-sample_fmt", "s16", "-f", "wav", tmp_out_path],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
            raise RuntimeError(f"ffmpeg timed out converting {input_format}")
        finally:
            try:
                os.unlink(tmp_in_path)
            except OSError:
                pass
 
        if proc.returncode != 0:
            try:
                os.unlink(tmp_out_path)
            except OSError:
                pass
            raise RuntimeError(f"ffmpeg failed (exit {proc.returncode}) for {input_format}")
 
        try:
            with open(tmp_out_path, "rb") as f:
                return f.read()
        finally:
            try:
                os.unlink(tmp_out_path)
            except OSError:
                pass
 
    @classmethod
    def _to_wav_sync(cls, audio_bytes: bytes, sample_rate: int) -> bytes:
        fmt = cls._detect_format(audio_bytes)
        if fmt == "pcm":
            return cls._pcm_to_wav(audio_bytes, sample_rate)
        if fmt == "wav":
            try:
                buf = io.BytesIO(audio_bytes)
                with wave.open(buf, "rb") as wf:
                    if (wf.getframerate() == sample_rate
                            and wf.getnchannels() == 1
                            and wf.getsampwidth() == 2):
                        return audio_bytes
            except Exception:
                pass
            return cls._convert_via_ffmpeg(audio_bytes, "wav", sample_rate)
        if fmt == "unknown":
            logger.warning("Unknown audio format — attempting raw PCM fallback")
            return cls._pcm_to_wav(audio_bytes, sample_rate)
        return cls._convert_via_ffmpeg(audio_bytes, fmt, sample_rate)
 
    async def prepare(self) -> None:
        self._audio_bytes = await asyncio.to_thread(
            self._to_wav_sync, self._raw_bytes, self.sample_rate
        )
 
    async def read(self) -> bytes:
        if self._audio_bytes is None:
            raise RuntimeError("MemoryUploadFile.prepare() was not awaited before read()")
        return self._audio_bytes
 
 
async def process_audio_chunk(
    session_id: str,
    audio_bytes: bytes,
) -> dict:

    try:
        file_obj = MemoryUploadFile(
            audio_bytes,
            sample_rate=VAD_SAMPLE_RATE
        )
        await file_obj.prepare()
        

        transcript_response = await asr_api(
            file=file_obj,
            lang="en"
        )

        transcript = (
            transcript_response.get("transcript") or ""
        ).strip()

        logger.info(
            "Session %s transcript: %r",
            session_id,
            transcript
        )

        if not transcript:
            return {
                "success": False,
                "transcript": "",
                "text": "",
                "audio_base64": "",
                "end_call": False,
                "trigger_booking_process": False,
                "message": "No speech detected"
            }

        payload = ChatRequest(
            session_id=session_id,
            lang_code="en",
            text=transcript
        )

        response = await _ai_booking_internal(payload)

        logger.info(
            "Session %s AI response: %s",
            session_id,
            response
        )

        ask = response.get("ask", {})

        response_text, audio_base64 = _extract_response(
            ask=ask,
            fallback_text=response.get("question", ""),
            fallback_audio=response.get("audio_base64", "")
        )

        end_call = _check_end_call(response_text)

        return {
            "success": response.get("success", True),
            "transcript": transcript,
            "text": response_text or "",
            "audio_base64": audio_base64 or "",
            "end_call": end_call,
            "trigger_booking_process": False
        }

    except Exception as e:
        logger.exception(
            "process_audio_chunk failed for session %s",
            session_id
        )

        return {
            "success": False,
            "transcript": "",
            "text": f"Internal error: {str(e)}",
            "audio_base64": "",
            "end_call": False,
            "trigger_booking_process": False
        }
 
# ---------------------------------------------------------------------------
# ConVox outgoing event senders
# ---------------------------------------------------------------------------
async def _send_media(ws: WebSocket, stream_sid: str, audio_base64: str, seq: int, chunk: int):
    """
    Send AI audio back to ConVox.
    ConVox plays this to the caller in real-time.
    """
    await ws.send_text(json.dumps({
        "event":           "media",
        "sequence_number": seq,
        "stream_sid":      stream_sid,
        "media": {
            "chunk":     chunk,
            "timestamp": _now_ms(),
            "payload":   audio_base64,   # base64 Linear PCM, 8 kHz mono 16-bit
        },
    }))
 
 
async def _send_stop(
    ws: WebSocket,
    stream_sid: str,
    call_sid: str,
    account_sid: str,
    seq: int,
    reason: str = "ai_terminated",
):
    
    await ws.send_text(json.dumps({
        "event":           "stop",
        "sequence_number": seq,
        "stream_sid":      stream_sid,
        "stop": {
            "call_sid":    call_sid,
            "account_sid": account_sid,
            "reason":      reason,
        },
        "timestamp": _now_iso(),
    }))
 
 
async def _send_clear(ws: WebSocket, stream_sid: str):
    """
    Tell ConVox / browser to stop playing the current audio queue (barge-in).
    """
    await ws.send_text(json.dumps({
        "event":      "clear",
        "stream_sid": stream_sid,
    }))


async def _send_processing(ws: WebSocket, stream_sid: str):
    """
    Tell the browser client that the bot is now processing (ASR + LLM + TTS).
    The browser should mute its mic immediately — don't wait for the media event.
    """
    await ws.send_text(json.dumps({
        "event":      "processing",
        "stream_sid": stream_sid,
    }))
 
 
# ---------------------------------------------------------------------------
# WebSocket endpoint  — ConVox connects here for every call
# ---------------------------------------------------------------------------
@router.websocket("/interview-webrtc")
async def convox_websocket(websocket: WebSocket):

    await websocket.accept()
 
    if len(ACTIVE_SESSIONS) >= MAX_CONCURRENT_SESSIONS:
        logger.warning("Session cap reached — closing new connection")
        await websocket.close(code=1013)   # 1013 = Try Again Later
        return
 
    # Per-session state populated once "start" arrives
    sess: dict = {
        "stream_sid":   None,
        "call_sid":     None,
        "account_sid":  None,
        "from_number":  None,
        "to_number":    None,
        "mobile_number": None,
        "sample_rate":  VAD_SAMPLE_RATE,
        "seq":          0,    # outgoing sequence counter
        "chunk":        0,    # outgoing media chunk counter
        "vad":          None,
    }
    stream_sid = None   # shorthand populated after "start"
 
    try:
        async for raw in websocket.iter_text():
            try:
                data = json.loads(raw)
            except json.JSONDecodeError:
                logger.warning("Non-JSON message — ignoring")
                continue
 
            event = data.get("event")
 

            if event == "connected":
                logger.info("ConVox connected (handshake)")
                # No reply needed; wait for "start"
 

            elif event == "start":
                start     = data.get("start", {})
                custom    = start.get("custom_parameters", {})
 
                sess["stream_sid"]   = start.get("stream_sid", "")
                sess["call_sid"]     = start.get("call_sid", "")
                sess["account_sid"]  = start.get("account_sid", "")
                sess["from_number"]  = start.get("from", "")
                sess["to_number"]    = start.get("to", "")
                sess["mobile_number"] = start.get("from", "")   # caller = mobile number
                sess["sample_rate"]  = int(custom.get("sample_rate", VAD_SAMPLE_RATE))
 
                stream_sid = sess["stream_sid"]
                ACTIVE_SESSIONS[stream_sid] = sess
 
                # Create AI session (same as old create_session call)
                create_session(
                    session_id=stream_sid,
                    mobile_number=sess["mobile_number"],
                )
 
                # VAD at negotiated sample rate.
                # 1000 ms silence required before treating a pause as utterance-end;
                # 500 ms was too short — mid-sentence pauses were triggering early sends.
                sess["vad"] = StreamingVAD(
                    sample_rate=sess["sample_rate"],
                    min_silence_duration_ms=1000,
                )
 
                logger.info(
                    "Call started — stream_sid=%s  call_sid=%s  from=%s  to=%s  rate=%sHz",
                    stream_sid, sess["call_sid"],
                    sess["from_number"], sess["to_number"], sess["sample_rate"],
                )
 

            elif event == "media":
                if stream_sid is None:
                    continue   # "start" not received yet — skip

                b64_payload = data.get("media", {}).get("payload", "")
                if not b64_payload:
                    continue

                # Decode base64 → raw PCM bytes
                try:
                    pcm_bytes = base64.b64decode(b64_payload)
                except Exception:
                    logger.warning("Failed to decode base64 payload — skipping chunk")
                    continue

                vad: StreamingVAD | None = sess.get("vad")
                if vad is None:
                    continue

                # ── Duplex: while bot is speaking/processing, still run VAD
                # so we can detect a barge-in (user interrupting the bot).
                if is_assistant_speaking(stream_sid):
                    vad_result = vad.process_chunk(pcm_bytes)
                    if vad_result and vad_result["event"] == "speech_started":
                        logger.info("Session %s — barge-in detected, clearing bot audio", stream_sid)
                        clear_speaking_state(stream_sid)
                        vad.reset()
                        await _send_clear(websocket, stream_sid)
                    continue   # never process speech_ended while bot is active

                vad_event = vad.process_chunk(pcm_bytes)
                if vad_event is None:
                    continue

                if vad_event["event"] == "speech_started":
                    logger.debug("Session %s — speech started", stream_sid)
                    continue

                if vad_event["event"] != "speech_ended":
                    continue

                # ── Speech ended: lock the session immediately so no second
                # utterance can be processed while ASR / LLM / TTS is running.
                logger.info("Session %s — utterance complete, processing", stream_sid)
                set_assistant_speaking(stream_sid, True)
                await _send_processing(websocket, stream_sid)

                response = None
                try:
                    session_lock = await acquire_session_lock_async(stream_sid)
                    try:
                        request_lock = await acquire_request_lock_async(stream_sid)
                        try:
                            session_data  = get_session(stream_sid)
                            mobile_number = (
                                session_data.get("mobile_number", sess["mobile_number"])
                                if session_data else sess["mobile_number"]
                            )
                            response = await process_audio_chunk(
                                session_id=stream_sid,
                                audio_bytes=vad_event["audio"],
                            )
                        finally:
                            release_request_lock(request_lock)
                    finally:
                        release_session_lock(session_lock)
                except Exception:
                    logger.exception("Session %s — processing failed", stream_sid)
                    clear_speaking_state(stream_sid)
                    continue

                if response is None:
                    clear_speaking_state(stream_sid)
                    continue

                response_text = response.get("text", "")
                audio_b64     = response.get("audio_base64", "")
                end_call_flag = response.get("end_call", False)

                logger.info(
                    "Session %s — AI text: %r  end_call=%s",
                    stream_sid, response_text, end_call_flag,
                )

                # ── Send audio reply to ConVox (media event) ──────────────
                # speaking flag was already set above; clear it if no audio.
                if audio_b64:
                    sess["seq"]   += 1
                    sess["chunk"] += 1
                    await _send_media(
                        websocket,
                        stream_sid=stream_sid,
                        audio_base64=audio_b64,
                        seq=sess["seq"],
                        chunk=sess["chunk"],
                    )
                    logger.info("Session %s — media (audio) sent to ConVox", stream_sid)
                else:
                    # No audio to play — unlock immediately so user can speak
                    clear_speaking_state(stream_sid)
 
                # ---- Queue confirm-booking if triggered ----
                # Will fire once ConVox sends "mark" (audio playback finished)
                if response["trigger_booking_process"]:
                    SESSION_PENDING_CONFIRM[stream_sid] = {
                        "mobile_number": mobile_number,
                        "transcript":    response["transcript"],
                    }
                    logger.info("Session %s — confirm booking queued", stream_sid)
 
                # ---- End-call: send stop event to ConVox ----
                # Triggered when AI response contains a farewell / error phrase
                if end_call_flag:
                    sess["seq"] += 1
                    await _send_stop(
                        websocket,
                        stream_sid=stream_sid,
                        call_sid=sess["call_sid"],
                        account_sid=sess["account_sid"],
                        seq=sess["seq"],
                        reason="ai_terminated",
                    )
                    logger.info("Session %s — stop sent, call ending", stream_sid)
                    break   # close the loop; websocket will disconnect cleanly
 

            elif event == "mark":
                mark_name = data.get("mark", {}).get("name", "")
                logger.info("Session %s — mark received: %s", stream_sid, mark_name)
 
                # Bot is no longer speaking — ready for next user utterance
                clear_speaking_state(stream_sid)
 
                # Fire pending confirm-booking call (if queued)
                pending = SESSION_PENDING_CONFIRM.pop(stream_sid, None)
                if pending:
                    logger.info("Session %s — firing confirm booking after mark", stream_sid)
                    try:
                        booking_payload = ChatRequest(
                            session_id=stream_sid,
                            lang_code="en",
                            text="ai booking process",
                        )
                        confirm_response = await _ai_booking_internal(
                            booking_payload, BackgroundTasks()
                        )
                        confirm_ask   = confirm_response.get("ask", {})
                        confirm_text, confirm_audio = _extract_response(confirm_ask)
                        confirm_end   = _check_end_call(confirm_text)
 
                        logger.info(
                            "Session %s — confirm booking text: %r  end_call=%s",
                            stream_sid, confirm_text, confirm_end,
                        )
 
                        # Send confirm audio to ConVox
                        if confirm_audio:
                            set_assistant_speaking(stream_sid, True)
                            sess["seq"]   += 1
                            sess["chunk"] += 1
                            await _send_media(
                                websocket,
                                stream_sid=stream_sid,
                                audio_base64=confirm_audio,
                                seq=sess["seq"],
                                chunk=sess["chunk"],
                            )
 
                        # End call if confirm booking response is a farewell
                        if confirm_end:
                            sess["seq"] += 1
                            await _send_stop(
                                websocket,
                                stream_sid=stream_sid,
                                call_sid=sess["call_sid"],
                                account_sid=sess["account_sid"],
                                seq=sess["seq"],
                                reason="ai_terminated",
                            )
                            logger.info("Session %s — stop sent after confirm booking", stream_sid)
                            break
 
                    except Exception:
                        logger.exception(
                            "Error in confirm booking for session %s", stream_sid
                        )
 
            # ------------------------------------------------------------------
            # clear — ConVox stopped audio queue (caller interrupted / barge-in)
            # ------------------------------------------------------------------
            elif event == "clear":
                logger.info("Session %s — clear received (caller barge-in)", stream_sid)
                if stream_sid:
                    clear_speaking_state(stream_sid)
                    vad = sess.get("vad")
                    if vad:
                        vad.reset()   # discard buffered speech from before barge-in
 
            # ------------------------------------------------------------------
            # dtmf — caller pressed a keypad digit
            # ------------------------------------------------------------------
            elif event == "dtmf":
                digit    = data.get("dtmf", {}).get("digit", "")
                duration = data.get("dtmf", {}).get("duration", "")
                logger.info(
                    "Session %s — DTMF digit=%s duration=%s ms",
                    stream_sid, digit, duration,
                )
                if not digit:
                    continue

                dtmf_history = sess.setdefault("dtmf_history", [])
                dtmf_history.append(
                    {"digit": digit, "duration": duration, "ts": _now_iso()}
                )
                if len(dtmf_history) > 10:
                    del dtmf_history[:-10]

                if digit == "9":
                    sess["seq"] += 1
                    await _send_stop(
                        websocket,
                        stream_sid=stream_sid,
                        call_sid=sess["call_sid"],
                        account_sid=sess["account_sid"],
                        seq=sess["seq"],
                        reason="dtmf_exit",
                    )
                    logger.info("Session %s — stop sent via DTMF menu", stream_sid)
                    break

            # ------------------------------------------------------------------
            # stop — ConVox ended the call (hang-up, transfer completed, error)
            # ------------------------------------------------------------------
            elif event == "stop":
                reason = data.get("stop", {}).get("reason", "unknown")
                logger.info(
                    "Session %s — stop received from ConVox, reason=%s",
                    stream_sid, reason,
                )
                break   # exit loop cleanly
 
            else:
                logger.debug("Unknown ConVox event: %s", event)
 
    except WebSocketDisconnect:
        logger.info("Session %s — WebSocket disconnected by ConVox", stream_sid)
 
    except Exception:
        logger.exception(
            "Unhandled error in ConVox WebSocket handler for session %s", stream_sid
        )
 
    finally:
        # Always clean up, no matter how the loop exited
        if stream_sid:
            ACTIVE_SESSIONS.pop(stream_sid, None)
            SESSION_PENDING_CONFIRM.pop(stream_sid, None)
            clear_speaking_state(stream_sid)
            cleanup_session_locks(stream_sid)
            logger.info("Session %s — cleaned up", stream_sid)
