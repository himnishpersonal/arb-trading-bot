"""Arbitrage opportunity detection helpers."""

from arb_bot.detection.detector import (
    DetectionConfig,
    DetectionResult,
    OpportunityCandidate,
    detect_opportunities,
    persist_opportunities,
    scan_confirmed_matches,
)

__all__ = [
    "DetectionConfig",
    "DetectionResult",
    "OpportunityCandidate",
    "detect_opportunities",
    "persist_opportunities",
    "scan_confirmed_matches",
]
