"""계정 설정에서 chat-svc session까지의 언어 전달과, 열린 run의 다음 진입 때 언어 전환."""

import json
from types import SimpleNamespace
from uuid import UUID

import httpx
import pytest
from app.errors import DomainError
from sqlalchemy import delete, event, text
from sqlalchemy.exc import OperationalError

from app.config import Settings
from app.models import Character, CharacterVoice, CharacterVoiceLanguage
from app.models.member.member import Member
from app.services.auth import create_access_token
from app.services.character import chat_svc
from app.services.character.chat_svc_http import ChatSvcRest
from app.services.character.run_open import RunOpenReason, RunOpenRejected
from tests.services.test_voice_lookup import set_legacy_content_locale
from tests.chat_clients import same_chat

CHARACTER_UID = UUID('11111111-1111-4111-8111-111111111111')
CHAPTER_UID = '22222222-2222-4222-8222-222222222222'
VOICES = {
    'ko': '61a12029-bc92-4753-97b5-1eb3c71b962c',
    'en': '7c1f8f3e-2a6b-4d1c-9e5f-0b2a4c6d8e10',
    'ja': '22222222-2222-4222-8222-222222222222',
    'hi': '33333333-3333-4333-8333-333333333333',
}
PREFERRED_LOCALES = {'ko': 'ko-KR', 'en': 'en-US', 'ja': 'ja-JP', 'hi': 'hi-IN'}


@pytest.fixture
async def transport(monkeypatch, db_session_factory):
    async with db_session_factory() as db:
        db.add_all([Member(id=1, status='active'), Member(id=2, status='guest')])
        db.add(CharacterVoice(id=1, name='test'))
        db.add_all([
            CharacterVoiceLanguage(character_voice_id=1, language=locale, voice_id=UUID(voice_id))
            for locale, voice_id in VOICES.items()
        ])
        db.add(Character(id=1, name='test', character_uid=CHARACTER_UID, voice_id=1))
        await db.commit()
    state = SimpleNamespace(
        active=None, posts=[], status=201, code='LOCALE_NOT_AVAILABLE',
        run_locale='ko', switches=[], switch_replies=[],
    )

    def handler(request):
        if request.method == 'GET':
            if request.url.path.endswith('/journey'):
                return httpx.Response(200, json={'chapters': [{'activeRunId': state.active}]})
            return httpx.Response(200, json={
                'chapter': {'status': 'ACTIVE'}, 'turn': {'remaining': 5}, 'locale': state.run_locale,
            })
        if request.url.path.endswith('/locale'):
            body = json.loads(request.content)
            state.switches.append((request.url.path, body))
            status, code = state.switch_replies.pop(0) if state.switch_replies else (200, None)
            if status == 200:
                state.run_locale = body['locale']
                return httpx.Response(200, json={'runId': 'x', **body, 'switched': True})
            return httpx.Response(status, json={'detail': {'error': {'code': code}}})
        state.posts.append(json.loads(request.content))
        if state.status == 409:
            return httpx.Response(409, json={'detail': {'error': {'code': state.code}}})
        return httpx.Response(201, json={'runId': f'run-{len(state.posts)}'})

    async def value(result):
        return result

    monkeypatch.setattr('app.db.session.AsyncSessionLocal', db_session_factory)
    monkeypatch.setattr(chat_svc, 'await_finalize', lambda *a: value(True))
    monkeypatch.setattr(chat_svc, '_register_run', lambda *a: value(True))
    monkeypatch.setattr(chat_svc, '_is_usable', lambda *a: value(True))
    monkeypatch.setattr(chat_svc, '_display_name_for', lambda *a: value('Tester'))
    monkeypatch.setattr(
        chat_svc, '_next_chapter',
        lambda *a: value(chat_svc._NextStage(CHAPTER_UID, 'previous-pass')),
    )
    settings = Settings(_env_file=None, chat_svc_base_url='http://chat.test', chat_svc_internal_token='test-token')
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        # 테스트가 진입점처럼 넘길 chat-svc 묶음.
        state.chat = same_chat(ChatSvcRest(client, settings))
        yield state


