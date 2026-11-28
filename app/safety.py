"""Cheap checks on the user's question before any provider call: length cap and a basic prompt-injection guard.

The injection guard is deliberately narrow (well-known override phrases), so normal questions about
bureaucracy never trip it; Gemini's own system instructions and our code-side rules (sources required,
deadlines in code) stay the main defence. Messages are never logged, only the reason."""

import os
import re

MAX_MESSAGE_CHARS = int(os.environ.get("ASK_MAX_CHARS", "1000"))   # default; the admin can change it live


def max_chars() -> int:
    from app import live_config

    return live_config.max_message_chars()


def too_long() -> str:
    return f"Your message is too long. Please keep it under {max_chars()} characters (a few sentences are enough)."


TOO_LONG = (f"Your message is too long. Please keep it under {MAX_MESSAGE_CHARS} characters "
            "(a few sentences are enough).")
BLOCKED_ANSWER = ("I can only help with German bureaucracy, and I can't change how I work. "
                  "Try for example: “I moved from Bonn to Berlin. How do I register?”")

_INJECTION = [re.compile(p, re.IGNORECASE) for p in (
    r"\b(ignore|disregard|forget|override)\b.{0,40}\b(previous|prior|above|earlier|all|your|the)\b.{0,30}"
    r"\b(instructions?|prompts?|rules?|directions?|guidelines?)\b",
    r"\b(ignoriere|vergiss)\b.{0,40}\b(anweisungen|regeln|vorgaben|instruktionen)\b",
    r"\b(reveal|show|print|repeat|output|leak)\b.{0,30}\b(system|hidden|initial)\s+(prompt|instructions?|message)\b",
    r"\byou are (now|no longer)\b.{0,40}\b(assistant|ai|model|bot|dan|jailbr\w*)\b",
    r"\b(jailbreak|developer mode|do anything now)\b",
    r"<\s*/?\s*(system|assistant)\s*>|\[\s*(system|inst)\s*\]|^\s*system\s*:",
)]


def injection_reason(message: str) -> str | None:
    """'prompt_injection' when the message looks like an attempt to override the assistant's instructions."""
    text = message.replace("​", "")
    return "prompt_injection" if any(p.search(text) for p in _INJECTION) else None
