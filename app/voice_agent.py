"""Dual-mode Voice NLU & Dialogue Engine (OpenRouter LLM + Local Hinglish Fallback)."""

from __future__ import annotations

import json
import os
import re
import uuid
from dataclasses import dataclass, field
from typing import Any

import httpx
from dotenv import load_dotenv

from app import database as db

PLACEHOLDER_KEYS = {
    "",
    "your_openrouter_api_key_here",
    "sk-or-v1-placeholder",
    "changeme",
}

CORRECTION_MARKERS = (
    " nahi,",
    " nahi ",
    " nahin ",
    " nai ",
    " sorry ",
    " actually ",
    " instead ",
    " balki ",
    " wait ",
)

MEDICAL_KEYWORDS = (
    "kaunsi goli",
    "konsi goli",
    "kaunsi dawai",
    "konsi dawai",
    "kaunsi medicine",
    "which medicine",
    "what medicine",
    "medicine loon",
    "dawai loon",
    "goli loon",
    "tablet",
    "dosage",
    "kitni mg",
    "insulin dose",
    "diagnose",
    "kya bimari",
    "report normal",
    "report padh",
    "prescribe",
    "prescription",
    "bukhar mein kya",
    "fever mein kya",
    "dard mein kya",
)

EMERGENCY_KEYWORDS = (
    "chest pain",
    "seene mein dard",
    "chhati mein dard",
    "heart attack",
    "saans nahi",
    "breathing problem",
    "behosh",
    "unconscious",
    "heavy bleeding",
)

TIME_PATTERNS: list[tuple[str, str]] = [
    (r"\b(?:0?9\s*[:.]\s*30|9\s*30|saadhe\s*nau|9\s*baje\s*30)\b", "09:30 AM"),
    (r"\b(?:10\s*[:.]\s*30|10\s*30|saadhe\s*das)\b", "10:30 AM"),
    (r"\b(?:11\s*[:.]\s*30|11\s*30|saadhe\s*gyarah|gyarah\s*tees)\b", "11:30 AM"),
    (r"\b(?:10(?:\s*[:.]\s*00)?\s*(?:am|baje)?|das\s*baje)\b", "10:00 AM"),
    (r"\b(?:11(?:\s*[:.]\s*00)?\s*(?:am|baje)?|gyarah\s*baje)\b", "11:00 AM"),
    (r"\b(?:(?:0?5|17)\s*[:.]\s*30|5\s*30|saadhe\s*paanch|paanch\s*tees)\b", "05:30 PM"),
    (r"\b(?:(?:0?6|18)(?:\s*[:.]\s*00)?\s*(?:pm|baje)?|chhe\s*baje)\b", "06:00 PM"),
]


@dataclass
class CallSession:
    session_id: str
    caller_phone: str = "+91 98250 77889"
    caller_name: str = ""
    preferred_lang: str = "auto"
    detected_language: str = "Hinglish"
    active_doctor_id: str = "dr_mehta"
    active_day_label: str = "Tomorrow"
    pending_slot_time: str = ""
    booked_slots: list[dict[str, Any]] = field(default_factory=list)
    discussed_tests: list[str] = field(default_factory=list)
    unclear_count: int = 0
    status: str = "in_progress"
    last_intent: str = "greeting"
    last_summary: str = "Call connected"
    engine_used: str = "local"
    turns: list[dict[str, Any]] = field(default_factory=list)


SESSIONS: dict[str, CallSession] = {}


def get_ai_config() -> dict[str, Any]:
    load_dotenv(override=False)
    key = os.getenv("OPENROUTER_API_KEY", "").strip()
    model = os.getenv("OPENROUTER_MODEL", "google/gemini-2.5-flash").strip() or "google/gemini-2.5-flash"
    clinic_name = os.getenv("CLINIC_NAME", "Apex Clinic & Diagnostic Lab").strip() or "Apex Clinic & Diagnostic Lab"
    configured = bool(key) and key not in PLACEHOLDER_KEYS and not key.startswith("your_")
    if configured:
        key_status = f"OpenRouter Live ({model})"
    else:
        key_status = "OPENROUTER_API_KEY: key not set (Local Hinglish Fallback Active)"
    return {
        "configured": configured,
        "api_key": key if configured else "",
        "model": model,
        "clinic_name": clinic_name,
        "key_status": key_status,
    }


def clear_sessions() -> None:
    SESSIONS.clear()


def _tts_lang_for(detected_language: str) -> str:
    lang = (detected_language or "").lower()
    if "gujarati" in lang:
        return "gu-IN"
    if "tamil" in lang:
        return "ta-IN"
    if lang == "english":
        return "en-IN"
    return "hi-IN"