def auth(member_id=1):
    return {'Authorization': f'Bearer {create_access_token(member_id)}'}


async def test_default_account_locale_is_forwarded_with_carryover(transport):
    assert await chat_svc.ensure_run(transport.chat, 1, 1, CHARACTER_UID) == 'run-1'
    assert transport.posts == [{
        'locale': 'ko', 'voiceId': VOICES['ko'], 'userDisplayName': 'Tester',
        'carryoverFromRunId': 'previous-pass',
    }]


@pytest.mark.parametrize('preferred_locale, locale', [
    ('ko-KR', 'ko'), ('en-US', 'en'), ('ja-JP', 'ja'), ('hi-IN', 'hi'),
])
async def test_account_selection_drives_new_run_locale_and_voice(
    transport, db_session_factory, preferred_locale, locale,
):
    async with db_session_factory() as db:
        (await db.get(Member, 1)).preferred_locale = preferred_locale
        await db.commit()

    assert await chat_svc.ensure_run_for_stream(transport.chat, 1, 1, CHARACTER_UID) == 'run-1'
    assert transport.posts == [{
        'locale': locale, 'voiceId': VOICES[locale], 'userDisplayName': 'Tester',
        'carryoverFromRunId': 'previous-pass',
    }]
    assert await chat_svc.ensure_run(transport.chat, 2, 1, CHARACTER_UID) == 'run-2'
    assert transport.posts[-1]['locale'] == 'ko'
    assert transport.posts[-1]['voiceId'] == VOICES['ko']


@pytest.mark.parametrize('preferred_locale, legacy_locale, locale', [
    ('hi-IN', 'ko', 'hi'), ('en-US', 'ja', 'en'),
    (None, 'en', 'ko'), (None, 'ja', 'ko'), (None, 'hi', 'ko'),
])
async def test_stage_b_new_run_ignores_real_legacy_content_column(
    transport, db_session_factory, preferred_locale, legacy_locale, locale,
):
    async with db_session_factory() as db:
        (await db.get(Member, 1)).preferred_locale = preferred_locale
        await db.flush()
        await set_legacy_content_locale(db, member_id=1, locale=legacy_locale)
        await db.commit()

    assert await chat_svc.ensure_run(transport.chat, 1, 1, CHARACTER_UID) == 'run-1'
    assert transport.posts == [{
        'locale': locale, 'voiceId': VOICES[locale], 'userDisplayName': 'Tester',
        'carryoverFromRunId': 'previous-pass',
    }]
    async with db_session_factory() as db:
        assert (await db.execute(text(
            'SELECT preferred_locale, content_locale FROM member WHERE id = 1'
        ))).one() == (preferred_locale, legacy_locale)


@pytest.mark.parametrize('preferred_locale, locale', [('en-US', 'en'), ('hi-IN', 'hi')])
async def test_ui_only_preference_request_applies_to_new_run(
    transport, request_scoped_client, preferred_locale, locale,
):
    response = await request_scoped_client.patch(
        '/api/v1/members/me/preferences', headers=auth(), json={'preferred_locale': preferred_locale},
    )
    assert response.status_code == 200
    assert await chat_svc.ensure_run(transport.chat, 1, 1, CHARACTER_UID) == 'run-1'
    assert transport.posts[-1]['locale'] == locale
    assert transport.posts[-1]['voiceId'] == VOICES[locale]


@pytest.mark.parametrize('locale', ['en', 'ja', 'hi'])
async def test_legacy_content_preference_is_used_by_new_stream_run_and_is_account_scoped(
    transport, request_scoped_client, locale,
):
    response = await request_scoped_client.patch(
        '/api/v1/members/me/preferences', headers=auth(), json={'content_locale': locale},
    )
    assert response.status_code == 200
    assert await chat_svc.ensure_run_for_stream(transport.chat, 1, 1, CHARACTER_UID) == 'run-1'
    assert transport.posts[-1]['locale'] == locale
    assert transport.posts[-1]['voiceId'] == VOICES[locale]
    assert await chat_svc.ensure_run(transport.chat, 2, 1, CHARACTER_UID) == 'run-2'
    assert transport.posts[-1]['locale'] == 'ko'
    assert transport.posts[-1]['voiceId'] == VOICES['ko']


