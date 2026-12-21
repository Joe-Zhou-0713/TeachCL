# TeachCL RP pilot

This standalone pilot has no SoSci or PostgreSQL dependencies. It runs the RP prompts and deterministic three-message State Logic, and preserves local per-session research records.

## Run locally

From this directory, install the dependencies and start Streamlit:

```powershell
python -m pip install -r requirements.txt
python -m streamlit run app.py
```

Set `OPENAI_API_KEY` in the environment or configure it in Streamlit secrets before starting. The pilot uses `gpt-6.2-sol` with `reasoning.effort=low` for both coding and chat, and `text.verbosity=medium` for chat. The model and settings are recorded in each new session's `model_settings`. Never commit the API key or participant data.

## GitHub and Streamlit Community Cloud

Put the contents of this folder in a private GitHub repository, including `requirements.txt`, `prompts/`, `ui.css`, and `chat_input_shortcuts.html`. Create a Streamlit app using `app.py` as the entry point, then configure `OPENAI_API_KEY` in the app's secrets settings. If using the containing project repository, choose `RP_test/app.py` and ensure the dependency file is available beside it.

## Pilot configuration

- `RP_CONDITION`: `AIS_ENABLED` (default) or `AIS_DISABLED`. Set on the host before a pilot session starts.
- `RP_SCENARIO_ID`: defaults to `PILOT`.
- `RP_SCENARIO_TEXT`: optional actual design scenario. If blank, the chatbot relies on the teacher's supplied context.
- `RP_DATA_DIR`: directory for local JSON snapshots, defaults to `data/` beside the app.
- `RP_ALLOW_EXPORT`: `true` (default) shows a research ZIP download only after ending a session. Set `false` to hide it from pilot participants when the researcher already has direct access to the data directory.

Participants enter their assigned code, converse with Aiden, and use **End pilot session** below the conversation. Alt+Enter and Shift+Enter add a line break and Enter sends the message. The chat preserves participants' line breaks and indentation. A completed session can be downloaded as a ZIP named after the participant code (for example, `00123.zip`), containing the transcript, full structured record, message CSV, segment-level coding CSV, decision CSV, and `reflections.csv`. A local JSON snapshot is also written on each submission and successful turn. For Cloud runs, local filesystem persistence is temporary and can be lost when an instance restarts. Collect the ZIP from each pilot session before leaving the app. Share the base app URL with testers so each person can start a separate session.

Every normal teaching reply streams to the chat as the model generates it. On an authorized reflection turn, the completed normal reply is followed by a separate reflection dialog containing the exact fixed stimulus and a text input. After entering a response and selecting **Submit and continue**, Aiden automatically streams a short continuation. Neither the separate reflection response nor the automatic assistant continuation increments the teacher-message count. The app records the reflection independently and stores each turn's coding and decision privately during the chat. An interrupted model stream is recorded as a partial attempt; retrying the pending message does not count it twice.