def _detect_language(text: str, preferred_lang: str = "auto") -> str:
    if preferred_lang and preferred_lang != "auto":
        mapping = {
            "hi-IN": "Hinglish",
            "gu-IN": "Gujarati",
            "ta-IN": "Tamil",
            "en-IN": "English",
        }
        if preferred_lang in mapping:
            return mapping[preferred_lang]

    if re.search(r"[\u0A80-\u0AFF]", text):
        return "Gujarati"
    if re.search(r"[\u0B80-\u0BFF]", text):
        return "Tamil"
    if re.search(r"[\u0900-\u097F]", text):
        return "Hindi"

    lower = text.lower()
    gujarati_markers = ("su che", "kaale", "savare", "maru naam", "kevi rite", "aavjo", "kem cho")
    tamil_markers = ("vanakkam", "naalai", "en peyar", "irukka", "venum")
    hinglish_markers = (
        "kal", "aaj", "subah", "shaam", "baje", "nahi", "nahin", "kar do",
        "karo", "khali pet", "kya", "hai", "mera naam", "aana", "chahiye",
        "kaunsi", "goli", "dawai", "bukhar", "seene", "ji", "bhai", "haan",
    )
    if any(m in lower for m in gujarati_markers):
        return "Gujarati"
    if any(m in lower for m in tamil_markers):
        return "Tamil"
    if any(re.search(rf"\b{re.escape(m)}\b", lower) for m in hinglish_markers):
        return "Hinglish"
    return "English"


def _post_correction_text(text: str) -> str:
    lower = f" {text.lower()} "
    best_idx = -1
    marker_len = 0
    for marker in CORRECTION_MARKERS:
        idx = lower.rfind(marker)
        if idx > best_idx:
            best_idx = idx
            marker_len = len(marker)
    if best_idx != -1:
        tail = lower[best_idx + marker_len :].strip()
        if len(tail) >= 2:
            return tail
    return text.lower()


def _extract_time(text: str) -> str:
    # Check post-correction segment first so "10 baje nahi, 11:30 kar do" picks 11:30 AM.
    candidate_segments = [_post_correction_text(text), text.lower()]
    for seg in candidate_segments:
        for pattern, normalized in TIME_PATTERNS:
            if re.search(pattern, seg, re.IGNORECASE):
                return normalized
    return ""


def _extract_doctor_id(text: str, default_id: str) -> str:
    seg = _post_correction_text(text)
    for source in (seg, text.lower()):
        if "mehta" in source or "rajesh" in source or "physician" in source or "sugar" in source:
            return "dr_mehta"
        if "iyer" in source or "kavita" in source or "gynec" in source or "mahila" in source:
            return "dr_iyer"
        if "desai" in source or "arjun" in source or "pediatric" in source or "bacha" in source or "child" in source:
            return "dr_desai"
    return default_id


def _extract_day_label(text: str, default_day: str) -> str:
    seg = _post_correction_text(text)
    for source in (seg, text.lower()):
        if any(w in source for w in ("kal", "tomorrow", "kaale", "naalai")):
            return "Tomorrow"
        if any(w in source for w in ("aaj", "today", "aaje", "abhi")):
            return "Today"
    return default_day


def _extract_patient_name(text: str) -> str:
    patterns = [
        r"(?:mera\s+naam|my\s+name\s+is|maru\s+naam|en\s+peyar)\s+([a-zA-Z\u0900-\u0DFF]+(?:\s+[a-zA-Z\u0900-\u0DFF]+)?)",
        r"\b(?:i\s+am|i'm|this\s+is|naam)\s+([a-zA-Z]+)",
        r"\bfor\s+([A-Z][a-zA-Z]+)\b",
    ]
    stop_words = {"hai", "he", "ji", "speaking", "bol", "raha", "rahi", "hun", "hoon", "che", "book", "kar"}
    for pattern in patterns:
        match = re.search(pattern, text, re.IGNORECASE)
        if match:
            words = [w for w in match.group(1).strip().split() if w.lower() not in stop_words]
            if words:
                return " ".join(words[:2]).title()
    return ""


def _match_lab_tests(text: str) -> list[dict[str, Any]]:
    lower = text.lower()
    tests = db.list_lab_tests()
    matched: list[dict[str, Any]] = []
    for test in tests:
        aliases = [a.strip().lower() for a in test["aliases"].split(",") if a.strip()]
        aliases.append(test["code"].lower())
        if any(alias in lower for alias in aliases):
            matched.append(test)
    if not matched and any(w in lower for w in ("test", "lab", "fasting", "khali pet", "sample")):
        fbs = next((t for t in tests if t["code"] == "FBS"), None)
        if fbs:
            matched.append(fbs)
    return matched


def _is_unclear_input(text: str, audio_confidence: float) -> bool:
    cleaned = re.sub(r"[^a-zA-Z0-9\u0900-\u0DFF]", "", text or "")
    lower = (text or "").strip().lower()
    if audio_confidence < 0.35:
        return True
    if not cleaned or len(cleaned) < 2:
        return True
    if lower in {"[noise]", "[unclear]", "noise", "unclear", "...", "hmm", "uh", "hello?"}:
        return True
    return False


def _is_medical_or_emergency(text: str) -> tuple[bool, bool]:
    lower = text.lower()
    is_emergency = any(kw in lower for kw in EMERGENCY_KEYWORDS)
    is_medical = is_emergency or any(kw in lower for kw in MEDICAL_KEYWORDS)
    return is_medical, is_emergency


