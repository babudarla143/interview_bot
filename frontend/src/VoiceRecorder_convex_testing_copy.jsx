import React, { useEffect, useRef, useState, useCallback } from "react";

// ─── CONFIG ──────────────────────────────────────────────────────────────────
const WS_URL = "wss://dannielle-zonal-defiantly.ngrok-free.dev/niruthi/ai-booking";  // ConVox WebSocket endpoint

// ngrok http --url=dannielle-zonal-defiantly.ngrok-free.dev 80
const MOBILE_NUMBER = "7008279837";
const STREAM_SID   = () => `stream-${crypto.randomUUID()}`;
const CALL_SID     = () => `call-${crypto.randomUUID()}`;
const ACCOUNT_SID  = "test-account-001";
const SAMPLE_RATE  = 8000;   // Must match ConVox default (8 kHz)
const VAD_CHUNK    = 256;    // 256 samples @ 8 kHz = 32 ms chunks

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
  let binary  = "";
  for (let i = 0; i < bytes.length; i++) binary += String.fromCharCode(bytes[i]);
  return btoa(binary);
}

async function playBase64Audio(base64) {
  const binary = atob(base64);
  const bytes  = new Uint8Array(binary.length);
  for (let i = 0; i < binary.length; i++) bytes[i] = binary.charCodeAt(i);
  const ctx    = new (window.AudioContext || window.webkitAudioContext)();
  const buffer = await ctx.decodeAudioData(bytes.buffer);
  const src    = ctx.createBufferSource();
  src.buffer   = buffer;
  src.connect(ctx.destination);
  src.start();
  return new Promise((resolve) => { src.onended = () => { ctx.close(); resolve(); }; });
}

// ─── STATUS LABELS ────────────────────────────────────────────────────────────
const STATUS_LABEL = {
  idle:       "Idle",
  connecting: "Connecting…",
  connected:  "Connected — listening",
  listening:  "Listening…",
  processing: "Processing…",
  speaking:   "Bot speaking…",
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
  error:      "#E24B4A",
  closed:     "#888780",
};

