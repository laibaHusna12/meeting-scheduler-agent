# Meeting Scheduler Agent

An AI agent that books, moves, lists and cancels meetings with the team. It checks
everyone's calendar, finds a time when they are all free, and saves the meeting. If
something is not possible it says so honestly.

## What's inside

- `agent.py` - the agent: model, system prompt, tools, loop, memory, guardrails.
- `tools.py` - the 6 tools (get_calendar, find_free_slots, book_meeting,
  list_my_meetings, cancel_meeting, ask_user) plus reschedule_meeting. All the
  "thinking about time" is here in plain Python.
- `tests.py` - runs the 8 assignment tests automatically (checks meetings.json only;
  you judge the replies yourself).
- `version_a.py` - the Step 1 single LLM call.
- `version_a_outputs.txt` - outputs of 3 runs of version_a.py and my observations.
- `app.py` - optional Streamlit chat page (bonus).
- `test_prompts.txt` - Alaa's prompts file for manual testing (14 requests).
- `HANDIN.md` - results table and answers to Q1-Q4.
- `data/team_calendar.json` - the team calendar.
- `data/preferences.json` - working hours, lunch, today's date.

## Setup

1. Python 3.10+.
2. Create a `.env` file in this folder with:
