"""FastAPI application and Exotel/Twilio-compatible webhook for ClinicVani."""

from __future__ import annotations

import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from app import database as db
from app import voice_agent as agent

STATIC_DIR = Path(__file__).resolve().parent / "static"


@asynccontextmanager
async def lifespan(_app: FastAPI):
    db.init_db()
    yield


app = FastAPI(
    title="ClinicVani · Vernacular AI Phone Receptionist",
    version="1.0.0",
    lifespan=lifespan,
)
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


class CallStartRequest(BaseModel):
    caller_phone: str = Field(default="+91 98250 77889")
    preferred_lang: str = Field(default="auto")


class CallTurnRequest(BaseModel):
    session_id: str
    transcript: str = Field(default="")
    audio_confidence: float = Field(default=0.95, ge=0.0, le=1.0)
    preferred_lang: str = Field(default="auto")


class CallEndRequest(BaseModel):
    session_id: str


@app.get("/", include_in_schema=False)
async def root() -> FileResponse:
    db.init_db()
    return FileResponse(str(STATIC_DIR / "index.html"))


@app.get("/api/status")
async def get_status() -> dict[str, Any]:
    db.init_db()
    cfg = agent.get_ai_config()
    return {
        "ok": True,
        "clinic_name": cfg["clinic_name"],
        "ai_configured": cfg["configured"],
        "key_status": cfg["key_status"],
        "model": cfg["model"],
        "port": int(os.getenv("PORT", "3000")),
    }


@app.get("/api/dashboard")
async def get_dashboard() -> dict[str, Any]:
    db.init_db()
    return db.get_dashboard_snapshot()


@app.post("/api/call/start")
async def api_call_start(payload: CallStartRequest) -> dict[str, Any]:
    db.init_db()
    return agent.start_call(
        caller_phone=payload.caller_phone,
        preferred_lang=payload.preferred_lang,
    )


@app.post("/api/call/turn")
async def api_call_turn(payload: CallTurnRequest) -> dict[str, Any]:
    db.init_db()
    return await agent.process_turn(
        session_id=payload.session_id,
        transcript=payload.transcript,
        audio_confidence=payload.audio_confidence,
        preferred_lang=payload.preferred_lang,
    )


@app.post("/api/call/end")
async def api_call_end(payload: CallEndRequest) -> dict[str, Any]:
    db.init_db()
    return agent.end_call(payload.session_id)


@app.post("/api/slots/{slot_id}/toggle-block")
async def api_toggle_slot_block(slot_id: int) -> dict[str, Any]:
    db.init_db()
    ok, slot, state = db.toggle_slot_block(slot_id)
    if not ok:
        status_code = 404 if state == "slot_not_found" else 409
        raise HTTPException(status_code=status_code, detail=state)
    return {"ok": True, "slot": slot, "new_state": state, "dashboard": db.get_dashboard_snapshot()}


@app.post("/api/callbacks/{callback_id}/resolve")
async def api_resolve_callback(callback_id: int) -> dict[str, Any]:
    db.init_db()
    ok, cb = db.resolve_callback(callback_id)
    if not ok:
        raise HTTPException(status_code=404, detail="callback_not_found")
    return {"ok": True, "callback": cb, "dashboard": db.get_dashboard_snapshot()}


@app.post("/api/admin/reset")
async def api_admin_reset() -> dict[str, Any]:
    agent.clear_sessions()
    db.reset_db()
    return {"ok": True, "dashboard": db.get_dashboard_snapshot()}


@app.post("/api/telephony/webhook")
async def telephony_webhook(request: Request) -> dict[str, Any]:
    """Accepts Exotel/Twilio-style webhook payloads (JSON or form-encoded)."""
    db.init_db()
    content_type = request.headers.get("content-type", "")
    if "application/json" in content_type:
        data = await request.json()
    else:
        form = await request.form()
        data = dict(form)

    call_sid = str(data.get("CallSid") or "").strip()
    caller_from = str(data.get("From") or "+91 98250 77889").strip()
    speech_result = str(data.get("SpeechResult") or "").strip()
    try:
        confidence = float(data.get("Confidence") or 0.95)
    except (TypeError, ValueError):
        confidence = 0.95

    if call_sid and call_sid in agent.SESSIONS:
        session_id = call_sid
    else:
        started = agent.start_call(caller_phone=caller_from)
        session_id = started["session_id"]
        if call_sid:
            sess = agent.SESSIONS.pop(session_id)
            sess.session_id = call_sid
            agent.SESSIONS[call_sid] = sess
            session_id = call_sid

        if not speech_result:
            return {
                "session_id": session_id,
                "say": started["spoken_reply"],
                "language": started["tts_lang"],
                "hangup": False,
                "action_taken": "greeting",
            }

    turn = await agent.process_turn(
        session_id=session_id,
        transcript=speech_result,
        audio_confidence=confidence,
    )
    return {
        "session_id": session_id,
        "say": turn["spoken_reply"],
        "language": turn["tts_lang"],
        "hangup": turn["action_taken"] in {"booked", "cancelled"} and False,
        "action_taken": turn["action_taken"],
    }
