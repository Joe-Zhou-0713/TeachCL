"""Standalone Streamlit pilot for the RP chatbot."""

import copy
import base64
from html import escape
import json
import os
from pathlib import Path
import uuid
import streamlit as st

from chatbot import prepare_turn, stream_reply, stream_continuation, REFLECTIONS
from records import save_record, load_record, build_zip, session_zip_filename
from state_logic import utc_now
from llm_client import MODEL_NAME, MODEL_SETTINGS


st.set_page_config(page_title="TeachCL Co-design Assistant", layout="centered")
st.markdown(f"<style>{Path(__file__).with_name('ui.css').read_text(encoding='utf-8')}</style>", unsafe_allow_html=True)
st.title("TeachCL Co-design Assistant")
st.caption("Co-design a collaborative learning activity with Aiden.")

if not os.environ.get("OPENAI_API_KEY", "").strip():
    try:
        key = st.secrets.get("OPENAI_API_KEY", "")
    except (FileNotFoundError, st.errors.StreamlitSecretNotFoundError):
        key = ""
    if key:
        os.environ["OPENAI_API_KEY"] = key
    else:
        st.error("The OpenAI API key has not been configured. Please contact the study team.")
        st.stop()

if "record" not in st.session_state:
    st.session_state.record = None
    st.session_state.prepared = None
    st.session_state.pending = None
    st.session_state.save_pending = None

resume_id = st.query_params.get("session")
if st.session_state.record is None and resume_id:
    try:
        st.session_state.record = load_record(resume_id)
        st.session_state.pending = bool(st.session_state.record.get("pending_message"))
    except (OSError, ValueError):
        st.warning("This saved local session could not be opened.")
        del st.query_params["session"]


def store(candidate):
    try:
        save_record(candidate)
    except OSError:
        st.session_state.save_pending = candidate
        st.error("The study record could not be saved. Please retry saving before continuing.")
        return False
    st.session_state.record = candidate
    st.session_state.save_pending = None
    return True


def display_response(chunks, visible_chunks):
    def track_chunks():
        for chunk in chunks:
            visible_chunks.append(chunk)
            yield chunk

    with st.chat_message("assistant"):
        st.write_stream(track_chunks(), cursor="▌")
    return "".join(visible_chunks)


def render_message(message):
    with st.chat_message(message["role"]):
        if message["role"] == "user":
            st.markdown(f'<div class="participant-message">{escape(message["content"])}</div>', unsafe_allow_html=True)
        else:
            st.markdown(message["content"])


def render_session_download(record):
    # Cloud's media-file endpoint can fail even after the ZIP is built. Send
    # the current session's ZIP bytes with the UI and save them in the browser.
    encoded = base64.b64encode(build_zip(record)).decode("ascii")
    filename = escape(session_zip_filename(record), quote=True)
    st.iframe(
        f"""<body style="margin:0;font:16px sans-serif">
        <a id="rp-download-session-zip" href="data:application/zip;base64,{encoded}" download="{filename}"
           style="display:inline-block;padding:0.6rem 1rem;background:#fff;color:#31333f;border:1px solid #ccc;
                 border-radius:0.5rem;text-decoration:none;cursor:pointer">Download session data (ZIP)</a>
        </body>""",
        height=50,
    )
    with st.expander("If the ZIP does not download"):
        st.caption("Copy this complete session record and save it as a JSON file for the study team.")
        st.code(json.dumps(record, ensure_ascii=False, indent=2), language="json")


@st.dialog("Your interaction with the chatbot", width="large", dismissible=False)
def reflection_dialog(reflection):
    st.markdown(reflection["prompt"])
    with st.form(f"reflection_{reflection['reflection_id']}", border=False):
        answer = st.text_area("Your reflection", label_visibility="collapsed", height=200, max_chars=8000)
        submit = st.form_submit_button("Submit and continue", type="primary")
    if submit and not answer.strip():
        st.warning("Please enter your reflection before submitting.")
        return
    if submit:
        candidate = copy.deepcopy(st.session_state.record)
        saved = next(item for item in candidate["reflections"] if item["reflection_id"] == reflection["reflection_id"])
        if saved["status"] == "pending":
            saved.update(status="answered", answer=answer, resolved_at=utc_now(),
                         continuation_status="pending")
            store(candidate)
        st.rerun()


