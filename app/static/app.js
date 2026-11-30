const state = {
  sessionId: null,
  activeCall: false,
  selectedDay: "Tomorrow",
  bottomTab: "logs",
  dashboard: null,
  recognition: null,
  isListening: false,
  timerInterval: null,
  callSeconds: 0,
};

const els = {
  clinicSubtitle: document.getElementById("clinicSubtitle"),
  engineStatusBadge: document.getElementById("engineStatusBadge"),
  resetDemoBtn: document.getElementById("resetDemoBtn"),
  callStatusPill: document.getElementById("callStatusPill"),
  callTimer: document.getElementById("callTimer"),
  toggleCallBtn: document.getElementById("toggleCallBtn"),
  langSelect: document.getElementById("langSelect"),
  autoListenToggle: document.getElementById("autoListenToggle"),
  muteTtsToggle: document.getElementById("muteTtsToggle"),
  micOrbBtn: document.getElementById("micOrbBtn"),
  micLabel: document.getElementById("micLabel"),
  interimText: document.getElementById("interimText"),
  smsCard: document.getElementById("smsCard"),
  smsToken: document.getElementById("smsToken"),
  smsBody: document.getElementById("smsBody"),
  transcriptBox: document.getElementById("transcriptBox"),
  textFallbackForm: document.getElementById("textFallbackForm"),
  fallbackInput: document.getElementById("fallbackInput"),
  kpiCalls: document.getElementById("kpiCalls"),
  kpiBookings: document.getElementById("kpiBookings"),
  kpiCallbacks: document.getElementById("kpiCallbacks"),
  kpiSaved: document.getElementById("kpiSaved"),
  callbackCountBadge: document.getElementById("callbackCountBadge"),
  callbackList: document.getElementById("callbackList"),
  scheduleGrid: document.getElementById("scheduleGrid"),
  bottomPanelContent: document.getElementById("bottomPanelContent"),
};