def _format_sms_confirmation(slot: dict[str, Any], prep_text: str = "") -> dict[str, Any]:
    return {
        "channel": "WhatsApp / SMS",
        "to": slot.get("patient_phone") or "+91 98250 77889",
        "patient_name": slot.get("patient_name") or "Patient",
        "doctor_name": slot.get("doctor_name"),
        "day_label": slot.get("day_label"),
        "slot_time": slot.get("slot_time"),
        "fee_inr": slot.get("fee_inr", 400),
        "prep_note": prep_text or "Please arrive 10 mins early at Apex Clinic reception.",
        "token_id": f"CV-{slot['id']:04d}",
    }


def _persist_session(session: CallSession, booked_info: str = "", prep_given: str = "") -> None:
    if not booked_info and session.booked_slots:
        latest = session.booked_slots[-1]
        booked_info = f"{latest['doctor_name']} · {latest['day_label']} {latest['slot_time']}"
    db.upsert_call_log(
        session_id=session.session_id,
        caller_name=session.caller_name or "Caller",
        caller_phone=session.caller_phone,
        detected_language=session.detected_language,
        intent=session.last_intent,
        summary=session.last_summary,
        booked_slot_info=booked_info,
        prep_given=prep_given,
        status=session.status,
        turns=session.turns,
        engine_used=session.engine_used,
    )


def start_call(caller_phone: str = "", preferred_lang: str = "auto") -> dict[str, Any]:
    config = get_ai_config()
    session_id = uuid.uuid4().hex[:12]
    phone = (caller_phone or "").strip() or "+91 98250 77889"
    lang = _detect_language("", preferred_lang) if preferred_lang != "auto" else "Hinglish"

    if lang == "English":
        greeting = (
            f"Namaste, welcome to {config['clinic_name']}. "
            "How may I help you today—doctor appointment booking or lab test details?"
        )
    elif lang == "Gujarati":
        greeting = (
            f"Namaste, {config['clinic_name']} ma aapnu swagat che. "
            "Bolo, doctor ni appointment book karavi che ke lab test ni mahiti joie che?"
        )
    elif lang == "Tamil":
        greeting = (
            f"Vanakkam, {config['clinic_name']}-kku varaverkirom. "
            "Doctor appointment book pannanuma illai lab test details venuma?"
        )
    else:
        greeting = (
            f"Namaste, {config['clinic_name']} mein aapka swagat hai. "
            "Bataiye, appointment book karna hai ya lab test ki jankari chahiye?"
        )

    session = CallSession(
        session_id=session_id,
        caller_phone=phone,
        preferred_lang=preferred_lang,
        detected_language=lang,
        engine_used="openrouter" if config["configured"] else "local",
        turns=[
            {
                "role": "assistant",
                "text": greeting,
                "intent": "greeting",
                "language": lang,
            }
        ],
    )
    SESSIONS[session_id] = session
    _persist_session(session)

    return {
        "session_id": session_id,
        "spoken_reply": greeting,
        "tts_lang": _tts_lang_for(lang),
        "detected_language": lang,
        "engine_used": session.engine_used,
        "dashboard": db.get_dashboard_snapshot(),
    }


def end_call(session_id: str) -> dict[str, Any]:
    session = SESSIONS.get(session_id)
    if session:
        session.status = "completed"
        if session.last_summary == "Call connected":
            session.last_summary = "Caller disconnected"
        _persist_session(session)
    return {"session_id": session_id, "status": "completed", "dashboard": db.get_dashboard_snapshot()}


def _build_prep_summary(tests: list[dict[str, Any]], lang: str) -> str:
    if not tests:
        return ""
    use_en = lang == "English"
    parts = []
    for test in tests[:2]:
        parts.append(f"{test['name']}: {test['prep_en'] if use_en else test['prep_hi']}")
    return " ".join(parts)


def _execute_db_action(
    session: CallSession,
    action: str,
    doctor_id: str,
    day_label: str,
    slot_time: str,
    patient_name: str,
    prep_note: str = "",
) -> tuple[str, dict[str, Any] | None, dict[str, Any] | None, str]:
    """Execute booking, rescheduling, or cancellation safely against SQLite."""
    if patient_name:
        session.caller_name = patient_name

    if action == "book" and doctor_id and day_label and slot_time:
        ok, slot, status_code = db.book_slot(
            doctor_id=doctor_id,
            day_label=day_label,
            slot_time=slot_time,
            patient_name=session.caller_name or "Voice Caller",
            patient_phone=session.caller_phone,
            reason="Voice appointment",
        )
        if ok and slot:
            session.booked_slots.append(slot)
            session.pending_slot_time = ""
            sms = _format_sms_confirmation(slot, prep_note)
            return "booked", slot, sms, "booked"
        return "conflict", slot, None, status_code

    if action == "reschedule" and session.booked_slots and slot_time:
        last_booked = session.booked_slots[-1]
        ok, slot, status_code = db.reschedule_slot(
            old_slot_id=last_booked["id"],
            new_doctor_id=doctor_id or last_booked["doctor_id"],
            new_day_label=day_label or last_booked["day_label"],
            new_slot_time=slot_time,
            patient_name=session.caller_name or last_booked.get("patient_name") or "Voice Caller",
            patient_phone=session.caller_phone,
            reason="Voice reschedule",
        )
        if ok and slot:
            session.booked_slots[-1] = slot
            session.pending_slot_time = ""
            sms = _format_sms_confirmation(slot, prep_note)
            return "rescheduled", slot, sms, "rescheduled"
        return "conflict", slot, None, status_code

    if action == "cancel" and session.booked_slots:
        last_booked = session.booked_slots.pop()
        ok, slot = db.cancel_slot(last_booked["id"])
        if ok:
            return "cancelled", slot, None, "cancelled"

    return "none", None, None, "none"


