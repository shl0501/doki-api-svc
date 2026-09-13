import pytest

from app.config import Settings
from app.services.common.lane_sizing import required_slots


def test_measured_execution_lane_floor_is_one_slot():
    assert required_slots(arrival_per_second=4.3, stages=1, hold_seconds=0.05,
                          utilization=0.7) == 1


def test_a_measured_lane_still_fits_the_process_db_pool():
    """Sizing a lane from a measurement is separate from the DB ceiling.

    The execution lane that was derived from the pool is gone: it gated fixed
    consumers that their own task count already bounded, and it wrapped remote
    HTTP in a number that meant database connections. What remains is the
    measurement helper, and the pool is still the ceiling it has to fit under.
    """
    settings = Settings(_env_file=None)
    assert required_slots(arrival_per_second=4.3, stages=1, hold_seconds=0.05,
                          utilization=0.7) <= settings.db_pool_size + settings.db_max_overflow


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