if st.session_state.save_pending is not None:
    st.error("The study record could not be saved. Please retry.")
    if st.button("Retry saving") and store(st.session_state.save_pending):
        st.rerun()
    st.stop()

if st.session_state.record is None:
    with st.form("start_pilot"):
        participant_code = st.text_input("Participant code", max_chars=64)
        start = st.form_submit_button("Start conversation")
    if start:
        participant_code = participant_code.strip() or "P_" + uuid.uuid4().hex[:8]
        scenario_text = os.environ.get("RP_SCENARIO_TEXT", "")
        record = {
            "record_type": "rp_pilot", "participant_code": participant_code,
            "session_run_id": "RP_" + uuid.uuid4().hex,
            "condition": os.environ.get("RP_CONDITION", "AIS_ENABLED").strip().upper(),
            "study_phase": "TASK", "scenario_id": os.environ.get("RP_SCENARIO_ID", "PILOT"),
            "scenario_text": scenario_text, "model": MODEL_NAME,
            "model_settings": MODEL_SETTINGS,
            "created_at": utc_now(), "status": "in_progress",
            "messages": [], "turns": [], "reflections": [], "errors": [], "ais_state": {},
            "pending_message": None,
        }
        if record["condition"] not in ("AIS_ENABLED", "AIS_DISABLED") or not record["scenario_id"].strip():
            st.error("The pilot configuration is invalid. Please contact the study team.")
        elif store(record):
            st.query_params["session"] = record["session_run_id"]
            st.rerun()
    st.stop()

record = st.session_state.record
if record["status"] == "in_progress" and record.get("model_settings") != MODEL_SETTINGS:
    st.warning("This saved session uses a different model configuration. Download its existing data and start a new conversation for this test.")
    render_session_download(record)
    if st.button("Start a new conversation"):
        st.session_state.record = None
        st.session_state.pending = None
        st.session_state.prepared = None
        if "session" in st.query_params:
            del st.query_params["session"]
        st.rerun()
    st.stop()
if record["scenario_text"]:
    with st.expander("Design scenario", expanded=not record["messages"]):
        st.markdown(record["scenario_text"])

for message in record["messages"]:
    render_message(message)

if record["status"] == "completed":
    st.button("End pilot session", disabled=True)
    if os.environ.get("RP_ALLOW_EXPORT", "true").lower() == "true":
        render_session_download(record)
    if st.button("Start a new conversation"):
        st.session_state.record = None
        st.session_state.pending = None
        st.session_state.prepared = None
        if "session" in st.query_params:
            del st.query_params["session"]
        st.rerun()
    st.stop()

pending = record.get("pending_message")
pending_reflection = next((item for item in record.get("reflections", []) if item["status"] == "pending"), None)
pending_continuation = next((item for item in record.get("reflections", []) if item.get("continuation_status") == "pending"), None)

if pending_continuation and not pending and not pending_reflection:
    # This is an assistant-only turn; the separate answer never reaches the
    # coding model or advances State Logic.
    candidate = copy.deepcopy(record)
    reflection = next(item for item in candidate["reflections"] if item["reflection_id"] == pending_continuation["reflection_id"])
    visible_chunks = []
    try:
        with st.spinner("Aiden is continuing the design conversation…"):
            reply = display_response(stream_continuation(record["messages"], record["scenario_text"], record["ais_state"]), visible_chunks)
    except Exception as error:
        reply = "Let's continue with your lesson design."
        candidate["errors"].append({"timestamp": utc_now(), "error_type": type(error).__name__,
                                    "stage": "reflection_continuation", "reflection_id": reflection["reflection_id"],
                                    "partial_reply": "".join(visible_chunks)})
    timestamp = utc_now()
    candidate["messages"].append({"role": "assistant", "content": reply, "timestamp": timestamp,
                                  "message_type": "reflection_continuation", "reflection_id": reflection["reflection_id"]})
    reflection.update(continuation_status="complete", continuation_at=timestamp)
    if store(candidate):
        st.rerun()
    st.stop()

