import pytest
from app.config import Settings
from app.db.session import create_application_engine


def test_database_pool_config_controls_actual_postgres_pool():
    # HTTP replicas run no control consumers, so a small pool is still valid.
    settings = Settings(_env_file=None, api_process_role="http", db_pool_size=2, db_max_overflow=0)
    engine = create_application_engine(settings)
    assert engine.pool.size() == 2
    assert engine.pool._max_overflow == 0


def test_phase_settings_reject_caps_above_total():
    with pytest.raises(ValueError):
        Settings(_env_file=None, chat_stream_max_preparing_requests=101)
    with pytest.raises(ValueError):
        Settings(_env_file=None, chat_stream_max_active_streams=101)


def test_split_role_requires_explicit_fleet_allocation():
    from app.services.common.fleet_startup import validate_startup_fleet
    with pytest.raises(ValueError, match='manifest'):
        validate_startup_fleet(Settings(_env_file=None, api_process_role='http'))
    assert validate_startup_fleet(Settings(_env_file=None)) is None


def manifest(settings):
    from dataclasses import asdict
    from tests.test_fleet_budget import group
    from app.services.common.fleet_startup import runtime_allocation
    allocation = runtime_allocation(settings)
    value = asdict(group())
    value.update(allocation, name='local', replicas=1, workers=1, surge=0, draining=0, fd_limit=1024)
    return {'version': 1, 'groups': [value], 'limits': dict(db_connections=1000, provider_slots=1000, queue_bytes=10**9, control_execution_slots=2)}


def test_startup_matches_actual_slots_and_peak_control_budget():
    import json
    from app.services.common.fleet_startup import validate_startup_fleet
    settings = Settings(_env_file=None)
    value = manifest(settings)
    settings.api_fleet_budget_manifest = json.dumps(value)
    settings.api_fleet_process_group = 'local'
    assert validate_startup_fleet(settings)['peak']['control_execution_slots'] == 2
    value['groups'][0]['draining'] = 1
    settings.api_fleet_budget_manifest = json.dumps(value)
    with pytest.raises(ValueError, match='control_execution_slots'):
        validate_startup_fleet(settings)
    value['groups'][0]['draining'] = 0
    value['groups'][0]['db_pool'] += 1
    settings.api_fleet_budget_manifest = json.dumps(value)
    with pytest.raises(ValueError, match='db_pool'):
        validate_startup_fleet(settings)


@pytest.mark.parametrize('field', ['request_slots', 'preparing_slots', 'binding_slots', 'active_stream_slots', 'end_observers', 'stream_http_connections', 'rest_http_connections', 'provider_slots', 'relay_bytes', 'frame_bytes', 'db_overflow'])
def test_each_runtime_allocation_mismatch_fails_closed(field):
    import json
    from app.services.common.fleet_startup import validate_startup_fleet
    settings = Settings(_env_file=None)
    value = manifest(settings)
    value['groups'][0][field] -= 1
    settings.api_fleet_budget_manifest = json.dumps(value)
    settings.api_fleet_process_group = 'local'
    with pytest.raises(ValueError):
        validate_startup_fleet(settings)


@pytest.mark.parametrize('raw', ['{"version":1,"version":1}', '[]', '{}', 'x' * 65537])
def test_malformed_manifest_is_rejected(raw):
    from app.services.common.fleet_startup import validate_startup_fleet
    with pytest.raises(ValueError):
        validate_startup_fleet(Settings(_env_file=None, api_fleet_budget_manifest=raw))


def test_lifespan_rejects_bad_fleet_before_starting_resources(monkeypatch):
    from fastapi.testclient import TestClient
    from tests.test_chat_stream_lifespan import _install_lifecycle_doubles, RecordingClient
    import app.main as main
    events = []
    settings = _install_lifecycle_doubles(monkeypatch, events)
    settings.api_process_role = 'http'
    with pytest.raises(ValueError, match='manifest'):
        with TestClient(main.create_app()):
            pass
    assert not RecordingClient.instances
    assert not events
