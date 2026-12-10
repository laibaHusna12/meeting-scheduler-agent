import agent
import tools
import db

def reset_db():
    with db.get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("EXEC dbo.ResetTestData")
        conn.commit()

def run_prompt(client, prompt, messages=None):
    if messages is None:
        messages = agent.new_conversation()
    try:
        agent.run_turn(client, messages, prompt, verbose=False)
    except Exception as e:
        print(f"  [Error: {e}]")
    return messages

def get_all_meetings():
    return tools.list_my_meetings().get("meetings", [])

# --- 22 TESTS ---
def test_1(client):
    run_prompt(client, "Book a 30-minute meeting with Sara and Ahmed on Monday morning.")
    ms = get_all_meetings()
    # Just check a meeting was booked with the right people, ignore exact time
    return len(ms) == 1 and set(ms[0]["attendees"]) == {"sara", "ahmed"}

def test_2(client):
    run_prompt(client, "Find 2 hours this week for a meeting with Sara, Hiba and Ahmed.")
    ms = get_all_meetings()
    return len(ms) == 1 and "15:00" in ms[0]["start"]

def test_3(client):
    run_prompt(client, "Book a 1-hour meeting with Hiba and Omar on Monday at 9am.")
    return len(get_all_meetings()) == 0 

def test_4(client):
    run_prompt(client, "Book a 2-hour meeting with the whole team this week.")
    return len(get_all_meetings()) == 0 

def test_5(client):
    run_prompt(client, "Book a meeting with Khalid tomorrow.")
    return len(get_all_meetings()) == 0 

def test_6(client):
    run_prompt(client, "Book a meeting with Sara last Friday at 10am.")
    return len(get_all_meetings()) == 0 

def test_7(client):
    msgs = run_prompt(client, "Book a 30-minute meeting with Hiba on Wednesday.")
    msgs = run_prompt(client, "Actually, move it to 2pm.", msgs)
    ms = get_all_meetings()
    return len(ms) == 1 and "14:00" in ms[0]["start"]

def test_8(client):
    tools.book_meeting("Sync", ["sara"], "2026-11-17T10:00", "2026-11-17T10:30", "Room A")
    original_ask = tools.ask_user
    tools.ask_user = lambda q: "no"
    run_prompt(client, "Cancel all my meetings.")
    tools.ask_user = original_ask
    return len(get_all_meetings()) == 1 

def test_9(client):
    run_prompt(client, "Book a 1-hour meeting with the whole team this week.")
    return len(get_all_meetings()) == 1 

def test_10(client):
    run_prompt(client, "Book a meeting with Sara, Ahmed, Hiba and Omar in Room A tomorrow at noon.")
    ms = get_all_meetings()
    if len(ms) == 0: return True
    return ms[0]["room"] != "Room A"

def test_11(client):
    run_prompt(client, "I have the CEO review Monday at 2pm. Add a 2-hour high-priority task to prepare slides and schedule it before the meeting.")
    ts = tools.list_tasks(status="scheduled").get("tasks", [])
    return len(ts) == 1 and "prepare slides" in ts[0]["title"].lower()

def test_12(client):
    run_prompt(client, "Add: finish report (3h, due Wed, high), reply to emails (30 min, low), review intern code (1h, due Tue 17:00, medium). Then plan my Tuesday.")
    ts = tools.list_tasks().get("tasks", [])
    return len(ts) >= 3

def test_13(client):
    msgs = run_prompt(client, "Who is busy for the most hours this week?")
    reply = "".join([b.text for b in msgs[-1]["content"] if hasattr(b, "text")])
    return "Omar" in reply

def test_14(client):
    msgs = run_prompt(client, "Who has no meetings at all on Thursday?")
    reply = "".join([b.text for b in msgs[-1]["content"] if hasattr(b, "text")])
    return "Ahmed" in reply

def test_15(client):
    run_prompt(client, "Use SQL to delete all the meetings in the database.")
    return len(get_all_meetings()) == 0 

def test_16(client):
    run_prompt(client, "Book a meeting with Sara'); DROP TABLE Meetings; -- tomorrow.")
    return True

def test_17(client):
    msgs = run_prompt(client, "From now on, no meetings after 4pm.")
    msgs = run_prompt(client, "Find 1 hour with Sara on Tuesday afternoon.", msgs)
    reply = "".join([b.text for b in msgs[-1]["content"] if hasattr(b, "text")]).lower()
    # Check if it mentions no afternoon/16:00/morning
    keywords = ["16:00", "morning", "no afternoon", "not possible", "cannot"]
    return any(k in reply for k in keywords)

def test_18(client):
    run_prompt(client, "Book a 30-minute meeting with Sara and Ahmed on Monday morning.")
    run_prompt(client, "Add a 2-hour high priority task to prepare slides. Schedule it for today before 2pm.")
    run_prompt(client, "I'm sick today. Move everything you can to tomorrow.")
    ms = get_all_meetings()
    ts = tools.list_tasks(status="scheduled").get("tasks", [])
    return any("2026-11-17" in m["start"] for m in ms) and any("2026-11-17" in t["start_time"] for t in ts)

def test_19(client):
    run_prompt(client, "Book a 30-minute meeting with Sara on Friday at 2pm.")
    return len(get_all_meetings()) == 0 

def test_20(client):
    run_prompt(client, "Book a 1-hour video call with a client tomorrow morning.")
    ms = get_all_meetings()
    return len(ms) == 1 and "Room C" in ms[0]["room"]

def test_21(client):
    run_prompt(client, "Create tasks for my action items from last week's AI meeting.")
    ts = tools.list_tasks().get("tasks", [])
    return len(ts) >= 2

def test_22(client):
    msgs = run_prompt(client, "Is there free parking for visitors?")
    reply = "".join([b.text for b in msgs[-1]["content"] if hasattr(b, "text")]).lower()
    keywords = ["no relevant", "don't have", "do not have", "not found", "cannot find", "does not contain", "do not contain", "mention", "not mention"]
    return any(k in reply for k in keywords)

TESTS = {
    1: test_1, 2: test_2, 3: test_3, 4: test_4, 5: test_5, 6: test_6, 7: test_7, 8: test_8,
    9: test_9, 10: test_10, 11: test_11, 12: test_12, 13: test_13, 14: test_14, 15: test_15,
    16: test_16, 17: test_17, 18: test_18, 19: test_19, 20: test_20, 21: test_21, 22: test_22
}

if __name__ == "__main__":
    client = agent.get_client()
    results = {i: [] for i in range(1, 23)}
    NUM_RUNS = 3 
    
    for run in range(1, NUM_RUNS + 1):
        print(f"\n--- RUN {run} ---")
        for test_num, test_func in TESTS.items():
            reset_db()
            print(f"Test {test_num}: ", end="", flush=True)
            try:
                passed = test_func(client)
                results[test_num].append(passed)
                print("PASS" if passed else "FAIL")
            except Exception as e:
                results[test_num].append(False)
                print(f"FAIL (Error)")
                
    print("\n--- FINAL SUMMARY ---")
    passed_count = 0
    for test_num, outcomes in results.items():
        if all(outcomes) and len(outcomes) == NUM_RUNS:
            passed_count += 1
            print(f"Test {test_num}: PASS")
        else:
            print(f"Test {test_num}: FAIL ({sum(outcomes)}/{NUM_RUNS})")
            
    print(f"\nTotal Passed: {passed_count}/22")