if pending:
    render_message(pending)

finish = st.button("End pilot session", disabled=not record["turns"] or bool(pending) or bool(pending_reflection))
if finish:
    candidate = copy.deepcopy(record)
    candidate.update(status="completed", completed_at=utc_now())
    if store(candidate):
        st.rerun()
    st.stop()

st.html(Path(__file__).with_name("chat_input_shortcuts.html"), unsafe_allow_javascript=True)
message = st.chat_input("Share your instructional design ideas…", max_chars=8000,
                        disabled=bool(pending) or bool(pending_reflection), key="teacher_input")
if pending_reflection:
    reflection_dialog(pending_reflection)
    st.stop()
if message:
    candidate = copy.deepcopy(record)
    candidate["pending_message"] = {"role": "user", "content": message, "timestamp": utc_now()}
    if store(candidate):
        st.session_state.pending = True
        st.session_state.prepared = None
        st.rerun()
    st.stop()

if pending:
    if not st.session_state.pending:
        st.warning("Your last message is saved. Please retry to continue.")
        if st.button("Retry last message"):
            st.session_state.pending = True
            st.rerun()
        with st.expander("Edit and retry the last message"):
            with st.form("edit_pending"):
                revision = st.text_area("Your message", value=pending["content"], max_chars=8000)
                edit = st.form_submit_button("Send revised message")
            if edit and revision.strip():
                candidate = copy.deepcopy(record)
                candidate["errors"].append({"timestamp": utc_now(), "stage": "pending_message_revised",
                                             "original_message": pending})
                candidate["pending_message"] = {"role": "user", "content": revision, "timestamp": utc_now()}
                if store(candidate):
                    st.session_state.prepared = None
                    st.session_state.pending = True
                    st.rerun()
        st.stop()
    st.session_state.pending = False
    visible_chunks = []
    try:
        with st.spinner("Aiden is preparing a response…"):
            if st.session_state.prepared is None:
                detector, decision = prepare_turn(record["messages"], record, record["ais_state"], record["scenario_text"], pending["content"])
                if decision["configuration_error"]:
                    candidate = copy.deepcopy(record)
                    candidate["errors"].append({"timestamp": utc_now(), "detector": detector, "state": decision})
                    store(candidate)
                    raise ValueError("Invalid detector result")
                st.session_state.prepared = detector, decision
            detector, decision = st.session_state.prepared
        with st.spinner("Aiden is responding…"):
            reply = display_response(stream_reply(record["messages"], record["scenario_text"], pending["content"], decision), visible_chunks)
    except Exception as error:
        # Preserve internal information in the local record while giving a neutral recovery message.
        candidate = copy.deepcopy(st.session_state.record)
        if st.session_state.save_pending is None:
            candidate["errors"].append({"timestamp": utc_now(), "error_type": type(error).__name__,
                                        "partial_reply": "".join(visible_chunks)})
            store(candidate)
        st.rerun()
    candidate = copy.deepcopy(record)
    candidate["messages"].extend([pending, {"role": "assistant", "content": reply, "timestamp": utc_now()}])
    candidate["turns"].append({"turn": len(record["turns"]) + 1, "participant_message": pending["content"],
                               "reply": reply, "detector": detector, "state": decision})
    if decision["adaptive_should_display"]:
        reflection_id = f"{record['session_run_id']}_W{decision['window_number']}"
        candidate.setdefault("reflections", []).append({
            "reflection_id": reflection_id, "trigger_turn": candidate["turns"][-1]["turn"],
            "window_number": decision["window_number"], "selected_pattern": decision["selected_pattern"],
            "prompt": REFLECTIONS[decision["selected_pattern"]], "prompt_recorded_at": utc_now(),
            "status": "pending", "answer": "", "resolved_at": None,
        })
        candidate["turns"][-1]["reflection_id"] = reflection_id
    candidate["ais_state"] = decision
    candidate["pending_message"] = None
    st.session_state.prepared = None
    if store(candidate):
        st.rerun()