@pytest.mark.parametrize('locale', ['en', 'hi'])
async def test_preference_change_switches_the_active_run_in_place(
    transport, request_scoped_client, locale,
):
    """하던 판은 그대로(같은 run, 새 세션 없음) 잇고, 다음 진입부터 새 언어·Voice로 낸다."""
    assert await chat_svc.ensure_run(transport.chat, 1, 1, CHARACTER_UID) == 'run-1'
    response = await request_scoped_client.patch(
        '/api/v1/members/me/preferences', headers=auth(), json={'preferred_locale': PREFERRED_LOCALES[locale]},
    )
    assert response.status_code == 200
    transport.active = 'run-1'
    assert await chat_svc.ensure_run(transport.chat, 1, 1, CHARACTER_UID) == 'run-1'
    assert len(transport.posts) == 1
    assert transport.switches == [
        ('/v1/runs/run-1/locale', {'locale': locale, 'voiceId': VOICES[locale]}),
    ]
    # 이미 바뀐 run 은 다시 바꾸지 않는다.
    assert await chat_svc.ensure_run(transport.chat, 1, 1, CHARACTER_UID) == 'run-1'
    assert len(transport.switches) == 1
    transport.active = None
    assert await chat_svc.ensure_run(transport.chat, 1, 1, CHARACTER_UID) == 'run-2'
    assert [p['locale'] for p in transport.posts] == ['ko', locale]


async def test_active_run_in_the_account_locale_is_reused_without_a_switch(transport):
    transport.active = 'pinned-run'

    assert await chat_svc.ensure_run(transport.chat, 1, 1, CHARACTER_UID) == 'pinned-run'
    assert transport.posts == []
    assert transport.switches == []


async def test_busy_run_is_switched_after_its_work_finishes(
    transport, db_session_factory, monkeypatch,
):
    async with db_session_factory() as db:
        (await db.get(Member, 1)).preferred_locale = 'hi-IN'
        await db.commit()
    monkeypatch.setattr(chat_svc, 'LOCALE_SWITCH_POLL_SECONDS', 0)
    transport.active = 'run-a'
    transport.switch_replies = [(409, 'RUN_LOCALE_SWITCH_BUSY'), (409, 'RUN_LOCALE_SWITCH_BUSY')]

    assert await chat_svc.ensure_run(transport.chat, 1, 1, CHARACTER_UID) == 'run-a'
    assert len(transport.switches) == 3
    assert transport.run_locale == 'hi'


@pytest.mark.parametrize('reply', [
    (409, 'RUN_LOCALE_SWITCH_BUSY'),
    (409, 'LOCALE_SWITCH_INCOMPATIBLE'),
    (409, 'LOCALE_NOT_AVAILABLE'),
    (503, None),
])
async def test_refused_switch_keeps_the_run_in_its_language(
    transport, db_session_factory, monkeypatch, reply,
):
    """전환이 안 되면 대화를 막지 않고 기존 언어로 잇는다 — 다음 진입 때 다시 시도한다."""
    async with db_session_factory() as db:
        (await db.get(Member, 1)).preferred_locale = 'hi-IN'
        await db.commit()
    monkeypatch.setattr(chat_svc, 'LOCALE_SWITCH_WAIT_SECONDS', 0)
    transport.active = 'run-a'
    transport.switch_replies = [reply]

    assert await chat_svc.ensure_run(transport.chat, 1, 1, CHARACTER_UID) == 'run-a'
    assert len(transport.switches) == 1
    assert transport.run_locale == 'ko'
    assert transport.posts == []


async def test_switch_without_a_voice_in_the_new_language_keeps_the_run(
    transport, db_session_factory,
):
    async with db_session_factory() as db:
        (await db.get(Member, 1)).preferred_locale = 'hi-IN'
        await db.execute(delete(CharacterVoiceLanguage).where(CharacterVoiceLanguage.language == 'hi'))
        await db.commit()
    transport.active = 'run-a'

    assert await chat_svc.ensure_run(transport.chat, 1, 1, CHARACTER_UID) == 'run-a'
    assert transport.switches == []


async def test_missing_member_does_not_create_a_default_language_run(transport):
    with pytest.raises(RunOpenRejected) as error:
        await chat_svc.ensure_run(transport.chat, 999, 1, CHARACTER_UID)
    assert error.value.reason is RunOpenReason.UPSTREAM_UNAVAILABLE
    assert transport.posts == []


async def test_preference_database_failure_does_not_create_a_default_language_run(
    transport, monkeypatch,
):
    def broken_session():
        raise RuntimeError('test storage unavailable')

    monkeypatch.setattr('app.db.session.AsyncSessionLocal', broken_session)
    with pytest.raises(RunOpenRejected) as error:
        await chat_svc.ensure_run(transport.chat, 1, 1, CHARACTER_UID)
    assert error.value.reason is RunOpenReason.UPSTREAM_UNAVAILABLE
    assert transport.posts == []


async def test_account_select_failure_does_not_send_a_session_request(
    transport, db_session_factory,
):
    def fail_account_query(conn, cursor, statement, parameters, context, executemany):
        if 'FROM member' in statement:
            raise OperationalError(statement, parameters, RuntimeError('test storage unavailable'))

    engine = db_session_factory.kw['bind'].sync_engine
    event.listen(engine, 'before_cursor_execute', fail_account_query)
    try:
        with pytest.raises(RunOpenRejected) as error:
            await chat_svc.ensure_run(transport.chat, 1, 1, CHARACTER_UID)
    finally:
        event.remove(engine, 'before_cursor_execute', fail_account_query)
    assert error.value.reason is RunOpenReason.UPSTREAM_UNAVAILABLE
    assert transport.posts == []


async def test_selected_hindi_without_voice_is_409_without_korean_session(
    transport, db_session_factory,
):
    from app.services.character.voice_lookup import VoiceLanguageUnavailable

    async with db_session_factory() as db:
        (await db.get(Member, 1)).preferred_locale = 'hi-IN'
        await db.execute(delete(CharacterVoiceLanguage).where(CharacterVoiceLanguage.language == 'hi'))
        await db.commit()
    with pytest.raises(VoiceLanguageUnavailable) as error:
        await chat_svc.ensure_run(transport.chat, 1, 1, CHARACTER_UID)
    assert error.value.detail == {
        'code': 'VOICE_LANGUAGE_NOT_AVAILABLE', 'retryable': False,
        'locale': 'hi', 'available': ['en', 'ja', 'ko'],
    }
    assert transport.posts == []


@pytest.mark.parametrize('locale', ['ja', 'hi'])
async def test_unavailable_locale_remains_409_without_a_korean_retry(
    transport, request_scoped_client, locale,
):
    response = await request_scoped_client.patch(
        '/api/v1/members/me/preferences', headers=auth(), json={'content_locale': locale},
    )
    assert response.status_code == 200
    transport.status = 409
    with pytest.raises(DomainError) as error:
        await chat_svc.ensure_run(transport.chat, 1, 1, CHARACTER_UID)
    assert error.value.status_code == 409
    assert error.value.detail == {'code': 'LOCALE_NOT_AVAILABLE', 'locale': locale}
    assert len(transport.posts) == 1
    assert transport.posts[0]['locale'] == locale


async def test_other_upstream_conflict_keeps_existing_failure_behavior(transport):
    transport.status = 409
    transport.code = 'ANOTHER_CONFLICT'
    with pytest.raises(RunOpenRejected) as error:
        await chat_svc.ensure_run(transport.chat, 1, 1, CHARACTER_UID)
    assert error.value.reason is RunOpenReason.UPSTREAM_UNAVAILABLE
    assert error.value.upstream_status == 409
    assert len(transport.posts) == 1


