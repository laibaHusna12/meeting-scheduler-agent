"""
External Calendar Service (Mock Outlook)
Runs on port 8001. Requires API Key. Has a failure mode.
"""
import hashlib
import random
import time
import uuid
from datetime import datetime
from fastapi import FastAPI, HTTPException, Header, Request
from pydantic import BaseModel
import db

app = FastAPI(title="External Calendar Service")

# Settings
EXT_API_KEY = "ext_secret_key_123"
FAIL_RATE = 0.10   # 0% for demo (set back to 0.10 after demo for assignment)
SLOW_RATE = 0.20  # 20% chance to be slow

# --- Helper: Verify API Key ---
def verify_api_key(x_api_key: str = Header(None)):
    if not x_api_key:
        raise HTTPException(status_code=401, detail="Missing API Key")
    
    hashed = hashlib.sha256(x_api_key.encode()).hexdigest()
    with db.get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT client_name FROM ext.ApiKeys WHERE api_key_hash = ?", hashed)
        if not cursor.fetchone():
            raise HTTPException(status_code=403, detail="Invalid API Key")

# --- Helper: Simulate bad day ---
def simulate_failure():
    if random.random() < FAIL_RATE:
        raise HTTPException(status_code=503, detail="Service Unavailable (Simulated)")
    if random.random() < SLOW_RATE:
        time.sleep(random.uniform(1.0, 3.0)) # slow down

# --- Models ---
class EventCreate(BaseModel):
    title: str
    organizer_id: str
    start_time: str
    end_time: str
    attendees: list[str]
    room_name: str = None
    request_id: str = None

class EventMove(BaseModel):
    new_start_time: str
    new_end_time: str

# --- Endpoints ---


@app.post("/events")
async def create_event(event: EventCreate, x_api_key: str = Header(None)):
    verify_api_key(x_api_key)
    simulate_failure()
    
    req_id = event.request_id or str(uuid.uuid4())
    
    # RULE CHECK: Friday after 12pm
    start_dt = datetime.fromisoformat(event.start_time)
    if start_dt.weekday() == 4 and start_dt.hour >= 12:
        return {"ok": False, "error": "Cannot book: Meetings on Friday must end by 12:00."}
    
    try:
        with db.get_connection() as conn:
            cursor = conn.cursor()
            # Insert event as DRAFT
            cursor.execute("""
                INSERT INTO ext.CalendarEvents (title, organizer_id, start_time, end_time, room_name, status, request_id)
                OUTPUT INSERTED.event_id
                VALUES (?, ?, ?, ?, ?, 'draft', ?)
            """, event.title, event.organizer_id, event.start_time, event.end_time, event.room_name, req_id)
            event_id = cursor.fetchone()[0]
            
            # Insert organizer first
            cursor.execute("""
                INSERT INTO ext.CalendarAttendees (event_id, person_id, status)
                VALUES (?, ?, 'organizer')
            """, event_id, event.organizer_id)

            # Insert other attendees
            for person in event.attendees:
                if person != event.organizer_id:
                    cursor.execute("""
                        INSERT INTO ext.CalendarAttendees (event_id, person_id, status)
                        VALUES (?, ?, 'invited')
                    """, event_id, person)
            conn.commit()
            return {"ok": True, "event_id": event_id, "status": "draft", "request_id": req_id}
    except Exception as e:
        return {"ok": False, "error": str(e)}

@app.post("/events/{event_id}/approve")
async def approve_event(event_id: int, x_api_key: str = Header(None)):
    verify_api_key(x_api_key)
    simulate_failure()
    
    with db.get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("UPDATE ext.CalendarEvents SET status = 'confirmed' WHERE event_id = ? AND status = 'draft'", event_id)
        conn.commit()
        if cursor.rowcount == 0:
            raise HTTPException(status_code=404, detail="Draft event not found")
    return {"ok": True, "event_id": event_id, "status": "confirmed"}

@app.get("/events")
async def list_events(person_id: str, x_api_key: str = Header(None)):
    verify_api_key(x_api_key)
    simulate_failure()
    
    with db.get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("""
            SELECT e.event_id, e.title, e.start_time, e.end_time, e.room_name, e.status
            FROM ext.CalendarEvents e
            JOIN ext.CalendarAttendees a ON e.event_id = a.event_id
            WHERE a.person_id = ?
        """, person_id)
        rows = cursor.fetchall()
        
        events = []
        for r in rows:
            # Get all attendees for this event
            cursor.execute("SELECT person_id FROM ext.CalendarAttendees WHERE event_id = ?", r.event_id)
            atts = [x.person_id for x in cursor.fetchall()]
            
            events.append({
                "event_id": r.event_id, 
                "title": r.title, 
                "start": r.start_time.isoformat(), 
                "end": r.end_time.isoformat(), 
                "room": r.room_name, 
                "status": r.status,
                "attendees": atts
            })
        return {"ok": True, "events": events}

@app.post("/events/{event_id}/move")
async def move_event(event_id: int, move: EventMove, x_api_key: str = Header(None)):
    verify_api_key(x_api_key)
    simulate_failure()
    with db.get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("""
            UPDATE ext.CalendarEvents 
            SET start_time = ?, end_time = ? 
            WHERE event_id = ? AND status != 'cancelled'
        """, move.new_start_time, move.new_end_time, event_id)
        conn.commit()
        if cursor.rowcount == 0:
            raise HTTPException(status_code=404, detail="Event not found or cancelled")
    return {"ok": True, "event_id": event_id, "moved_to": move.new_start_time}

@app.post("/events/{event_id}/cancel")
async def cancel_event(event_id: int, x_api_key: str = Header(None)):
    verify_api_key(x_api_key)
    simulate_failure()
    with db.get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("UPDATE ext.CalendarEvents SET status = 'cancelled' WHERE event_id = ?", event_id)
        conn.commit()
    return {"ok": True, "event_id": event_id, "status": "cancelled"}

@app.get("/health")
async def health_check():
    """Lightweight liveness probe — no auth, no failure simulation."""
    return {"status": "ok", "service": "External Calendar", "time": datetime.now().isoformat()}


if __name__ == "__main__":
    import uvicorn
    print("Starting External Calendar Service on port 8001...")
    uvicorn.run(app, host="0.0.0.0", port=8001)