"""Atomic local pilot records and researcher-facing ZIP exports."""

import csv
import io
import json
import os
from pathlib import Path, PureWindowsPath
import re
from tempfile import NamedTemporaryFile
from zipfile import ZipFile, ZIP_DEFLATED


def _data_directory():
    return Path(os.environ.get("RP_DATA_DIR", str(Path(__file__).parent / "data")))


def session_zip_filename(record):
    participant_code = str(record.get("participant_code") or "")
    stem = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", participant_code).strip(" .")
    if not stem:
        stem = record["session_run_id"]
    if PureWindowsPath(stem + ".zip").is_reserved():
        stem = "_" + stem
    return stem + ".zip"


def load_record(session_run_id):
    if not re.fullmatch(r"RP_[0-9a-f]{32}", session_run_id):
        raise ValueError("Invalid local session ID.")
    with (_data_directory() / f"{session_run_id}.json").open(encoding="utf-8") as file:
        record = json.load(file)
    if record.get("session_run_id") != session_run_id:
        raise ValueError("Session ID mismatch.")
    return record


def save_record(record):
    directory = _data_directory()
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / (record["session_run_id"] + ".json")
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=directory, delete=False) as file:
        json.dump(record, file, ensure_ascii=False, indent=2)
        temporary = Path(file.name)
    try:
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def _csv(rows, fields):
    output = io.StringIO(newline="")
    writer = csv.DictWriter(output, fields, extrasaction="ignore")
    writer.writeheader()
    for row in rows:
        normalized = {}
        for key in fields:
            value = row.get(key, "")
            if isinstance(value, (list, dict)):
                value = json.dumps(value, ensure_ascii=False)
            if isinstance(value, str) and value.startswith(("=", "+", "-", "@")):
                value = "'" + value
            normalized[key] = value
        writer.writerow(normalized)
    return output.getvalue().encode("utf-8-sig")


def build_zip(record):
    output = io.BytesIO()
    run_id = record["session_run_id"]
    turns = record["turns"]
    segments = []
    decisions = []
    for turn in turns:
        state = turn["state"]
        metadata = {"participant_code": record["participant_code"], "session_run_id": run_id,
                    "turn": turn["turn"], "participant_message": turn["participant_message"],
                    "reply": turn["reply"]}
        decisions.append({**metadata, **state})
        for index, segment in enumerate(turn["detector"].get("segments", []), 1):
            segments.append({**metadata, "segment_index": index, **segment})
    transcript = "\n\n".join(f"[{message['timestamp']}] {message['role']}: {message['content']}" for message in record["messages"])
    with ZipFile(output, "w", ZIP_DEFLATED) as archive:
        archive.writestr(f"{run_id}.json", json.dumps(record, ensure_ascii=False, indent=2))
        archive.writestr(f"{run_id}.txt", transcript)
        archive.writestr("messages.csv", _csv(record["messages"], ("role", "content", "timestamp", "message_type", "reflection_id")))
        archive.writestr("segments.csv", _csv(segments, ("participant_code", "session_run_id", "turn", "segment_index", "text", "code", "function", "referenced_genai_contribution", "rationale")))
        fields = tuple(decisions[0]) if decisions else ("participant_code", "session_run_id", "turn", "participant_message", "reply")
        archive.writestr("decisions.csv", _csv(decisions, fields))
        reflections = [{"participant_code": record["participant_code"], "session_run_id": run_id, **item}
                       for item in record.get("reflections", [])]
        archive.writestr("reflections.csv", _csv(reflections, (
            "participant_code", "session_run_id", "reflection_id", "trigger_turn", "window_number",
            "selected_pattern", "prompt", "prompt_recorded_at", "status", "answer", "resolved_at",
            "continuation_status", "continuation_at",
        )))
    return output.getvalue()
