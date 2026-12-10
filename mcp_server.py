# -*- coding: utf-8 -*-
"""
Level 4: MCP Server exposing tools, resources, and prompts.
Run with: python mcp_server.py (runs on HTTP at port 8000)

Authentication : Bearer token per user
Rate Limiting  : 60 tool calls per minute per user
Logging        : Every call printed to stdout + stored in DB log table
"""
import hashlib
import json
import os
import time
import logging
from collections import defaultdict
from datetime import datetime

from fastapi import FastAPI, HTTPException, Header, Request
from pydantic import BaseModel
from dotenv import load_dotenv

# IMPORTANT: load_dotenv() MUST run before importing tools,
# so that USE_EXTERNAL_CALENDAR is set when tools.py loads.
load_dotenv()

import tools
import db

# ---------------------------------------------------------------------------
# Logging setup
# ---------------------------------------------------------------------------
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s  %(levelname)-8s  %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
log = logging.getLogger("mcp_server")

app = FastAPI(
    title="Scheduler MCP Server",
    description="MCP-compatible HTTP server for the Level-4 Scheduler Agent",
    version="1.0.0",
)

# ---------------------------------------------------------------------------
# Authentication: SHA-256 hash lookup in dbo.AccessTokens (DB is source of truth)
# Plaintext tokens are NEVER stored in the server — only their hashes live in DB.
# ---------------------------------------------------------------------------

# ---------------------------------------------------------------------------
# Rate limiting: 60 calls / 60 s per user
# asyncio.Lock is REQUIRED: async endpoints run concurrently, so without a
# lock all 61 coroutines read count=0 before any append → race condition.
# ---------------------------------------------------------------------------
import asyncio
_user_calls: dict[str, list[float]] = defaultdict(list)
_rate_lock = asyncio.Lock()          # one lock for all users (low contention)
RATE_LIMIT = 60
RATE_WINDOW = 60  # seconds


def _authenticate(authorization: str | None) -> str:
    """Validate Bearer token via SHA-256 hash lookup in AccessTokens table."""
    if not authorization:
        raise HTTPException(status_code=401, detail="No Authorization header provided")
    token = authorization.removeprefix("Bearer ").strip()
    token_hash = hashlib.sha256(token.encode()).hexdigest()

    with db.get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            "SELECT user_id FROM dbo.AccessTokens WHERE token_hash = ?",
            token_hash
        )
        row = cursor.fetchone()
        if not row:
            raise HTTPException(status_code=401, detail="Invalid or expired token")
        return row.user_id


async def _rate_check(user_id: str) -> None:
    """Enforce 60-calls-per-minute limit or raise 429.

    WHY async + Lock?
    FastAPI async endpoints run concurrently in a single thread via asyncio.
    Without a lock, 61 rapid requests all read `current_count` before any
    append executes, so the check never fires.  The Lock serialises the
    read-check-append block so each request sees the true running count.
    """
    async with _rate_lock:                   # ← atomic section START
        now = time.time()
        # Evict timestamps older than the window
        _user_calls[user_id] = [
            t for t in _user_calls[user_id] if now - t < RATE_WINDOW
        ]
        current_count = len(_user_calls[user_id])
        print(
            f"  [RATE CHECK] User: {user_id} | "
            f"Calls in last 60s: {current_count} | Limit: {RATE_LIMIT}"
        )
        if current_count >= RATE_LIMIT:
            raise HTTPException(
                status_code=429,
                detail=f"Rate limit exceeded: max {RATE_LIMIT} calls per {RATE_WINDOW}s",
            )
        _user_calls[user_id].append(now)     # ← atomic section END