// ─── COMPONENT ────────────────────────────────────────────────────────────────
export default function VoiceRecorder() {
  const [status,        setStatus]        = useState("idle");
  const [transcript,    setTranscript]    = useState("");
  const [assistantText, setAssistantText] = useState("");
  const [eventLog,      setEventLog]      = useState([]);
  const [error,         setError]         = useState("");

  const wsRef          = useRef(null);
  const mediaStreamRef = useRef(null);
  const audioCtxRef    = useRef(null);
  const processorRef   = useRef(null);
  const streamSidRef   = useRef(STREAM_SID());
  const callSidRef     = useRef(CALL_SID());
  const seqRef         = useRef(0);
  const chunkRef       = useRef(0);
  const isSpeakingRef  = useRef(false);   // bot is playing audio — ignore mic
  const logRef         = useRef(null);

  const addLog = useCallback((dir, event, detail = "") => {
    setEventLog(prev => [
      ...prev.slice(-80),   // keep last 80 entries
      { dir, event, detail, time: new Date().toLocaleTimeString() }
    ]);
    setTimeout(() => { logRef.current?.scrollTo(0, logRef.current.scrollHeight); }, 50);
  }, []);

  // ── Send helpers ────────────────────────────────────────────────────────────
  const wsSend = useCallback((obj) => {
    if (wsRef.current?.readyState === WebSocket.OPEN) {
      wsRef.current.send(JSON.stringify(obj));
    }
  }, []);

  const sendConnected = useCallback(() => {
    const msg = { event: "connected" };
    wsSend(msg);
    addLog("out", "connected");
  }, [wsSend, addLog]);

  const sendStart = useCallback(() => {
    seqRef.current++;
    const msg = {
      event:           "start",
      sequence_number: seqRef.current,
      start: {
        stream_sid:   streamSidRef.current,
        call_sid:     callSidRef.current,
        account_sid:  ACCOUNT_SID,
        from:         MOBILE_NUMBER,
        to:           "bot-endpoint",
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
    };
    
    wsSend(msg);
    addLog("out", "start", `stream_sid=${streamSidRef.current}`);
  }, [wsSend, addLog]);

  const sendMediaChunk = useCallback((base64Payload) => {
    seqRef.current++;
    chunkRef.current++;
    wsSend({
      event:           "media",
      sequence_number: seqRef.current,
      stream_sid:      streamSidRef.current,
      media: {
        chunk:     chunkRef.current,
        timestamp: nowMs(),
        payload:   base64Payload,
      },
    });
  }, [wsSend]);

  const sendMark = useCallback(() => {
    seqRef.current++;
    wsSend({
      event:           "mark",
      sequence_number: seqRef.current,
      stream_sid:      streamSidRef.current,
      mark: { name: `audio_played_${chunkRef.current}` },
    });
    addLog("out", "mark", `audio_played_${chunkRef.current}`);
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
      stop: {
        call_sid:    callSidRef.current,
        account_sid: ACCOUNT_SID,
        reason,
      },
      timestamp: nowIso(),
    });
    addLog("out", "stop", reason);
  }, [wsSend, addLog]);

  // ── WebSocket message handler ────────────────────────────────────────────────
  const handleIncoming = useCallback(async (raw) => {
    let data;
    try { data = JSON.parse(raw); } catch { return; }

    const ev = data.event;
    addLog("in", ev || "unknown", JSON.stringify(data).slice(0, 120));

    // Bot sends "media" → play audio back to user
    if (ev === "media") {
      const b64 = data.media?.payload;
      if (!b64) return;
      isSpeakingRef.current = true;
      setStatus("speaking");
      try {
        await playBase64Audio(b64);
      } catch (e) {
        setError("Audio playback failed: " + e.message);
      }
      isSpeakingRef.current = false;
      setStatus("connected");
      // Tell server audio finished playing
      sendMark();
      return;
    }

    // Bot sends "stop" → server wants to end call
    if (ev === "stop") {
      addLog("in", "stop", data.stop?.reason || "");
      cleanup();
      setStatus("closed");
      return;
    }

    // Bot sends "clear" → server interrupted its own audio (barge-in)
    if (ev === "clear") {
      isSpeakingRef.current = false;
      setStatus("connected");
      return;
    }
  }, [addLog, sendMark]);

  // ── Microphone capture → send media chunks ──────────────────────────────────
  const startMicCapture = useCallback(() => {
    if (!mediaStreamRef.current) return;

    const ctx = new AudioContext({ sampleRate: SAMPLE_RATE });
    audioCtxRef.current = ctx;

    const source    = ctx.createMediaStreamSource(mediaStreamRef.current);
    const processor = ctx.createScriptProcessor(VAD_CHUNK, 1, 1);
    processorRef.current = processor;

    processor.onaudioprocess = (e) => {
      // Skip while bot is speaking (prevents echo)
      if (isSpeakingRef.current) return;
      if (wsRef.current?.readyState !== WebSocket.OPEN) return;

      const float32 = e.inputBuffer.getChannelData(0);
      const b64     = pcmToBase64(float32);
      sendMediaChunk(b64);
    };

    source.connect(processor);
    processor.connect(ctx.destination);
  }, [sendMediaChunk]);

  // ── Cleanup ─────────────────────────────────────────────────────────────────
  const cleanup = useCallback(() => {
    try { processorRef.current?.disconnect(); }  catch (_) {}
    try { audioCtxRef.current?.close(); }        catch (_) {}
    try { mediaStreamRef.current?.getTracks().forEach(t => t.stop()); } catch (_) {}
    try { wsRef.current?.close(); }              catch (_) {}

    processorRef.current  = null;
    audioCtxRef.current   = null;
    mediaStreamRef.current = null;
    wsRef.current          = null;
    isSpeakingRef.current  = false;
    seqRef.current         = 0;
    chunkRef.current       = 0;
  }, []);

  useEffect(() => () => cleanup(), [cleanup]);

  // ── Connect ─────────────────────────────────────────────────────────────────
  const startSession = async () => {
    setError("");
    setTranscript("");
    setAssistantText("");
    setEventLog([]);

    // Fresh IDs for each session
    streamSidRef.current = STREAM_SID();
    callSidRef.current   = CALL_SID();
    seqRef.current       = 0;
    chunkRef.current     = 0;

    try {
      setStatus("connecting");

      // 1. Microphone
      const stream = await navigator.mediaDevices.getUserMedia({
        audio: { sampleRate: SAMPLE_RATE, channelCount: 1, echoCancellation: true, noiseSuppression: true },
      });
      mediaStreamRef.current = stream;

      // 2. WebSocket
      const ws = new WebSocket(WS_URL);
      wsRef.current = ws;

      ws.onopen = () => {
        addLog("sys", "ws_open", WS_URL);
        // Step 1: send connected handshake
        sendConnected();
        // Step 2: send start event with call metadata
        sendStart();
        // Step 3: begin streaming mic audio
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
        if (status !== "closed") setStatus("closed");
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

  // ─── RENDER ──────────────────────────────────────────────────────────────────
  const dot = STATUS_COLOR[status] || "#888";
  const isRunning = !["idle", "error", "closed"].includes(status);

  return (
    <div style={styles.root}>
      <div style={styles.card}>

        {/* Header */}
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

        {/* Config strip */}
        <div style={styles.configStrip}>
          <span style={styles.configItem}><span style={styles.configKey}>WS</span>{WS_URL}</span>
          <span style={styles.configItem}><span style={styles.configKey}>From</span>{MOBILE_NUMBER}</span>
          <span style={styles.configItem}><span style={styles.configKey}>Rate</span>{SAMPLE_RATE} Hz</span>
        </div>

        {/* IDs */}
        <div style={styles.idStrip}>
          <span style={styles.idItem}><span style={styles.configKey}>Stream</span>{streamSidRef.current?.slice(0,18)}…</span>
          <span style={styles.idItem}><span style={styles.configKey}>Call</span>{callSidRef.current?.slice(0,18)}…</span>
        </div>

        {/* Controls */}
        <div style={styles.controls}>
          <button style={{ ...styles.btn, ...styles.btnGreen }} onClick={startSession} disabled={isRunning}>
            ▶ Start Session
          </button>
          <button style={{ ...styles.btn, ...styles.btnRed }} onClick={stopSession} disabled={!isRunning}>
            ■ Stop
          </button>
          <button style={{ ...styles.btn, ...styles.btnGray }} onClick={sendClear} disabled={!isRunning}>
            ✕ Send Clear
          </button>
        </div>

        {error && (
          <div style={styles.errorBox}>
            <strong>Error:</strong> {error}
          </div>
        )}

        {/* Transcript + assistant text */}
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

        {/* Event log */}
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
                background: e.dir === "in" ? "rgba(55,138,221,.18)" : e.dir === "out" ? "rgba(29,158,117,.18)" : "rgba(136,135,128,.15)",
                color:      e.dir === "in" ? "#85B7EB"              : e.dir === "out" ? "#5DCAA5"              : "#B4B2A9",
              }}>
                {e.dir === "in" ? "← IN" : e.dir === "out" ? "→ OUT" : "SYS"}
              </span>
              <span style={styles.logEvent}>{e.event}</span>
              {e.detail && <span style={styles.logDetail}>{e.detail}</span>}
            </div>
          ))}
        </div>

        {/* Footer hint */}
        <div style={styles.footer}>
          Speak after connecting — audio streams automatically as ConVox media events
        </div>
      </div>
    </div>
  );
}

