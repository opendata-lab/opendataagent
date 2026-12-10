"""Resolution and validation for context-governance settings.

These values reach the Cell through the ``cell.init`` frame and decide when the
prompt cache is deliberately invalidated, so a typo must surface at startup
rather than as a quietly degraded run.
"""

from __future__ import annotations

from typing import Any

CACHE_RETENTIONS = ("short", "long", "off")


class InvalidContextGovernance(ValueError):
    """A governance setting is outside its permitted range."""


def resolve_cache_retention(cfg: Any, provider_env: dict[str, str] | None = None) -> str:
    """Explicit retention, with the legacy flag honoured only when it says off.

    ``DISABLE_PROMPT_CACHING`` is a Claude Code variable the Pi runtime never
    reads, so it silently did nothing there. It is respected here when set, but
    it cannot override an explicit retention.
    """
    configured = str(getattr(cfg, "dataagent_pi_cache_retention", "") or "").strip().lower()
    if configured:
        if configured not in CACHE_RETENTIONS:
            raise InvalidContextGovernance(
                f"DATAAGENT_PI_CACHE_RETENTION must be one of {CACHE_RETENTIONS}, got {configured!r}"
            )
        if configured != "short":
            return configured

    # DISABLE_PROMPT_CACHING is produced by provider_runtime.build_provider_env,
    # not by Settings — reading it off cfg found nothing and silently ignored an
    # operator who had switched caching off.
    legacy = str((provider_env or {}).get("DISABLE_PROMPT_CACHING", "") or "").strip().lower()
    if legacy in {"1", "true", "yes"}:
        return "off"
    return configured or "short"


def max_context_tokens(cfg: Any) -> int:
    """Window Pi assumes for a model without a configured one (cell.ts)."""
    return int(getattr(cfg, "dataagent_context_max_context_tokens", 64_000))


def build_governance_settings(cfg: Any, provider_env: dict[str, str] | None = None) -> dict[str, Any]:
    """Assemble the ``governance_settings`` section of the cell.init frame."""
    return {
        "max_inline_result_bytes": int(
            getattr(cfg, "dataagent_context_max_inline_result_bytes", 16 * 1024)
        ),
        "max_context_tokens": max_context_tokens(cfg),
        "cache_retention": resolve_cache_retention(cfg, provider_env),
    }
