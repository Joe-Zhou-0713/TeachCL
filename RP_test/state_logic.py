"""Deterministic implementation of the RP study's State Logic contract."""

from datetime import datetime, timezone
import json
import math
import re


SOCIAL = ("S1", "S2a", "S2b", "S2c", "S3", "S4", "S5")
SUPPLEMENTARY = ("PC", "SC", "U", "O")
PATTERN_COUNTERS = {
    "P1": "p1_count", "P2": "p2_count", "P3-FEEDBACK": "p3_feedback_count",
    "P3-ACCEPTANCE": "p3_acceptance_count", "P4": "p4_count", "P5": "p5_count",
}
COUNTERS = ("teacher_message_count", "window_number", *PATTERN_COUNTERS.values(), "session_prompt_count")


def utc_now():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def as_object(value):
    if isinstance(value, str):
        value = re.sub(r"^\s*```(?:json)?\s*|\s*```\s*$", "", value.strip(), flags=re.I)
        try:
            value = json.loads(value)
        except ValueError:
            return {}
    return value if isinstance(value, dict) else {}


def normalize_code(value):
    code = str(value).strip().upper()
    return code[:2] + code[2:].lower() if code in ("S2A", "S2B", "S2C") else code


def ordered_codes(values, allowed=SOCIAL):
    normalized = {normalize_code(value) for value in values}
    return [code for code in allowed if code in normalized]


def parse_detector(raw):
    detector = as_object(raw)
    for key in ("output", "content"):
        if "segments" not in detector and key in detector:
            detector = as_object(detector[key]) or detector
    return detector


def number(value, fallback):
    try:
        result = float(value or 0)  # JSON null and blank convert to zero.
        return int(result) if math.isfinite(result) and result.is_integer() else result if math.isfinite(result) else fallback
    except (ValueError, TypeError, OverflowError):
        return fallback


def boolean(value, fallback=False):
    if isinstance(value, (bool, int, float)):
        return bool(value)
    if isinstance(value, str) and value.strip().lower() in ("true", "false"):
        return value.strip().lower() == "true"
    return fallback


def decide(detector, flow_state, runtime):
    detector = parse_detector(detector)
    previous = as_object(flow_state.get("ais_state"))
    state = {key: number(previous.get(key, flow_state.get(key, 0)), number(flow_state.get(key, 0), 0))
             for key in COUNTERS}
    buffer = previous.get("window_buffer", flow_state.get("window_buffer", []))
    buffer = [ordered_codes(item) for item in buffer[-2:]] if isinstance(buffer, list) and all(isinstance(item, list) for item in buffer) else []
    condition = str(flow_state.get("condition") or previous.get("condition") or "UNASSIGNED").strip().upper()
    condition_valid = condition in ("AIS_ENABLED", "AIS_DISABLED")
    if not condition_valid:
        condition = "UNASSIGNED"
    state.update({
        "version": "5.0-scaffolding-design", "record_type": "runtime_support_decision",
        "runtime_codes_are_outcome_scores": False, "state_recorded_at": runtime["state_recorded_at"],
        "condition": condition, "condition_valid": condition_valid,
        "ais_enabled": condition == "AIS_ENABLED",
        "debug_enabled": boolean(flow_state.get("debug_enabled"), boolean(previous.get("debug_enabled"))),
    })
    for key, default in (("flow_version", "n3-report-2026-11-29"), ("participant_code", ""),
                         ("study_phase", "UNASSIGNED"), ("session_run_id", ""), ("scenario_id", "")):
        state[key] = str(flow_state.get(key) or previous.get(key) or default).strip()
    state["study_phase"] = state["study_phase"].upper()
    for key in ("native_session_id", "native_chat_id", "native_chatflow_id"):
        state[key] = str(runtime.get(key) or "").strip()
    segments = detector.get("segments")
    codes = detector.get("message_codes", [])
    valid_segments = isinstance(segments, list) and bool(segments) and all(
        isinstance(segment, dict) and normalize_code(segment.get("code")) in SOCIAL + SUPPLEMENTARY for segment in segments)
    valid_codes = isinstance(codes, list) and all(normalize_code(code) in SOCIAL for code in codes)
    detector_valid = valid_segments and valid_codes
    segment_codes = [normalize_code(segment.get("code")) for segment in segments if isinstance(segment, dict)] if isinstance(segments, list) else []
    current = ordered_codes(segment_codes + (codes if isinstance(codes, list) else []))
    supplementary = ordered_codes(segment_codes, SUPPLEMENTARY)
    closure = isinstance(segments, list) and any(
        isinstance(segment, dict) and normalize_code(segment.get("code")) == "PC"
        and str(segment.get("function", "")).strip().lower() == "task closure" for segment in segments)
    errors = []
    if not condition_valid: errors.append("invalid_condition")
    if not detector_valid: errors.append("invalid_detector_output")
    metadata_errors = []
    if not state["participant_code"]: metadata_errors.append("missing_participant_code")
    if state["study_phase"] not in ("TASK", "SESSION1", "SESSION2", "SESSION3"): metadata_errors.append("invalid_study_phase")
    if not state["session_run_id"]: metadata_errors.append("missing_session_run_id")
    if not state["scenario_id"]: metadata_errors.append("missing_scenario_id")
    errors.extend(metadata_errors)
    ready = not errors
    window = []
    counts = {}
    prevalence = {}
    matched = []
    if ready:
        state["teacher_message_count"] += 1
        buffer.append(current)
        if len(buffer) == 3:
            state["window_number"] += 1
            window, buffer = buffer, []
            counts = {code: sum(code in message for message in window) for code in SOCIAL}
            prevalence = {code: round(count / 3, 2) for code, count in counts.items()}
            counts["S2b_or_S2c"] = sum("S2b" in message or "S2c" in message for message in window)
            if not counts["S4"] and not counts["S5"]:
                for pattern, code in (("P1", "S1"), ("P2", "S2a"), ("P3-FEEDBACK", "S2b_or_S2c"), ("P3-ACCEPTANCE", "S3")):
                    if counts[code] >= 2:
                        matched.append(pattern)
            if counts["S4"] >= 2 and not counts["S5"]:
                matched.append("P4")
            if counts["S5"]:
                matched.append("P5")
    selected = matched[-1] if matched else "NONE"
    if selected in PATTERN_COUNTERS:
        state[PATTERN_COUNTERS[selected]] += 1
    support = selected not in ("NONE", "P5")
    display = ready and state["ais_enabled"] and bool(window) and support and not closure
    if display:
        state["session_prompt_count"] += 1
    reasons = ((not condition_valid, "invalid_condition"), (not detector_valid, "invalid_detector_output"),
               (bool(metadata_errors), "invalid_study_metadata"), (not window, "window_not_complete"),
               (selected == "NONE", "no_pattern"), (selected == "P5", "no_support_needed"),
               (closure, "task_closure"), (not state["ais_enabled"], "ais_disabled"))
    state.update({
        "metadata_valid": not metadata_errors, "detector_valid": detector_valid,
        "configuration_error": ";".join(errors), "segment_codes": segment_codes,
        "current_message_codes": current, "current_supplementary_codes": supplementary,
        "uncertain_segments_present": "U" in supplementary, "task_closure": closure,
        "window_buffer": buffer, "window_complete": bool(window), "window_messages": window,
        "code_message_counts": counts, "code_prevalence": prevalence, "matched_patterns": matched,
        "selected_pattern": selected, "support_needed": support, "adaptive_should_display": display,
        "suppression_reason": next((reason for active, reason in reasons if active), ""),
    })
    return state
