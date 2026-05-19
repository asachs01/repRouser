from typing import Protocol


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
    """Real implementation — filled in by Task 10."""

    async def draft(
        self,
        issue: str,
        official_name: str,
        official_role: str,
        constituent_name: str,
        constituent_address: str,
    ) -> str:
        raise NotImplementedError
