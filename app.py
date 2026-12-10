"""
Streamlit app for the Meeting Scheduler Agent.
Run:  python -m streamlit run app.py
"""
import streamlit as st
import bcrypt
import requests
import db
from datetime import datetime, timedelta

# Cookie Manager import (with graceful fallback)
try:
    import extra_streamlit_components as stx
    _COOKIES_AVAILABLE = True
except ImportError:
    _COOKIES_AVAILABLE = False

st.set_page_config(page_title="Scheduler Agent", page_icon="📅", layout="wide")

# ==========================================
# COOKIE MANAGER (must be called early)
# ==========================================
if _COOKIES_AVAILABLE:
    cookie_manager = stx.CookieManager()

# ==========================================
# 1. PERSISTENT LOGIN — Check Cookie
# ==========================================
if "logged_in" not in st.session_state:
    st.session_state.logged_in = False

if "just_logged_out" not in st.session_state:
    st.session_state.just_logged_out = False

# Auto-login from cookie if session expired
# We ONLY auto-login if the user didn't explicitly click Logout
if not st.session_state.get("logged_in") and _COOKIES_AVAILABLE and not st.session_state.just_logged_out:
    try:
        saved_user = cookie_manager.get(cookie="scheduler_user")
        if saved_user:
            st.session_state.logged_in = True
            st.session_state.username = saved_user
            st.session_state.page = "Chat"
    except Exception:
        pass  # Cookie not set yet — ignore

# ==========================================
# 2. LOGIN FORM (shown when not logged in)
# ==========================================
if not st.session_state.get("logged_in"):
    st.title("🔐 Meeting Scheduler Login")
    st.write("Please log in to access the chat.")

    with st.form("login_form"):
        username = st.selectbox("Who are you?", ["nour", "sara", "ahmed", "hiba", "omar"])
        password = st.text_input("Password (Hint: password123)", type="password")
        submitted = st.form_submit_button("Login")

        if submitted:
            with db.get_connection() as conn:
                cursor = conn.cursor()
                cursor.execute("SELECT password_hash FROM dbo.People WHERE person_id = ?", username)
                row = cursor.fetchone()

                if row and row.password_hash:
                    if bcrypt.checkpw(password.encode("utf-8"), row.password_hash.encode("utf-8")):
                        st.session_state.logged_in = True
                        st.session_state.username = username
                        st.session_state.page = "Chat"
                        st.session_state.just_logged_out = False  # Reset the flag on login

                        # Set persistent cookie (30 days)
                        if _COOKIES_AVAILABLE:
                            try:
                                cookie_manager.set(
                                    "scheduler_user",
                                    username,
                                    expires_at=datetime.now() + timedelta(days=30)
                                )
                            except Exception:
                                pass  # Cookie set failed — not critical
                        st.rerun()
                    else:
                        st.error("❌ Wrong password!")
                else:
                    st.error("❌ User not found or password not set.")

    st.stop()

# ==========================================
# 3. SIDEBAR
# ==========================================
with st.sidebar:
    st.success(f"👤 Logged in as: **{st.session_state.username.title()}**")

    # --- Navigation ---
    st.markdown("---")
    st.subheader("Navigation")

    if "page" not in st.session_state:
        st.session_state.page = "Chat"

    if st.button("💬 Chat Assistant", use_container_width=True):
        st.session_state.page = "Chat"
        st.rerun()
    if st.button("📈 Monitoring Dashboard", use_container_width=True):
        st.session_state.page = "Monitoring"
        st.rerun()

    # --- Pending Drafts ---
    st.markdown("---")
    st.subheader("📥 My Pending Drafts")

    try:
        r = requests.get(
            "http://localhost:8001/events",
            params={"person_id": st.session_state.username},
            headers={"X-API-Key": "ext_secret_key_123"},
            timeout=5,
        )
        if r.status_code == 200:
            events = r.json().get("events", [])
            drafts = [e for e in events if e["status"] == "draft"]

            if not drafts:
                st.info("No pending drafts.")
            else:
                for d in drafts:
                    with st.expander(f"📋 {d['title']} ({d['start'][:16]})"):
                        st.write(f"**Time:** {d['start'][:16]} → {d['end'][:16]}")
                        st.write(f"**Room:** {d.get('room') or 'Not specified'}")
                        col1, col2 = st.columns(2)
                        if col1.button("✅ Approve", key=f"app_{d['event_id']}"):
                            ap = requests.post(
                                f"http://localhost:8001/events/{d['event_id']}/approve",
                                headers={"X-API-Key": "ext_secret_key_123"},
                            )
                            if ap.status_code == 200:
                                st.success("Approved! ✅")
                                st.rerun()
                            else:
                                st.error("Failed to approve.")
                        if col2.button("❌ Reject", key=f"rej_{d['event_id']}"):
                            rj = requests.post(
                                f"http://localhost:8001/events/{d['event_id']}/cancel",
                                headers={"X-API-Key": "ext_secret_key_123"},
                            )
                            if rj.status_code == 200:
                                st.warning("Draft rejected.")
                                st.rerun()
                            else:
                                st.error("Failed to reject.")
        else:
            st.warning("Could not connect to calendar service.")
    except Exception as e:
        st.caption(f"Calendar service offline: {e}")

    # --- Confirmed Inbox ---
    st.markdown("---")
    st.subheader("📬 My Inbox (Confirmed)")

    try:
        r_inbox = requests.get(
            "http://localhost:8001/events",
            params={"person_id": st.session_state.username},
            headers={"X-API-Key": "ext_secret_key_123"},
            timeout=5,
        )
        if r_inbox.status_code == 200:
            inbox_events = r_inbox.json().get("events", [])
            confirmed = [e for e in inbox_events if e["status"] == "confirmed"]
            if not confirmed:
                st.info("No confirmed meetings yet.")
            else:
                for m in confirmed:
                    st.success(
                        f"📅 **{m['title']}**  \n"
                        f"🕐 {m['start'][:16]} → {m['end'][:16]}  \n"
                        f"📍 {m.get('room') or 'N/A'}"
                    )
        else:
            st.caption("Could not load inbox.")
    except Exception as e:
        st.caption(f"Inbox offline: {e}")

    # --- Logout ---
    st.markdown("---")
    if st.button("🚪 Logout", use_container_width=True):
        # 1. Set flag so auto-login is bypassed on rerun
        st.session_state.just_logged_out = True
        
        # 2. Clear persistent cookie
        if _COOKIES_AVAILABLE:
            try:
                cookie_manager.delete("scheduler_user")
            except Exception:
                pass
        
        # 3. Clear session state (but KEEP the just_logged_out flag)
        for key in list(st.session_state.keys()):
            if key != "just_logged_out":
                del st.session_state[key]
                
        # 4. Rerun (will now show login page, not auto-login)
        st.rerun()

# ==========================================
# 4. PAGE ROUTING
# ==========================================

# ---- CHAT PAGE ----
if st.session_state.page == "Chat":
    st.title(f"📅 Scheduler Agent — Welcome, {st.session_state.username.title()}!")

    if "messages" not in st.session_state:
        st.session_state.messages = []

    # Display previous messages with feedback buttons
    for msg in st.session_state.messages:
        if msg["role"] == "user":
            with st.chat_message("user"):
                st.write(msg["content"])
        elif msg["role"] == "assistant":
            with st.chat_message("assistant"):
                st.write(msg["content"])

                # 👍 / 👎 Feedback buttons
                fb_col1, fb_col2, _ = st.columns([1, 1, 10])
                msg_idx = st.session_state.messages.index(msg)

                if fb_col1.button("👍", key=f"up_{msg_idx}"):
                    with db.get_connection() as conn:
                        cursor = conn.cursor()
                        cursor.execute(
                            "INSERT INTO dbo.Feedback (user_id, message_index, rating) VALUES (?, ?, 'up')",
                            st.session_state.username, msg_idx
                        )
                        conn.commit()
                    st.toast("Thanks for the feedback! 🎉")

                if fb_col2.button("👎", key=f"down_{msg_idx}"):
                    with db.get_connection() as conn:
                        cursor = conn.cursor()
                        cursor.execute(
                            "INSERT INTO dbo.Feedback (user_id, message_index, rating) VALUES (?, ?, 'down')",
                            st.session_state.username, msg_idx
                        )
                        conn.commit()
                    st.toast("Feedback recorded. We'll improve! 🙏")

    # Chat Input with spinner (reduces perceived blur/freeze)
    if user_text := st.chat_input("Ask me to schedule something..."):
        # Show user message immediately
        with st.chat_message("user"):
            st.write(user_text)

        # Show spinner while agent thinks
        with st.chat_message("assistant"):
            with st.spinner("Agents are thinking and checking rules..."):
                try:
                    import multi_agent
                    reply = multi_agent.run_agent_for_user(user_text, st.session_state.username)
                    st.write(reply)
                except Exception as e:
                    st.error(f"An error occurred: {e}")
                    reply = "Sorry, I encountered an error. Please try again."

        st.session_state.messages.append({"role": "user", "content": user_text})
        st.session_state.messages.append({"role": "assistant", "content": reply})

# ---- MONITORING PAGE ----
elif st.session_state.page == "Monitoring":
    st.title("📈 System Monitoring Dashboard")
    st.caption("Live metrics from dbo.EvalResults, dbo.Feedback, and dbo.AgentLogs")

    with db.get_connection() as conn:
        cursor = conn.cursor()

        # --- Feedback ---
        st.subheader("💬 User Feedback")
        cursor.execute("SELECT rating, COUNT(*) as count FROM dbo.Feedback GROUP BY rating")
        fb_data = {r.rating: r.count for r in cursor.fetchall()}
        col1, col2 = st.columns(2)
        col1.metric("Thumbs Up 👍", fb_data.get("up", 0))
        col2.metric("Thumbs Down 👎", fb_data.get("down", 0))

        st.markdown("---")

        # --- Request Stats ---
        st.subheader("⚡ Request Stats (Last Hour)")
        cursor.execute("""
            SELECT COUNT(*) as total_reqs,
                   SUM(CASE WHEN passed = 0 THEN 1 ELSE 0 END) as failed_reqs
            FROM dbo.EvalResults
            WHERE created_at >= DATEADD(hour, -1, GETDATE())
        """)
        stats = cursor.fetchone()
        total_reqs   = stats.total_reqs   if stats else 0
        total_failed = stats.failed_reqs  if stats else 0

        cursor.execute("""
            SELECT SUM(cost_usd) FROM dbo.EvalResults
            WHERE CAST(created_at AS DATE) = CAST(GETDATE() AS DATE)
        """)
        daily_cost = cursor.fetchone()[0] or 0.0

        col3, col4, col5 = st.columns(3)
        col3.metric("Requests (Last Hour)", total_reqs)
        err_rate = (total_failed / total_reqs * 100) if total_reqs > 0 else 0.0
        col4.metric("Error Rate", f"{err_rate:.1f}%")
        col5.metric("Cost Today (USD)", f"${daily_cost:.4f}")

        # --- Alerts ---
        st.markdown("---")
        st.subheader("🚨 Alerts")
        alert_fired = False
        if err_rate > 5.0:
            st.error(f"🚨 **ALERT:** Error rate is {err_rate:.1f}% (above 5% threshold)!")
            alert_fired = True
        if daily_cost > 5.00:
            st.error(f"🚨 **ALERT:** Daily cost is ${daily_cost:.2f} (above $5.00 limit)!")
            alert_fired = True
        if not alert_fired:
            st.success("✅ All metrics are within normal limits.")

        st.markdown("---")

        # --- Latency ---
        st.subheader("⏱️ Latency (Last 24h)")
        cursor.execute("""
            SELECT latency_ms FROM dbo.EvalResults
            WHERE created_at >= DATEADD(day, -1, GETDATE())
              AND latency_ms IS NOT NULL
            ORDER BY latency_ms
        """)
        latencies = [r.latency_ms for r in cursor.fetchall()]
        if latencies:
            avg_lat = sum(latencies) / len(latencies)
            p95_lat = latencies[max(0, int(len(latencies) * 0.95) - 1)]
            col6, col7 = st.columns(2)
            col6.metric("Average Latency (ms)", f"{avg_lat:.0f}")
            col7.metric("P95 Latency (ms)", f"{p95_lat}")
        else:
            st.info("No latency data for the last 24 hours.")

        st.markdown("---")

        # --- Agent Health ---
        st.subheader("🔧 Agent Health (Today)")
        col8, col9 = st.columns(2)
        with col8:
            cursor.execute("""
                SELECT COUNT(*) FROM dbo.AgentLogs
                WHERE tool_output LIKE '%error%'
                  AND CAST(created_at AS DATE) = CAST(GETDATE() AS DATE)
            """)
            st.metric("Failed Tool Calls", cursor.fetchone()[0])
        with col9:
            cursor.execute("""
                SELECT COUNT(*) FROM dbo.AgentLogs
                WHERE tool_output LIKE '%Reviewer rejected%'
                  AND CAST(created_at AS DATE) = CAST(GETDATE() AS DATE)
            """)
            st.metric("Reviewer Rejections", cursor.fetchone()[0])

        st.markdown("---")

        # --- Pass Rate ---
        st.subheader("📊 Pass Rate by Agent Version")
        cursor.execute("""
            SELECT version,
                   COUNT(*) AS total,
                   ROUND(SUM(CASE WHEN passed=1 THEN 1 ELSE 0 END)*100.0/COUNT(*), 1) AS pass_rate
            FROM dbo.EvalResults
            GROUP BY version
        """)
        rows = cursor.fetchall()
        if rows:
            import pandas as pd
            df = pd.DataFrame(
                [(r.version, r.total, float(r.pass_rate)) for r in rows],
                columns=["Version", "Total Runs", "Pass Rate (%)"]
            )
            st.dataframe(df, use_container_width=True)
        else:
            st.info("No eval data yet. Run python run_eval.py first.")