def _log_call(user_id: str, action: str, detail: str = "") -> None:
    """Print + optionally persist every API call."""
    msg = f"[{user_id}] {action}"
    if detail:
        msg += f" | {detail}"
    log.info(msg)
    # Optional DB logging (non-fatal if table doesn't exist)
    try:
        with db.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                IF OBJECT_ID('dbo.MCPCallLog', 'U') IS NOT NULL
                    INSERT INTO dbo.MCPCallLog (user_id, action, detail, called_at)
                    VALUES (?, ?, ?, GETDATE())
                """,
                user_id, action, detail[:500],
            )
            conn.commit()
    except Exception:
        pass  # table may not exist — logging still works via stdout


# ---------------------------------------------------------------------------
# Pydantic request models
# ---------------------------------------------------------------------------
class ToolCallRequest(BaseModel):
    tool_name: str
    args: dict = {}


class PromptRequest(BaseModel):
    prompt_name: str
    args: dict = {}


# ---------------------------------------------------------------------------
# Middleware: log every HTTP request
# ---------------------------------------------------------------------------
@app.middleware("http")
async def log_requests(request: Request, call_next):
    start = time.perf_counter()
    response = await call_next(request)
    elapsed = (time.perf_counter() - start) * 1000
    log.info(f"{request.method} {request.url.path}  → {response.status_code}  ({elapsed:.1f}ms)")
    return response


# ===========================================================================
# ENDPOINTS
# ===========================================================================

@app.get("/health", tags=["meta"])
async def health():
    """Deep health check — verifies DB, AI key, and Calendar service."""
    import requests as _req
    status = {"db": "unknown", "ai": "unknown", "calendar": "unknown"}

    # 1. Check DB
    try:
        with db.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT 1")
            status["db"] = "ok"
    except Exception as e:
        status["db"] = f"fail: {e}"

    # 2. Check AI (key presence = ok)
    if os.getenv("ANTHROPIC_API_KEY"):
        status["ai"] = "ok"
    else:
        status["ai"] = "missing api key"

    # 3. Check Calendar Service
    try:
        r = _req.get("http://localhost:8001/health", timeout=3)
        status["calendar"] = "ok" if r.status_code == 200 else f"fail: {r.status_code}"
    except Exception as e:
        status["calendar"] = f"fail: {e}"

    overall = "ok" if all(v == "ok" for v in status.values()) else "degraded"
    return {"status": overall, "server": "Scheduler MCP",
            "time": datetime.now().isoformat(), **status}


# ---------------------------------------------------------------------------
# 1. TOOLS
# ---------------------------------------------------------------------------
TOOL_MANIFEST = [
    {"name": "search_documents",  "description": "Semantic search over policy documents",          "type": "read"},
    {"name": "get_calendar",       "description": "List meetings for a person on a date",           "type": "read"},
    {"name": "find_free_slots",    "description": "Find available time slots on a given day",       "type": "read"},
    {"name": "list_my_meetings",   "description": "List current user meetings",                     "type": "read"},
    {"name": "list_tasks",         "description": "List current user tasks (filtered by status)",   "type": "read"},
    {"name": "run_sql_query",      "description": "Run a read-only SQL SELECT query",               "type": "read"},
    {"name": "book_meeting",       "description": "Book a new meeting (write)",                     "type": "write"},
    {"name": "move_meeting",       "description": "Reschedule an existing meeting (write)",         "type": "write"},
    {"name": "cancel_meeting",     "description": "Cancel a meeting the user organises (write)",    "type": "write"},
    {"name": "add_task",           "description": "Create a new task for the user (write)",         "type": "write"},
    {"name": "schedule_task",      "description": "Assign a start time to a task (write)",          "type": "write"},
    {"name": "save_preference",    "description": "Save a user scheduling preference (write)",      "type": "write"},
]

# Tools where user_id must be injected server-side
_USER_AWARE_TOOLS = {
    "book_meeting", "cancel_meeting", "add_task",
    "list_tasks", "schedule_task", "list_my_meetings",
}


@app.get("/tools", tags=["tools"])
async def list_tools(authorization: str = Header(None)):
    """Return the full tool manifest."""
    user = _authenticate(authorization)
    await _rate_check(user)
    _log_call(user, "LIST_TOOLS")
    return {"tools": TOOL_MANIFEST}


@app.post("/call_tool", tags=["tools"])
async def call_tool(request: ToolCallRequest, authorization: str = Header(None)):
    """Execute a tool on behalf of the authenticated user."""
    user = _authenticate(authorization)
    await _rate_check(user)

    args = dict(request.args)

    # Security: inject server-side user_id — client cannot spoof it
    if request.tool_name in _USER_AWARE_TOOLS:
        args["user_id"] = user
    # book_meeting uses organizer_id, not user_id
    if request.tool_name == "book_meeting":
        args["organizer_id"] = user
        args.pop("user_id", None)

    _log_call(user, f"CALL_TOOL:{request.tool_name}", json.dumps(args)[:300])

    func = getattr(tools, request.tool_name, None)
    if func is None:
        raise HTTPException(status_code=404, detail=f"Tool '{request.tool_name}' not found")

    try:
        result = func(**args)
        return {"ok": True, "result": result}
    except TypeError as e:
        raise HTTPException(status_code=400, detail=f"Bad arguments: {e}")
    except Exception as e:
        return {"ok": False, "error": str(e)}


# ---------------------------------------------------------------------------
# 2. RESOURCES  (12 policy documents)
# ---------------------------------------------------------------------------
_DOC_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "documents")


@app.get("/resources", tags=["resources"])
async def list_resources(authorization: str = Header(None)):
    """List all available documents as MCP resources."""
    user = _authenticate(authorization)
    await _rate_check(user)
    _log_call(user, "LIST_RESOURCES")

    docs = []
    if os.path.exists(_DOC_DIR):
        for f in sorted(os.listdir(_DOC_DIR)):
            if f.endswith((".md", ".pdf", ".txt")):
                docs.append({
                    "name": f,
                    "uri": f"resource://documents/{f}",
                    "mime_type": "text/markdown" if f.endswith(".md") else
                                 "text/plain"     if f.endswith(".txt") else
                                 "application/pdf",
                })
    return {"resources": docs, "count": len(docs)}


@app.get("/resource/{name:path}", tags=["resources"])
async def get_resource(name: str, authorization: str = Header(None)):
    """Read and return a single document resource."""
    user = _authenticate(authorization)
    await _rate_check(user)
    _log_call(user, f"GET_RESOURCE:{name}")

    # Security: prevent path traversal
    doc_path = os.path.normpath(os.path.join(_DOC_DIR, name))
    if not doc_path.startswith(os.path.normpath(_DOC_DIR)):
        raise HTTPException(status_code=400, detail="Invalid resource path")
    if not os.path.exists(doc_path):
        raise HTTPException(status_code=404, detail=f"Resource '{name}' not found")

    if name.endswith(".pdf"):
        try:
            import pdfplumber
            text = ""
            with pdfplumber.open(doc_path) as pdf:
                for page in pdf.pages:
                    text += page.extract_text() or ""
            return {"name": name, "content": text, "mime_type": "application/pdf"}
        except ImportError:
            raise HTTPException(status_code=501, detail="pdfplumber not installed; cannot read PDF")
    else:
        with open(doc_path, "r", encoding="utf-8", errors="replace") as f:
            return {"name": name, "content": f.read(), "mime_type": "text/plain"}


# ---------------------------------------------------------------------------
# 3. PROMPTS
# ---------------------------------------------------------------------------
PROMPT_MANIFEST = [
    {
        "name": "plan_my_day",
        "description": "Return a day-planning context: all meetings + scheduled tasks for a given date.",
        "args": {"date": "YYYY-MM-DD  (required)"},
    },
    {
        "name": "prepare_for_meeting",
        "description": "Gather context for the user's next upcoming meeting: attendees, relevant docs.",
        "args": {"meeting_id": "integer  (optional — omit to use the next upcoming meeting)"},
    },
]


@app.get("/prompts", tags=["prompts"])
async def list_prompts(authorization: str = Header(None)):
    """List the two built-in prompts."""
    user = _authenticate(authorization)
    await _rate_check(user)
    _log_call(user, "LIST_PROMPTS")
    return {"prompts": PROMPT_MANIFEST}


@app.post("/run_prompt", tags=["prompts"])
async def run_prompt(request: PromptRequest, authorization: str = Header(None)):
    """Execute a named prompt and return structured context."""
    user = _authenticate(authorization)
    await _rate_check(user)
    _log_call(user, f"RUN_PROMPT:{request.prompt_name}", json.dumps(request.args))

    # ------------------------------------------------------------------
    # Prompt 1: plan_my_day
    # ------------------------------------------------------------------
    if request.prompt_name == "plan_my_day":
        date = request.args.get("date")
        if not date:
            raise HTTPException(status_code=400, detail="'date' argument required (YYYY-MM-DD)")
        meetings = tools.list_my_meetings(date=date, user_id=user)
        tasks    = tools.list_tasks(status="scheduled", user_id=user)
        unscheduled = tools.list_tasks(status="unscheduled", user_id=user)
        return {
            "prompt": "plan_my_day",
            "user": user,
            "context": {
                "date": date,
                "meetings": meetings,
                "scheduled_tasks": tasks,
                "unscheduled_tasks": unscheduled,
            },
            "suggested_system_prompt": (
                f"You are helping {user} plan their day on {date}. "
                "Use the meetings and tasks provided. Suggest an optimal schedule."
            ),
        }

    # ------------------------------------------------------------------
    # Prompt 2: prepare_for_meeting  (takes optional meeting_id)
    # ------------------------------------------------------------------
    elif request.prompt_name == "prepare_for_meeting":
        all_meetings = tools.list_my_meetings(user_id=user).get("meetings", [])
        # Filter only future/booked meetings
        now_iso = datetime.now().isoformat(timespec="minutes")
        upcoming = [m for m in all_meetings if m.get("start", "") >= now_iso and m.get("status") == "booked"]

        meeting_id = request.args.get("meeting_id")
        if meeting_id:
            target = next((m for m in all_meetings if m["id"] == int(meeting_id)), None)
            if not target:
                raise HTTPException(status_code=404, detail=f"Meeting {meeting_id} not found")
        else:
            if not upcoming:
                raise HTTPException(status_code=404, detail="No upcoming meetings found")
            target = upcoming[0]  # soonest

        attendees = target.get("attendees", [])
        query = f"meeting with {', '.join(attendees)}" if attendees else target.get("title", "meeting")
        docs = tools.search_documents(query)
        return {
            "prompt": "prepare_for_meeting",
            "user": user,
            "context": {
                "meeting": target,
                "relevant_docs": docs,
                "upcoming_count": len(upcoming),
            },
            "suggested_system_prompt": (
                f"You are preparing {user} for their meeting: '{target.get('title')}' "
                f"at {target.get('start')} in {target.get('room')}. "
                "Summarise relevant documents and suggest talking points."
            ),
        }

    else:
        raise HTTPException(
            status_code=404,
            detail=f"Prompt '{request.prompt_name}' not found. Available: plan_my_day, prepare_for_meeting",
        )


# ---------------------------------------------------------------------------
# Rate limit status (useful for debugging)
# ---------------------------------------------------------------------------
@app.get("/rate_status", tags=["meta"])
async def rate_status(authorization: str = Header(None)):
    """How many calls has this user made in the last minute?"""
    user = _authenticate(authorization)
    now = time.time()
    recent = [t for t in _user_calls[user] if now - t < RATE_WINDOW]
    return {
        "user": user,
        "calls_in_last_minute": len(recent),
        "limit": RATE_LIMIT,
        "remaining": RATE_LIMIT - len(recent),
    }


# ===========================================================================
# Entry point
# ===========================================================================
if __name__ == "__main__":
    import uvicorn

    print("=" * 60)
    print("  Scheduler MCP Server")
    print("  http://localhost:8000")
    print("  Docs: http://localhost:8000/docs")
    print()
    print("  Auth: tokens stored hashed in dbo.AccessTokens (DB is source of truth)")
    print("  Plaintext tokens: see tokens.txt")
    print("=" * 60)

    uvicorn.run(app, host="0.0.0.0", port=8000, log_level="info")
