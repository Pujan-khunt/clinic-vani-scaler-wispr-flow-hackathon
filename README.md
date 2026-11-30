# ClinicVani — Vernacular AI Phone Receptionist for Indian Clinics & Pathology Labs

> Built for **Build for Bharat (Scaler × Wispr Flow Hackathon)** — Healthcare Access Track

**ClinicVani** answers incoming clinic and pathology lab phone calls in Hindi, Hinglish, Gujarati, Tamil, and Indian English with **zero app download for patients**. It checks live doctor availability, handles mid-sentence self-corrections (*"10 baje nahi, 11:30 kar do"*), reads deterministic clinic-approved lab prep rules (e.g., fasting hours), books/reschedules slots into a live clinic desk dashboard, and immediately flags medical advice questions or noisy lines for a human desk callback.

---

## Key Features
- **Zero-Habit Patient Interface:** Browser Phone Call Simulator (with live Web Speech API mic input + speech synthesis) wired to the same backend pipeline as `/api/telephony/webhook` (Exotel/Twilio compatible).
- **Real Bharat Speech Nuances:** Understands code-switched Hinglish, Gujarati, Tamil, and English queries, spoken times, and mid-sentence overrides (*"10 nahi, 11:30 kar do"*).
- **Real-Time Clinic Desk Sync (SQLite):**
  - Voice bookings update the clinic schedule instantly and prevent double-booking.
  - Receptionists can toggle **Walk-in Busy** on any open slot, and ClinicVani stops offering that slot immediately on the next call.
- **Clinical Safety Guardrails:** Never invents lab prep or medical diagnoses; enforces deterministic pathology templates and raises urgent **Human Callback Alerts** on symptom/medicine questions or 2-strike repeated line noise.
- **Zero-Key Docker Compliance:** Starts cleanly with `docker compose up` even without a `.env` file or `OPENROUTER_API_KEY`, explicitly showing `"key not set"` while running its built-in deterministic Hinglish engine.

---

## Quickstart (`docker compose up`)

### 1. Run without API keys (Local Hinglish Fallback Mode)
```bash
docker compose up --build
```
Open **http://localhost:3000** in Chrome/Edge (for Web Speech API mic support) or any browser (Quick Voice Test Chips + text input work everywhere).

### 2. Optional: Enable Live OpenRouter LLM Reasoning
```bash
cp .env.example .env
# Edit .env and add your OPENROUTER_API_KEY
docker compose up --build
```

---

## Run Tests
Run the 10-case integration test suite inside the container or locally:
```bash
docker compose exec -T clinicvani pytest -v
# or locally:
pip install -r requirements.txt
pytest -v
```

---

## API Overview
- `GET /` — Split-screen Phone Simulator + Clinic Receptionist Dashboard
- `GET /api/status` — AI engine & API key configuration status
- `GET /api/dashboard` — Doctors, slots, lab prep rules, call logs, and callbacks
- `POST /api/call/start` — Start a voice session
- `POST /api/call/turn` — Process a spoken turn with NLU, safety guardrails, and DB actions
- `POST /api/call/end` — Close a call session
- `POST /api/slots/{slot_id}/toggle-block` — Toggle `available` ↔ `walkin_blocked`
- `POST /api/callbacks/{callback_id}/resolve` — Mark callback alert resolved
- `POST /api/admin/reset` — Reset demo database to seed state
- `POST /api/telephony/webhook` — Exotel/Twilio-compatible voice webhook
