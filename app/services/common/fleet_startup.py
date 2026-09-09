"""Validate the selected process against an explicit peak fleet allocation."""
import json
import resource

from app.services.common.fleet_budget import FleetLimits, ProcessGroup, validate_fleet_budget


def runtime_allocation(settings):
    http = settings.api_process_role != 'control'
    control = settings.api_process_role != 'http'
    return dict(
        role=settings.api_process_role,
        preparing_slots=(settings.chat_stream_max_preparing_requests or settings.chat_stream_max_concurrent_streams) if http else 0,
        binding_slots=settings.chat_stream_max_binding_waiters if http else 0,
        active_stream_slots=(settings.chat_stream_max_active_streams or settings.chat_stream_max_concurrent_streams) if http else 0,
        request_slots=settings.chat_stream_max_concurrent_streams if http else 0,
        end_observers=settings.call_finalization_max_observers if http else 0,
        stream_http_connections=settings.chat_stream_http_max_connections if http else 0,
        rest_http_connections=settings.chat_rest_http_max_connections,
        rest_short_slots=settings.chat_rest_short_concurrency,
        history_slots=settings.chat_history_lookup_concurrency,
        control_http_slots=settings.chat_finalization_http_concurrency,
        control_execution_slots=settings.call_finalization_concurrency if control else 0,
        db_pool=settings.db_pool_size, db_overflow=settings.db_max_overflow,
        relay_bytes=settings.chat_stream_relay_process_max_bytes if http else 0,
        frame_bytes=settings.chat_stream_max_frame_bytes if http else 0,
        provider_slots=settings.api_provider_max_concurrent if http else 0,
    )


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('duplicate fleet manifest key')
        result[key] = value
    return result


def validate_startup_fleet(settings):
    raw = settings.api_fleet_budget_manifest
    if raw is None:
        if settings.api_process_role != 'combined' or settings.api_fleet_process_group is not None:
            raise ValueError('split process roles require a fleet budget manifest')
        return None
    if not isinstance(raw, str) or len(raw.encode('utf-8')) > 65536:
        raise ValueError('fleet manifest exceeds 64 KiB')
    try:
        manifest = json.loads(raw, object_pairs_hook=_unique_object)
        if set(manifest) != {'version', 'groups', 'limits'} or type(manifest['version']) is not int or manifest['version'] != 1:
            raise ValueError('invalid fleet manifest version or fields')
        if not isinstance(manifest['groups'], list) or not 1 <= len(manifest['groups']) <= 32:
            raise ValueError('fleet manifest requires 1..32 groups')
        groups = [ProcessGroup(**group) for group in manifest['groups']]
        limits = FleetLimits(**manifest['limits'])
        report = validate_fleet_budget(groups, limits)
    except (TypeError, KeyError, json.JSONDecodeError) as exc:
        raise ValueError('invalid fleet manifest') from exc
    selected = next((group for group in groups if group.name == settings.api_fleet_process_group), None)
    if selected is None:
        raise ValueError('fleet process group must select an allocated group')
    for name, actual in runtime_allocation(settings).items():
        if getattr(selected, name) != actual:
            raise ValueError(f'fleet process allocation differs from runtime {name}')
    soft_limit, _ = resource.getrlimit(resource.RLIMIT_NOFILE)
    if soft_limit != resource.RLIM_INFINITY and selected.fd_limit > soft_limit:
        raise ValueError('fleet fd_limit exceeds actual process soft limit')
    return report | {'manifest_version': 1, 'process_group': selected.name}
