import React, { useEffect, useRef, useState, useCallback } from "react";

// ─── CONFIG ──────────────────────────────────────────────────────────────────
const WS_URL        = "ws://localhost:7435/api/v2/interview-webrtc";
const MOBILE_NUMBER = "8658925693";
const STREAM_SID    = () => `stream-${crypto.randomUUID()}`;
const CALL_SID      = () => `call-${crypto.randomUUID()}`;
const ACCOUNT_SID   = "test-account-001";
const SAMPLE_RATE   = 8000;
const VAD_CHUNK     = 256;

// How many raw PCM bytes to accumulate before scheduling a music playback node.
// 160 bytes = 10 ms  → too small, causes giz-giz gaps from decode overhead
// 3200 bytes = 200 ms → smooth buffer, latency still imperceptible for background music
const MUSIC_BUFFER_BYTES = 3200; // 200 ms worth of 8 kHz 16-bit mono PCM

// ─── HELPERS ─────────────────────────────────────────────────────────────────
const nowMs  = () => String(Date.now());
const nowIso = () => new Date().toISOString();

function pcmToBase64(float32Array) {
  const int16 = new Int16Array(float32Array.length);
  for (let i = 0; i < float32Array.length; i++) {
    const s = Math.max(-1, Math.min(1, float32Array[i]));
    int16[i] = s < 0 ? s * 0x8000 : s * 0x7fff;
  }
  const bytes = new Uint8Array(int16.buffer);
  let binary = "";
  for (let i = 0; i < bytes.length; i++) binary += String.fromCharCode(bytes[i]);
  return btoa(binary);
}

/**
 * Build a WAV file (44-byte header + PCM body) from raw signed 16-bit PCM bytes.
 * Required because decodeAudioData() needs a complete audio FILE, not raw PCM.
 */
function buildWavBuffer(pcmBytes, sampleRate = SAMPLE_RATE, channels = 1, bitsPerSample = 16) {
  const dataLen    = pcmBytes.byteLength;
  const blockAlign = channels * (bitsPerSample / 8);
  const byteRate   = sampleRate * blockAlign;
  const buffer     = new ArrayBuffer(44 + dataLen);
  const view       = new DataView(buffer);
  const writeStr   = (off, s) => { for (let i = 0; i < s.length; i++) view.setUint8(off + i, s.charCodeAt(i)); };

  writeStr(0,  "RIFF");
  view.setUint32(4,  36 + dataLen, true);
  writeStr(8,  "WAVE");
  writeStr(12, "fmt ");
  view.setUint32(16, 16, true);
  view.setUint16(20, 1,  true);
  view.setUint16(22, channels, true);
  view.setUint32(24, sampleRate, true);
  view.setUint32(28, byteRate, true);
  view.setUint16(32, blockAlign, true);
  view.setUint16(34, bitsPerSample, true);
  writeStr(36, "data");
  view.setUint32(40, dataLen, true);
  new Uint8Array(buffer, 44).set(new Uint8Array(pcmBytes));
  return buffer;
}

// Shared AudioContext — reused across all playbacks to avoid browser limits.
let _sharedAudioCtx = null;
function getAudioCtx() {
  if (!_sharedAudioCtx || _sharedAudioCtx.state === "closed") {
    _sharedAudioCtx = new (window.AudioContext || window.webkitAudioContext)({ sampleRate: SAMPLE_RATE });
  }
  if (_sharedAudioCtx.state === "suspended") _sharedAudioCtx.resume();
  return _sharedAudioCtx;
}

/**
 * Decode and play a base64 bot-audio payload.
 * Handles raw PCM (wraps in WAV header) and proper WAV files.
 * Returns a Promise that resolves when playback ends.
 */
async function playBase64Audio(base64) {
  const binary   = atob(base64);
  const rawBytes = new Uint8Array(binary.length);
  for (let i = 0; i < binary.length; i++) rawBytes[i] = binary.charCodeAt(i);

  const isWav = (
    rawBytes[0] === 0x52 && rawBytes[1] === 0x49 &&
    rawBytes[2] === 0x46 && rawBytes[3] === 0x46
  );

  const audioBuffer = isWav
    ? rawBytes.buffer
    : buildWavBuffer(rawBytes.buffer, SAMPLE_RATE, 1, 16);

  const ctx     = getAudioCtx();
  const decoded = await ctx.decodeAudioData(audioBuffer.slice(0));
  const src     = ctx.createBufferSource();
  src.buffer    = decoded;
  src.connect(ctx.destination);
  src.start();

  return new Promise((resolve) => { src.onended = resolve; });
}