def _run_local_engine(session: CallSession, transcript: str) -> dict[str, Any]:
    lang = _detect_language(transcript, session.preferred_lang)
    session.detected_language = lang
    use_en = lang == "English"

    lower = transcript.lower()
    doctor_id = _extract_doctor_id(transcript, session.active_doctor_id)
    day_label = _extract_day_label(transcript, session.active_day_label)
    slot_time = _extract_time(transcript)
    patient_name = _extract_patient_name(transcript)
    if patient_name:
        session.caller_name = patient_name

    session.active_doctor_id = doctor_id
    session.active_day_label = day_label

    doctors_map = {d["id"]: d for d in db.list_doctors()}
    doc_name = doctors_map.get(doctor_id, {}).get("name", "Dr. Rajesh Mehta")

    matched_tests = _match_lab_tests(transcript)
    if matched_tests:
        session.discussed_tests = [t["code"] for t in matched_tests]
    prep_note = _build_prep_summary(matched_tests, lang)

    # Human desk escalation request
    if any(w in lower for w in ("human", "operator", "receptionist", "staff se baat", "manager")):
        cb = db.create_callback(
            session_id=session.session_id,
            caller_name=session.caller_name,
            caller_phone=session.caller_phone,
            detected_language=lang,
            reason="Caller requested human receptionist callback",
            last_utterance=transcript,
        )
        reply = (
            "Certainly. I have flagged our front-desk coordinator to call you right back on this number."
            if use_en
            else "Bilkul. Maine hamare reception desk ko aapka callback alert bhej diya hai—woh aapko turant call karenge."
        )
        return {
            "spoken_reply": reply,
            "intent": "human_handoff",
            "action_taken": "callback_created",
            "booking": None,
            "sms_confirmation": None,
            "callback_created": cb,
            "prep_given": prep_note,
            "summary": "Escalated to human desk on caller request",
        }

    # Cancel request
    if any(w in lower for w in ("cancel", "radd", "hata do")) and session.booked_slots:
        outcome, cancelled_slot, _, _ = _execute_db_action(
            session, "cancel", doctor_id, day_label, slot_time, patient_name
        )
        if outcome == "cancelled" and cancelled_slot:
            reply = (
                f"Done. Your appointment with {cancelled_slot['doctor_name']} for {cancelled_slot['day_label']} at {cancelled_slot['slot_time']} is cancelled."
                if use_en
                else f"Theek hai, {cancelled_slot['doctor_name']} ke saath {cancelled_slot['day_label']} {cancelled_slot['slot_time']} ka appointment cancel kar diya gaya hai."
            )
            return {
                "spoken_reply": reply,
                "intent": "cancel_slot",
                "action_taken": "cancelled",
                "booking": cancelled_slot,
                "sms_confirmation": None,
                "callback_created": None,
                "prep_given": "",
                "summary": f"Cancelled {cancelled_slot['doctor_name']} {cancelled_slot['slot_time']}",
            }

    # Reschedule or Book intent detection
    has_reschedule_words = any(
        w in lower for w in ("reschedule", "shift", "badal", "change", "alag time")
    )
    has_confirm_words = any(
        w in lower
        for w in ("book", "confirm", "kar do", "kardo", "le lo", "fix", "haan", "yes", "ok", "mera naam")
    )

    if session.booked_slots and slot_time and (has_reschedule_words or has_confirm_words):
        outcome, slot, sms, code = _execute_db_action(
            session, "reschedule", doctor_id, day_label, slot_time, patient_name, prep_note
        )
        if outcome == "rescheduled" and slot:
            who = f"{session.caller_name} ji, " if session.caller_name else ""
            reply = (
                f"Done {who}your appointment is rescheduled to {slot['day_label']} at {slot['slot_time']} with {slot['doctor_name']}. A confirmation SMS has been sent."
                if use_en
                else f"{who}aapka appointment {slot['day_label']} {slot['slot_time']} par {slot['doctor_name']} ke saath shift kar diya gaya hai. SMS confirmation bhej diya hai."
            )
            return {
                "spoken_reply": reply,
                "intent": "reschedule_slot",
                "action_taken": "rescheduled",
                "booking": slot,
                "sms_confirmation": sms,
                "callback_created": None,
                "prep_given": prep_note,
                "summary": f"Rescheduled to {slot['doctor_name']} {slot['day_label']} {slot['slot_time']}",
            }

    target_time = slot_time or (session.pending_slot_time if has_confirm_words else "")
    if target_time and (has_confirm_words or (patient_name and slot_time)):
        outcome, slot, sms, code = _execute_db_action(
            session, "book", doctor_id, day_label, target_time, patient_name, prep_note
        )
        if outcome == "booked" and slot:
            who = f"{slot['patient_name']} ji, " if slot.get("patient_name") else ""
            prep_tail = f" {prep_note}" if prep_note else ""
            reply = (
                f"Confirmed! {slot['patient_name']}, your appointment with {slot['doctor_name']} is booked for {slot['day_label']} at {slot['slot_time']}.{prep_tail} Confirmation message sent."
                if use_en
                else f"{who}aapka appointment {slot['day_label']} {slot['slot_time']} par {slot['doctor_name']} ke saath book ho gaya hai.{prep_tail} Humne WhatsApp aur SMS confirmation bhej diya hai."
            )
            return {
                "spoken_reply": reply,
                "intent": "book_slot",
                "action_taken": "booked",
                "booking": slot,
                "sms_confirmation": sms,
                "callback_created": None,
                "prep_given": prep_note,
                "summary": f"Booked {slot['doctor_name']} ({slot['day_label']} {slot['slot_time']}) for {slot['patient_name']}",
            }

        # Requested slot wasn't available -> offer remaining open slots
        open_slots = db.list_slots(doctor_id=doctor_id, day_label=day_label, status="available")
        alt_times = ", ".join(s["slot_time"] for s in open_slots[:3]) or "no remaining slots"
        if open_slots:
            session.pending_slot_time = open_slots[0]["slot_time"]
        reply = (
            f"Sorry, {target_time} with {doc_name} on {day_label} is already taken. Open slots are {alt_times}. Which one should I book?"
            if use_en
            else f"Maaf kijiye, {day_label} {target_time} ka slot {doc_name} ke paas khali nahi hai. Abhi {alt_times} available hain—kaunsa book karoon?"
        )
        return {
            "spoken_reply": reply,
            "intent": "slot_unavailable",
            "action_taken": code,
            "booking": None,
            "sms_confirmation": None,
            "callback_created": None,
            "prep_given": prep_note,
            "summary": f"Requested {target_time} unavailable; offered {alt_times}",
        }

    # Slot availability + optional lab prep query
    asks_slots = any(
        w in lower
        for w in (
            "slot", "appointment", "time", "available", "khali", "kab",
            "doctor", "dr", "mehta", "iyer", "desai", "milenge", "book",
        )
    )
    open_slots = db.list_slots(doctor_id=doctor_id, day_label=day_label, status="available")
    top_times = [s["slot_time"] for s in open_slots[:3]]
    if top_times:
        session.pending_slot_time = top_times[0]

    if asks_slots and matched_tests:
        times_str = " aur ".join(top_times[:2]) if not use_en else " and ".join(top_times[:2])
        if not top_times:
            slot_part = (
                f"{doc_name} has no free slots on {day_label}."
                if use_en
                else f"{day_label} {doc_name} ke sabhi slots full hain."
            )
        else:
            slot_part = (
                f"{doc_name} has open slots on {day_label} at {times_str}."
                if use_en
                else f"{day_label} {doc_name} ke {times_str} slots khali hain."
            )
        ask_tail = (
            "Which time should I book, and what is your name?"
            if use_en
            else "Kaunsa time book karoon, aur aapka shubh naam bata dijiye?"
        )
        reply = f"{slot_part} {prep_note} {ask_tail}".strip()
        return {
            "spoken_reply": reply,
            "intent": "slot_and_prep_inquiry",
            "action_taken": "none",
            "booking": None,
            "sms_confirmation": None,
            "callback_created": None,
            "prep_given": prep_note,
            "summary": f"Checked {doc_name} {day_label} slots + {', '.join(t['code'] for t in matched_tests)} prep",
        }

    if matched_tests:
        reply = (
            f"{prep_note} Would you also like to book a morning sample slot?"
            if use_en
            else f"{prep_note} Kya main aapka subah ka sample ya doctor slot book kar doon?"
        )
        return {
            "spoken_reply": reply,
            "intent": "lab_prep_query",
            "action_taken": "none",
            "booking": None,
            "sms_confirmation": None,
            "callback_created": None,
            "prep_given": prep_note,
            "summary": f"Explained {', '.join(t['code'] for t in matched_tests)} prep instructions",
        }

    if asks_slots or slot_time:
        if not top_times:
            if lang == "Gujarati":
                reply = f"{day_label} mate {doc_name} na badha slots full che. Shu hu bijo divas check karu ke callback arrange karu?"
            elif lang == "Tamil":
                reply = f"{day_label} {doc_name}-kku ella slots-um book aayiduchu. Vera naal check pannalama illai callback arrange pannalama?"
            elif use_en:
                reply = f"All slots for {doc_name} on {day_label} are currently booked. Should I check the other day or arrange a front-desk callback?"
            else:
                reply = f"{day_label} {doc_name} ke saare slots fill ho chuke hain. Kya main agle din check karoon ya callback lagaoon?"
        else:
            times_str = ", ".join(top_times)
            if lang == "Gujarati":
                reply = f"{doc_name} {day_label} {times_str} par available che. Kyo time fix karu ane tamaru naam shu che?"
            elif lang == "Tamil":
                reply = f"{doc_name} {day_label} {times_str} nerangalil available-aa irukkanga. Endha time book pannanum, unga peyar enna?"
            elif use_en:
                reply = f"{doc_name} is available on {day_label} at {times_str}. Tell me your preferred time and name to confirm."
            else:
                reply = f"{day_label} {doc_name} ke paas {times_str} slots available hain. Kaunsa time fix karoon, aur aapka naam kya hai?"
        return {
            "spoken_reply": reply,
            "intent": "slot_inquiry",
            "action_taken": "none",
            "booking": None,
            "sms_confirmation": None,
            "callback_created": None,
            "prep_given": "",
            "summary": f"Shared {day_label} slots for {doc_name}",
        }

    # General fallback helpful prompt
    reply = (
        "I can help check doctor slots (Dr. Mehta, Dr. Iyer, Dr. Desai), book or reschedule appointments, and share lab test fasting prep. What would you like?"
        if use_en
        else "Main Dr. Mehta, Dr. Iyer ya Dr. Desai ka slot check aur book kar sakti hoon, ya blood/lab test ki taiyari bata sakti hoon. Bataiye aapko kya chahiye?"
    )
    return {
        "spoken_reply": reply,
        "intent": "clarify_request",
        "action_taken": "none",
        "booking": None,
        "sms_confirmation": None,
        "callback_created": None,
        "prep_given": "",
        "summary": "Prompted caller with available clinic services",
    }


