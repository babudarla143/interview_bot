import React, { useCallback, useEffect, useRef, useState } from "react";

const API_BASE = import.meta.env.VITE_API_BASE || "http://localhost:7435";
const UPLOAD_URL = `${API_BASE}/upload-resume`;
const WS_URL =
  import.meta.env.VITE_WS_URL ||
  API_BASE.replace(/^http/, "ws") + "/api/v2/interview-webrtc";
const ACCOUNT_SID = "test-account-001";
const MOBILE_NUMBER = "7008279837";
const SAMPLE_RATE = 8000;
const VAD_CHUNK = 256;

function nowMs() {
  return String(Date.now());
}

function nowIso() {
  return new Date().toISOString();
}

function createRandomId(prefix) {
  return `${prefix}-${crypto.randomUUID()}`;
}

function pcmToBase64(float32Array) {
  const int16 = new Int16Array(float32Array.length);
  for (let i = 0; i < float32Array.length; i++) {
    const s = Math.max(-1, Math.min(1, float32Array[i]));
    int16[i] = s < 0 ? s * 0x8000 : s * 0x7fff;
  }

  let binary = "";
  const bytes = new Uint8Array(int16.buffer);
  for (let i = 0; i < bytes.length; i++) {
    binary += String.fromCharCode(bytes[i]);
  }
  return btoa(binary);
}

async function playBase64Audio(base64) {
  const binary = atob(base64);
  const bytes = new Uint8Array(binary.length);
  for (let i = 0; i < binary.length; i++) {
    bytes[i] = binary.charCodeAt(i);
  }
  const int16 = new Int16Array(bytes.buffer);
  const float32 = new Float32Array(int16.length);
  for (let i = 0; i < int16.length; i++) {
    float32[i] = int16[i] / 32768;
  }

  const ctx = new (window.AudioContext || window.webkitAudioContext)();
  const buffer = ctx.createBuffer(1, float32.length, SAMPLE_RATE);
  buffer.copyToChannel(float32, 0);
  const source = ctx.createBufferSource();
  source.buffer = buffer;
  source.connect(ctx.destination);
  source.start();

  return new Promise((resolve) => {
    source.onended = () => {
      ctx.close();
      resolve();
    };
  });
}

