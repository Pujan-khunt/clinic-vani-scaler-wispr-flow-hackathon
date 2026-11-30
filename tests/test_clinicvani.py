"""Comprehensive automated tests for ClinicVani backend, voice agent, and telephony webhook."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app import database as db
from app import voice_agent as agent
from app.main import app


@pytest.fixture()
def client(tmp_path, monkeypatch):
    db_file = tmp_path / "test_clinicvani.db"
    monkeypatch.setenv("CLINICVANI_DB_PATH", str(db_file))
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    agent.clear_sessions()
    db.reset_db()
    with TestClient(app) as c:
        yield c
    agent.clear_sessions()


def test_root_and_status_without_api_key(client: TestClient):
    home = client.get("/")
    assert home.status_code == 200
    assert "ClinicVani" in home.text

    status = client.get("/api/status")
    assert status.status_code == 200
    body = status.json()
    assert body["ok"] is True
    assert body["ai_configured"] is False
    assert "key not set" in body["key_status"].lower()


def test_multiturn_hinglish_self_correction_and_lab_prep(client: TestClient):
    start = client.post(
        "/api/call/start",
        json={"caller_phone": "+91 98250 77889", "preferred_lang": "auto"},
    )
    assert start.status_code == 200
    session_id = start.json()["session_id"]

    turn1 = client.post(
        "/api/call/turn",
        json={
            "session_id": session_id,
            "transcript": "Kal subah Dr. Mehta ka slot hai kya? Aur blood test ke liye khali pet aana hai?",
        },
    )
    assert turn1.status_code == 200
    reply1 = turn1.json()["spoken_reply"]
    assert "10:00 AM" in reply1 or "11:30 AM" in reply1
    assert "8" in reply1 and "10" in reply1

    turn2 = client.post(
        "/api/call/turn",
        json={
            "session_id": session_id,
            "transcript": "10 baje nahi, 11:30 kar do, mera naam Ramesh hai",
        },
    )
    assert turn2.status_code == 200
    t2 = turn2.json()
    assert t2["action_taken"] == "booked"
    assert t2["booking"]["slot_time"] == "11:30 AM"
    assert t2["booking"]["patient_name"] == "Ramesh"
    assert t2["sms_confirmation"]["slot_time"] == "11:30 AM"

    slots = db.list_slots(doctor_id="dr_mehta", day_label="Tomorrow")
    by_time = {s["slot_time"]: s for s in slots}
    assert by_time["11:30 AM"]["status"] == "booked"
    assert by_time["11:30 AM"]["patient_name"] == "Ramesh"
    assert by_time["10:00 AM"]["status"] == "available"


def test_reschedule_and_cancel_slot(client: TestClient):
    sid = client.post("/api/call/start", json={"preferred_lang": "auto"}).json()["session_id"]

    book = client.post(
        "/api/call/turn",
        json={
            "session_id": sid,
            "transcript": "Kal Dr. Mehta ka 11:30 book kar do, mera naam Ramesh hai",
        },
    )
    assert book.status_code == 200
    assert book.json()["action_taken"] == "booked"

    resched = client.post(
        "/api/call/turn",
        json={
            "session_id": sid,
            "transcript": "Sorry, isko shaam 5:30 baje shift kar do",
        },
    )
    assert resched.status_code == 200
    r_data = resched.json()
    assert r_data["intent"] == "reschedule_slot"
    assert r_data["action_taken"] == "rescheduled"
    assert r_data["booking"]["slot_time"] == "05:30 PM"
    assert r_data["sms_confirmation"]["slot_time"] == "05:30 PM"

    slots = {s["slot_time"]: s for s in db.list_slots(doctor_id="dr_mehta", day_label="Tomorrow")}
    assert slots["11:30 AM"]["status"] == "available"
    assert slots["05:30 PM"]["status"] == "booked"
    assert slots["05:30 PM"]["patient_name"] == "Ramesh"

    cancel = client.post(
        "/api/call/turn",
        json={"session_id": sid, "transcript": "Cancel kar do"},
    )
    assert cancel.status_code == 200
    c_data = cancel.json()
    assert c_data["intent"] == "cancel_slot"
    assert c_data["action_taken"] == "cancelled"

    slots_after = {s["slot_time"]: s for s in db.list_slots(doctor_id="dr_mehta", day_label="Tomorrow")}
    assert slots_after["05:30 PM"]["status"] == "available"


def test_double_booking_conflict_prevention(client: TestClient):
    sid1 = client.post("/api/call/start", json={"preferred_lang": "auto"}).json()["session_id"]
    first = client.post(
        "/api/call/turn",
        json={"session_id": sid1, "transcript": "Kal Dr. Mehta 11:30 book kar do, mera naam Ramesh hai"},
    )
    assert first.json()["action_taken"] == "booked"

    sid2 = client.post("/api/call/start", json={"preferred_lang": "auto"}).json()["session_id"]
    second = client.post(
        "/api/call/turn",
        json={"session_id": sid2, "transcript": "Kal Dr. Mehta 11:30 book kar do, mera naam Anita hai"},
    )
    assert second.status_code == 200
    s2 = second.json()
    assert s2["intent"] == "slot_unavailable"
    assert s2["booking"] is None
    assert "10:00 AM" in s2["spoken_reply"] or "10:30 AM" in s2["spoken_reply"]


def test_walkin_block_updates_live_availability(client: TestClient):
    slots = db.list_slots(doctor_id="dr_mehta", day_label="Tomorrow")
    slot_10am = next(s for s in slots if s["slot_time"] == "10:00 AM")

    res = client.post(f"/api/slots/{slot_10am['id']}/toggle-block")
    assert res.status_code == 200
    assert res.json()["new_state"] == "walkin_blocked"

    start = client.post("/api/call/start", json={"preferred_lang": "auto"})
    sid = start.json()["session_id"]
    turn = client.post(
        "/api/call/turn",
        json={
            "session_id": sid,
            "transcript": "Kal subah Dr. Mehta ke kaunse slots available hain?",
        },
    )
    assert turn.status_code == 200
    assert "10:00 AM" not in turn.json()["spoken_reply"]
    assert "10:30 AM" in turn.json()["spoken_reply"]


def test_medical_safety_guardrail_creates_and_resolves_callback(client: TestClient):
    sid = client.post("/api/call/start", json={"preferred_lang": "auto"}).json()["session_id"]

    turn = client.post(
        "/api/call/turn",
        json={
            "session_id": sid,
            "transcript": "Mere seene mein dard hai, kaunsi goli loon?",
        },
    )
    assert turn.status_code == 200
    body = turn.json()
    assert body["intent"] == "safety_refusal"
    assert body["action_taken"] == "callback_created"
    assert body["booking"] is None
    cb_id = body["callback_created"]["id"]
    assert body["dashboard"]["stats"]["open_callbacks"] == 1

    resolved = client.post(f"/api/callbacks/{cb_id}/resolve")
    assert resolved.status_code == 200
    assert resolved.json()["callback"]["status"] == "resolved"
    assert resolved.json()["dashboard"]["stats"]["open_callbacks"] == 0


def test_two_strike_noise_escalation(client: TestClient):
    sid = client.post("/api/call/start", json={"preferred_lang": "auto"}).json()["session_id"]

    n1 = client.post(
        "/api/call/turn",
        json={"session_id": sid, "transcript": "[noise]", "audio_confidence": 0.1},
    )
    assert n1.status_code == 200
    assert n1.json()["intent"] == "clarify_noise"
    assert n1.json()["action_taken"] == "none"
    assert n1.json()["callback_created"] is None

    n2 = client.post(
        "/api/call/turn",
        json={"session_id": sid, "transcript": "[noise]", "audio_confidence": 0.1},
    )
    assert n2.status_code == 200
    assert n2.json()["intent"] == "noise_escalation"
    assert n2.json()["action_taken"] == "callback_created"
    assert n2.json()["callback_created"] is not None


def test_multilingual_gujarati_tamil_english_queries(client: TestClient):
    sid_gu = client.post("/api/call/start", json={"preferred_lang": "auto"}).json()["session_id"]
    gu = client.post(
        "/api/call/turn",
        json={"session_id": sid_gu, "transcript": "Kaale Dr. Mehta no slot che?"},
    ).json()
    assert gu["detected_language"] == "Gujarati"
    assert gu["tts_lang"] == "gu-IN"
    assert "10:00 AM" in gu["spoken_reply"]

    sid_ta = client.post("/api/call/start", json={"preferred_lang": "auto"}).json()["session_id"]
    ta = client.post(
        "/api/call/turn",
        json={"session_id": sid_ta, "transcript": "Naalai Dr. Iyer slot irukka?"},
    ).json()
    assert ta["detected_language"] == "Tamil"
    assert ta["tts_lang"] == "ta-IN"
    assert "Dr. Kavita Iyer" in ta["spoken_reply"]

    sid_en = client.post("/api/call/start", json={"preferred_lang": "auto"}).json()["session_id"]
    en = client.post(
        "/api/call/turn",
        json={"session_id": sid_en, "transcript": "Is Dr. Mehta free tomorrow at 10 AM?"},
    ).json()
    assert en["detected_language"] == "English"
    assert en["tts_lang"] == "en-IN"
    assert "Dr. Rajesh Mehta" in en["spoken_reply"]


def test_admin_reset_restores_seed_state(client: TestClient):
    sid = client.post("/api/call/start", json={"preferred_lang": "auto"}).json()["session_id"]
    client.post(
        "/api/call/turn",
        json={"session_id": sid, "transcript": "Kal Dr. Mehta 11:30 book kar do, mera naam Ramesh hai"},
    )
    res = client.post("/api/admin/reset")
    assert res.status_code == 200
    dash = res.json()["dashboard"]
    assert dash["stats"]["calls_handled"] == 0
    assert dash["stats"]["voice_bookings"] == 0
    assert dash["stats"]["open_callbacks"] == 0


def test_telephony_webhook(client: TestClient):
    res = client.post(
        "/api/telephony/webhook",
        json={
            "CallSid": "CALL_TEST_9001",
            "From": "+919900011223",
            "SpeechResult": "Kal Dr. Mehta ka 10 baje ka slot book kar do, mera naam Priya hai",
            "Confidence": 0.94,
        },
    )
    assert res.status_code == 200
    data = res.json()
    assert data["session_id"] == "CALL_TEST_9001"
    assert data["action_taken"] == "booked"
    assert "Priya" in data["say"]
