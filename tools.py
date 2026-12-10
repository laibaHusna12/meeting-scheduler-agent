"""
Level 2 Tools - Database Version
All data is now fetched from SQL Server (SchedulerDB).
"""
import json
import os
import re
import numpy as np
from rank_bm25 import BM25Okapi
from datetime import datetime, timedelta, date as date_cls
from sentence_transformers import SentenceTransformer
import db  # Import our database connection

# --- SETTINGS FOR PART 8 ---
USE_EXTERNAL_CALENDAR = os.getenv("USE_EXTERNAL_CALENDAR", "false").lower() == "true"
EXTERNAL_API_KEY = "ext_secret_key_123"
EXTERNAL_BASE_URL = "http://localhost:8001"

# --- Global Settings (Fixed for testing) ---
NOW = datetime(2026, 11, 16, 8, 30)  # Fixed "today"
WORK_START = datetime.strptime("09:00", "%H:%M").time()
WORK_END = datetime.strptime("17:00", "%H:%M").time()
LUNCH_START = datetime.strptime("13:00", "%H:%M").time()
LUNCH_END = datetime.strptime("14:00", "%H:%M").time()
DEFAULT_MINUTES = 30
STEP = timedelta(minutes=30)

# --- Meeting Rooms Information (from room_guide.md) ---
ROOMS = {
    "Room A": {"capacity": 2, "video": False},
    "Room B": {"capacity": 4, "video": False},
    "Room C": {"capacity": 10, "video": True},
}

# Load the same embedding model used in ingest.py
print("Loading embedding model for search...")
embedding_model = SentenceTransformer('all-MiniLM-L6-v2')

# Room reservations by other teams (from room_guide.md)
ROOM_RESERVATIONS = [
    {"room": "Room B", "start": datetime(2026, 11, 16, 10, 0), "end": datetime(2026, 11, 16, 11, 30)},
    {"room": "Room B", "start": datetime(2026, 11, 17, 12, 0), "end": datetime(2026, 11, 17, 13, 0)},
    {"room": "Room C", "start": datetime(2026, 11, 16, 9, 0), "end": datetime(2026, 11, 16, 10, 0)},
    {"room": "Room C", "start": datetime(2026, 11, 18, 12, 0), "end": datetime(2026, 11, 18, 13, 0)},
]


def _error(message, **extra):
    return {"error": message, **extra}


def _overlap(start1, end1, start2, end2):
    return start1 < end2 and start2 < end1


def _clean_people(people, organizer_id="nour"):
    """Lower-case names, remove organizer (the logged-in user) and duplicates."""
    if isinstance(people, str):
        try:
            parsed = json.loads(people)
            if isinstance(parsed, list):
                people = parsed
            else:
                people = [people]
        except Exception:
            people = [people]

    clean, unknown = [], []
    with db.get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT person_id FROM dbo.People")
        team = list(set([row.person_id for row in cursor.fetchall()]))

    for p in people or []:
        name = str(p).strip().lower()
        if name == organizer_id or name in clean:
            continue

        if not name.replace(" ", "").isalpha():
            unknown.append(str(p))
            continue

        if name in team:
            clean.append(name)
        else:
            unknown.append(str(p))
    return clean, unknown, team


def _unknown_message(unknown, team):
    return f"Unknown person(s): {', '.join(unknown)}. Team members are: {', '.join(sorted(team))}."


def _busy(person, day):
    """Returns a list of (start, end, title) a person is busy on `day`."""
    busy = []
    day_start = datetime.combine(day, datetime.min.time())
    day_end = datetime.combine(day, datetime.max.time())

    with db.get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("""
            SELECT title, start_time, end_time FROM dbo.CalendarEvents 
            WHERE person_id = ? AND start_time >= ? AND start_time <= ?
        """, person, day_start, day_end)
        for row in cursor.fetchall():
            busy.append((row.start_time, row.end_time, row.title))

        cursor.execute("""
            SELECT m.title, m.start_time, m.end_time FROM dbo.Meetings m
            JOIN dbo.MeetingAttendees ma ON m.meeting_id = ma.meeting_id
            WHERE ma.person_id = ? AND m.status = 'booked' AND m.start_time >= ? AND m.start_time <= ?
        """, person, day_start, day_end)
        for row in cursor.fetchall():
            busy.append((row.start_time, row.end_time, row.title))
            
    return sorted(busy)


def _slot_problems(people, start, end, room_name=None):
    """The Guardrail: Checks all rules. Returns a list of problems (empty = OK)."""
    if end <= start:
        return ["the end time must be after the start time"]
    if start.date() != end.date():
        return ["a meeting must start and end on the same day"]

    problems = []

    try:
        with db.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT pref_key, pref_value FROM dbo.Preferences WHERE source = 'learned'")
            for row in cursor.fetchall():
                if row.pref_key == "no_meetings_after":
                    max_time = datetime.strptime(row.pref_value, "%H:%M").time()
                    if end.time() > max_time:
                        problems.append(f"Meetings must end by {row.pref_value} (learned preference)")
    except Exception:
        pass

    if start.weekday() == 4 and end.time() > datetime.strptime("12:00", "%H:%M").time():
        problems.append("Meetings on Friday must end by 12:00")
    if start < NOW:
        problems.append(f"{start:%Y-%m-%d %H:%M} is in the past")
    if start.weekday() >= 5:
        problems.append("that day is a weekend")
    if start.time() < WORK_START or end.time() > WORK_END:
        problems.append("outside working hours (09:00-17:00)")

    lunch_s = datetime.combine(start.date(), LUNCH_START)
    lunch_e = datetime.combine(start.date(), LUNCH_END)
    if _overlap(start, end, lunch_s, lunch_e):
        problems.append("it overlaps lunch (13:00-14:00)")

    for person in list(people):
        for b_start, b_end, title in _busy(person, start.date()):
            if _overlap(start, end, b_start, b_end):
                problems.append(f"{person} is busy: '{title}' {b_start:%H:%M}-{b_end:%H:%M}")

    if room_name:
        for res in ROOM_RESERVATIONS:
            if res["room"] == room_name and _overlap(start, end, res["start"], res["end"]):
                problems.append(f"{room_name} is reserved by another team at this time")
        
        with db.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
                SELECT title, start_time, end_time FROM dbo.Meetings 
                WHERE room_name = ? AND status = 'booked'
            """, room_name)
            for row in cursor.fetchall():
                if _overlap(start, end, row.start_time, row.end_time):
                    problems.append(f"{room_name} already has a meeting '{row.title}' at this time")

    return problems


# ==========================================
# TOOLS
# ==========================================

def get_calendar(person, date):
    """Returns a person's events and agent meetings on a date (YYYY-MM-DD)."""
    name = str(person).strip().lower()
    try:
        day = date_cls.fromisoformat(str(date))
    except ValueError:
        return _error(f"Bad date '{date}'. Use YYYY-MM-DD.")

    # PART 8: Read from External Calendar if enabled
    if USE_EXTERNAL_CALENDAR:
        import requests
        try:
            r = requests.get(f"{EXTERNAL_BASE_URL}/events", 
                             params={"person_id": name},
                             headers={"X-API-Key": EXTERNAL_API_KEY}, timeout=5)
            if r.status_code == 200:
                all_events = r.json().get("events", [])
                # Filter for the specific date and non-cancelled events
                day_events = [
                    e for e in all_events 
                    if e["start"].startswith(str(day)) and e["status"] != "cancelled"
                ]
                meetings = [
                    {"title": e["title"], "start": e["start"][:16], "end": e["end"][:16]}
                    for e in day_events
                ]
                return {"person": name, "date": str(day), "meetings": meetings}
        except Exception:
            pass # Fallback to internal DB if external fails

    # --- INTERNAL DB FALLBACK (Purana Code) ---
    clean, unknown, team = _clean_people([name])
    if unknown and name != "nour":
        return _error(_unknown_message(unknown, team))

    meetings = [{"title": t, "start": s.isoformat(timespec="minutes"), "end": e.isoformat(timespec="minutes")} for s, e, t in _busy(name, day)]
    return {"person": name, "date": str(day), "meetings": meetings}


def find_free_slots(people, date, minutes=None):
    """Returns times when 'nour' + everyone listed are free."""
    clean, unknown, team = _clean_people(people)
    if unknown:
        return _error(_unknown_message(unknown, team))
    try:
        day = date_cls.fromisoformat(str(date))
        minutes = int(minutes) if minutes else DEFAULT_MINUTES
    except (ValueError, TypeError):
        return _error("Bad date or minutes.")

    length = timedelta(minutes=minutes)
    day_end = datetime.combine(day, WORK_END)
    slots = []
    start = datetime.combine(day, WORK_START)
    
    while start + length <= day_end:
        if not _slot_problems(clean, start, start + length):
            slots.append({"start": start.isoformat(timespec="minutes"), "end": (start + length).isoformat(timespec="minutes")})
        start += STEP

    return {"date": str(day), "minutes": minutes, "people": ["nour"] + clean, "free_slots": slots}