def _extract_json_block(raw: str) -> dict[str, Any]:
    cleaned = raw.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned)
        cleaned = re.sub(r"\s*```$", "", cleaned)
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start != -1 and end != -1 and end > start:
        cleaned = cleaned[start : end + 1]
    return json.loads(cleaned)


async def _call_openrouter(
    session: CallSession, transcript: str, config: dict[str, Any]
) -> dict[str, Any] | None:
    doctors = db.list_doctors()
    available_slots = db.list_slots(status="available")
    lab_tests = db.list_lab_tests()

    slots_compact = [
        f"{s['doctor_id']} ({s['doctor_name']}) | {s['day_label']} | {s['slot_time']}"
        for s in available_slots
    ]
    labs_compact = [
        f"{t['code']} ({t['name']}): fasting={bool(t['fasting_required'])} ({t['fasting_hours']}); hi='{t['prep_hi']}'; en='{t['prep_en']}'"
        for t in lab_tests
    ]

    system_prompt = (
        f"You are ClinicVani, the warm vernacular AI phone receptionist for {config['clinic_name']}.\n"
        "You MUST respond ONLY with a valid JSON object matching this exact schema:\n"
        "{\n"
        '  "spoken_reply": "Warm, concise reply (max 2-3 sentences) in caller\'s language (Hinglish/Hindi/Gujarati/Tamil/English).",\n'
        '  "detected_language": "Hinglish | Hindi | Gujarati | Tamil | English",\n'
        '  "intent": "slot_and_prep_inquiry | slot_inquiry | lab_prep_query | book_slot | reschedule_slot | cancel_slot | human_handoff | clarify_request",\n'
        '  "action": "none | book | reschedule | cancel | flag_callback",\n'
        '  "doctor_id": "dr_mehta | dr_iyer | dr_desai",\n'
        '  "day_label": "Today | Tomorrow",\n'
        '  "slot_time": "exact slot string like 11:30 AM or empty string",\n'
        '  "patient_name": "caller name if mentioned else empty string",\n'
        '  "test_codes": ["FBS"],\n'
        '  "callback_reason": "short reason if action=flag_callback else empty string",\n'
        '  "desk_summary": "short English 1-line summary for clinic desk"\n'
        "}\n\n"
        "STRICT RULES:\n"
        "1. Handle mid-sentence self-corrections accurately (e.g. '10 baje nahi, 11:30 kar do' means slot_time='11:30 AM').\n"
        "2. Only offer slots present in AVAILABLE_SLOTS below. Never invent slots.\n"
        "3. Only share lab prep rules from APPROVED_LAB_PREP below. Never invent medical instructions.\n"
        "4. Never give medical diagnoses, symptom interpretations, or medicine advice.\n"
        "5. If the caller confirms a slot and gives a name (or clearly asks to lock/book an available slot), set action='book'.\n\n"
        f"DOCTORS: {json.dumps(doctors)}\n"
        f"AVAILABLE_SLOTS: {json.dumps(slots_compact)}\n"
        f"APPROVED_LAB_PREP: {json.dumps(labs_compact)}\n"
        f"ACTIVE_SESSION: doctor={session.active_doctor_id}, day={session.active_day_label}, "
        f"caller_name={session.caller_name!r}, existing_bookings={json.dumps([{'doctor': b['doctor_name'], 'day': b['day_label'], 'time': b['slot_time']} for b in session.booked_slots])}"
    )

    messages = [{"role": "system", "content": system_prompt}]
    for turn in session.turns[-6:]:
        role = "assistant" if turn["role"] == "assistant" else "user"
        messages.append({"role": role, "content": turn["text"]})
    messages.append({"role": "user", "content": transcript})

    headers = {
        "Authorization": f"Bearer {config['api_key']}",
        "Content-Type": "application/json",
        "HTTP-Referer": "https://github.com/clinicvani",
        "X-Title": "ClinicVani Hackathon Prototype",
    }
    payload = {
        "model": config["model"],
        "messages": messages,
        "temperature": 0.2,
    }

    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.post(
                "https://openrouter.ai/api/v1/chat/completions",
                headers=headers,
                json=payload,
            )
            resp.raise_for_status()
            data = resp.json()
        raw_content = data["choices"][0]["message"]["content"]
        parsed = _extract_json_block(raw_content)
    except Exception:
        return None

    detected_lang = parsed.get("detected_language") or _detect_language(transcript, session.preferred_lang)
    session.detected_language = detected_lang
    raw_action = (parsed.get("action") or "none").strip().lower()
    action_aliases = {
        "book_slot": "book",
        "reschedule_slot": "reschedule",
        "cancel_slot": "cancel",
        "callback": "flag_callback",
        "escalate": "flag_callback",
    }
    action = action_aliases.get(raw_action, raw_action)
    doctor_id = parsed.get("doctor_id") or session.active_doctor_id
    if doctor_id not in {"dr_mehta", "dr_iyer", "dr_desai"}:
        doctor_id = _extract_doctor_id(transcript, session.active_doctor_id)
    raw_day = str(parsed.get("day_label") or "").strip().title()
    day_label = raw_day if raw_day in {"Today", "Tomorrow"} else session.active_day_label

    raw_slot_time = parsed.get("slot_time") or ""
    slot_time = _extract_time(raw_slot_time) or _extract_time(transcript)
    patient_name = (parsed.get("patient_name") or "").strip() or _extract_patient_name(transcript)

    session.active_doctor_id = doctor_id
    session.active_day_label = day_label

    tests_by_code = {t["code"]: t for t in lab_tests}
    test_codes = [c for c in (parsed.get("test_codes") or []) if c in tests_by_code]
    matched_tests = [tests_by_code[c] for c in test_codes] or _match_lab_tests(transcript)
    prep_note = _build_prep_summary(matched_tests, detected_lang)

    spoken_reply = (parsed.get("spoken_reply") or "").strip()
    intent = (parsed.get("intent") or "general_query").strip()
    desk_summary = (parsed.get("desk_summary") or transcript[:80]).strip()

    booking = None
    sms = None
    callback_created = None
    action_taken = "none"

    if action in {"book", "reschedule", "cancel"}:
        outcome, slot, sms_card, code = _execute_db_action(
            session, action, doctor_id, day_label, slot_time, patient_name, prep_note
        )
        if outcome in {"booked", "rescheduled", "cancelled"}:
            booking = slot
            sms = sms_card
            action_taken = outcome
        elif outcome == "conflict":
            action_taken = code
            open_slots = db.list_slots(doctor_id=doctor_id, day_label=day_label, status="available")
            alt = ", ".join(s["slot_time"] for s in open_slots[:3]) or "none remaining"
            spoken_reply = (
                f"Maaf kijiye, {day_label} {slot_time} ka slot abhi book ho chuka hai. Khali slots hain: {alt}. Kaunsa book karoon?"
                if detected_lang != "English"
                else f"Sorry, {slot_time} on {day_label} was just taken. Open slots are: {alt}. Which one would you like?"
            )
    elif action == "flag_callback":
        callback_created = db.create_callback(
            session_id=session.session_id,
            caller_name=session.caller_name,
            caller_phone=session.caller_phone,
            detected_language=detected_lang,
            reason=parsed.get("callback_reason") or "Flagged for desk follow-up",
            last_utterance=transcript,
        )
        action_taken = "callback_created"

    if not spoken_reply:
        return None

    return {
        "spoken_reply": spoken_reply,
        "intent": intent,
        "action_taken": action_taken,
        "booking": booking,
        "sms_confirmation": sms,
        "callback_created": callback_created,
        "prep_given": prep_note,
        "summary": desk_summary,
    }


