from typing import Protocol

import anthropic

from app.config import get_settings

DRAFTING_SYSTEM_PROMPT = (
    "You are helping a US constituent write a respectful, firm, and concise message "
    "to an elected official. Keep the message under approximately 250 words. "
    "Include a clear ask — state specifically what you want the official to do. "
    "Do not fabricate facts or make up statistics. Use a plain, civil tone. "
    "Output ONLY the message body — no subject line, no preamble such as "
    "'Here is your message' or 'Sure, here is a draft'. "
    "Begin the message directly with the salutation."
)


def build_messages(
    issue: str,
    official_name: str,
    official_role: str,
    constituent_name: str,
    constituent_address: str,
) -> tuple[list, list]:
    """Build (system_blocks, messages) for the Anthropic API.

    The system prompt is marked for prompt caching so that repeated calls
    with the same static instructions do not incur full input-token cost.
    """
    system_blocks = [
        {
            "type": "text",
            "text": DRAFTING_SYSTEM_PROMPT,
            "cache_control": {"type": "ephemeral"},
        }
    ]

    user_content = (
        f"Please write a constituent message for me.\n\n"
        f"Issue / concern: {issue}\n\n"
        f"Official name: {official_name}\n"
        f"Official role: {official_role}\n\n"
        f"My name: {constituent_name}\n"
        f"My address: {constituent_address}"
    )

    messages = [{"role": "user", "content": user_content}]

    return system_blocks, messages


class Drafter(Protocol):
    async def draft(
        self,
        issue: str,
        official_name: str,
        official_role: str,
        constituent_name: str,
        constituent_address: str,
    ) -> str: ...


class FakeDrafter:
    async def draft(
        self,
        issue: str,
        official_name: str,
        official_role: str,
        constituent_name: str,
        constituent_address: str,
    ) -> str:
        return f"Dear {official_name},\n\nRegarding {issue}.\n\n— {constituent_name}"


class AnthropicDrafter:
    """Real Claude-backed implementation using prompt caching."""

    def __init__(self) -> None:
        self._client = anthropic.AsyncAnthropic(
            api_key=get_settings().anthropic_api_key
        )

    async def draft(
        self,
        issue: str,
        official_name: str,
        official_role: str,
        constituent_name: str,
        constituent_address: str,
    ) -> str:
        system_blocks, messages = build_messages(
            issue=issue,
            official_name=official_name,
            official_role=official_role,
            constituent_name=constituent_name,
            constituent_address=constituent_address,
        )
        response = await self._client.messages.create(
            model="claude-opus-4-7",
            max_tokens=1024,
            system=system_blocks,
            messages=messages,
        )
        if not response.content or not hasattr(response.content[0], "text"):
            raise ValueError("Claude response contained no text content")
        return response.content[0].text
