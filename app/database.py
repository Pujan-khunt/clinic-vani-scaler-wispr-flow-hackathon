"""SQLite persistence and deterministic clinic seed data for ClinicVani."""

from __future__ import annotations

import json
import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

DEFAULT_DB_PATH = Path(__file__).resolve().parent.parent / "data" / "clinicvani.db"

SLOT_TIMES = [
    "09:30 AM",
    "10:00 AM",
    "10:30 AM",
    "11:00 AM",
    "11:30 AM",
    "05:30 PM",
    "06:00 PM",
]

SEED_DOCTORS = [
    {
        "id": "dr_mehta",
        "name": "Dr. Rajesh Mehta",
        "specialty": "General Physician & Diabetologist",
        "languages": "Hindi, Gujarati, English",
        "fee_inr": 400,
    },
    {
        "id": "dr_iyer",
        "name": "Dr. Kavita Iyer",
        "specialty": "Gynecologist & Maternal Care",
        "languages": "Tamil, Hindi, English",
        "fee_inr": 500,
    },
    {
        "id": "dr_desai",
        "name": "Dr. Arjun Desai",
        "specialty": "Pediatrician",
        "languages": "Gujarati, Hindi, English",
        "fee_inr": 450,
    },
]

# Pre-seeded slots to make the dashboard look realistic while keeping
# Dr. Mehta's Tomorrow 10:00 AM and 11:30 AM available for the core demo flow.
SEED_SLOT_OVERRIDES: dict[tuple[str, str, str], tuple[str, str, str, str]] = {
    ("dr_mehta", "Today", "09:30 AM"): (
        "booked",
        "Suresh Patel",
        "+91 98250 11223",
        "Routine sugar follow-up",
    ),
    ("dr_mehta", "Today", "10:30 AM"): (
        "walkin_blocked",
        "",
        "",
        "Walk-in rush buffer",
    ),
    ("dr_mehta", "Tomorrow", "09:30 AM"): (
        "booked",
        "Anita Shah",
        "+91 98790 44510",
        "BP checkup",
    ),
    ("dr_iyer", "Today", "10:00 AM"): (
        "booked",
        "Priya Nair",
        "+91 98401 33219",
        "ANC consultation",
    ),
    ("dr_desai", "Today", "05:30 PM"): (
        "walkin_blocked",
        "",
        "",
        "Evening walk-in OPD",
    ),
}