def book_meeting(title, attendees, start, end, room_name, organizer_id="nour"):
    """Checks everyone is free and the room has no other agent meeting, then saves the meeting."""
    import json

    if isinstance(attendees, str):
        try:
            parsed = json.loads(attendees)
            if isinstance(parsed, list):
                attendees = parsed
        except Exception:
            attendees = [a.strip().strip('"').strip("'") for a in attendees.strip("[]").split(",")]

    clean, unknown, team = _clean_people(attendees, organizer_id)
    if unknown:
        return _error(_unknown_message(unknown, team))

    # PART 8: External Calendar Logic
    if USE_EXTERNAL_CALENDAR:
        import requests
        try:
            s_dt = datetime.fromisoformat(str(start))
            e_dt = datetime.fromisoformat(str(end))
        except ValueError:
            return _error("Bad time format. Use YYYY-MM-DDTHH:MM")
        problems = _slot_problems([organizer_id] + clean, s_dt, e_dt, room_name)
        if problems:
            return _error("Cannot book: " + "; ".join(problems))

        import time
        import uuid
        request_id = str(uuid.uuid4())
        payload = {
            "title": title,
            "organizer_id": organizer_id,
            "start_time": s_dt.isoformat(),
            "end_time": e_dt.isoformat(),
            "attendees": clean,
            "room_name": room_name,
            "request_id": request_id,
        }

        max_retries = 3
        for attempt in range(1, max_retries + 1):
            try:
                r = requests.post(
                    f"{EXTERNAL_BASE_URL}/events",
                    json=payload,
                    headers={"X-API-Key": EXTERNAL_API_KEY},
                    timeout=10,
                )
                if r.status_code == 200:
                    res_data = r.json()
                    if res_data.get("ok"):
                        return {
                            "ok": True,
                            "status": "draft",
                            "event_id": res_data["event_id"],
                            "message": "Draft created on external service. Waiting for organizer approval.",
                        }
                    return _error(f"External Service Error: {res_data.get('error')}")
                elif r.status_code == 503:
                    print(f"  [Retry {attempt}/{max_retries}] External Service 503 — waiting 2s...")
                    time.sleep(2)
                else:
                    return _error(f"External Service Error {r.status_code}: {r.text}")
            except requests.exceptions.Timeout:
                print(f"  [Retry {attempt}/{max_retries}] External Service Timeout — waiting 2s...")
                time.sleep(2)
            except Exception as e:
                return _error(f"External Service Unreachable: {e}")

        return _error("External Service failed after 3 retries. Please try again later.")


    # If we reach here, USE_EXTERNAL_CALENDAR is False — run the original SQL logic.
    try:
        s, e = datetime.fromisoformat(str(start)), datetime.fromisoformat(str(end))
    except ValueError:
        return _error("Bad time format. Use YYYY-MM-DDTHH:MM")

    if room_name not in ROOMS:
        return _error(f"Unknown room '{room_name}'. Available rooms: {', '.join(ROOMS.keys())}")

    total_people = 1 + len(clean)
    if ROOMS[room_name]["capacity"] < total_people:
        return _error(f"{room_name} only fits {ROOMS[room_name]['capacity']} people, but you have {total_people}.")

    problems = _slot_problems([organizer_id] + clean, s, e, room_name)
    if problems:
        return _error("Cannot book this meeting: " + "; ".join(problems), problems=problems)

    try:
        with db.get_connection() as conn:
            cursor = conn.cursor()

            cursor.execute("SET TRANSACTION ISOLATION LEVEL SERIALIZABLE")
            cursor.execute("BEGIN TRANSACTION")

            cursor.execute("""
                SELECT COUNT(*) FROM dbo.Meetings WITH (UPDLOCK, HOLDLOCK)
                WHERE room_name = ?
                  AND status = 'booked'
                  AND start_time < ?
                  AND end_time > ?
            """, room_name, e, s)
            clash_count = cursor.fetchone()[0]

            if clash_count > 0:
                cursor.execute("ROLLBACK TRANSACTION")
                return _error(
                    f"Room clash: {room_name} is already booked for {s.strftime('%H:%M')}–{e.strftime('%H:%M')}. "
                    "Another booking was just confirmed."
                )

            people_problems = _slot_problems([organizer_id] + clean, s, e, room_name)
            if people_problems:
                cursor.execute("ROLLBACK TRANSACTION")
                return _error("Cannot book this meeting: " + "; ".join(people_problems), problems=people_problems)

            import uuid
            req_id = str(uuid.uuid4())

            cursor.execute("""
                INSERT INTO dbo.Meetings (title, start_time, end_time, room_name, status, organizer_id, request_id)
                OUTPUT INSERTED.meeting_id
                VALUES (?, ?, ?, ?, 'booked', ?, ?)
            """, title, s, e, room_name, organizer_id, req_id)
            meeting_id = cursor.fetchone()[0]

            cursor.execute("INSERT INTO dbo.MeetingAttendees (meeting_id, person_id) VALUES (?, ?)", meeting_id, organizer_id)
            for person in clean:
                cursor.execute("INSERT INTO dbo.MeetingAttendees (meeting_id, person_id) VALUES (?, ?)", meeting_id, person)

            cursor.execute("COMMIT TRANSACTION")

            return {
                "ok": True,
                "meeting_id": meeting_id,
                "meeting": {"id": meeting_id, "title": title, "organizer": organizer_id, "attendees": clean,
                            "start": s.isoformat(timespec="minutes"), "end": e.isoformat(timespec="minutes"), "room": room_name}
            }
    except Exception as ex:
        try:
            cursor.execute("ROLLBACK TRANSACTION")
        except Exception:
            pass
        return _error(f"Database error: {ex}")