@pytest.mark.parametrize('locale', ['en', 'hi'])
async def test_call_creation_pins_locale_before_dispatch(db_session_factory, monkeypatch, locale):
    from app.models import CallFinalizationIntent, Member
    from app.services.conversation import finalization_worker as worker
    from tests.services.test_call_session import unbound

    async with db_session_factory() as db:
        _, identity, call, request = await unbound(db)
        member = await db.get(Member, identity.member_id)
        member.preferred_locale = PREFERRED_LOCALES[locale]
        # 위임 통화는 그 언어의 Voice 가 있어야 세션 요청을 고정한다(ADR-0025).
        from uuid import uuid4
        from app.models import Character, CharacterVoice, CharacterVoiceLanguage
        voice_id = uuid4()
        bundle = CharacterVoice(name='b', languages=[CharacterVoiceLanguage(language=locale, voice_id=voice_id)])
        db.add(bundle)
        await db.flush()
        (await db.get(Character, identity.character_id)).voice_id = bundle.id
        await db.commit()

    async def ready(*args, **kwargs):
        return True

    async def next_stage(*args, **kwargs):
        return chat_svc._NextStage(str(identity.stage_uid), None)

    async def observe(*args, **kwargs):
        return 'run-bound'

    async def dispatch(*args, **kwargs):
        async with db_session_factory() as db:
            intent = await db.get(CallFinalizationIntent, call.id)
            assert intent.session_request['body']['locale'] == locale
            assert intent.session_request['body']['voiceId'] == str(voice_id)
            member = await db.get(Member, identity.member_id)
            member.preferred_locale = 'ja-JP'
            await db.commit()

    monkeypatch.setattr('app.db.session.AsyncSessionLocal', db_session_factory)
    monkeypatch.setattr(chat_svc, 'await_finalize', ready)
    monkeypatch.setattr(chat_svc, 'resolve_next_chapter', next_stage)
    monkeypatch.setattr(worker, 'dispatch_inline', dispatch)
    monkeypatch.setattr(worker, 'wait_for_call_session', observe)
    chat = same_chat(SimpleNamespace(configured=True))
    assert await chat_svc.ensure_run_for_call(
        chat,
        identity.member_id, identity.character_id, request['character_uid'], call.id
    ) == 'run-bound'
    async with db_session_factory() as db:
        intent = await db.get(CallFinalizationIntent, call.id)
        assert intent.session_request['body']['locale'] == locale
        assert intent.session_request['body']['voiceId'] == str(voice_id)


@pytest.mark.parametrize('locale', ['ja', 'hi'])
async def test_durable_call_locale_conflict_is_observable_409(db_session_factory, monkeypatch, locale):
    from app.services.conversation import call_session, finalization_worker as worker
    from tests.services.test_call_session import unbound

    async with db_session_factory() as db:
        _, identity, call, request = await unbound(db)
        request['body']['locale'] = locale
        await call_session.prepare_call_session_request(db, call_id=call.id, request=request)
        claim = await call_session.claim_due_call_session(db, now=worker.now(), lease_seconds=90)
        await db.commit()

    class Rest:
        session_path = staticmethod(ChatSvcRest.session_path)

        async def post(self, path, **kwargs):
            assert kwargs['json']['locale'] == locale
            return httpx.Response(409, json={'detail': {'error': {'code': 'LOCALE_NOT_AVAILABLE'}}})

    chat = same_chat(Rest())
    await worker.process_call_session(chat, db_session_factory, claim)
    with pytest.raises(DomainError) as error:
        await worker.wait_for_call_session(db_session_factory, member_id=identity.member_id,
            character_id=identity.character_id, call_id=call.id, timeout_seconds=0.1)
    assert error.value.status_code == 409
    assert error.value.detail == {'code': 'LOCALE_NOT_AVAILABLE', 'locale': locale}


