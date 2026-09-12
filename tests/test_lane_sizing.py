import pytest

from app.config import Settings
from app.services.common.lane_sizing import execution_lane_slots, required_slots


def test_measured_execution_lane_floor_is_one_slot():
    assert required_slots(arrival_per_second=4.3, stages=1, hold_seconds=0.05,
                          utilization=0.7) == 1


def test_derived_lane_matches_the_process_db_cap():
    settings = Settings(_env_file=None)
    assert execution_lane_slots(settings) == settings.db_pool_size + settings.db_max_overflow
    assert required_slots(arrival_per_second=4.3, stages=1, hold_seconds=0.05,
                          utilization=0.7) <= execution_lane_slots(settings)


@pytest.mark.parametrize("kwargs", [
    {"arrival_per_second": 0.0, "stages": 1, "hold_seconds": 0.05, "utilization": 0.7},
    {"arrival_per_second": float("inf"), "stages": 1, "hold_seconds": 0.05, "utilization": 0.7},
    {"arrival_per_second": 4.3, "stages": 0, "hold_seconds": 0.05, "utilization": 0.7},
    {"arrival_per_second": 4.3, "stages": 1, "hold_seconds": 0.0, "utilization": 0.7},
    {"arrival_per_second": 4.3, "stages": 1, "hold_seconds": 0.05, "utilization": 0.0},
])
def test_lane_sizing_rejects_unmeasured_inputs(kwargs):
    with pytest.raises(ValueError):
        required_slots(**kwargs)