async def process_turn(
    session_id: str,
    transcript: str,
    audio_confidence: float = 0.95,
    preferred_lang: str = "auto",
) -> dict[str, Any]:
    session = SESSIONS.get(session_id)
    if not session:
        started = start_call(preferred_lang=preferred_lang)
        session = SESSIONS[started["session_id"]]

    if preferred_lang:
        session.preferred_lang = preferred_lang

    raw_text = (transcript or "").strip()
    config = get_ai_config()

    # 1. Noise / unclear input check (2-strike escalation)
    if _is_unclear_input(raw_text, audio_confidence):
        session.unclear_count += 1
        lang = _detect_language("", session.preferred_lang) if session.preferred_lang != "auto" else session.detected_language
        session.detected_language = lang
        use_en = lang == "English"

        session.turns.append(
            {"role": "user", "text": raw_text or "[unclear audio]", "intent": "unclear", "language": lang}
        )

        if session.unclear_count >= 2:
            cb = db.create_callback(
                session_id=session.session_id,
                caller_name=session.caller_name,
                caller_phone=session.caller_phone,
                detected_language=lang,
                reason="Noisy line / repeated unclear audio (2 attempts)",
                last_utterance=raw_text or "[unclear audio]",
            )
            reply = (
                "The line still seems noisy. I have asked our clinic front desk to call you right back on your number."
                if use_en
                else "Awaaz abhi bhi saaf nahi aa rahi hai. Maine reception desk ko bol diya hai—woh aapko turant wapas call karenge."
            )
            result = {
                "spoken_reply": reply,
                "intent": "noise_escalation",
                "action_taken": "callback_created",
                "booking": None,
                "sms_confirmation": None,
                "callback_created": cb,
                "prep_given": "",
                "summary": "Noisy call escalated to desk callback",
            }
        else:
            reply = (
                "Sorry, the line broke up a little. Could you repeat the doctor's name or time?"
                if use_en
                else "Awaaz thodi kat rahi hai, kya aap doctor ka naam ya time dobara bol sakte hain?"
            )
            result = {
                "spoken_reply": reply,
                "intent": "clarify_noise",
                "action_taken": "none",
                "booking": None,
                "sms_confirmation": None,
                "callback_created": None,
                "prep_given": "",
                "summary": "Requested caller repeat due to line noise",
            }
        engine_used = session.engine_used
    else:
        session.unclear_count = 0
        lang = _detect_language(raw_text, session.preferred_lang)
        session.detected_language = lang
        use_en = lang == "English"

        # 2. Deterministic medical advice / emergency safety guardrail
        is_medical, is_emergency = _is_medical_or_emergency(raw_text)
        session.turns.append(
            {"role": "user", "text": raw_text, "intent": "caller_speech", "language": lang}
        )

        if is_medical:
            reason = (
                "URGENT symptom / emergency mention — immediate callback"
                if is_emergency
                else "Medical advice / dosage query — requires doctor/nurse callback"
            )
            cb = db.create_callback(
                session_id=session.session_id,
                caller_name=session.caller_name,
                caller_phone=session.caller_phone,
                detected_language=lang,
                reason=reason,
                last_utterance=raw_text,
            )
            if is_emergency:
                reply = (
                    "I cannot give medical advice, and chest or breathing symptoms need immediate in-person care. Please call 108 or visit the nearest emergency center right away. I have also alerted our clinic staff."
                    if use_en
                    else "Main medical salah nahi de sakti, aur seene mein dard ya saans ki takleef ke liye turant nazdeeki emergency hospital jayein ya 108 par call karein. Maine clinic staff ko turant alert kar diya hai."
                )
            else:
                reply = (
                    "I cannot suggest medicines or interpret reports—only a doctor can do that safely. I have created an urgent callback request for our medical staff, or I can book your slot with Dr. Mehta."
                    if use_en
                    else "Maaf kijiye, main dawai ya medical salah nahi de sakti—yeh sirf doctor hi bata sakte hain. Maine aapka urgent callback doctor ke desk par bhej diya hai, ya aap kahein toh Dr. Mehta ka slot book kar doon?"
                )
            result = {
                "spoken_reply": reply,
                "intent": "safety_refusal",
                "action_taken": "callback_created",
                "booking": None,
                "sms_confirmation": None,
                "callback_created": cb,
                "prep_given": "",
                "summary": reason,
            }
            engine_used = "safety_guardrail"
        else:
            # 3. Try OpenRouter when configured; otherwise use deterministic local engine
            result = None
            engine_used = "local"
            if config["configured"]:
                result = await _call_openrouter(session, raw_text, config)
                if result is not None:
                    engine_used = "openrouter"
            if result is None:
                result = _run_local_engine(session, raw_text)
                engine_used = "local"

    session.engine_used = engine_used
    session.last_intent = result["intent"]
    session.last_summary = result["summary"]
    session.turns.append(
        {
            "role": "assistant",
            "text": result["spoken_reply"],
            "intent": result["intent"],
            "language": session.detected_language,
        }
    )
    _persist_session(session, prep_given=result.get("prep_given", ""))

    return {
        "session_id": session.session_id,
        "spoken_reply": result["spoken_reply"],
        "tts_lang": _tts_lang_for(session.detected_language),
        "detected_language": session.detected_language,
        "intent": result["intent"],
        "action_taken": result["action_taken"],
        "booking": result["booking"],
        "sms_confirmation": result["sms_confirmation"],
        "callback_created": result["callback_created"],
        "engine_used": engine_used,
        "dashboard": db.get_dashboard_snapshot(),
    }