def move_meeting(meeting_id, new_start):
    """Moves a meeting. Keeps the same ID."""
    try:
        s = datetime.fromisoformat(str(new_start))
    except ValueError:
        return _error("Bad time format. Use YYYY-MM-DDTHH:MM")

    with db.get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT end_time, start_time, room_name, title FROM dbo.Meetings WHERE meeting_id = ?", meeting_id)
        row = cursor.fetchone()
        if not row:
            return _error(f"Meeting {meeting_id} not found.")
        
        old_length = row.end_time - row.start_time
        e = s + old_length
        
        cursor.execute("SELECT person_id FROM dbo.MeetingAttendees WHERE meeting_id = ?", meeting_id)
        attendees = [r.person_id for r in cursor.fetchall() if r.person_id != "nour"]
        
        problems = _slot_problems(attendees, s, e, row.room_name)
        if problems:
            return _error("Cannot move meeting: " + "; ".join(problems))

        cursor.execute("UPDATE dbo.Meetings SET start_time = ?, end_time = ? WHERE meeting_id = ?", s, e, meeting_id)
        conn.commit()
        return {"ok": True, "meeting_id": meeting_id, "new_start": s.isoformat(), "new_end": e.isoformat()}


def cancel_meeting(meeting_id, user_id="nour"):
    """Sets status to 'cancelled', but only if user_id is the organizer."""
    with db.get_connection() as conn:
        cursor = conn.cursor()

        cursor.execute("SELECT organizer_id FROM dbo.Meetings WHERE meeting_id = ?", meeting_id)
        row = cursor.fetchone()

        if not row:
            return _error(f"Meeting {meeting_id} not found.")

        organizer = row.organizer_id

        if organizer != user_id:
            return _error(
                f"Permission denied: Only the organizer ({organizer}) can cancel this meeting. "
                f"You are logged in as {user_id}."
            )

        cursor.execute("UPDATE dbo.Meetings SET status = 'cancelled' WHERE meeting_id = ?", meeting_id)
        conn.commit()

        if cursor.rowcount == 0:
            return _error(f"Meeting {meeting_id} not found.")

        return {"ok": True, "cancelled": meeting_id}


