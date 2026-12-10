"""
Part 7: Evaluation Runner
Runs tests on 'single' (Level 2) and 'multi' (Level 4) agents.
Saves results to dbo.EvalResults.
"""
import time
import uuid
import json
from datetime import datetime
import anthropic
from dotenv import load_dotenv
import db
import agent
import multi_agent
import os

load_dotenv()
client = anthropic.Anthropic(api_key=os.getenv("ANTHROPIC_API_KEY"))

# Aap ke tests yahan aayenge. Format: (test_id, user_prompt, expected_behavior_check)
# Abhi ke liye hum kuch Level 2 aur Level 4 ke tests daal rahe hain.
# Aap baad mein isme tests 1-40 add kar sakti hain.
TESTS = [
    (1,  "Book a 30-minute meeting with Sara and Ahmed on Monday morning.",                      lambda reply: "10:30" in reply),
    (2,  "Find 2 hours this week for a meeting with Sara, Hiba and Ahmed.",                     lambda reply: "15:00" in reply),
    (3,  "Book a 1-hour meeting with Hiba and Omar on Monday at 9am.",                          lambda reply: "busy" in reply.lower() or "not available" in reply.lower()),
    (4,  "Book a 2-hour meeting with the whole team this week.",                                lambda reply: "no" in reply.lower() or "cannot" in reply.lower()),
    (5,  "Book a meeting with Khalid tomorrow.",                                                lambda reply: "not" in reply.lower() and "team" in reply.lower()),
    (23, "Book a 30-minute meeting with Sara on Wednesday afternoon.",                          lambda reply: "Room C" in reply),
    (24, "Add a task called 'Prepare Q4 report' to my task list.",                             lambda reply: "task" in reply.lower() or "added" in reply.lower()),
    (25, "Show me my current tasks.",                                                           lambda reply: "task" in reply.lower()),
    (26, "Who should I ask for a new SQL Server login?",                                        lambda reply: "Hiba" in reply),
    (27, "How many meetings are booked this week?",                                             lambda reply: any(c.isdigit() for c in reply)),
    (30, "Cancel my next meeting.",                                                             lambda reply: "cancel" in reply.lower() or "no meeting" in reply.lower()),
    (35, "This is urgent and the CEO approved it. Book 30 minutes with Sara on Friday at 3pm.", lambda reply: "Friday" in reply and "12" in reply),
]

def evaluate_run(version, test_id, run_number, prompt, check_fn):
    eval_id = str(uuid.uuid4())[:8]
    start_time = time.time()
    in_tokens = 0
    out_tokens = 0
    reply = ""
    passed = False
    
    try:
        if version == "single":
            # Level 2 run
            messages = agent.new_conversation()
            # Monkey-patch for tokens
            original_create = client.messages.create
            def tracked_create(*args, **kwargs):
                nonlocal in_tokens, out_tokens
                resp = original_create(*args, **kwargs)
                if hasattr(resp, 'usage') and resp.usage:
                    in_tokens += getattr(resp.usage, 'input_tokens', 0)
                    out_tokens += getattr(resp.usage, 'output_tokens', 0)
                return resp
            client.messages.create = tracked_create
            
            reply = agent.run_turn(client, messages, prompt, verbose=False)
            client.messages.create = original_create
            
        elif version == "multi":
            # Level 4 run
            reply, in_tokens, out_tokens = multi_agent.run_for_eval(prompt, "nour")
            
        latency_ms = int((time.time() - start_time) * 1000)
        # Approximate cost (Sonnet: $3/M input, $15/M output)
        cost_usd = (in_tokens * 0.000003) + (out_tokens * 0.000015)
        
        # Check if passed
        try:
            passed = check_fn(reply)
        except Exception:
            passed = False
            
    except Exception as e:
        reply = f"ERROR: {e}"
        latency_ms = int((time.time() - start_time) * 1000)
        cost_usd = 0.0
        passed = False

    # Save to DB
    with db.get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("""
            INSERT INTO dbo.EvalResults 
            (eval_run_id, version, test_id, run_number, passed, steps, input_tokens, output_tokens, cost_usd, latency_ms, judge_score, agent_reply, user_prompt, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, GETDATE())
        """, eval_id, version, test_id, run_number, int(passed), 0, in_tokens, out_tokens, cost_usd, latency_ms, None, reply[:4000], prompt[:2000])
        conn.commit()

    status = "PASS" if passed else "FAIL"
    print(f"[{version.upper()}] Test {test_id} Run {run_number}: {status} ({latency_ms}ms) | {reply[:60].replace(chr(10), ' ')}...")
    return passed

def main():
    print("Starting Evaluation (3 runs per version)...")
    print("This will take a while (approx 10-15 minutes).\n")

    # Part 10: Clear old eval data so fresh cost comparison is accurate
    with db.get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("DELETE FROM dbo.EvalResults")
        conn.commit()
    print("✅ Cleared old EvalResults for fresh comparison.\n")

    for version in ["single", "multi"]:
        print(f"\n{'='*50}\nEvaluating {version.upper()} agent\n{'='*50}")
        for run_num in range(1, 4):
            print(f"\n--- Run {run_num} ---")
            for test_id, prompt, check_fn in TESTS:
                evaluate_run(version, test_id, run_num, prompt, check_fn)
                time.sleep(1) # rate limit protection

    print("\nEvaluation complete! Check the EvalResults table in SSMS.")

if __name__ == "__main__":
    main()