function ResumeVoiceLanding() {
  const [resumeFile, setResumeFile] = useState(null);
  const [resumeName, setResumeName] = useState("");
  const [resumeUploaded, setResumeUploaded] = useState(false);
  const [parsedResume, setParsedResume] = useState(null);
  const [isReady, setIsReady] = useState(false);
  const [status, setStatus] = useState("idle");
  const [error, setError] = useState("");
  const [logs, setLogs] = useState([]);

  const wsRef = useRef(null);
  const mediaStreamRef = useRef(null);
  const audioCtxRef = useRef(null);
  const processorRef = useRef(null);
  const seqRef = useRef(0);
  const chunkRef = useRef(0);
  const streamSidRef = useRef(createRandomId("stream"));
  const callSidRef = useRef(createRandomId("call"));
  const isSpeakingRef = useRef(false);
  const logRef = useRef(null);

  const cleanup = useCallback(() => {
    try {
      processorRef.current?.disconnect();
    } catch (_) {}
    try {
      audioCtxRef.current?.close();
    } catch (_) {}
    try {
      mediaStreamRef.current?.getTracks().forEach((track) => track.stop());
    } catch (_) {}
    try {
      wsRef.current?.close();
    } catch (_) {}

    processorRef.current = null;
    audioCtxRef.current = null;
    mediaStreamRef.current = null;
    wsRef.current = null;
    isSpeakingRef.current = false;
    seqRef.current = 0;
    chunkRef.current = 0;
  }, []);

  useEffect(() => {
    setIsReady(resumeUploaded);
  }, [resumeUploaded]);

  useEffect(() => {
    return () => {
      cleanup();
    };
  }, [cleanup]);

  const addLog = (direction, event, detail = "") => {
    setLogs((current) => [
      { time: new Date().toLocaleTimeString(), direction, event, detail },
      ...current.slice(0, 40),
    ]);
  };

  const uploadResume = async (file) => {
    const formData = new FormData();
    formData.append("file", file);

    const response = await fetch(UPLOAD_URL, {
      method: "POST",
      body: formData,
    });

    if (!response.ok) {
      const errorBody = await response.text();
      throw new Error(errorBody || "Upload failed");
    }

    const result = await response.json();
    if (!result.success) {
      throw new Error(result.detail || "Resume parsing failed");
    }

    return result;
  };

  const handleFileChange = async (event) => {
    const file = event.target.files?.[0] ?? null;
    if (!file) {
      setResumeFile(null);
      setResumeName("");
      setResumeUploaded(false);
      setStatus("idle");
      return;
    }

    setResumeFile(file);
    setResumeName(file.name);
    setStatus("uploading_resume");
    setError("");
    setResumeUploaded(false);
    setParsedResume(null);
    addLog("ui", "resume_selected", file.name);

    try {
      const result = await uploadResume(file);
      setParsedResume(result.data);
      setResumeUploaded(true);
      setStatus("resume_uploaded");
      addLog("ui", "resume_uploaded", file.name);
    } catch (err) {
      setResumeUploaded(false);
      setParsedResume(null);
      setStatus("upload_error");
      setError(err.message || "Failed to upload resume");
      addLog("ui", "upload_error", err.message ?? "Upload failed");
    }
  };

  const sendJson = useCallback((payload) => {
    if (wsRef.current?.readyState === WebSocket.OPEN) {
      wsRef.current.send(JSON.stringify(payload));
      addLog("out", payload.event, JSON.stringify(payload).slice(0, 120));
    }
  }, [addLog]);

  const sendConnected = useCallback(() => {
    sendJson({ event: "connected" });
  }, [sendJson]);

  const sendStart = useCallback(() => {
    seqRef.current += 1;
    sendJson({
      event: "start",
      sequence_number: seqRef.current,
      start: {
        stream_sid: streamSidRef.current,
        call_sid: callSidRef.current,
        account_sid: ACCOUNT_SID,
        from: MOBILE_NUMBER,
        to: "bot-endpoint",
        custom_parameters: {
          platform_agent_id: "",
          public_key: "",
          call_id: null,
          sample_rate: SAMPLE_RATE,
          recording: false,
          recording_both: false,
        },
        media_format: { encoding: "audio/x-l16", sample_rate: SAMPLE_RATE },
      },
    });
  }, [sendJson]);

  const sendMediaChunk = useCallback((data) => {
    seqRef.current += 1;
    chunkRef.current += 1;
    sendJson({
      event: "media",
      sequence_number: seqRef.current,
      stream_sid: streamSidRef.current,
      media: {
        payload: data,
        payload_format: "audio/linear16",
        chunk_sequence: chunkRef.current,
      },
      timestamp: nowIso(),
    });
  }, [sendJson]);

  const sendMark = useCallback(() => {
    seqRef.current += 1;
    sendJson({
      event: "mark",
      sequence_number: seqRef.current,
      stream_sid: streamSidRef.current,
      mark: { type: "agent_audio_end" },
      timestamp: nowIso(),
    });
  }, [sendJson]);

  const sendStop = useCallback((reason = "user_hangup") => {
    seqRef.current += 1;
    sendJson({
      event: "stop",
      sequence_number: seqRef.current,
      stream_sid: streamSidRef.current,
      stop: {
        call_sid: callSidRef.current,
        account_sid: ACCOUNT_SID,
        reason,
      },
      timestamp: nowIso(),
    });
    addLog("out", "stop", reason);
  }, [sendJson, addLog]);

  const handleIncoming = useCallback(async (raw) => {
    let data = null;
    try {
      data = JSON.parse(raw);
    } catch (err) {
      addLog("in", "invalid_json", raw.slice(0, 120));
      return;
    }

    const event = data.event || "unknown";
    addLog("in", event, JSON.stringify(data).slice(0, 120));

    if (event === "media") {
      const b64 = data.media?.payload;
      if (!b64) return;
      isSpeakingRef.current = true;
      setStatus("speaking");
      try {
        await playBase64Audio(b64);
      } catch (err) {
        setError(`Audio playback failed: ${err.message}`);
      }
      isSpeakingRef.current = false;
      setStatus("connected");
      sendMark();
      return;
    }

    if (event === "stop") {
      setStatus("ended");
      addLog("in", "stop", data.stop?.reason || "");
      cleanup();
      return;
    }

    if (event === "clear") {
      isSpeakingRef.current = false;
      setStatus("connected");
      return;
    }
  }, [addLog, cleanup, sendMark]);

  const startMicCapture = useCallback(async () => {
    if (!navigator.mediaDevices?.getUserMedia) {
      setError("Browser does not support microphone capture.");
      return;
    }

    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      mediaStreamRef.current = stream;
      const context = new AudioContext({ sampleRate: SAMPLE_RATE });
      audioCtxRef.current = context;
      const source = context.createMediaStreamSource(stream);
      const processor = context.createScriptProcessor(VAD_CHUNK, 1, 1);
      processorRef.current = processor;

      processor.onaudioprocess = (event) => {
        if (isSpeakingRef.current) return;
        if (wsRef.current?.readyState !== WebSocket.OPEN) return;

        const input = event.inputBuffer.getChannelData(0);
        sendMediaChunk(pcmToBase64(input));
      };

      source.connect(processor);
      processor.connect(context.destination);
      setStatus("connected");
      addLog("sys", "mic_started", "Microphone capture active");
    } catch (err) {
      setError(`Microphone access failed: ${err.message}`);
      setStatus("error");
      addLog("sys", "mic_error", err.message);
    }
  }, [sendMediaChunk]);

  const connectVoiceSocket = async () => {
    if (wsRef.current && wsRef.current.readyState === WebSocket.OPEN) {
      return;
    }

    setStatus("connecting");
    setError("");

    const ws = new WebSocket(WS_URL);
    wsRef.current = ws;

    ws.onopen = async () => {
      setStatus("connected");
      addLog("sys", "ws_open", WS_URL);
      sendConnected();
      sendStart();
      await startMicCapture();
    };

    ws.onmessage = async (event) => {
      await handleIncoming(event.data);
    };

    ws.onerror = (ev) => {
      setStatus("error");
      setError("WebSocket connection failed.");
      addLog("sys", "ws_error", String(ev));
    };

    ws.onclose = () => {
      if (status !== "error") {
        setStatus("closed");
      }
      addLog("sys", "ws_closed");
    };
  };

  const disconnectVoiceSocket = () => {
    if (wsRef.current?.readyState === WebSocket.OPEN) {
      sendStop("user_disconnect");
    }
    cleanup();
    setStatus("closed");
    addLog("ui", "disconnect");
  };

  return (
    <div style={styles.page}>
      <div style={styles.card}>
        <h1 style={styles.title}>Resume + Voice Interview</h1>
        <p style={styles.subtitle}>
          Upload your resume first, then activate the voice WebSocket session.
        </p>

        <section style={styles.section}>
          <div style={styles.sectionHeader}>
            <h2 style={styles.sectionTitle}>1. Upload Resume</h2>
            <span style={styles.badge}>{resumeName || "No file selected"}</span>
          </div>
          <input
            id="resume-upload"
            type="file"
            accept=".pdf,.doc,.docx,.txt"
            style={styles.hiddenInput}
            onChange={handleFileChange}
          />
          <label htmlFor="resume-upload" style={styles.uploadButton}>
            Upload Resume
          </label>

          {parsedResume && (
            <div style={styles.parsedPanel}>
              <div style={styles.parsedHeader}>Parsed Resume Preview</div>
              <pre style={styles.parsedJson}>
                {JSON.stringify(parsedResume, null, 2)}
              </pre>
            </div>
          )}
        </section>

        <section style={styles.section}>
          <div style={styles.sectionHeader}>
            <h2 style={styles.sectionTitle}>2. Start Voice Session</h2>
            <span style={styles.statusLabel}>{status.replace("_", " ")}</span>
          </div>
          <button
            style={{
              ...styles.voiceButton,
              opacity: isReady ? 1 : 0.45,
              cursor: isReady ? "pointer" : "not-allowed",
            }}
            onClick={connectVoiceSocket}
            disabled={!isReady}
            aria-label="Activate voice WebSocket API"
          >
            ▶
          </button>
          <button
            style={styles.disconnectButton}
            onClick={disconnectVoiceSocket}
            disabled={!wsRef.current || wsRef.current.readyState !== WebSocket.OPEN}
          >
            Disconnect
          </button>
        </section>

        {error && <div style={styles.errorBox}>{error}</div>}

        <section style={styles.logSection}>
          <h3 style={styles.logTitle}>Activity Log</h3>
          <div style={styles.logPanel} ref={logRef}>
            {logs.length === 0 && <div style={styles.logEmpty}>No activity yet.</div>}
            {logs.map((entry, index) => (
              <div key={index} style={styles.logRow}>
                <span style={styles.logTime}>{entry.time}</span>
                <span style={styles.logDirection}>{entry.direction}</span>
                <span style={styles.logEvent}>{entry.event}</span>
                {entry.detail && <span style={styles.logDetail}>{entry.detail}</span>}
              </div>
            ))}
          </div>
        </section>
      </div>
    </div>
  );
}

