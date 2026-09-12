import json
from types import SimpleNamespace

from app.services.common.capacity_metrics import capacity_snapshot


class Snapshot:
    def __init__(self, **values):
        self.values = values
    def snapshot(self):
        return self.values


def test_unavailable_is_null_and_read_does_not_construct_resources():
    value = capacity_snapshot(role='http', process_id=123, group_name=None, manifest_version=None)
    assert value['stream'] is None
    assert value['control'] is None
    assert value['provider'] is None
    assert value['observers'] is None
    assert value['db_pool']['checked_out'] is None
    assert value['db_checkout_wait_ms'] is None
    json.dumps(value, allow_nan=False)


def test_snapshot_preserves_counters_and_labels_budget_waits():
    lane = Snapshot(active=2, waiting=3, limit=4, max_waiters=8,
                    wait_count=5, wait_ms_total=50.0, wait_ms_max=20.0,
                    rejections={'capacity_queue_full': 2})
    pool = SimpleNamespace(size=lambda: 5, checkedout=lambda: 2, overflow=lambda: -3)
    value = capacity_snapshot(role='control', process_id=42, group_name='control0', manifest_version='v1',
        rest_budgets=SimpleNamespace(lanes={'short': lane, 'history': lane, 'finalization': lane}),
        control_budget=lane, provider_budget=SimpleNamespace(concurrent=lane),
        worker=SimpleNamespace(_observer_count=7), db_pool=pool)
    assert value['rest']['short']['waiting'] == 3
    assert value['control']['budget_queue_wait']['total_ms'] == 50
    assert value['control']['budget_queue_wait']['mean_ms'] == 10
    assert value['provider']['budget_queue_wait']['max_ms'] == 20
    assert value['observers'] == 7
    assert value['db_pool'] == {'size': 5, 'checked_out': 2, 'overflow': -3}
    assert value['db_checkout_wait_ms'] is None


def test_snapshot_has_fixed_cardinality_and_no_payload_fields():
    source = Snapshot(active=1, waiting=0, limit=2, max_waiters=3,
        wait_count=0, wait_ms_total=float('nan'), wait_ms_max=float('inf'),
        rejections={'capacity_wait_expired': 2, 'secret-user-123': 5}, payload='dialogue-secret')
    stream = Snapshot(request_owners=2, preparing_requests=1, binding_waiters=1,
        active_streams=0, relay_retained_bytes=25, limits={'active_streams': 3, 'secret': 1},
        rejections={'secret-user': 1}, payload='dialogue-secret')
    value = capacity_snapshot(role='http', process_id=42, group_name=None, manifest_version=None,
        stream_capacity=stream, control_budget=source,
        rest_budgets=SimpleNamespace(lanes={'short': source, 'secret-user': source}))
    encoded = json.dumps(value, allow_nan=False)
    assert 'secret' not in encoded
    assert value['stream']['relay_retained_bytes'] == 25
    assert value['control']['budget_queue_wait']['total_ms'] is None
    assert value['control']['budget_queue_wait']['mean_ms'] is None
    assert set(value['rest']) == {'short', 'history', 'finalization'}


def test_unsupported_pool_measurement_is_unavailable():
    def failed():
        raise NotImplementedError
    value = capacity_snapshot(role='combined', process_id=1, group_name=None, manifest_version=None,
                              db_pool=SimpleNamespace(size=failed, checkedout=lambda: 0))
    assert value['db_pool'] == {'size': None, 'checked_out': 0, 'overflow': None}


def test_budget_snapshot_excludes_retired_partitions_and_unknown_values():
    from app.services.common.capacity_metrics import _budget

    class Source:
        def snapshot(self):
            return {'active': 1, 'waiting': 0, 'limit': 3, 'max_waiters': 4,
                    'partitions': {'normal': {'limit': 3, 'active': 1, 'waiting': 0,
                                              'private': 'secret'}},
                    'secret-run': 99}

    result = _budget(Source())
    assert 'partitions' not in result
    assert set(result) == {'active', 'waiting', 'limit', 'max_waiters', 'budget_queue_wait',
                           'rejections'}
    assert 'secret' not in json.dumps(result, allow_nan=False)