def list_my_meetings(date=None, user_id="nour"):
    """Returns the logged-in user's booked meetings on a date (or all if no date)."""
    
    # PART 8: Read from External Calendar if enabled
    if USE_EXTERNAL_CALENDAR:
        import requests
        try:
            r = requests.get(f"{EXTERNAL_BASE_URL}/events", 
                             params={"person_id": user_id},
                             headers={"X-API-Key": EXTERNAL_API_KEY}, timeout=5)
            if r.status_code == 200:
                events = r.json().get("events", [])
                if date:
                    events = [e for e in events if e["start"].startswith(str(date))]
                
                confirmed = [e for e in events if e["status"] == "confirmed"]
                return {"meetings": confirmed, "user": user_id}
        except Exception:
            pass

    # --- INTERNAL DB FALLBACK ---
    with db.get_connection() as conn:
        cursor = conn.cursor()
        query = """
            SELECT m.meeting_id, m.title, m.start_time, m.end_time, m.room_name
            FROM dbo.Meetings m
            JOIN dbo.MeetingAttendees ma ON m.meeting_id = ma.meeting_id
            WHERE ma.person_id = ? AND m.status = 'booked'
        """
        params = [user_id]
        if date:
            query += " AND CAST(m.start_time AS DATE) = ?"
            params.append(date)

        cursor.execute(query, params)
        rows = cursor.fetchall()

        meetings = []
        for row in rows:
            cursor.execute("SELECT person_id FROM dbo.MeetingAttendees WHERE meeting_id = ?", row.meeting_id)
            attendees = [r.person_id for r in cursor.fetchall() if r.person_id != user_id]
            meetings.append({
                "id": row.meeting_id,
                "title": row.title,
                "start": row.start_time.isoformat(timespec="minutes"),
                "end": row.end_time.isoformat(timespec="minutes"),
                "room": row.room_name,
                "attendees": attendees
            })
        return {"meetings": meetings, "user": user_id}


def ask_user(question):
    print(f"\n[Agent asks] {question}")
    return input("Your answer> ").strip()


def extract_date_from_question(question):
    match = re.search(
        r"(\d{1,2})\s+(January|February|March|April|May|June|July|August|September|October|November|December)",
        question,
        re.IGNORECASE,
    )
    if not match:
        return None

    try:
        parsed = datetime.strptime(f"{match.group(1)} {match.group(2)} 2026", "%d %B %Y")
        return parsed.date().isoformat()
    except ValueError:
        return None


