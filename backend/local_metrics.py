"""Read-only local runtime and usage metrics for the dashboard.

The dashboard is deliberately honest: provider usage comes only from the
durable response ledger, and GPU values come from the machine's own
``nvidia-smi`` process. If either source is unavailable, the API returns an
explicit unavailable state instead of inventing a number.
"""

from __future__ import annotations

import math
import shutil
import subprocess
from typing import Any, Mapping


LUNA_API_PRICING = {
    "model": "gpt-6-luna",
    "inputPerMillion": 0.10,
    "cachedInputPerMillion": 0.01,
    "outputPerMillion": 0.50,
    "currency": "USD",
    "source": "https://developers.openai.com/api/docs/models/gpt-6-luna",
    "sourceLabel": "OpenAI model pricing",
}


def _numeric(value: Any) -> float | None:
    try:
        number = float(str(value).strip().replace("%", ""))
    except (TypeError, ValueError, OverflowError):
        return None
    return number if math.isfinite(number) else None


def gpu_snapshot() -> dict[str, Any]:
    """Return a point-in-time NVIDIA snapshot, or a typed unavailable state."""

    command = shutil.which("nvidia-smi")
    if not command:
        return {
            "available": False,
            "name": None,
            "utilizationPercent": None,
            "memoryUsedMb": None,
            "memoryTotalMb": None,
            "temperatureC": None,
            "message": "nvidia-smi is not available on PATH.",
        }
    try:
        result = subprocess.run(
            [
                command,
                "--query-gpu=name,memory.used,memory.total,utilization.gpu,temperature.gpu",
                "--format=csv,noheader,nounits",
            ],
            capture_output=True,
            text=True,
            timeout=3,
            check=False,
        )
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        return {
            "available": False,
            "name": None,
            "utilizationPercent": None,
            "memoryUsedMb": None,
            "memoryTotalMb": None,
            "temperatureC": None,
            "message": f"Could not read the NVIDIA device ({type(exc).__name__}).",
        }
    if result.returncode != 0 or not result.stdout.strip():
        return {
            "available": False,
            "name": None,
            "utilizationPercent": None,
            "memoryUsedMb": None,
            "memoryTotalMb": None,
            "temperatureC": None,
            "message": "nvidia-smi returned no GPU telemetry.",
        }
    fields = [item.strip() for item in result.stdout.splitlines()[0].split(",")]
    while len(fields) < 5:
        fields.append("")
    used = _numeric(fields[1])
    total = _numeric(fields[2])
    utilization = _numeric(fields[3])
    temperature = _numeric(fields[4])
    return {
        "available": True,
        "name": fields[0] or "NVIDIA GPU",
        "utilizationPercent": round(utilization, 1) if utilization is not None else None,
        "memoryUsedMb": round(used, 1) if used is not None else None,
        "memoryTotalMb": round(total, 1) if total is not None else None,
        "temperatureC": round(temperature, 1) if temperature is not None else None,
        "message": None,
    }


def estimate_api_cost(usage: Mapping[str, Any]) -> dict[str, float]:
    """Calculate an API-equivalent estimate; ChatGPT subscription is not billed here."""

    input_tokens = max(0, int(usage.get("input_tokens") or 0))
    cached_tokens = max(0, min(input_tokens, int(usage.get("cached_input_tokens") or 0)))
    output_tokens = max(0, int(usage.get("output_tokens") or 0))
    uncached_tokens = max(0, input_tokens - cached_tokens)
    input_cost = uncached_tokens * LUNA_API_PRICING["inputPerMillion"] / 1_000_000
    cached_cost = cached_tokens * LUNA_API_PRICING["cachedInputPerMillion"] / 1_000_000
    output_cost = output_tokens * LUNA_API_PRICING["outputPerMillion"] / 1_000_000
    return {
        "inputUsd": round(input_cost, 8),
        "cachedInputUsd": round(cached_cost, 8),
        "outputUsd": round(output_cost, 8),
        "totalUsd": round(input_cost + cached_cost + output_cost, 8),
    }


def usage_payload(usage: Mapping[str, Any]) -> dict[str, Any]:
    payload = {str(key): int(value or 0) for key, value in usage.items()}
    payload["estimatedApiCost"] = estimate_api_cost(usage)
    payload["pricing"] = dict(LUNA_API_PRICING)
    return payload