SEED_LAB_TESTS = [
    {
        "code": "FBS",
        "name": "Fasting Blood Sugar (FBS)",
        "aliases": "fasting sugar,blood sugar,sugar test,glucose,blood test,khali pet,diabetes test",
        "price_inr": 150,
        "fasting_required": 1,
        "fasting_hours": "8-10 hours",
        "prep_hi": "Fasting Blood Sugar ke liye 8 se 10 ghante khali pet aana hoga. Sirf saaf paani pee sakte hain; chai, coffee ya nashta na karein.",
        "prep_en": "Requires 8-10 hours overnight fasting. Plain water is allowed; avoid tea, coffee, milk, or breakfast before sample collection.",
        "report_tat": "Same day by 4:00 PM",
    },
    {
        "code": "LIPID",
        "name": "Lipid Profile",
        "aliases": "lipid,cholesterol,triglyceride,heart test,fat profile",
        "price_inr": 550,
        "fasting_required": 1,
        "fasting_hours": "10-12 hours",
        "prep_hi": "Lipid Profile ke liye 10 se 12 ghante khali pet rehna zaroori hai. Sirf paani pee sakte hain, aur pichle 24 ghante mein alcohol ya heavy fried khana avoid karein.",
        "prep_en": "Requires 10-12 hours fasting (water only). Avoid alcohol and heavy oily meals for 24 hours prior.",
        "report_tat": "Same day by 6:00 PM",
    },
    {
        "code": "THYROID",
        "name": "Thyroid Profile (T3, T4, TSH)",
        "aliases": "thyroid,tsh,t3,t4",
        "price_inr": 450,
        "fasting_required": 0,
        "fasting_hours": "No fasting needed",
        "prep_hi": "Thyroid (TSH) test ke liye khali pet aana zaroori nahi hai. Subah ki thyroid goli sample dene ke baad lein toh behtar hota hai.",
        "prep_en": "No fasting required. Ideally give your blood sample in the morning before taking your daily thyroid tablet.",
        "report_tat": "Same day by 6:00 PM",
    },
    {
        "code": "HBA1C",
        "name": "HbA1c (3-Month Average Sugar)",
        "aliases": "hba1c,a1c,3 month sugar,three month sugar,average sugar",
        "price_inr": 480,
        "fasting_required": 0,
        "fasting_hours": "No fasting needed",
        "prep_hi": "HbA1c test ke liye khali pet aane ki zaroorat nahi hai; yeh din ke kisi bhi samay ho sakta hai.",
        "prep_en": "No fasting required. Can be taken at any time of the day.",
        "report_tat": "Same day by 5:00 PM",
    },
    {
        "code": "CBC",
        "name": "Complete Blood Count (CBC)",
        "aliases": "cbc,hemoglobin,hb,platelet,blood count",
        "price_inr": 300,
        "fasting_required": 0,
        "fasting_hours": "No fasting needed",
        "prep_hi": "CBC test ke liye khali pet rehna zaroori nahi hai. Sample subah 7:30 baje se shaam 7:00 baje tak kabhi bhi de sakte hain.",
        "prep_en": "No fasting required. Sample can be given any time between 7:30 AM and 7:00 PM.",
        "report_tat": "Within 4 hours",
    },
    {
        "code": "LFT",
        "name": "Liver Function Test (LFT)",
        "aliases": "lft,liver,bilirubin,sgpt,sgot,jaundice",
        "price_inr": 600,
        "fasting_required": 1,
        "fasting_hours": "8-10 hours",
        "prep_hi": "Liver Function Test ke liye 8 se 10 ghante khali pet aana behtar hota hai; sirf saaf paani pee sakte hain.",
        "prep_en": "8-10 hours fasting is recommended for accurate results; plain water is permitted.",
        "report_tat": "Same day by 6:00 PM",
    },
]


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def get_db_path() -> Path:
    override = os.getenv("CLINICVANI_DB_PATH")
    return Path(override) if override else DEFAULT_DB_PATH