// ─── MUSIC SCHEDULER ─────────────────────────────────────────────────────────
/**
 * Gapless PCM music streamer using Web Audio API scheduling.
 *
 * How it works:
 *   - Incoming 10 ms PCM chunks are accumulated into a pending byte array.
 *   - Once MUSIC_BUFFER_BYTES accumulate (200 ms), a Float32 AudioBuffer is
 *     created and an AudioBufferSourceNode is scheduled to start at
 *     `nextMusicStartTime` — the exact moment the previous chunk ends.
 *   - This "clock-scheduled" approach eliminates all gaps between chunks
 *     because each node starts exactly where the last one stopped.
 *   - When muted (bot speaking), incoming chunks are still accumulated but
 *     `nextMusicStartTime` is reset to "now" so music resumes cleanly.
 *
 * Usage:
 *   const scheduler = createMusicScheduler();
 *   scheduler.push(rawPcmBytes);   // call for every incoming music chunk
 *   scheduler.setMuted(true/false); // mute while bot is speaking
 *   scheduler.stop();               // on session end
 */
function createMusicScheduler() {
  let pendingBytes      = new Uint8Array(0);
  let nextStartTime     = 0;       // AudioContext.currentTime when next chunk should play
  let muted             = false;
  let stopped           = false;
  let gainNode          = null;    // shared gain node for smooth mute/unmute

  function getGain() {
    const ctx = getAudioCtx();
    if (!gainNode || gainNode.context !== ctx) {
      gainNode = ctx.createGain();
      gainNode.gain.value = 1.0;
      gainNode.connect(ctx.destination);
    }
    return gainNode;
  }

  function scheduleChunk(pcmBytes) {
    if (stopped) return;
    const ctx = getAudioCtx();

    // Convert Int16 PCM bytes → Float32 samples
    const int16    = new Int16Array(pcmBytes.buffer, pcmBytes.byteOffset, pcmBytes.byteLength / 2);
    const float32  = new Float32Array(int16.length);
    for (let i = 0; i < int16.length; i++) float32[i] = int16[i] / 32768.0;

    // Build an AudioBuffer
    const audioBuf = ctx.createBuffer(1, float32.length, SAMPLE_RATE);
    audioBuf.copyToChannel(float32, 0);

    const src = ctx.createBufferSource();
    src.buffer = audioBuf;
    src.connect(getGain());

    // Schedule at the next gapless position (or now if we're behind)
    const startAt = Math.max(nextStartTime, ctx.currentTime + 0.005);
    src.start(startAt);
    nextStartTime = startAt + audioBuf.duration;
  }

  return {
    push(rawPcmBytes /* Uint8Array */) {
      if (stopped) return;
      if (muted) {
        // While muted: discard chunks so we don't queue a backlog.
        // Reset nextStartTime so music resumes from "now" when unmuted.
        nextStartTime = 0;
        return;
      }

      // Append incoming bytes to pending buffer
      const merged = new Uint8Array(pendingBytes.length + rawPcmBytes.length);
      merged.set(pendingBytes);
      merged.set(rawPcmBytes, pendingBytes.length);
      pendingBytes = merged;

      // Schedule in MUSIC_BUFFER_BYTES chunks for gapless playback
      while (pendingBytes.length >= MUSIC_BUFFER_BYTES) {
        const chunk   = pendingBytes.slice(0, MUSIC_BUFFER_BYTES);
        pendingBytes  = pendingBytes.slice(MUSIC_BUFFER_BYTES);
        scheduleChunk(chunk);
      }
    },

    setMuted(val) {
      muted = val;
      if (val) {
        // Reset scheduling position so next unmute starts fresh from "now".
        nextStartTime = 0;
        pendingBytes  = new Uint8Array(0);
      }
    },

    stop() {
      stopped      = true;
      pendingBytes = new Uint8Array(0);
      nextStartTime = 0;
      if (gainNode) {
        try { gainNode.disconnect(); } catch (_) {}
        gainNode = null;
      }
    },
  };
}

