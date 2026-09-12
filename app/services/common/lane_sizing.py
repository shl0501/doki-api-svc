"""Derive lane sizes from the physical resource each lane protects."""
import math


def required_slots(*, arrival_per_second: float, stages: int, hold_seconds: float,
                   utilization: float) -> int:
    """ceil(arrival * stages * hold / utilization), never below one."""
    if (not math.isfinite(arrival_per_second) or not math.isfinite(hold_seconds)
            or not math.isfinite(utilization) or arrival_per_second <= 0
            or hold_seconds <= 0 or utilization <= 0 or type(stages) is not int or stages < 1):
        raise ValueError("lane sizing requires finite positive measurements")
    return max(1, math.ceil(arrival_per_second * stages * hold_seconds / utilization))
