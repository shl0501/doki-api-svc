"""Payload-free snapshots of existing process counters; never acquires capacity.

Budget queue wait is cumulative process-lifetime admission wait. It is not physical
DB checkout latency, HTTP pool latency, a fleet aggregate, or a rolling percentile.
Call on the owning application event loop so counter reads do not cross awaits.
"""
from __future__ import annotations

import math
from collections.abc import Mapping

_BUDGET_REJECTIONS = ('capacity_queue_full', 'capacity_wait_expired')
_STREAM_REJECTIONS = (
    'request_owner_capacity_full', 'preparation_capacity_full',
    'binding_wait_capacity_full', 'stream_capacity_full',
)
_STREAM_FIELDS = (
    'request_owners', 'preparing_requests', 'preparing_without_binding', 'binding_waiters',
    'active_streams', 'relay_retained_bytes',
)
_STREAM_LIMITS = ('request_owners', 'preparing_requests', 'binding_waiters', 'active_streams', 'relay_bytes')


def _number(value, *, negative=False):
    if type(value) not in (int, float) or not math.isfinite(value):
        return None
    return value if negative or value >= 0 else None


def _snapshot(source):
    method = getattr(source, 'snapshot', None)
    if not callable(method):
        return None
    value = method()
    return value if isinstance(value, Mapping) else None


def _rejections(value, reasons):
    if not isinstance(value, Mapping):
        return None
    return {name: _number(value.get(name, 0)) for name in reasons}


def _budget(source):
    value = _snapshot(source)
    if value is None:
        return None
    count = _number(value.get('wait_count'))
    total = _number(value.get('wait_ms_total'))
    partitions = value.get('partitions')
    partition_snapshot = {}
    if isinstance(partitions, dict) and all(isinstance(partitions.get(name), dict) for name in ('normal', 'receipt')):
        partition_snapshot['partitions'] = {
            name: {field: _number(partitions[name].get(field)) for field in ('limit', 'active', 'waiting')}
            for name in ('normal', 'receipt')
        }
    return {
        **partition_snapshot,
        **{name: _number(value.get(name)) for name in ('active', 'waiting', 'limit', 'max_waiters')},
        'budget_queue_wait': {
            'count': count,
            'total_ms': total,
            'max_ms': _number(value.get('wait_ms_max')),
            'mean_ms': total / count if count and total is not None else None,
        },
        'rejections': _rejections(value.get('rejections'), _BUDGET_REJECTIONS),
    }


def _pool_value(pool, name):
    method = getattr(pool, name, None)
    if not callable(method):
        return None
    try:
        return _number(method(), negative=name == 'overflow')
    except (NotImplementedError, AttributeError):
        return None


def capacity_snapshot(*, role, process_id, group_name, manifest_version,
                      stream_capacity=None, worker=None, rest_budgets=None,
                      control_budget=None, provider_budget=None, db_pool=None):
    """Read only the supplied already-created resources; all missing metrics are null.

    Process/group/version are trusted configuration identity, never request data.
    Fixed fields and lane/reason allowlists prevent response cardinality from
    growing with business identities or arbitrary event payloads.
    """
    stream = _snapshot(stream_capacity)
    if stream is not None:
        limits = stream.get('limits')
        limits = limits if isinstance(limits, Mapping) else {}
        stream = {
            **{name: _number(stream.get(name)) for name in _STREAM_FIELDS},
            'limits': {name: _number(limits.get(name)) for name in _STREAM_LIMITS},
            'rejections': _rejections(stream.get('rejections'), _STREAM_REJECTIONS),
        }
    lanes = getattr(rest_budgets, 'lanes', None)
    lanes = lanes if isinstance(lanes, Mapping) else {}
    return {
        'schema_version': 1,
        'role': role,
        'process_id': process_id,
        'group_name': group_name,
        'manifest_version': manifest_version,
        'stream': stream,
        'observers': _number(getattr(worker, '_observer_count', None)),
        'rest': {name: _budget(lanes.get(name)) for name in ('short', 'history', 'finalization')},
        'control': _budget(control_budget),
        'provider': _budget(getattr(provider_budget, 'concurrent', None)),
        'db_pool': {
            'size': _pool_value(db_pool, 'size'),
            'checked_out': _pool_value(db_pool, 'checkedout'),
            'overflow': _pool_value(db_pool, 'overflow'),
        },
        'db_checkout_wait_ms': None,
    }