function escapeHtml(str) {
  return String(str || "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function formatTimer(secs) {
  const m = String(Math.floor(secs / 60)).padStart(2, "0");
  const s = String(secs % 60).padStart(2, "0");
  return `${m}:${s}`;
}

function startTimer() {
  stopTimer();
  state.callSeconds = 0;
  els.callTimer.textContent = "00:00";
  state.timerInterval = setInterval(() => {
    state.callSeconds += 1;
    els.callTimer.textContent = formatTimer(state.callSeconds);
  }, 1000);
}

function stopTimer() {
  if (state.timerInterval) {
    clearInterval(state.timerInterval);
    state.timerInterval = null;
  }
}

function speakText(text, langCode) {
  if (els.muteTtsToggle.checked || !("speechSynthesis" in window) || !text) {
    return;
  }
  window.speechSynthesis.cancel();
  const utter = new SpeechSynthesisUtterance(text);
  utter.lang = langCode || "hi-IN";
  utter.rate = 0.98;
  const voices = window.speechSynthesis.getVoices();
  const match =
    voices.find((v) => v.lang.toLowerCase() === utter.lang.toLowerCase()) ||
    voices.find((v) => v.lang.toLowerCase().startsWith(utter.lang.slice(0, 2).toLowerCase())) ||
    voices.find((v) => v.lang.toLowerCase().includes("in"));
  if (match) {
    utter.voice = match;
  }
  utter.onend = () => {
    if (state.activeCall && els.autoListenToggle.checked && !state.isListening) {
      tryStartListening();
    }
  };
  window.speechSynthesis.speak(utter);
}

function appendMessage(role, text, metaLabel) {
  const empty = els.transcriptBox.querySelector(".empty-transcript");
  if (empty) {
    empty.remove();
  }
  const div = document.createElement("div");
  div.className = `msg msg-${role}`;
  const who = role === "user" ? "Caller" : "ClinicVani";
  div.innerHTML = `
    <div class="msg-meta">
      <span>${who}</span>
      <span>${escapeHtml(metaLabel)}</span>
    </div>
    <div>${escapeHtml(text)}</div>
  `;
  els.transcriptBox.appendChild(div);
  els.transcriptBox.scrollTop = els.transcriptBox.scrollHeight;
}

function renderSmsCard(sms) {
  if (!sms) return;
  els.smsCard.classList.remove("hidden");
  els.smsToken.textContent = sms.token_id || "CV-BOOKED";
  els.smsBody.innerHTML = `
    <strong>${escapeHtml(sms.patient_name)}</strong> · ${escapeHtml(sms.doctor_name)}<br/>
    Slot: <strong>${escapeHtml(sms.day_label)} at ${escapeHtml(sms.slot_time)}</strong> (Fee ₹${sms.fee_inr})<br/>
    <span class="muted">${escapeHtml(sms.prep_note)}</span>
  `;
}

async function fetchJson(url, options = {}) {
  const res = await fetch(url, {
    headers: { "Content-Type": "application/json" },
    ...options,
  });
  if (!res.ok) {
    const errText = await res.text();
    throw new Error(errText || `HTTP ${res.status}`);
  }
  return res.json();
}

async function loadStatus() {
  try {
    const data = await fetchJson("/api/status");
    els.clinicSubtitle.textContent = `${data.clinic_name} · Reception Co-Pilot`;
    els.engineStatusBadge.textContent = data.key_status;
    els.engineStatusBadge.className = `status-badge ${
      data.ai_configured ? "status-ok" : "status-warn"
    }`;
  } catch (err) {
    els.engineStatusBadge.textContent = "Backend unreachable";
  }
}

async function loadDashboard() {
  const data = await fetchJson("/api/dashboard");
  renderDashboard(data);
}

function renderDashboard(dash) {
  if (!dash) return;
  state.dashboard = dash;

  els.kpiCalls.textContent = dash.stats.calls_handled;
  els.kpiBookings.textContent = dash.stats.voice_bookings;
  els.kpiCallbacks.textContent = dash.stats.open_callbacks;
  els.kpiSaved.textContent = `${dash.stats.est_mins_saved}m`;

  renderCallbacks(dash.callbacks || []);
  renderSchedule(dash.doctors || [], dash.slots || []);
  renderBottomPanel(dash);
}

function renderCallbacks(callbacks) {
  const openCount = callbacks.filter((c) => c.status === "open").length;
  els.callbackCountBadge.textContent = `${openCount} open`;
  els.callbackCountBadge.className = `pill ${openCount > 0 ? "pill-alert" : "pill-idle"}`;

  if (!callbacks.length) {
    els.callbackList.innerHTML = `<p class="muted">No callback escalations yet.</p>`;
    return;
  }

  els.callbackList.innerHTML = callbacks
    .map(
      (cb) => `
      <div class="callback-item ${cb.status === "resolved" ? "resolved" : ""}">
        <div>
          <div class="callback-title">${escapeHtml(cb.reason)}</div>
          <div class="callback-sub">
            ${escapeHtml(cb.caller_name)} (${escapeHtml(cb.caller_phone)}) · ${escapeHtml(cb.detected_language)}
            · "${escapeHtml(cb.last_utterance)}"
          </div>
        </div>
        ${
          cb.status === "open"
            ? `<button class="btn btn-primary" type="button" onclick="resolveCallback(${cb.id})">Resolve</button>`
            : `<span class="pill pill-idle">Resolved</span>`
        }
      </div>
    `
    )
    .join("");
}

function renderSchedule(doctors, slots) {
  const daySlots = slots.filter((s) => s.day_label === state.selectedDay);
  els.scheduleGrid.innerHTML = doctors
    .map((doc) => {
      const docSlots = daySlots.filter((s) => s.doctor_id === doc.id);
      const rows = docSlots
        .map((s) => {
          const subText =
            s.status === "booked"
              ? s.patient_name || "Booked"
              : s.status === "walkin_blocked"
              ? "Walk-in Busy"
              : "Open";
          const title =
            s.status === "booked"
              ? `Booked for ${s.patient_name}`
              : "Click to toggle Walk-in Busy";
          return `
            <button
              class="slot-btn slot-${s.status}"
              type="button"
              title="${escapeHtml(title)}"
              ${s.status === "booked" ? "disabled" : ""}
              onclick="toggleSlotBlock(${s.id})"
            >
              <span><strong>${escapeHtml(s.slot_time)}</strong></span>
              <span class="slot-sub">${escapeHtml(subText)}</span>
            </button>
          `;
        })
        .join("");

      return `
        <div class="doctor-col">
          <div class="doctor-head">
            <h4>${escapeHtml(doc.name)}</h4>
            <p>${escapeHtml(doc.specialty)} · ₹${doc.fee_inr}</p>
            <p>${escapeHtml(doc.languages)}</p>
          </div>
          <div class="slots-stack">${rows}</div>
        </div>
      `;
    })
    .join("");
}

function renderBottomPanel(dash) {
  if (state.bottomTab === "labs") {
    const tests = dash.lab_tests || [];
    els.bottomPanelContent.innerHTML = `
      <table class="data-table">
        <thead>
          <tr>
            <th>Test</th>
            <th>Fee</th>
            <th>Fasting</th>
            <th>Approved Bilingual Prep</th>
          </tr>
        </thead>
        <tbody>
          ${tests
            .map(
              (t) => `
            <tr>
              <td><strong>${escapeHtml(t.name)}</strong><br/><span class="muted">TAT: ${escapeHtml(t.report_tat)}</span></td>
              <td>₹${t.price_inr}</td>
              <td>${escapeHtml(t.fasting_hours)}</td>
              <td>${escapeHtml(t.prep_hi)}<br/><span class="muted">${escapeHtml(t.prep_en)}</span></td>
            </tr>
          `
            )
            .join("")}
        </tbody>
      </table>
    `;
    return;
  }

  const logs = dash.call_logs || [];
  if (!logs.length) {
    els.bottomPanelContent.innerHTML = `<p class="muted">No calls logged yet. Start a voice call on the left to watch live rows appear.</p>`;
    return;
  }

  els.bottomPanelContent.innerHTML = `
    <table class="data-table">
      <thead>
        <tr>
          <th>Caller</th>
          <th>Language</th>
          <th>Intent / Summary</th>
          <th>Booked Slot</th>
          <th>Engine</th>
        </tr>
      </thead>
      <tbody>
        ${logs
          .map(
            (log) => `
          <tr>
            <td><strong>${escapeHtml(log.caller_name || "Caller")}</strong><br/><span class="muted">${escapeHtml(log.caller_phone)}</span></td>
            <td>${escapeHtml(log.detected_language)}</td>
            <td><strong>${escapeHtml(log.intent)}</strong><br/><span class="muted">${escapeHtml(log.summary)}</span></td>
            <td>${escapeHtml(log.booked_slot_info || "—")}</td>
            <td><span class="pill pill-idle">${escapeHtml(log.engine_used)}</span></td>
          </tr>
        `
          )
          .join("")}
      </tbody>
    </table>
  `;
}

window.toggleSlotBlock = async (slotId) => {
  try {
    const res = await fetchJson(`/api/slots/${slotId}/toggle-block`, { method: "POST" });
    renderDashboard(res.dashboard);
  } catch (err) {
    alert("Cannot block an already-booked slot.");
  }
};

window.resolveCallback = async (callbackId) => {
  const res = await fetchJson(`/api/callbacks/${callbackId}/resolve`, { method: "POST" });
  renderDashboard(res.dashboard);
};

async function startOrEndCall() {
  if (state.activeCall) {
    stopListening();
    if ("speechSynthesis" in window) {
      window.speechSynthesis.cancel();
    }
    if (state.sessionId) {
      const res = await fetchJson("/api/call/end", {
        method: "POST",
        body: JSON.stringify({ session_id: state.sessionId }),
      });
      renderDashboard(res.dashboard);
    }
    state.activeCall = false;
    state.sessionId = null;
    stopTimer();
    els.toggleCallBtn.textContent = "Start Call";
    els.toggleCallBtn.className = "btn btn-primary";
    els.callStatusPill.textContent = "Line Idle";
    els.callStatusPill.className = "pill pill-idle";
    els.micOrbBtn.disabled = true;
    els.micLabel.textContent = "Start Call to Speak";
    return;
  }

  els.transcriptBox.innerHTML = "";
  els.smsCard.classList.add("hidden");
  const data = await fetchJson("/api/call/start", {
    method: "POST",
    body: JSON.stringify({
      caller_phone: "+91 98250 77889",
      preferred_lang: els.langSelect.value,
    }),
  });
  state.sessionId = data.session_id;
  state.activeCall = true;
  startTimer();
  els.toggleCallBtn.textContent = "End Call";
  els.toggleCallBtn.className = "btn btn-danger";
  els.callStatusPill.textContent = "Call Connected";
  els.callStatusPill.className = "pill pill-live";
  els.micOrbBtn.disabled = false;
  els.micLabel.textContent = "Click to Speak";

  appendMessage("assistant", data.spoken_reply, `${data.detected_language} · greeting`);
  renderDashboard(data.dashboard);
  speakText(data.spoken_reply, data.tts_lang);
}

async function sendCallerTurn(transcript, confidence = 0.95) {
  const text = (transcript || "").trim();
  if (!text) return;

  if (!state.activeCall || !state.sessionId) {
    await startOrEndCall();
  }

  appendMessage("user", text, els.langSelect.value);
  els.interimText.textContent = "ClinicVani is thinking...";

  try {
    const res = await fetchJson("/api/call/turn", {
      method: "POST",
      body: JSON.stringify({
        session_id: state.sessionId,
        transcript: text,
        audio_confidence: confidence,
        preferred_lang: els.langSelect.value,
      }),
    });

    appendMessage(
      "assistant",
      res.spoken_reply,
      `${res.detected_language} · ${res.intent} · ${res.engine_used}`
    );
    els.interimText.textContent = `Last intent: ${res.intent} (${res.action_taken})`;

    if (res.sms_confirmation) {
      renderSmsCard(res.sms_confirmation);
    }
    if (res.booking && res.booking.day_label) {
      state.selectedDay = res.booking.day_label;
      document.querySelectorAll("[data-day]").forEach((b) => {
        b.classList.toggle("active", b.dataset.day === state.selectedDay);
      });
    }
    renderDashboard(res.dashboard);
    speakText(res.spoken_reply, res.tts_lang);
  } catch (err) {
    els.interimText.textContent = "Turn failed — please try again.";
  }
}

function tryStartListening() {
  const SpeechRec = window.SpeechRecognition || window.webkitSpeechRecognition;
  if (!SpeechRec) {
    els.interimText.textContent = "Web SpeechRecognition unavailable in this browser — use chips or Wispr Flow input below.";
    return;
  }
  if (!state.activeCall) return;
  if ("speechSynthesis" in window) {
    window.speechSynthesis.cancel();
  }

  if (state.isListening && state.recognition) {
    state.recognition.stop();
    return;
  }

  const rec = new SpeechRec();
  const chosen = els.langSelect.value;
  rec.lang = chosen === "auto" ? "hi-IN" : chosen;
  rec.interimResults = true;
  rec.maxAlternatives = 1;

  rec.onstart = () => {
    state.isListening = true;
    els.micOrbBtn.classList.add("listening");
    els.micLabel.textContent = "Listening... (Click to stop)";
    els.interimText.textContent = "Speak naturally in Hindi, Gujarati, Tamil, Hinglish, or English...";
  };

  let finalText = "";
  let finalConfidence = 0.92;

  rec.onresult = (event) => {
    let interim = "";
    for (let i = event.resultIndex; i < event.results.length; i += 1) {
      const res = event.results[i];
      if (res.isFinal) {
        finalText += res[0].transcript + " ";
        if (typeof res[0].confidence === "number" && res[0].confidence > 0) {
          finalConfidence = res[0].confidence;
        }
      } else {
        interim += res[0].transcript;
      }
    }
    els.interimText.textContent = (finalText + interim).trim() || "Listening...";
  };

  rec.onerror = (event) => {
    state.isListening = false;
    els.micOrbBtn.classList.remove("listening");
    els.micLabel.textContent = "Click to Speak";
    els.interimText.textContent = `Mic note (${event.error}) — you can also click a phrase chip or type below.`;
  };

  rec.onend = () => {
    state.isListening = false;
    els.micOrbBtn.classList.remove("listening");
    els.micLabel.textContent = "Click to Speak";
    if (finalText.trim()) {
      sendCallerTurn(finalText.trim(), finalConfidence);
    }
  };

  state.recognition = rec;
  rec.start();
}

function stopListening() {
  if (state.recognition && state.isListening) {
    state.recognition.stop();
  }
  state.isListening = false;
  els.micOrbBtn.classList.remove("listening");
}

els.toggleCallBtn.addEventListener("click", startOrEndCall);
els.micOrbBtn.addEventListener("click", tryStartListening);

els.textFallbackForm.addEventListener("submit", async (e) => {
  e.preventDefault();
  const val = els.fallbackInput.value.trim();
  if (!val) return;
  els.fallbackInput.value = "";
  await sendCallerTurn(val, val === "[noise]" ? 0.1 : 0.98);
});

document.querySelectorAll(".chip-btn").forEach((btn) => {
  btn.addEventListener("click", () => {
    const phrase = btn.dataset.phrase;
    sendCallerTurn(phrase, phrase === "[noise]" ? 0.1 : 0.98);
  });
});

document.querySelectorAll("[data-day]").forEach((btn) => {
  btn.addEventListener("click", () => {
    state.selectedDay = btn.dataset.day;
    document.querySelectorAll("[data-day]").forEach((b) => b.classList.remove("active"));
    btn.classList.add("active");
    if (state.dashboard) {
      renderSchedule(state.dashboard.doctors, state.dashboard.slots);
    }
  });
});

document.querySelectorAll("[data-bottom]").forEach((btn) => {
  btn.addEventListener("click", () => {
    state.bottomTab = btn.dataset.bottom;
    document.querySelectorAll("[data-bottom]").forEach((b) => b.classList.remove("active"));
    btn.classList.add("active");
    if (state.dashboard) {
      renderBottomPanel(state.dashboard);
    }
  });
});

els.resetDemoBtn.addEventListener("click", async () => {
  if (state.activeCall) {
    await startOrEndCall();
  }
  const res = await fetchJson("/api/admin/reset", { method: "POST" });
  state.callSeconds = 0;
  els.callTimer.textContent = "00:00";
  els.transcriptBox.innerHTML =
    `<div class="empty-transcript">Demo reset. Click <strong>Start Call</strong> to test a fresh call.</div>`;
  els.smsCard.classList.add("hidden");
  els.interimText.textContent = 'Click "Start Call", then speak into your mic or test a phrase below.';
  renderDashboard(res.dashboard);
});

loadStatus();
loadDashboard();
