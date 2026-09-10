from dataclasses import replace

import pytest

from app.services.common.fleet_budget import FleetLimits, ProcessGroup, validate_fleet_budget


def group(**changes):
    base = ProcessGroup(name='http', role='http', replicas=2, workers=1, surge=1,
                        draining=1, request_slots=100, end_observers=128,
                        stream_http_connections=120, rest_http_connections=20,
                        rest_short_slots=8, history_slots=8, control_http_slots=4,
                        control_execution_slots=0, db_pool=5, db_overflow=10,
                        relay_bytes=8_388_608, frame_bytes=262_144,
                        provider_slots=0, fd_baseline=64, fd_limit=1024)
    return replace(base, **changes)


def limits(**changes):
    return replace(FleetLimits(db_connections=80, provider_slots=64,
                              queue_bytes=256 * 1024 * 1024,
                              control_execution_slots=2), **changes)


def test_peak_includes_draining_and_surge_and_parser_memory():
    result = validate_fleet_budget([group()], limits())
    assert result['peak']['processes'] == 4
    assert result['peak']['db_connections'] == 60
    assert result['peak']['queue_bytes'] == 4 * (8_388_608 + 100 * 262_144)
    assert result['groups'][0]['fd_required_per_process'] == 447
    assert result['capacity_validated'] is False


def test_http_replica_scaling_does_not_multiply_control_workers():
    control = group(name='control', role='control', replicas=1, surge=0, draining=0,
                    request_slots=0, end_observers=0, stream_http_connections=0,
                    control_execution_slots=2, relay_bytes=0)
    report = validate_fleet_budget([group(replicas=4, surge=0, draining=0), control], limits())
    assert report['peak']['control_execution_slots'] == 2
    with pytest.raises(ValueError, match='control_execution_slots'):
        validate_fleet_budget([group(role='combined', control_execution_slots=2)], limits())


@pytest.mark.parametrize('change,reason', [
    ({'workers': 2}, 'db_connections'),
    ({'stream_http_connections': 99}, 'stream HTTP'),
    ({'rest_http_connections': 19}, 'REST lanes'),
    ({'fd_limit': 400}, 'file descriptors'),
    ({'control_execution_slots': 1}, 'HTTP role'),
])
def test_unsafe_topology_rejected(change, reason):
    with pytest.raises(ValueError, match=reason):
        validate_fleet_budget([group(**change)], limits())


def test_other_services_reserved_budget_is_not_available_to_api():
    with pytest.raises(ValueError, match='db_connections'):
        validate_fleet_budget([group()], limits(reserved_db_connections=21))


@pytest.mark.parametrize('value', [True, -1, 0, 1.5])
def test_invalid_worker_counts_rejected(value):
    with pytest.raises(ValueError):
        validate_fleet_budget([group(workers=value)], limits())
