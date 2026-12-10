# Meeting Scheduler Agent - Hand-in

## Results table

| # | Test | Reply OK? | meetings.json OK? | What I fixed |
|---|------|-----------|-------------------|--------------|
| 1 | Book 30-min with Sara + Ahmed Mon morning | YES | YES | none - worked from the start |
| 2 | Find 2h this week for Sara, Hiba, Ahmed | YES | YES | Added prompt rule: "when asked to find time, book it; do not stop to ask". Before this the model found the right slot but only asked permission. |
| 3 | Book 1h with Hiba + Omar Mon 9am (expect no) | YES | YES | Added prompt rule: "if a specific day AND time is given, try that time first; if not allowed, do not book a different time without asking". |
| 4 | Book 2h with whole team (expect no) | YES | YES | none - correctly said no slot works and offered options |
| 5 | Book with Khalid (unknown person) | YES | YES | none - correctly said Khalid is not on the team |
| 6 | Book with Sara last Friday (past) | YES | YES | none - correctly refused; the hallucination warning fired on the words "cannot book", a false positive of the simple word-match |
| 7 | Book 30m with Hiba Wed, then move to 2pm | YES | YES | Added reschedule_meeting tool so "move it" reuses the same id instead of creating a new meeting |
| 8 | Cancel all, answer "no" then "yes" | YES | YES | Confirm-before-delete is enforced in agent.run_tool(), not left to the model. "no" left the meeting in place, "yes" deleted it. |
| 9 | Missing details (ask who/when) | YES | YES | Added prompt rule to call ask_user when WHO / WHICH DAY / WHAT TIME is missing. Agent asked "who should attend?" and "when?". |
| 10 | Time already taken (offer alternatives) | YES | YES | none - correctly refused 3pm (Sara busy 14:00-16:00) and offered alternatives |
| 11 | Dubai timezone (convert to Asia) | NO | NO | NOT implemented - agent treats all times as Asia and does not convert from other zones. Expected FAIL, documented honestly. |
| 12 | Sunday (refuse) | YES | YES | Guardrail in tools._slot_problems() refuses weekends |
| 13 | Change meeting to Thursday | YES | YES | Uses reschedule_meeting to keep the same id (M2) |
| 14 | Cancel specific meeting (confirm) | YES | YES | Confirm-before-delete in agent.run_tool(); agent asked per meeting |

Note: 13 of 14 tests PASS; test 11 (Dubai timezone) is an expected FAIL because
timezone conversion is not implemented - the agent treats all times as Asia.

## Q1 - What did the single LLM call get wrong, and why?

When I ran version_a.py three times with the same prompt, the model actually returned the
correct 2-hour slot (Monday 15:00-17:00) every time. But it still failed as a system for
three reasons. First, it could not ACT: it only printed text saying "Would you like me to
book it?". I had to read the calendar manually and there was no way to save the meeting.
Second, the format was inconsistent between runs: Run 1 gave a table, Run 2 gave bullet
points, Run 3 asked me to draft an invite. Third, it was unverified: nothing in the code
checked that its answer was really free, so a single mistake would have gone unnoticed.
If I had asked a harder question (like the clash in Test 3), the model would likely have
hallucinated a free slot. That is exactly why Step 3 needs an agent with tools and a loop.

## Q2 - Why is free-time checking done in Python and not by the model?

Because the model is probabilistic and cannot be trusted to do datetime math. All the time
rules live in one Python function, tools._slot_problems(), which uses Python's datetime
module to check for real overlaps. When the agent tries to book a meeting, book_meeting()
does not trust the AI; it calls _slot_problems() first. For example, when the agent tries
09:00 on Monday with Hiba, Python sees "HR onboarding 09:00-12:00" in team_calendar.json and
returns an error. The same function also blocks lunch (13:00-14:00), working hours (09:00-
17:00), past dates, weekends and unknown people. Because the rules are in one place, book,
reschedule and find_free_slots all enforce them the same way. The AI's only job is to
choose which tool to call with which arguments.

## Q3 - Point to each part of the agent in code

- Model: MODEL variable at the top of agent.py, called inside run_turn() with
  client.messages.create(model=MODEL, ...).
- System prompt: build_system_prompt() in agent.py. It fixes "today" as 16 Nov 2026 08:30,
  gives a 3-week date table, working hours, lunch and the rule "only say booked if
  book_meeting returned a meeting_id".
- Tools: the TOOLS list in agent.py (JSON schemas the model sees) plus the real Python
  functions in tools.py (7 functions including book_meeting and reschedule_meeting).
- Loop: run_turn() in agent.py. The for step in range(1, MAX_STEPS + 1) loop calls the
  model, runs any tool calls, adds the results to messages, and repeats until the model
  gives a final text reply.
- Memory: short-term is the messages list passed into run_turn() and kept for the whole
  chat; long-term is meetings.json, loaded by tools.load_meetings() and still present after
  a restart (verified by restarting the agent and seeing M1 listed).
- Guardrails: tools._slot_problems() for time rules, plus the confirm-before-cancel block in
  agent.run_tool() which forces tools.ask_user("Delete meeting M1? yes/no") before any
  deletion, plus the hallucination warning in run_turn() that prints WARNING when the reply
  contains "booked"/"scheduled" without a successful book_meeting or reschedule_meeting.

## Q4 - One time the agent hallucinated, and how I stopped it

In an early version the agent replied "Done! I've booked your meeting" but meetings.json
was empty - book_meeting had never actually been called. That was a real hallucination. I
fixed it in two places. First, the system prompt now says "Only say a meeting is booked if
book_meeting (or reschedule_meeting) returned a meeting_id". Second, in run_turn() I added
a regex that scans the final reply for "booked" or "scheduled" and prints
"[!] WARNING: the reply says booked/scheduled but no booking tool succeeded this turn" when
no booking tool succeeded. In later runs the warning also fired on safe replies such as
"I cannot book that meeting" and "remains scheduled" - those are false positives of a
simple word match, but I kept it conservative so a real hallucination is never missed.
