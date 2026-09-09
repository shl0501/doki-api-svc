"""Declared deployment resource bounds; throughput requires separate load evidence."""
from dataclasses import asdict, dataclass


@dataclass(frozen=True)
class ProcessGroup:
    name: str
    role: str
    replicas: int
    workers: int
    surge: int
    draining: int
    request_slots: int
    end_observers: int
    stream_http_connections: int
    rest_http_connections: int
    rest_short_slots: int
    history_slots: int
    control_http_slots: int
    control_execution_slots: int
    db_pool: int
    db_overflow: int
    relay_bytes: int
    frame_bytes: int
    provider_slots: int
    fd_baseline: int
    fd_limit: int
    preparing_slots: int = 0
    binding_slots: int = 0
    active_stream_slots: int = 0


@dataclass(frozen=True)
class FleetLimits:
    db_connections: int
    provider_slots: int
    queue_bytes: int
    control_execution_slots: int
    reserved_db_connections: int = 0
    reserved_provider_slots: int = 0
    reserved_queue_bytes: int = 0
    reserved_control_execution_slots: int = 0


def _integer(value, name, minimum=0):
    if type(value) is not int or value < minimum:
        raise ValueError(f'{name} must be an integer >= {minimum}')


def validate_fleet_budget(groups, limits):
    """Validate HTTP/1.1 upstream worst case, including live draining processes.

    Queue accounting includes one maximum input frame per request alongside
    the shared relay payload budget. It is a payload bound, not an RSS estimate:
    Python objects, decoded strings, TLS/kernel buffers need measured RSS gates.
    HTTP groups may use finalization REST lanes to submit commands, but may not
    run control pollers. Process groups must enumerate every running role.
    """
    if not groups:
        raise ValueError('at least one process group is required')
    names = set()
    for name, value in asdict(limits).items():
        _integer(value, name)
    resources = ('db_connections', 'provider_slots', 'queue_bytes', 'control_execution_slots')
    steady = {name: getattr(limits, 'reserved_' + name) for name in resources}
    peak = dict(steady)
    steady['processes'] = peak['processes'] = 0
    reports = []
    for group in groups:
        if not isinstance(group.name, str) or not group.name or group.name in names:
            raise ValueError('process group names must be nonempty and unique')
        names.add(group.name)
        if group.role not in {'http', 'control', 'combined'}:
            raise ValueError('unknown process role')
        for name, value in asdict(group).items():
            if name not in {'name', 'role'}:
                _integer(value, name, 1 if name in {'replicas', 'workers', 'fd_limit'} else 0)
        if max(group.preparing_slots, group.binding_slots, group.active_stream_slots) > group.request_slots:
            raise ValueError('phase allocation exceeds request slots')
        if group.role == 'http' and group.control_execution_slots:
            raise ValueError('HTTP role cannot own control execution slots')
        if group.role == 'control' and (group.request_slots or group.end_observers
                                        or group.stream_http_connections or group.relay_bytes):
            raise ValueError('control role cannot own HTTP observer resources')
        if group.stream_http_connections < group.request_slots:
            raise ValueError('stream HTTP connection pool must cover request slots')
        if group.rest_short_slots + group.history_slots + group.control_http_slots > group.rest_http_connections:
            raise ValueError('REST lanes exceed shared connection pool')
        if group.control_execution_slots > group.control_http_slots:
            raise ValueError('control execution exceeds reserved HTTP lane')
        if group.request_slots and (not group.frame_bytes or not group.relay_bytes):
            raise ValueError('HTTP observers require finite frame and relay payload budgets')
        database = group.db_pool + group.db_overflow
        descriptors = (group.fd_baseline + group.request_slots + group.end_observers
                       + group.stream_http_connections + group.rest_http_connections + database)
        if descriptors > group.fd_limit:
            raise ValueError('file descriptors exceed process limit')
        per_process = dict(db_connections=database, provider_slots=group.provider_slots,
                           queue_bytes=group.relay_bytes + group.request_slots * group.frame_bytes,
                           control_execution_slots=group.control_execution_slots)
        normal = group.replicas * group.workers
        maximum = (group.replicas + group.surge + group.draining) * group.workers
        for count, totals in ((normal, steady), (maximum, peak)):
            totals['processes'] += count
            for resource in resources:
                totals[resource] += count * per_process[resource]
        reports.append(dict(name=group.name, role=group.role, steady_processes=normal,
                            peak_processes=maximum, per_process=per_process,
                            fd_required_per_process=descriptors, fd_limit=group.fd_limit))
    for resource in resources:
        if peak[resource] > getattr(limits, resource):
            raise ValueError(f'{resource} peak allocation exceeds fleet budget')
    return dict(steady=steady, peak=peak, groups=reports, resources_feasible=True,
                capacity_validated=False, protocol_assumption='HTTP/1.1 upstream socket per stream',
                scope='declared bounds; actual connection distribution and RSS require measurement')