def search_documents(question, doc_type=None, doc_date=None, debug=False):
    """Hybrid search with AI Re-ranking."""
    if not doc_date:
        doc_date = extract_date_from_question(question)

    question_embedding = embedding_model.encode(question).tolist()
    q_vec = np.array(question_embedding)

    query = "SELECT document_name, chunk_text, embedding, section_title, document_type, document_date FROM dbo.DocumentChunks WHERE 1=1"
    params = []
    if doc_type:
        query += " AND document_type = ?"
        params.append(doc_type)
    if doc_date:
        query += " AND document_date = ?"
        params.append(doc_date)

    with db.get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(query, params)
        rows = cursor.fetchall()

    if not rows:
        return {"answer": "No relevant information found in documents."}

    chunks = []
    corpus_tokens = []
    stopwords = {"a", "an", "the", "is", "are", "to", "for", "of", "in", "on", "and", "or", "can", "i", "we"}

    def tokenize(value):
        return [token for token in re.findall(r"[a-z0-9]+", value.lower()) if token not in stopwords]

    for row in rows:
        section = row.section_title or "Unknown"
        chunks.append({
            "document": row.document_name,
            "section": section,
            "text": row.chunk_text,
            "embedding": np.array(json.loads(row.embedding))
        })
        corpus_tokens.append(tokenize(f"{section} {row.chunk_text}"))

    from rank_bm25 import BM25Okapi
    bm25 = BM25Okapi(corpus_tokens)
    bm25_scores = bm25.get_scores(tokenize(question))

    for i, chunk in enumerate(chunks):
        chunk_vec = chunk["embedding"]
        cosine_score = np.dot(q_vec, chunk_vec) / (np.linalg.norm(q_vec) * np.linalg.norm(chunk_vec))
        chunk["cosine_score"] = float(cosine_score)
        chunk["bm25_score"] = float(bm25_scores[i])

    sorted_cosine = sorted(chunks, key=lambda x: x["cosine_score"], reverse=True)
    for rank, chunk in enumerate(sorted_cosine):
        chunk["cosine_rank"] = rank + 1
    sorted_bm25 = sorted(chunks, key=lambda x: x["bm25_score"], reverse=True)
    for rank, chunk in enumerate(sorted_bm25):
        chunk["bm25_rank"] = rank + 1

    k = 30
    for chunk in chunks:
        chunk["rrf_score"] = (1 / (k + chunk["cosine_rank"])) + (1 / (k + chunk["bm25_rank"]))

    chunks.sort(key=lambda x: x["rrf_score"], reverse=True)
    top_10 = chunks[:20]

    AMEND = re.compile(r"changes in this version|changelog|errata|amendment", re.I)
    top_ids = {id(c) for c in top_10}
    amend_chunks = [
        c for c in chunks
        if AMEND.search(c["section"])
        and len(c["text"].strip()) > 60
        and id(c) not in top_ids
    ]
    top_10 = top_10 + amend_chunks[:3]

    if debug:
        print("\n[CANDIDATES SENT TO RE-RANKER]")
        for i, c in enumerate(top_10):
            print(f"  {i}: {c['section']}  (rrf {c['rrf_score']:.4f})")

    import anthropic
    from dotenv import load_dotenv
    load_dotenv()
    client = anthropic.Anthropic(api_key=os.getenv("ANTHROPIC_API_KEY"))

    context = "\n\n".join([
        f"ID: {i}\nDoc: {c['document']}\nSection: {c['section']}\nText:\n{c['text'][:800]}..."
        for i, c in enumerate(top_10)
    ])

    prompt = f"""You are a strict search re-ranker. Pick the three document chunks that most directly answer the user's question.

Question: {question}

Candidates:
{context}

Rules:
- Prefer an amendment, Appendix, update, or change section over an older conflicting rule.
- If two sections disagree, the newer section is authoritative.
- Some documents have a "Changes in this version" or amendments section that overrides older sections. If such a candidate covers the same topic as the question (for example "Section 4.3: ... booking ..."), rank it FIRST, ahead of the original section.
- Match the exact requested fact, not merely a related topic.
- Return ONLY a JSON list of three IDs, such as [0, 4, 7]. Do not explain."""

    try:
        resp = client.messages.create(
            model=os.getenv("ANTHROPIC_MODEL", "claude-sonnet-4-5"),
            max_tokens=50,
            messages=[{"role": "user", "content": prompt}]
        )
        if debug:
            print("[RERANKER REPLY]", resp.content[0].text)
        ids_match = re.search(r'\[.*?\]', resp.content[0].text)
        if not ids_match:
            raise ValueError("Re-ranker did not return a JSON ID list")
        ids_str = ids_match.group()
        best_ids = json.loads(ids_str)
        final_results = [top_10[i] for i in best_ids if isinstance(i, int) and 0 <= i < len(top_10)]
        if not final_results:
            raise ValueError("Re-ranker returned no valid candidate IDs")
    except Exception as ex:
        if debug:
            print(f"[RE-RANK FAILED] {type(ex).__name__}: {ex}")
        final_results = top_10[:3]

    return {"results": [
        {"document": c["document"], "section": c["section"], "text": c["text"], "rrf_score": round(c["rrf_score"], 4)}
        for c in final_results
    ]}


def run_sql_query(query):
    """Runs a read-only SELECT query written by the AI."""
    query_upper = query.strip().upper()
    if not (query_upper.startswith("SELECT") or query_upper.startswith("WITH")):
        return _error("Security Error: Only SELECT queries are allowed.")

    forbidden = ["INSERT", "UPDATE", "DELETE", "DROP", "ALTER", "CREATE", "EXEC", "MERGE", "TRUNCATE", "GRANT"]
    for word in forbidden:
        if re.search(rf"\b{word}\b", query_upper):
            return _error(f"Security Error: The word '{word}' is not allowed.")

    try:
        with db.get_readonly_connection() as conn:
            conn.timeout = 10
            cursor = conn.cursor()
            cursor.execute(query)

            columns = [column[0] for column in cursor.description]
            rows = cursor.fetchmany(100)

            results = []
            for row in rows:
                row_dict = {}
                for col, val in zip(columns, row):
                    if hasattr(val, 'as_tuple'):
                        row_dict[col] = float(val)
                    elif hasattr(val, 'isoformat'):
                        row_dict[col] = val.isoformat()
                    else:
                        row_dict[col] = val
                results.append(row_dict)

            return {"rows": results, "count": len(results)}

    except Exception as ex:
        return _error(f"SQL Error: {ex}")


