"""Support KPIs computed from recorded interactions."""

from collections import defaultdict

from .models import Interaction, Resolution


def _pct(part: int, whole: int) -> float:
    return round(100 * part / whole, 1) if whole else 0.0


def compute_metrics(interactions: list[Interaction]) -> dict:
    total = len(interactions)
    automated = sum(1 for i in interactions if i.resolution == Resolution.AUTOMATED)
    latencies = sorted(i.latency_ms for i in interactions)

    by_intent: dict[str, dict[str, int]] = defaultdict(lambda: {"total": 0, "automated": 0})
    tool_usage: dict[str, int] = defaultdict(int)
    for i in interactions:
        by_intent[i.intent]["total"] += 1
        by_intent[i.intent]["automated"] += i.resolution == Resolution.AUTOMATED
        for name in i.tools_used:
            tool_usage[name] += 1

    return {
        "total_interactions": total,
        "automated": automated,
        "escalated": total - automated,
        "automation_rate_pct": _pct(automated, total),
        "avg_latency_ms": round(sum(latencies) / total) if total else 0,
        "p95_latency_ms": latencies[min(total - 1, int(total * 0.95))] if total else 0,
        "by_intent": {
            name: {**counts, "automation_rate_pct": _pct(counts["automated"], counts["total"])}
            for name, counts in sorted(by_intent.items())
        },
        "tool_usage": dict(sorted(tool_usage.items(), key=lambda kv: -kv[1])),
    }
