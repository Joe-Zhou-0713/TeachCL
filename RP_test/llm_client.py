"""Small OpenAI Responses API wrapper used by every model-backed feature."""

import os

from openai import OpenAI


MODEL_NAME = "gpt-6.2-sol"
DETECTOR_OPTIONS = {"reasoning": {"effort": "low"}}
RESPONSE_OPTIONS = {"reasoning": {"effort": "low"}, "text": {"verbosity": "medium"}}
MODEL_SETTINGS = {"model": MODEL_NAME, "detector": DETECTOR_OPTIONS, "response_generator": RESPONSE_OPTIONS}


def _client():
    key = os.environ.get("OPENAI_API_KEY", "").strip()
    if not key:
        raise RuntimeError("The study OpenAI key is not configured.")
    return OpenAI(api_key=key)


def call_openai(system_prompt, user_input, response_format=None):
    """Call the configured model using the server's study key."""
    client = _client()
    options = {**DETECTOR_OPTIONS, "text": {"format": response_format}} if response_format else RESPONSE_OPTIONS
    response = client.responses.create(
        model=MODEL_NAME,
        instructions=system_prompt,
        input=user_input,
        **options,
    )
    return response.output_text


def stream_openai(system_prompt, user_input):
    """Yield response text as the Responses API produces it."""
    client = _client()
    completed = False
    with client.responses.create(
        model=MODEL_NAME,
        instructions=system_prompt,
        input=user_input,
        stream=True,
        **RESPONSE_OPTIONS,
    ) as stream:
        for event in stream:
            if event.type == "response.output_text.delta" and event.delta:
                yield event.delta
            elif event.type == "response.completed":
                completed = True
            elif event.type in ("response.failed", "response.incomplete", "error"):
                raise RuntimeError(f"Model stream ended with {event.type}.")
    if not completed:
        raise RuntimeError("The model stream ended before completion.")


def conversation_input(messages):
    """Convert app messages into the Responses API's role/content format."""
    return [
        {"role": item["role"], "content": item["content"]}
        for item in messages
        if item.get("role") in {"user", "assistant"}
    ]