// ─── STATUS ────────────────────────────────────────────────────────────────
const STATUS_LABEL = {
  idle:       "Idle",
  connecting: "Connecting…",
  connected:  "Ready — waiting for you",
  listening:  "Listening…",
  processing: "Bot thinking…",
  speaking:   "Bot speaking…",
  bargein:    "You interrupted — listening",
  error:      "Error",
  closed:     "Disconnected",
};
const STATUS_COLOR = {
  idle:       "#888780",
  connecting: "#EF9F27",
  connected:  "#1D9E75",
  listening:  "#378ADD",
  processing: "#7F77DD",
  speaking:   "#D85A30",
  bargein:    "#E2A020",
  error:      "#E24B4A",
  closed:     "#888780",
};

// ─── COMPONENT ─────────────────────────────────────────────────────────────
export default function VoiceRecorder() {
  const [status,        setStatus]        = useState("idle");
  const [transcript,    setTranscript]    = useState("");
  const [assistantText, setAssistantText] = useState("");
  const [eventLog,      setEventLog]      = useState([]);
  const [error,         setError]         = useState("");

  const wsRef            = useRef(null);
  const mediaStreamRef   = useRef(null);
  const audioCtxRef      = useRef(null);
  const processorRef     = useRef(null);
  const streamSidRef     = useRef(STREAM_SID());
  const callSidRef       = useRef(CALL_SID());
  const seqRef           = useRef(0);
  const chunkRef         = useRef(0);
  const isBotSpeakingRef    = useRef(false);
  const botPlayQueueRef     = useRef(Promise.resolve());
  const musicRef            = useRef(null);   // createMusicScheduler() instance
  const logRef              = useRef(null);
  const listeningTimerRef   = useRef(null);   // debounce: resets "listening" → "connected"

  const addLog = useCallback((dir, event, detail = "") => {
    setEventLog(prev => [
      ...prev.slice(-80),
      { dir, event, detail, time: new Date().toLocaleTimeString() },
    ]);
    setTimeout(() => { logRef.current?.scrollTo(0, logRef.current.scrollHeight); }, 50);
  }, []);

  // ── Send helpers ────────────────────────────────────────────────────────
  const wsSend = useCallback((obj) => {
    if (wsRef.current?.readyState === WebSocket.OPEN) wsRef.current.send(JSON.stringify(obj));
  }, []);

  const sendConnected = useCallback(() => {
    wsSend({ event: "connected" });
    addLog("out", "connected");
  }, [wsSend, addLog]);

  const sendStart = useCallback(() => {
    seqRef.current++;
    wsSend({
      event:           "start",
      sequence_number: seqRef.current,
      start: {
        stream_sid:  streamSidRef.current,
        call_sid:    callSidRef.current,
        account_sid: ACCOUNT_SID,
        from:        MOBILE_NUMBER,
        to:          "bot-endpoint",
        custom_parameters: {
          platform_agent_id: "",
          public_key:        "",
          call_id:           null,
          sample_rate:       SAMPLE_RATE,
          recording:         false,
          recording_both:    false,
        },
        media_format: { encoding: "audio/x-l16", sample_rate: SAMPLE_RATE },
      },
    });
    addLog("out", "start", `stream_sid=${streamSidRef.current}`);
  }, [wsSend, addLog]);

  const sendMediaChunk = useCallback((base64Payload) => {
    seqRef.current++;
    chunkRef.current++;
    wsSend({
      event:           "media",
      sequence_number: seqRef.current,
      stream_sid:      streamSidRef.current,
      media: { chunk: chunkRef.current, timestamp: nowMs(), payload: base64Payload },
    });
  }, [wsSend]);

  const sendMarkAfterBot = useCallback(() => {
    seqRef.current++;
    wsSend({
      event:           "mark",
      sequence_number: seqRef.current,
      stream_sid:      streamSidRef.current,
      mark: { name: `bot_audio_played_${chunkRef.current}` },
    });
    addLog("out", "mark", `bot_audio_played_${chunkRef.current}`);
  }, [wsSend, addLog]);

  const sendClear = useCallback(() => {
    wsSend({ event: "clear", stream_sid: streamSidRef.current });
    addLog("out", "clear");
  }, [wsSend, addLog]);

  const sendStop = useCallback((reason = "user_hangup") => {
    seqRef.current++;
    wsSend({
      event:           "stop",
      sequence_number: seqRef.current,
      stream_sid:      streamSidRef.current,
      stop: { call_sid: callSidRef.current, account_sid: ACCOUNT_SID, reason },
      timestamp: nowIso(),
    });
    addLog("out", "stop", reason);
  }, [wsSend, addLog]);

  // ── WebSocket message handler ────────────────────────────────────────────
  const handleIncoming = useCallback((raw) => {
    let data;
    try { data = JSON.parse(raw); } catch { return; }

    const ev    = data.event;
    const track = data.track || "bot";

    // Only log non-music-media events to keep the log readable
    if (!(ev === "media" && track === "music")) {
      addLog("in", ev || "unknown", JSON.stringify(data).slice(0, 120));
    }

    // ── processing — server locked the session, bot is thinking ────────
    // Set the speaking flag NOW (before media arrives) so the mic stops
    // sending audio immediately and closes the race window.
    if (ev === "processing") {
      isBotSpeakingRef.current = true;
      musicRef.current?.setMuted(true);
      setStatus("processing");
      return;
    }

    // ── media ──────────────────────────────────────────────────────────
    if (ev === "media") {
      const b64 = data.media?.payload;
      if (!b64) return;

      if (track === "music") {
        try {
          const binary   = atob(b64);
          const rawBytes = new Uint8Array(binary.length);
          for (let i = 0; i < binary.length; i++) rawBytes[i] = binary.charCodeAt(i);
          musicRef.current?.push(rawBytes);
        } catch (_) {}
        return;
      }

      // ── BOT SPEECH CHUNK ─────────────────────────────────────────────
      // isBotSpeakingRef is already true from the "processing" event above.
      botPlayQueueRef.current = botPlayQueueRef.current.then(async () => {
        isBotSpeakingRef.current = true;
        musicRef.current?.setMuted(true);
        setStatus("speaking");
        try {
          await playBase64Audio(b64);
        } catch (e) {
          console.error("Bot audio playback failed:", e);
          setError("Bot audio playback failed: " + e.message);
        }
        isBotSpeakingRef.current = false;
        musicRef.current?.setMuted(false);
        setStatus("connected");
        sendMarkAfterBot();
      });
      return;
    }

    if (ev === "stop") {
      cleanup();
      setStatus("closed");
      return;
    }

    // ── clear — server detected barge-in or explicit interrupt ─────────
    if (ev === "clear") {
      botPlayQueueRef.current  = Promise.resolve();
      isBotSpeakingRef.current = false;
      musicRef.current?.setMuted(false);
      setStatus("bargein");
      // Brief visual flash then back to ready
      setTimeout(() => setStatus(s => s === "bargein" ? "connected" : s), 1200);
      return;
    }
  }, [addLog, sendMarkAfterBot]);

  // ── Microphone capture ─────────────────────────────────────────────────
  const startMicCapture = useCallback(() => {
    if (!mediaStreamRef.current) return;
    const ctx = new AudioContext({ sampleRate: SAMPLE_RATE });
    audioCtxRef.current = ctx;
    const source    = ctx.createMediaStreamSource(mediaStreamRef.current);
    const processor = ctx.createScriptProcessor(VAD_CHUNK, 1, 1);
    processorRef.current = processor;
    processor.onaudioprocess = (e) => {
      if (wsRef.current?.readyState !== WebSocket.OPEN) return;

      const samples = e.inputBuffer.getChannelData(0);

      // Compute RMS so we know if the user is actually making sound.
      let sum = 0;
      for (let i = 0; i < samples.length; i++) sum += samples[i] * samples[i];
      const rms = Math.sqrt(sum / samples.length);

      if (isBotSpeakingRef.current) {
        // Duplex / barge-in path: forward audio to the server only when the
        // user is clearly speaking (above silence floor).  The server-side
        // Silero VAD will fire speech_started and send us a "clear" event,
        // stopping bot playback and switching back to listening.
        if (rms > 0.02) sendMediaChunk(pcmToBase64(samples));
        return;
      }

      // Normal listening path: send every chunk; light up "Listening" while
      // the user's voice is audible, then auto-reset after 1.5 s of silence.
      if (rms > 0.01) {
        setStatus("listening");
        clearTimeout(listeningTimerRef.current);
        listeningTimerRef.current = setTimeout(
          () => setStatus(s => s === "listening" ? "connected" : s),
          1500,
        );
      }
      sendMediaChunk(pcmToBase64(samples));
    };
    source.connect(processor);
    processor.connect(ctx.destination);
  }, [sendMediaChunk]);

  // ── Cleanup ─────────────────────────────────────────────────────────────
  const cleanup = useCallback(() => {
    clearTimeout(listeningTimerRef.current);
    musicRef.current?.stop();
    musicRef.current = null;
    try { processorRef.current?.disconnect(); }  catch (_) {}
    try { audioCtxRef.current?.close(); }        catch (_) {}
    try { mediaStreamRef.current?.getTracks().forEach(t => t.stop()); } catch (_) {}
    try { wsRef.current?.close(); }              catch (_) {}
    processorRef.current     = null;
    audioCtxRef.current      = null;
    mediaStreamRef.current   = null;
    wsRef.current            = null;
    isBotSpeakingRef.current = false;
    seqRef.current           = 0;
    chunkRef.current         = 0;
    botPlayQueueRef.current  = Promise.resolve();
  }, []);

  useEffect(() => () => cleanup(), [cleanup]);

  // ── Connect ─────────────────────────────────────────────────────────────
  const startSession = async () => {
    setError("");
    setTranscript("");
    setAssistantText("");
    setEventLog([]);

    streamSidRef.current    = STREAM_SID();
    callSidRef.current      = CALL_SID();
    seqRef.current          = 0;
    chunkRef.current        = 0;
    botPlayQueueRef.current = Promise.resolve();

    try {
      setStatus("connecting");

      const stream = await navigator.mediaDevices.getUserMedia({
        audio: {
          sampleRate: SAMPLE_RATE, channelCount: 1,
          echoCancellation: true, noiseSuppression: true,
        },
      });
      mediaStreamRef.current = stream;

      // Create AudioContext on user gesture (required by browsers for autoplay).
      // Also initialises the music scheduler so it's ready when chunks arrive.
      getAudioCtx();
      musicRef.current = createMusicScheduler();

      const ws = new WebSocket(WS_URL);
      wsRef.current = ws;

      ws.onopen = () => {
        addLog("sys", "ws_open", WS_URL);
        sendConnected();
        sendStart();
        startMicCapture();
        setStatus("connected");
      };

      ws.onmessage = (e) => handleIncoming(e.data);

      ws.onerror = () => {
        setError("WebSocket connection failed — is the server running?");
        setStatus("error");
        cleanup();
      };

      ws.onclose = (e) => {
        addLog("sys", "ws_close", `code=${e.code}`);
        setStatus("closed");
        cleanup();
      };

    } catch (err) {
      setError(err?.message || String(err));
      setStatus("error");
      cleanup();
    }
  };

  const stopSession = () => {
    sendStop("user_hangup");
    cleanup();
    setStatus("idle");
  };

  // ─── RENDER ────────────────────────────────────────────────────────────
  const dot       = STATUS_COLOR[status] || "#888";
  const isRunning = !["idle", "error", "closed"].includes(status);

  return (
    <div style={styles.root}>
      <div style={styles.card}>

        <div style={styles.header}>
          <div style={styles.headerLeft}>
            <span style={styles.brand}>ConVox</span>
            <span style={styles.brandSub}>WebSocket Tester</span>
          </div>
          <div style={styles.statusPill}>
            <span style={{ ...styles.statusDot, background: dot }} />
            <span style={styles.statusTxt}>{STATUS_LABEL[status] || status}</span>
          </div>
        </div>

        <div style={styles.configStrip}>
          <span style={styles.configItem}><span style={styles.configKey}>WS</span>{WS_URL}</span>
          <span style={styles.configItem}><span style={styles.configKey}>From</span>{MOBILE_NUMBER}</span>
          <span style={styles.configItem}><span style={styles.configKey}>Rate</span>{SAMPLE_RATE} Hz</span>
        </div>

        <div style={styles.idStrip}>
          <span style={styles.idItem}><span style={styles.configKey}>Stream</span>{streamSidRef.current?.slice(0, 18)}…</span>
          <span style={styles.idItem}><span style={styles.configKey}>Call</span>{callSidRef.current?.slice(0, 18)}…</span>
        </div>

        <div style={styles.controls}>
          <button style={{ ...styles.btn, ...styles.btnGreen }} onClick={startSession} disabled={isRunning}>
            ▶ Start
          </button>
          <button style={{ ...styles.btn, ...styles.btnRed }} onClick={stopSession} disabled={!isRunning}>
            ■ Stop
          </button>
          <button
            style={{
              ...styles.btn,
              background: status === "speaking" || status === "processing" ? "#b45309" : "#1e2535",
              color: status === "speaking" || status === "processing" ? "#fff" : "#85B7EB",
              border: "1px solid #2a3248",
              opacity: (isRunning && (status === "speaking" || status === "processing")) ? 1 : 0.4,
            }}
            onClick={() => {
              // Interrupt the bot: stop local playback and tell the server.
              botPlayQueueRef.current  = Promise.resolve();
              isBotSpeakingRef.current = false;
              musicRef.current?.setMuted(false);
              sendClear();
              setStatus("connected");
            }}
            disabled={!isRunning || (status !== "speaking" && status !== "processing")}
          >
            ⏹ Interrupt
          </button>
        </div>

        {error && (
          <div style={styles.errorBox}>
            <strong>Error:</strong> {error}
          </div>
        )}

        {(transcript || assistantText) && (
          <div style={styles.responseBox}>
            {transcript && (
              <div style={styles.responseRow}>
                <span style={styles.responseLabel}>You said</span>
                <span style={styles.responseText}>{transcript}</span>
              </div>
            )}
            {assistantText && (
              <div style={styles.responseRow}>
                <span style={{ ...styles.responseLabel, color: "#1D9E75" }}>Bot</span>
                <span style={styles.responseText}>{assistantText}</span>
              </div>
            )}
          </div>
        )}

        <div style={styles.logHeader}>
          <span>Event log</span>
          <span style={styles.logCount}>{eventLog.length} events</span>
        </div>
        <div style={styles.log} ref={logRef}>
          {eventLog.length === 0 && (
            <span style={styles.logEmpty}>No events yet — start a session</span>
          )}
          {eventLog.map((e, i) => (
            <div key={i} style={styles.logRow}>
              <span style={styles.logTime}>{e.time}</span>
              <span style={{
                ...styles.logTag,
                background: e.dir === "in"  ? "rgba(55,138,221,.18)"  :
                            e.dir === "out" ? "rgba(29,158,117,.18)"   :
                                              "rgba(136,135,128,.15)",
                color:      e.dir === "in"  ? "#85B7EB" :
                            e.dir === "out" ? "#5DCAA5"  : "#B4B2A9",
              }}>
                {e.dir === "in" ? "← IN" : e.dir === "out" ? "→ OUT" : "SYS"}
              </span>
              <span style={styles.logEvent}>{e.event}</span>
              {e.detail && <span style={styles.logDetail}>{e.detail}</span>}
            </div>
          ))}
        </div>

        <div style={styles.footer}>
          Duplex: mic active during bot speech for barge-in · 1 s VAD silence threshold
        </div>
      </div>
    </div>
  );
}