async def _pinned_call(db_session_factory, *, locale='ko'):
    """세션 요청으로 run 이 묶인 이어하기 통화. 회원 언어는 hi 로 바꿔 둔다."""
    from uuid import uuid4

    from app.models import CallFinalizationIntent, Member
    from tests.services.test_registered_run_binding import NOW, admitted

    _, identity, call, _ = await admitted(db_session_factory)
    voice_id = uuid4()
    async with db_session_factory() as db:
        character = await db.get(Character, identity.character_id)
        bundle = CharacterVoice(name='call', languages=[
            CharacterVoiceLanguage(language='ko', voice_id=uuid4()),
            CharacterVoiceLanguage(language='hi', voice_id=voice_id),
        ])
        db.add(bundle)
        await db.flush()
        character.voice_id = bundle.id
        (await db.get(Member, identity.member_id)).preferred_locale = 'hi-IN'
        intent = await db.get(CallFinalizationIntent, call.id)
        intent.session_request = {
            'version': 1, 'member_id': identity.member_id, 'character_id': identity.character_id,
            'character_uid': str(character.character_uid), 'stage_uid': str(identity.stage_uid),
            'body': {'voiceId': 'old-voice', 'locale': locale, 'userDisplayName': 'kept'},
        }
        intent.session_idempotency_key = 'pinned-session-key'
        intent.session_requested_at = NOW
        await db.commit()
        return identity, call, character.character_uid, str(voice_id)


@pytest.mark.parametrize('bound_admission', [True, False])
async def test_resumed_call_switches_its_run_and_session_request(
    db_session_factory, monkeypatch, bound_admission,
):
    """이어하기 통화의 다음 발화부터 새 언어·Voice. 저장된 세션 요청도 실제 run 과 맞춘다."""
    from app.models import CallFinalizationIntent

    identity, call, character_uid, voice_id = await _pinned_call(db_session_factory)
    switches = []

    async def post(path, **kwargs):
        switches.append((path, kwargs['json']))
        return httpx.Response(200, json={'switched': True})

    async def usable(*args, **kwargs):
        return True

    monkeypatch.setattr('app.db.session.AsyncSessionLocal', db_session_factory)
    monkeypatch.setattr(chat_svc, 'get_settings', lambda: SimpleNamespace(
        chat_bound_run_admission_enabled=bound_admission))
    monkeypatch.setattr(chat_svc, '_is_usable', usable)
    chat = same_chat(SimpleNamespace(configured=True, post=post))

    run_id = await chat_svc.ensure_run_for_call(
        chat,
        identity.member_id, identity.character_id, character_uid, call.id
    )

    assert run_id == identity.run_id
    assert switches == [
        (f'/v1/runs/{identity.run_id}/locale', {'locale': 'hi', 'voiceId': voice_id}),
    ]
    async with db_session_factory() as db:
        body = (await db.get(CallFinalizationIntent, call.id)).session_request['body']
    assert body == {'voiceId': voice_id, 'locale': 'hi', 'userDisplayName': 'kept'}

    # 다음 턴은 저장값이 계정 언어와 같아 chat-svc 를 다시 부르지 않는다.
    await chat_svc.ensure_run_for_call(
        chat,
        identity.member_id, identity.character_id, character_uid, call.id
    )
    assert len(switches) == 1


async def test_call_in_the_account_locale_makes_no_remote_call(db_session_factory, monkeypatch):
    identity, call, character_uid, _ = await _pinned_call(db_session_factory, locale='hi')

    async def unexpected(*args, **kwargs):
        raise AssertionError('no locale switch expected')

    monkeypatch.setattr('app.db.session.AsyncSessionLocal', db_session_factory)
    monkeypatch.setattr(chat_svc, 'get_settings', lambda: SimpleNamespace(
        chat_bound_run_admission_enabled=True))
    chat = same_chat(SimpleNamespace(configured=True, post=unexpected))

    assert await chat_svc.ensure_run_for_call(
        chat,
        identity.member_id, identity.character_id, character_uid, call.id
    ) == identity.run_id