@contextmanager
def get_conn() -> Iterator[sqlite3.Connection]:
    db_path = get_db_path()
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path), timeout=10.0)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _create_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS doctors (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            specialty TEXT NOT NULL,
            languages TEXT NOT NULL,
            fee_inr INTEGER NOT NULL
        );

        CREATE TABLE IF NOT EXISTS slots (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            doctor_id TEXT NOT NULL,
            day_label TEXT NOT NULL,
            slot_time TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'available',
            patient_name TEXT NOT NULL DEFAULT '',
            patient_phone TEXT NOT NULL DEFAULT '',
            reason TEXT NOT NULL DEFAULT '',
            updated_at TEXT NOT NULL,
            UNIQUE(doctor_id, day_label, slot_time)
        );

        CREATE TABLE IF NOT EXISTS lab_tests (
            code TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            aliases TEXT NOT NULL,
            price_inr INTEGER NOT NULL,
            fasting_required INTEGER NOT NULL,
            fasting_hours TEXT NOT NULL,
            prep_hi TEXT NOT NULL,
            prep_en TEXT NOT NULL,
            report_tat TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS call_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            session_id TEXT UNIQUE NOT NULL,
            caller_name TEXT NOT NULL DEFAULT '',
            caller_phone TEXT NOT NULL DEFAULT '',
            detected_language TEXT NOT NULL DEFAULT 'Hinglish',
            intent TEXT NOT NULL DEFAULT 'greeting',
            summary TEXT NOT NULL DEFAULT '',
            booked_slot_info TEXT NOT NULL DEFAULT '',
            prep_given TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'in_progress',
            turns_json TEXT NOT NULL DEFAULT '[]',
            engine_used TEXT NOT NULL DEFAULT 'local',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS callbacks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            session_id TEXT NOT NULL,
            caller_name TEXT NOT NULL DEFAULT '',
            caller_phone TEXT NOT NULL DEFAULT '',
            detected_language TEXT NOT NULL DEFAULT 'Hinglish',
            reason TEXT NOT NULL,
            last_utterance TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'open',
            created_at TEXT NOT NULL
        );
        """
    )


def _seed_data(conn: sqlite3.Connection) -> None:
    now = utc_now_iso()
    for doc in SEED_DOCTORS:
        conn.execute(
            """
            INSERT OR IGNORE INTO doctors (id, name, specialty, languages, fee_inr)
            VALUES (?, ?, ?, ?, ?)
            """,
            (doc["id"], doc["name"], doc["specialty"], doc["languages"], doc["fee_inr"]),
        )

    for doc in SEED_DOCTORS:
        for day_label in ("Today", "Tomorrow"):
            for slot_time in SLOT_TIMES:
                override = SEED_SLOT_OVERRIDES.get((doc["id"], day_label, slot_time))
                status, patient_name, patient_phone, reason = (
                    override if override else ("available", "", "", "")
                )
                conn.execute(
                    """
                    INSERT OR IGNORE INTO slots (
                        doctor_id, day_label, slot_time, status,
                        patient_name, patient_phone, reason, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        doc["id"],
                        day_label,
                        slot_time,
                        status,
                        patient_name,
                        patient_phone,
                        reason,
                        now,
                    ),
                )

    for test in SEED_LAB_TESTS:
        conn.execute(
            """
            INSERT OR IGNORE INTO lab_tests (
                code, name, aliases, price_inr, fasting_required,
                fasting_hours, prep_hi, prep_en, report_tat
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                test["code"],
                test["name"],
                test["aliases"],
                test["price_inr"],
                test["fasting_required"],
                test["fasting_hours"],
                test["prep_hi"],
                test["prep_en"],
                test["report_tat"],
            ),
        )


def init_db() -> None:
    with get_conn() as conn:
        _create_schema(conn)
        doctor_count = conn.execute("SELECT COUNT(*) FROM doctors").fetchone()[0]
        if doctor_count == 0:
            _seed_data(conn)


def reset_db() -> None:
    with get_conn() as conn:
        _create_schema(conn)
        conn.executescript(
            """
            DELETE FROM callbacks;
            DELETE FROM call_logs;
            DELETE FROM slots;
            DELETE FROM lab_tests;
            DELETE FROM doctors;
            """
        )
        _seed_data(conn)


def list_doctors() -> list[dict[str, Any]]:
    with get_conn() as conn:
        rows = conn.execute("SELECT * FROM doctors ORDER BY id").fetchall()
        return [dict(r) for r in rows]


def list_slots(
    doctor_id: str | None = None,
    day_label: str | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    query = """
        SELECT s.*, d.name AS doctor_name, d.specialty AS doctor_specialty, d.fee_inr
        FROM slots s
        JOIN doctors d ON d.id = s.doctor_id
        WHERE 1=1
    """
    params: list[Any] = []
    if doctor_id:
        query += " AND s.doctor_id = ?"
        params.append(doctor_id)
    if day_label:
        query += " AND s.day_label = ?"
        params.append(day_label)
    if status:
        query += " AND s.status = ?"
        params.append(status)
    query += " ORDER BY s.day_label, s.doctor_id, s.id"
    with get_conn() as conn:
        rows = conn.execute(query, params).fetchall()
        return [dict(r) for r in rows]


def list_lab_tests() -> list[dict[str, Any]]:
    with get_conn() as conn:
        rows = conn.execute("SELECT * FROM lab_tests ORDER BY code").fetchall()
        return [dict(r) for r in rows]


def book_slot(
    doctor_id: str,
    day_label: str,
    slot_time: str,
    patient_name: str,
    patient_phone: str = "",
    reason: str = "Voice appointment",
) -> tuple[bool, dict[str, Any] | None, str]:
    now = utc_now_iso()
    clean_name = patient_name.strip() or "Walk-in / Voice Caller"
    with get_conn() as conn:
        row = conn.execute(
            """
            SELECT s.*, d.name AS doctor_name, d.fee_inr
            FROM slots s
            JOIN doctors d ON d.id = s.doctor_id
            WHERE s.doctor_id = ? AND s.day_label = ? AND s.slot_time = ?
            """,
            (doctor_id, day_label, slot_time),
        ).fetchone()
        if not row:
            return False, None, "slot_not_found"
        if row["status"] != "available":
            return False, dict(row), f"slot_{row['status']}"

        cur = conn.execute(
            """
            UPDATE slots
            SET status = 'booked',
                patient_name = ?,
                patient_phone = ?,
                reason = ?,
                updated_at = ?
            WHERE id = ? AND status = 'available'
            """,
            (clean_name, patient_phone, reason, now, row["id"]),
        )
        if cur.rowcount == 0:
            return False, dict(row), "slot_conflict"

        updated = conn.execute(
            """
            SELECT s.*, d.name AS doctor_name, d.fee_inr
            FROM slots s
            JOIN doctors d ON d.id = s.doctor_id
            WHERE s.id = ?
            """,
            (row["id"],),
        ).fetchone()
        return True, dict(updated), "booked"


def reschedule_slot(
    old_slot_id: int,
    new_doctor_id: str,
    new_day_label: str,
    new_slot_time: str,
    patient_name: str,
    patient_phone: str = "",
    reason: str = "Voice reschedule",
) -> tuple[bool, dict[str, Any] | None, str]:
    now = utc_now_iso()
    with get_conn() as conn:
        target = conn.execute(
            """
            SELECT s.*, d.name AS doctor_name, d.fee_inr
            FROM slots s
            JOIN doctors d ON d.id = s.doctor_id
            WHERE s.doctor_id = ? AND s.day_label = ? AND s.slot_time = ?
            """,
            (new_doctor_id, new_day_label, new_slot_time),
        ).fetchone()
        if not target:
            return False, None, "slot_not_found"
        if target["status"] != "available":
            return False, dict(target), f"slot_{target['status']}"

        cur = conn.execute(
            """
            UPDATE slots
            SET status = 'booked',
                patient_name = ?,
                patient_phone = ?,
                reason = ?,
                updated_at = ?
            WHERE id = ? AND status = 'available'
            """,
            (patient_name.strip() or "Voice Caller", patient_phone, reason, now, target["id"]),
        )
        if cur.rowcount == 0:
            return False, dict(target), "slot_conflict"

        conn.execute(
            """
            UPDATE slots
            SET status = 'available',
                patient_name = '',
                patient_phone = '',
                reason = '',
                updated_at = ?
            WHERE id = ? AND status = 'booked'
            """,
            (now, old_slot_id),
        )
        updated = conn.execute(
            """
            SELECT s.*, d.name AS doctor_name, d.fee_inr
            FROM slots s
            JOIN doctors d ON d.id = s.doctor_id
            WHERE s.id = ?
            """,
            (target["id"],),
        ).fetchone()
        return True, dict(updated), "rescheduled"


def cancel_slot(slot_id: int) -> tuple[bool, dict[str, Any] | None]:
    now = utc_now_iso()
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM slots WHERE id = ?", (slot_id,)).fetchone()
        if not row or row["status"] != "booked":
            return False, dict(row) if row else None
        conn.execute(
            """
            UPDATE slots
            SET status = 'available',
                patient_name = '',
                patient_phone = '',
                reason = '',
                updated_at = ?
            WHERE id = ?
            """,
            (now, slot_id),
        )
        updated = conn.execute(
            """
            SELECT s.*, d.name AS doctor_name, d.fee_inr
            FROM slots s
            JOIN doctors d ON d.id = s.doctor_id
            WHERE s.id = ?
            """,
            (slot_id,),
        ).fetchone()
        return True, dict(updated)


def toggle_slot_block(slot_id: int) -> tuple[bool, dict[str, Any] | None, str]:
    now = utc_now_iso()
    with get_conn() as conn:
        row = conn.execute(
            """
            SELECT s.*, d.name AS doctor_name, d.fee_inr
            FROM slots s
            JOIN doctors d ON d.id = s.doctor_id
            WHERE s.id = ?
            """,
            (slot_id,),
        ).fetchone()
        if not row:
            return False, None, "slot_not_found"
        if row["status"] == "booked":
            return False, dict(row), "slot_already_booked"

        new_status = "walkin_blocked" if row["status"] == "available" else "available"
        new_reason = "Walk-in rush blocked by desk" if new_status == "walkin_blocked" else ""
        conn.execute(
            """
            UPDATE slots
            SET status = ?, reason = ?, updated_at = ?
            WHERE id = ?
            """,
            (new_status, new_reason, now, slot_id),
        )
        updated = conn.execute(
            """
            SELECT s.*, d.name AS doctor_name, d.fee_inr
            FROM slots s
            JOIN doctors d ON d.id = s.doctor_id
            WHERE s.id = ?
            """,
            (slot_id,),
        ).fetchone()
        return True, dict(updated), new_status


def upsert_call_log(
    session_id: str,
    caller_name: str,
    caller_phone: str,
    detected_language: str,
    intent: str,
    summary: str,
    booked_slot_info: str,
    prep_given: str,
    status: str,
    turns: list[dict[str, Any]],
    engine_used: str,
) -> None:
    now = utc_now_iso()
    turns_json = json.dumps(turns, ensure_ascii=False)
    with get_conn() as conn:
        existing = conn.execute(
            "SELECT id FROM call_logs WHERE session_id = ?", (session_id,)
        ).fetchone()
        if existing:
            conn.execute(
                """
                UPDATE call_logs
                SET caller_name = ?, caller_phone = ?, detected_language = ?,
                    intent = ?, summary = ?, booked_slot_info = ?, prep_given = ?,
                    status = ?, turns_json = ?, engine_used = ?, updated_at = ?
                WHERE session_id = ?
                """,
                (
                    caller_name,
                    caller_phone,
                    detected_language,
                    intent,
                    summary,
                    booked_slot_info,
                    prep_given,
                    status,
                    turns_json,
                    engine_used,
                    now,
                    session_id,
                ),
            )
        else:
            conn.execute(
                """
                INSERT INTO call_logs (
                    session_id, caller_name, caller_phone, detected_language,
                    intent, summary, booked_slot_info, prep_given, status,
                    turns_json, engine_used, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    session_id,
                    caller_name,
                    caller_phone,
                    detected_language,
                    intent,
                    summary,
                    booked_slot_info,
                    prep_given,
                    status,
                    turns_json,
                    engine_used,
                    now,
                    now,
                ),
            )


def create_callback(
    session_id: str,
    caller_name: str,
    caller_phone: str,
    detected_language: str,
    reason: str,
    last_utterance: str,
) -> dict[str, Any]:
    now = utc_now_iso()
    with get_conn() as conn:
        cur = conn.execute(
            """
            INSERT INTO callbacks (
                session_id, caller_name, caller_phone, detected_language,
                reason, last_utterance, status, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, 'open', ?)
            """,
            (
                session_id,
                caller_name or "Unknown Caller",
                caller_phone or "+91-Caller",
                detected_language,
                reason,
                last_utterance,
                now,
            ),
        )
        row = conn.execute("SELECT * FROM callbacks WHERE id = ?", (cur.lastrowid,)).fetchone()
        return dict(row)


def resolve_callback(callback_id: int) -> tuple[bool, dict[str, Any] | None]:
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM callbacks WHERE id = ?", (callback_id,)).fetchone()
        if not row:
            return False, None
        conn.execute("UPDATE callbacks SET status = 'resolved' WHERE id = ?", (callback_id,))
        updated = conn.execute("SELECT * FROM callbacks WHERE id = ?", (callback_id,)).fetchone()
        return True, dict(updated)


def get_dashboard_snapshot() -> dict[str, Any]:
    doctors = list_doctors()
    slots = list_slots()
    lab_tests = list_lab_tests()
    with get_conn() as conn:
        call_rows = conn.execute(
            "SELECT * FROM call_logs ORDER BY id DESC LIMIT 30"
        ).fetchall()
        callback_rows = conn.execute(
            "SELECT * FROM callbacks ORDER BY CASE WHEN status='open' THEN 0 ELSE 1 END, id DESC LIMIT 30"
        ).fetchall()

    call_logs = []
    for row in call_rows:
        item = dict(row)
        try:
            item["turns"] = json.loads(item.pop("turns_json", "[]"))
        except json.JSONDecodeError:
            item["turns"] = []
        call_logs.append(item)

    callbacks = [dict(r) for r in callback_rows]
    voice_booked_count = sum(
        1 for s in slots if s["status"] == "booked" and "Voice" in (s["reason"] or "")
    )
    open_callbacks = sum(1 for c in callbacks if c["status"] == "open")
    calls_handled = len(call_logs)
    est_mins_saved = calls_handled * 4 + voice_booked_count * 2

    return {
        "stats": {
            "calls_handled": calls_handled,
            "voice_bookings": voice_booked_count,
            "open_callbacks": open_callbacks,
            "est_mins_saved": est_mins_saved,
            "available_slots": sum(1 for s in slots if s["status"] == "available"),
        },
        "doctors": doctors,
        "slots": slots,
        "lab_tests": lab_tests,
        "call_logs": call_logs,
        "callbacks": callbacks,
    }
