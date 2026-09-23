from __future__ import annotations

import asyncio
import random
import time
from enum import Enum

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel


app = FastAPI(
    title="PulseWatch Fault Injection API",
    version="1.0.0",
)


# ============================================================
# Scenario definitions
# ============================================================


class Scenario(str, Enum):
    STABLE = "STABLE"
    GRADUAL_SLOWDOWN = "GRADUAL_SLOWDOWN"
    INTERMITTENT_FAILURE = "INTERMITTENT_FAILURE"
    SUDDEN_OUTAGE = "SUDDEN_OUTAGE"
    RECOVERY = "RECOVERY"


class ScenarioRequest(BaseModel):
    scenario: Scenario


# ============================================================
# Global experiment state
# ============================================================


current_scenario = Scenario.STABLE

scenario_started_at = time.time()

request_count = 0


# ============================================================
# Scenario state helpers
# ============================================================


def reset_scenario_state() -> None:
    global scenario_started_at
    global request_count

    scenario_started_at = time.time()
    request_count = 0


def elapsed_seconds() -> float:
    return time.time() - scenario_started_at


# ============================================================
# Health response
# ============================================================


async def stable_behavior():
    """
    Normal API behavior.
    """

    await asyncio.sleep(0.20)

    return {
        "status": "healthy",
        "scenario": Scenario.STABLE,
    }


async def gradual_slowdown_behavior():
    """
    Gradually increase latency while continuing
    to return HTTP 200.
    """

    elapsed = elapsed_seconds()

    # Increase latency by approximately 100 ms
    # every 10 seconds.

    additional_delay = min(
        elapsed / 10.0 * 0.10,
        3.0,
    )

    delay = 0.20 + additional_delay

    await asyncio.sleep(delay)

    return {
        "status": "degraded",
        "scenario": Scenario.GRADUAL_SLOWDOWN,
        "simulated_latency_seconds": round(
            delay,
            3,
        ),
    }


async def intermittent_failure_behavior():
    """
    Mostly successful responses with occasional
    503 failures.
    """

    await asyncio.sleep(0.20)

    # Approximately 30% failure probability.
    if random.random() < 0.30:
        raise HTTPException(
            status_code=503,
            detail={
                "status": "failure",
                "scenario": Scenario.INTERMITTENT_FAILURE,
            },
        )

    return {
        "status": "healthy",
        "scenario": Scenario.INTERMITTENT_FAILURE,
    }


async def sudden_outage_behavior():
    """
    Healthy for the first 20 seconds, then
    returns 503.
    """

    await asyncio.sleep(0.20)

    if elapsed_seconds() >= 20:
        raise HTTPException(
            status_code=503,
            detail={
                "status": "outage",
                "scenario": Scenario.SUDDEN_OUTAGE,
            },
        )

    return {
        "status": "healthy",
        "scenario": Scenario.SUDDEN_OUTAGE,
    }


async def recovery_behavior():
    """
    Failure during the first 20 seconds,
    followed by healthy responses.
    """

    await asyncio.sleep(0.20)

    if elapsed_seconds() < 20:
        raise HTTPException(
            status_code=503,
            detail={
                "status": "recovering",
                "scenario": Scenario.RECOVERY,
            },
        )

    return {
        "status": "healthy",
        "scenario": Scenario.RECOVERY,
    }


# ============================================================
# Main health endpoint
# ============================================================


@app.get("/health")
async def health():

    global request_count

    request_count += 1

    if current_scenario == Scenario.STABLE:

        return await stable_behavior()

    if current_scenario == Scenario.GRADUAL_SLOWDOWN:

        return await gradual_slowdown_behavior()

    if current_scenario == Scenario.INTERMITTENT_FAILURE:

        return await intermittent_failure_behavior()

    if current_scenario == Scenario.SUDDEN_OUTAGE:

        return await sudden_outage_behavior()

    if current_scenario == Scenario.RECOVERY:

        return await recovery_behavior()

    raise HTTPException(
        status_code=500,
        detail="Unknown experiment scenario",
    )


# ============================================================
# Scenario management
# ============================================================


@app.get("/scenario")
async def get_scenario():

    return {
        "scenario": current_scenario,
        "elapsed_seconds": round(
            elapsed_seconds(),
            2,
        ),
        "request_count": request_count,
    }


@app.post("/scenario")
async def set_scenario(
    request: ScenarioRequest,
):

    global current_scenario

    current_scenario = request.scenario

    reset_scenario_state()

    return {
        "message": "Scenario changed",
        "scenario": current_scenario,
        "elapsed_seconds": 0,
        "request_count": 0,
    }


@app.post("/reset")
async def reset():

    global current_scenario

    current_scenario = Scenario.STABLE

    reset_scenario_state()

    return {
        "message": "Experiment reset",
        "scenario": current_scenario,
        "elapsed_seconds": 0,
        "request_count": 0,
    }


# ============================================================
# Root endpoint
# ============================================================


@app.get("/")
async def root():

    return {
        "service": "PulseWatch Fault Injection API",
        "status": "running",
        "scenario": current_scenario,
    }