def add_task(title, duration_minutes, priority, due_time=None, user_id="nour"):
    """Saves a new unscheduled task for a specific user."""
    if priority not in ("high", "medium", "low"):
        return _error("Priority must be high, medium, or low.")
    if int(duration_minutes) <= 0:
        return _error("Duration must be greater than 0.")

    formatted_due = None
    if due_time:
        try:
            formatted_due = datetime.fromisoformat(str(due_time)).strftime('%Y-%m-%d %H:%M:%S')
        except ValueError:
            return _error("Bad due_time format. Use YYYY-MM-DDTHH:MM")

    with db.get_connection() as conn:
        cursor = conn.cursor()
        try:
            cursor.execute("""
                INSERT INTO dbo.Tasks (title, duration_minutes, priority, due_time, status, owner_id)
                OUTPUT INSERTED.task_id
                VALUES (?, ?, ?, ?, 'unscheduled', ?)
            """, title, int(duration_minutes), priority, formatted_due, user_id)
        except Exception:
            cursor.execute("""
                INSERT INTO dbo.Tasks (title, duration_minutes, priority, due_time, status)
                OUTPUT INSERTED.task_id
                VALUES (?, ?, ?, ?, 'unscheduled')
            """, title, int(duration_minutes), priority, formatted_due)
        task_id = cursor.fetchone()[0]
        conn.commit()
    return {"ok": True, "task_id": task_id, "title": title, "owner": user_id}


def list_tasks(status="all", user_id="nour"):
    """Lists tasks based on status, only for the given user."""
    query = "SELECT task_id, title, duration_minutes, priority, due_time, status, start_time, end_time FROM dbo.Tasks WHERE owner_id = ?"
    params = [user_id]

    if status in ("unscheduled", "scheduled", "done"):
        query += " AND status = ?"
        params.append(status)
    query += " ORDER BY task_id"

    with db.get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(query, params)
        tasks = []
        for row in cursor.fetchall():
            tasks.append({
                "id": row.task_id, "title": row.title, "duration_minutes": row.duration_minutes,
                "priority": row.priority, "due_time": str(row.due_time) if row.due_time else None,
                "status": row.status, "start_time": str(row.start_time) if row.start_time else None,
                "end_time": str(row.end_time) if row.end_time else None
            })
        return {"tasks": tasks, "user": user_id}


def schedule_task(task_id, start_time, user_id="nour"):
    """Gives a task a time, but only if it belongs to the user."""
    try:
        s = datetime.fromisoformat(str(start_time))
    except ValueError:
        return _error("Bad time format. Use YYYY-MM-DDTHH:MM")

    with db.get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT duration_minutes, due_time, status, owner_id FROM dbo.Tasks WHERE task_id = ?", task_id)
        row = cursor.fetchone()
        if not row:
            return _error(f"Task {task_id} not found.")
        if row.owner_id != user_id:
            return _error(f"Permission denied: Task {task_id} does not belong to you.")

        if row.status == "done":
            return _error("Task is already done.")

        e = s + timedelta(minutes=row.duration_minutes)

        if row.due_time and e > row.due_time:
            return _error(f"Cannot schedule: task ends after its due time ({row.due_time}).")

        problems = _slot_problems([], s, e)
        if problems:
            return _error("Cannot schedule task: " + "; ".join(problems))

        cursor.execute("SELECT title, start_time, end_time FROM dbo.Tasks WHERE status = 'scheduled'")
        for t in cursor.fetchall():
            if _overlap(s, e, t.start_time, t.end_time):
                return _error(f"Clashes with another task: '{t.title}' at {t.start_time}")

        cursor.execute("UPDATE dbo.Tasks SET start_time = ?, end_time = ?, status = 'scheduled' WHERE task_id = ?", s, e, task_id)
        conn.commit()
        return {"ok": True, "task_id": task_id, "start": s.isoformat(), "end": e.isoformat()}


def save_preference(key, value):
    """Saves a learned preference in Preferences."""
    with db.get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("""
            MERGE INTO dbo.Preferences AS target
            USING (SELECT ? AS pref_key, ? AS pref_value) AS source
            ON (target.pref_key = source.pref_key)
            WHEN MATCHED THEN UPDATE SET pref_value = source.pref_value, source = 'learned', updated_at = SYSDATETIME()
            WHEN NOT MATCHED THEN INSERT (pref_key, pref_value, source) VALUES (source.pref_key, source.pref_value, 'learned');
        """, key, value)
        conn.commit()
        return {"ok": True, "saved_preference": {key: value}}