// ─── STYLES ───────────────────────────────────────────────────────────────────
const styles = {
  root: {
    minHeight: "100vh",
    background: "#0d1117",
    display: "flex",
    alignItems: "center",
    justifyContent: "center",
    fontFamily: "'IBM Plex Mono', 'Fira Code', monospace",
    padding: "24px 16px",
  },
  card: {
    width: "100%",
    maxWidth: 720,
    background: "#161b27",
    border: "1px solid #2a3248",
    borderRadius: 14,
    overflow: "hidden",
  },
  header: {
    display: "flex",
    alignItems: "center",
    justifyContent: "space-between",
    padding: "16px 20px",
    borderBottom: "1px solid #2a3248",
    background: "#1a2035",
  },
  headerLeft: { display: "flex", alignItems: "baseline", gap: 10 },
  brand:    { fontSize: 18, fontWeight: 700, color: "#4f8ef7", letterSpacing: 1 },
  brandSub: { fontSize: 12, color: "#64748b", letterSpacing: 0.5 },
  statusPill: {
    display: "flex", alignItems: "center", gap: 7,
    background: "#0d1117", borderRadius: 20,
    padding: "5px 12px", border: "1px solid #2a3248",
  },
  statusDot: { width: 8, height: 8, borderRadius: "50%", flexShrink: 0 },
  statusTxt: { fontSize: 12, color: "#c8d3e0" },

  configStrip: {
    display: "flex", flexWrap: "wrap", gap: 0,
    borderBottom: "1px solid #2a3248",
  },
  configItem: {
    flex: "1 1 auto",
    padding: "6px 14px",
    fontSize: 11,
    color: "#64748b",
    borderRight: "1px solid #2a3248",
    overflow: "hidden",
    textOverflow: "ellipsis",
    whiteSpace: "nowrap",
  },
  configKey: {
    display: "inline-block",
    marginRight: 6,
    color: "#4f8ef7",
    fontWeight: 700,
    fontSize: 10,
    letterSpacing: 0.8,
  },
  idStrip: {
    display: "flex", flexWrap: "wrap",
    borderBottom: "1px solid #2a3248",
    background: "#11151f",
  },
  idItem: {
    flex: "1 1 auto",
    padding: "5px 14px",
    fontSize: 10,
    color: "#4a5568",
    borderRight: "1px solid #1e2535",
    overflow: "hidden",
    textOverflow: "ellipsis",
    whiteSpace: "nowrap",
  },

  controls: {
    display: "flex", gap: 10, padding: "14px 20px",
    borderBottom: "1px solid #2a3248",
  },
  btn: {
    flex: 1, padding: "9px 0", borderRadius: 7, border: "none",
    cursor: "pointer", fontSize: 12, fontWeight: 700,
    fontFamily: "inherit", letterSpacing: 0.5,
    transition: "opacity .15s, transform .1s",
  },
  btnGreen: { background: "#1D9E75", color: "#fff" },
  btnRed:   { background: "#b91c1c", color: "#fff" },
  btnGray:  { background: "#1e2535", color: "#85B7EB", border: "1px solid #2a3248" },

  errorBox: {
    margin: "0 20px 14px",
    padding: "10px 14px",
    background: "rgba(226,75,74,.1)",
    border: "1px solid rgba(226,75,74,.3)",
    borderRadius: 8,
    fontSize: 12,
    color: "#fca5a5",
  },

  responseBox: {
    margin: "0 20px 14px",
    background: "#11151f",
    border: "1px solid #2a3248",
    borderRadius: 8,
    overflow: "hidden",
  },
  responseRow: {
    display: "flex", alignItems: "flex-start", gap: 10,
    padding: "8px 12px",
    borderBottom: "1px solid #1e2535",
  },
  responseLabel: { fontSize: 10, fontWeight: 700, color: "#64748b", minWidth: 48, paddingTop: 1 },
  responseText:  { fontSize: 13, color: "#c8d3e0", lineHeight: 1.6 },

  logHeader: {
    display: "flex", justifyContent: "space-between", alignItems: "center",
    padding: "8px 20px 6px",
    fontSize: 11, fontWeight: 700, color: "#4a5568", letterSpacing: 0.8,
    borderBottom: "1px solid #2a3248",
    textTransform: "uppercase",
  },
  logCount: { fontSize: 10, color: "#2a3248", fontWeight: 400 },
  log: {
    height: 260,
    overflowY: "auto",
    padding: "8px 12px",
    display: "flex",
    flexDirection: "column",
    gap: 3,
    scrollBehavior: "smooth",
  },
  logEmpty: { fontSize: 11, color: "#2a3248", fontStyle: "italic", padding: "8px 4px" },
  logRow: { display: "flex", alignItems: "baseline", gap: 8, fontSize: 11 },
  logTime:   { color: "#2a3248", minWidth: 60, flexShrink: 0 },
  logTag: {
    fontSize: 9, fontWeight: 700, padding: "1px 6px", borderRadius: 3,
    letterSpacing: 0.6, flexShrink: 0,
  },
  logEvent:  { color: "#c8d3e0", fontWeight: 600, flexShrink: 0 },
  logDetail: { color: "#4a5568", fontSize: 10, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" },

  footer: {
    padding: "8px 20px",
    fontSize: 10,
    color: "#2a3248",
    borderTop: "1px solid #1e2535",
    textAlign: "center",
    letterSpacing: 0.4,
  },
};