// ─── STYLES ────────────────────────────────────────────────────────────────
const styles = {
  root: {
    minHeight: "100vh", background: "#0d1117", display: "flex",
    alignItems: "center", justifyContent: "center",
    fontFamily: "'IBM Plex Mono', 'Fira Code', monospace", padding: "24px 16px",
  },
  card: {
    width: "100%", maxWidth: 720, background: "#161b27",
    border: "1px solid #2a3248", borderRadius: 14, overflow: "hidden",
  },
  header: {
    display: "flex", alignItems: "center", justifyContent: "space-between",
    padding: "16px 20px", borderBottom: "1px solid #2a3248", background: "#1a2035",
  },
  headerLeft: { display: "flex", alignItems: "baseline", gap: 10 },
  brand:      { fontSize: 18, fontWeight: 700, color: "#4f8ef7", letterSpacing: 1 },
  brandSub:   { fontSize: 12, color: "#64748b", letterSpacing: 0.5 },
  statusPill: {
    display: "flex", alignItems: "center", gap: 7, background: "#0d1117",
    borderRadius: 20, padding: "5px 12px", border: "1px solid #2a3248",
  },
  statusDot: { width: 8, height: 8, borderRadius: "50%", flexShrink: 0 },
  statusTxt: { fontSize: 12, color: "#c8d3e0" },
  configStrip: { display: "flex", flexWrap: "wrap", gap: 0, borderBottom: "1px solid #2a3248" },
  configItem: {
    flex: "1 1 auto", padding: "6px 14px", fontSize: 11, color: "#64748b",
    borderRight: "1px solid #2a3248", overflow: "hidden",
    textOverflow: "ellipsis", whiteSpace: "nowrap",
  },
  configKey: {
    display: "inline-block", marginRight: 6, color: "#4f8ef7",
    fontWeight: 700, fontSize: 10, letterSpacing: 0.8,
  },
  idStrip: {
    display: "flex", flexWrap: "wrap", borderBottom: "1px solid #2a3248", background: "#11151f",
  },
  idItem: {
    flex: "1 1 auto", padding: "5px 14px", fontSize: 10, color: "#4a5568",
    borderRight: "1px solid #1e2535", overflow: "hidden",
    textOverflow: "ellipsis", whiteSpace: "nowrap",
  },
  controls: { display: "flex", gap: 10, padding: "14px 20px", borderBottom: "1px solid #2a3248" },
  btn: {
    flex: 1, padding: "9px 0", borderRadius: 7, border: "none", cursor: "pointer",
    fontSize: 12, fontWeight: 700, fontFamily: "inherit", letterSpacing: 0.5,
    transition: "opacity .15s, transform .1s",
  },
  btnGreen: { background: "#1D9E75", color: "#fff" },
  btnRed:   { background: "#b91c1c", color: "#fff" },
  btnGray:  { background: "#1e2535", color: "#85B7EB", border: "1px solid #2a3248" },
  errorBox: {
    margin: "0 20px 14px", padding: "10px 14px",
    background: "rgba(226,75,74,.1)", border: "1px solid rgba(226,75,74,.3)",
    borderRadius: 8, fontSize: 12, color: "#fca5a5",
  },
  responseBox: {
    margin: "0 20px 14px", background: "#11151f",
    border: "1px solid #2a3248", borderRadius: 8, overflow: "hidden",
  },
  responseRow: {
    display: "flex", alignItems: "flex-start", gap: 10, padding: "8px 12px",
    borderBottom: "1px solid #1e2535",
  },
  responseLabel: { fontSize: 10, fontWeight: 700, color: "#64748b", minWidth: 48, paddingTop: 1 },
  responseText:  { fontSize: 13, color: "#c8d3e0", lineHeight: 1.6 },
  logHeader: {
    display: "flex", justifyContent: "space-between", alignItems: "center",
    padding: "8px 20px 6px", fontSize: 11, fontWeight: 700, color: "#4a5568",
    letterSpacing: 0.8, borderBottom: "1px solid #2a3248", textTransform: "uppercase",
  },
  logCount: { fontSize: 10, color: "#2a3248", fontWeight: 400 },
  log: {
    height: 260, overflowY: "auto", padding: "8px 12px",
    display: "flex", flexDirection: "column", gap: 3, scrollBehavior: "smooth",
  },
  logEmpty: { fontSize: 11, color: "#2a3248", fontStyle: "italic", padding: "8px 4px" },
  logRow:   { display: "flex", alignItems: "baseline", gap: 8, fontSize: 11 },
  logTime:  { color: "#2a3248", minWidth: 60, flexShrink: 0 },
  logTag: {
    fontSize: 9, fontWeight: 700, padding: "1px 6px", borderRadius: 3,
    letterSpacing: 0.6, flexShrink: 0,
  },
  logEvent:  { color: "#c8d3e0", fontWeight: 600, flexShrink: 0 },
  logDetail: { color: "#4a5568", fontSize: 10, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" },
  footer: {
    padding: "8px 20px", fontSize: 10, color: "#2a3248",
    borderTop: "1px solid #1e2535", textAlign: "center", letterSpacing: 0.4,
  },
};