const styles = {
  page: {
    minHeight: "100vh",
    display: "flex",
    alignItems: "center",
    justifyContent: "center",
    padding: "30px",
    background: "#0f172a",
    color: "#e2e8f0",
    fontFamily: "Inter, system-ui, sans-serif",
  },
  card: {
    width: "100%",
    maxWidth: 820,
    borderRadius: 24,
    padding: "32px",
    background: "#111827",
    boxShadow: "0 30px 80px rgba(0,0,0,0.35)",
  },
  title: {
    margin: 0,
    fontSize: "2rem",
    fontWeight: 700,
    color: "#f8fafc",
  },
  subtitle: {
    margin: "10px 0 28px",
    color: "#94a3b8",
    lineHeight: 1.6,
  },
  section: {
    marginBottom: "28px",
    padding: "22px",
    borderRadius: 20,
    background: "#1f2937",
    border: "1px solid #334155",
  },
  sectionHeader: {
    display: "flex",
    alignItems: "center",
    justifyContent: "space-between",
    marginBottom: "18px",
  },
  sectionTitle: {
    margin: 0,
    fontSize: "1.05rem",
    fontWeight: 600,
  },
  badge: {
    fontSize: "0.85rem",
    color: "#cbd5e1",
    background: "#334155",
    borderRadius: 999,
    padding: "7px 14px",
  },
  hiddenInput: {
    display: "none",
  },
  uploadButton: {
    display: "inline-flex",
    alignItems: "center",
    justifyContent: "center",
    width: "100%",
    maxWidth: 260,
    height: 52,
    borderRadius: 999,
    background: "#2563eb",
    color: "#fff",
    fontWeight: 700,
    cursor: "pointer",
    border: "none",
    textAlign: "center",
    letterSpacing: "0.02em",
    transition: "transform 0.15s ease",
  },
  voiceButton: {
    width: 90,
    height: 90,
    borderRadius: "50%",
    border: "none",
    background: "#10b981",
    color: "#f8fafc",
    fontSize: "2rem",
    fontWeight: 700,
    display: "inline-flex",
    alignItems: "center",
    justifyContent: "center",
    marginRight: "18px",
    boxShadow: "0 20px 40px rgba(16,185,129,0.24)",
  },
  disconnectButton: {
    minWidth: 140,
    height: 48,
    padding: "0 18px",
    borderRadius: 999,
    border: "1px solid #334155",
    background: "transparent",
    color: "#cbd5e1",
    cursor: "pointer",
  },
  statusLabel: {
    fontSize: "0.875rem",
    color: "#94a3b8",
  },
  errorBox: {
    marginBottom: "24px",
    padding: "18px",
    borderRadius: 18,
    background: "#7f1d1d",
    color: "#fee2e2",
  },
  parsedPanel: {
    marginTop: "20px",
    padding: "14px",
    borderRadius: 16,
    background: "#0b1120",
    border: "1px solid #334155",
    maxHeight: 240,
    overflow: "auto",
  },
  parsedHeader: {
    marginBottom: "12px",
    fontSize: "0.95rem",
    fontWeight: 700,
    color: "#e2e8f0",
  },
  parsedJson: {
    fontSize: "0.8rem",
    lineHeight: 1.4,
    color: "#cbd5e1",
    whiteSpace: "pre-wrap",
    wordBreak: "break-word",
    margin: 0,
  },
  logSection: {
    marginTop: "12px",
  },
  logTitle: {
    marginBottom: "12px",
    fontSize: "1rem",
    fontWeight: 600,
  },
  logPanel: {
    minHeight: 180,
    maxHeight: 260,
    overflowY: "auto",
    borderRadius: 18,
    background: "#0f172a",
    border: "1px solid #334155",
    padding: "16px",
  },
  logEmpty: {
    color: "#94a3b8",
    fontStyle: "italic",
  },
  logRow: {
    display: "grid",
    gridTemplateColumns: "80px 60px 1fr",
    gap: "10px",
    alignItems: "center",
    padding: "10px 0",
    borderBottom: "1px solid rgba(148,163,184,0.08)",
  },
  logTime: {
    color: "#94a3b8",
    fontSize: "0.8rem",
  },
  logDirection: {
    color: "#cbd5e1",
    fontSize: "0.82rem",
    textTransform: "uppercase",
  },
  logEvent: {
    fontSize: "0.92rem",
    color: "#e2e8f0",
  },
  logDetail: {
    color: "#94a3b8",
    fontSize: "0.82rem",
    gridColumn: "1 / -1",
  },
};

export default ResumeVoiceLanding;
