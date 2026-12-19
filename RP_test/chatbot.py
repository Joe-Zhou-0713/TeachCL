"""Model calls and reflection routing for the standalone RP pilot."""

import json
from pathlib import Path
import re
from contextlib import closing
from llm_client import call_openai, stream_openai
from state_logic import SOCIAL, SUPPLEMENTARY, parse_detector, decide, utc_now


PROMPTS = Path(__file__).resolve().parent / "prompts"
DETECTOR_FILE = PROMPTS / "1 Pattern_Detector.txt"
RESPONSE_FILE = PROMPTS / "3 Response_Generator .txt"
REFLECTIONS = {
    "P1": "Before moving on, how could you show Aiden more of your design ideas, and the reasoning behind your responses with Aiden, and ask for feedback on that?",
    "P2": "How could you ask Aiden for further clarification while also explaining your own perspective?",
    "P3-FEEDBACK": "How have you used Aiden's feedback or explanations in the discussion so far?\n\nWhat could you contribute next to develop or critically examine its suggestions?",
    "P3-ACCEPTANCE": "Have you discussed with Aiden which of its latest suggestions you agree or disagree with, and explained your reasoning?",
    "P4": "Do you agree with all of Aiden's design suggestions above?\n\nIf you have any concerns, would it be helpful to choose one suggestion that seems promising but may have limitations, and discuss your concerns with Aiden?",
}

MODAL_RESPONSE_INSTRUCTIONS = """
LOCAL PILOT: SEPARATE REFLECTION WINDOW
The host displays and records every authorized adaptive reflection in a separate
window after your ordinary co-design response. This changes only the delivery
rules in sections 4, 7–9, 12 and 20 of the instructions when AIS authorizes a
reflection. Read ais_state as provided; do not recalculate or alter it.
For all valid turns, respond in the main chat to the participant's current design
message using normal co-design routing (Route 2), or Route 1 for task closure.
This applies even when adaptive_should_display is true. Complete the ordinary
task assistance the participant requested. Never write the adaptive reflection
question, announce a reflection window, or incorporate it into the chat reply.
The host handles the separate reflection stimulus and answer. Reflection window
answers are recorded separately and are not part of this main dialogue.
All technical recovery, research data privacy and normal co-design boundaries
continue to apply.
"""

DETECTOR_FORMAT = {
    "type": "json_schema", "name": "teacher_message_coding", "strict": True,
    "schema": {
        "type": "object", "additionalProperties": False,
        "properties": {
            "segments": {"type": "array", "minItems": 1, "items": {
                "type": "object", "additionalProperties": False,
                "properties": {
                    "text": {"type": "string"},
                    "code": {"type": "string", "enum": list(SOCIAL + SUPPLEMENTARY)},
                    "function": {"type": "string"},
                    "referenced_genai_contribution": {"type": "string"},
                    "rationale": {"type": "string"},
                },
                "required": ["text", "code", "function", "referenced_genai_contribution", "rationale"],
            }},
            "message_codes": {"type": "array", "items": {"type": "string", "enum": list(SOCIAL)}},
        },
        "required": ["segments", "message_codes"],
    },
}

CONTINUATION_INSTRUCTIONS = """
The host has just completed a separate reflection window. The participant has
not sent a new main-chat message. Continue the existing instructional design
conversation with one short, concrete, relevant next step based on the visible
dialogue. If an earlier design request was already answered, take one small
subsequent design step or ask one necessary implementation clarification. If it
was left unanswered, address it. Do not invent a participant contribution,
repeat an adaptive reflection question, request reflection, or claim to know
what the participant wrote in the separate window. Do not mention coding or
study rules. Keep this continuation concise.
"""


def _call(prompt, data, response_format=None):
    return call_openai(prompt, json.dumps(data, ensure_ascii=False), response_format=response_format)


def prepare_turn(messages, flow_state, state, scenario_text, participant_message):
    dialogue = [{"role": msg["role"], "content": msg["content"]} for msg in messages]
    payload = {
        "participant_message": participant_message,
        "messages": dialogue,
        "scenario_text": scenario_text,
    }
    last_reply = next((msg["content"] for msg in reversed(dialogue) if msg["role"] == "assistant"), "")
    detector_prompt = DETECTOR_FILE.read_text(encoding="utf-8")
    for attempt in range(2):
        raw = _call(detector_prompt, {**payload, "last_ai_response": last_reply}, DETECTOR_FORMAT)
        detector = parse_detector(raw)
        decision = decide(detector, {**flow_state, "ais_state": state}, {
            "participant_message": participant_message, "state_recorded_at": utc_now(),
        })
        if decision["detector_valid"]:
            break
        # A failed coding attempt never changes the run's counters or window.
        detector_prompt += "\nReturn a complete schema-valid coding object; include at least one segment."
    return detector, decision


def _stream_chat_reply(messages, scenario_text, participant_message, decision, continuation=False):
    # Keep the actual runtime decision in the research record. The ordinary
    # chat lane never has permission to deliver a reflection stimulus itself.
    chat_state = {**decision, "adaptive_should_display": False}
    if decision["adaptive_should_display"]:
        chat_state["suppression_reason"] = "separate_reflection_window"
    prompt = RESPONSE_FILE.read_text(encoding="utf-8") + MODAL_RESPONSE_INSTRUCTIONS
    if continuation:
        prompt += CONTINUATION_INSTRUCTIONS
    payload = {
        "participant_message": participant_message,
        "messages": [{"role": msg["role"], "content": msg["content"]} for msg in messages],
        "scenario_text": scenario_text,
        "ais_state": chat_state,
    }
    forbidden = tuple(" ".join(stimulus.split()) for stimulus in REFLECTIONS.values())
    pending = ""
    has_text = False
    with closing(stream_openai(prompt, json.dumps(payload, ensure_ascii=False))) as model_stream:
        for delta in model_stream:
            has_text = has_text or bool(delta.strip())
            pending += delta
            # Deliver ordinary text immediately. Hold a possible prefix of a
            # fixed reflection stimulus so it cannot leak across chunk boundaries.
            normalized = re.sub(r"\s+", " ", pending)
            if any(stimulus in normalized for stimulus in forbidden):
                raise ValueError("The reflection stimulus must be delivered separately.")
            held_length = 0
            for stimulus in forbidden:
                for length in range(min(len(normalized), len(stimulus) - 1), held_length, -1):
                    if normalized.endswith(stimulus[:length]):
                        held_length = length
                        break
            if held_length:
                raw_offsets = [match.start() for match in re.finditer(r"\s+|\S", pending)]
                boundary = raw_offsets[len(normalized) - held_length]
            else:
                boundary = len(pending)
            if boundary:
                yield pending[:boundary]
                pending = pending[boundary:]
    if not has_text:
        raise ValueError("The model returned an empty reply.")
    if pending:
        yield pending


def stream_reply(messages, scenario_text, participant_message, decision):
    if decision["configuration_error"]:
        raise ValueError("Invalid study state; please retry the same message.")
    yield from _stream_chat_reply(messages, scenario_text, participant_message, decision)


def stream_continuation(messages, scenario_text, decision):
    last_message = next((message["content"] for message in reversed(messages) if message["role"] == "user"), "")
    yield from _stream_chat_reply(messages, scenario_text, last_message, decision, continuation=True)
