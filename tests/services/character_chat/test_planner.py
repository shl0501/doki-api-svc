from app.services.character_chat.llm.types import StructuredCompletionRequest
from app.services.character_chat.planner import DEFAULT_PLAN, TurnPlan, TurnPlanner
from app.services.character_chat.prompt import PromptContextTurn


class FakeStructuredClient:
    def __init__(self, *, raise_error: bool = False):
        self.raise_error = raise_error
        self.last_request: StructuredCompletionRequest | None = None

    async def complete_structured(self, request, schema):
        self.last_request = request
        if self.raise_error:
            raise RuntimeError("boom")
        return schema(
            situation_tags=["general"], emotion="neutral", skill="answer", recall_hints=[]
        )


async def test_no_client_degrades_to_default_plan():
    planner = TurnPlanner(client=None, enabled=True)
    plan = await planner.plan(user_message="안녕", recent_turns=[])
    assert plan.degraded is True
    assert plan.degrade_reason == "no_client"
    assert plan.situation_tags == ("general",)


async def test_disabled_degrades():
    planner = TurnPlanner(client=FakeStructuredClient(), enabled=False)
    plan = await planner.plan(user_message="안녕", recent_turns=[])
    assert plan.degrade_reason == "disabled"


async def test_llm_error_degrades_without_raising():
    planner = TurnPlanner(client=FakeStructuredClient(raise_error=True), enabled=True)
    plan = await planner.plan(user_message="안녕", recent_turns=[])
    assert plan.degraded is True
    assert plan.degrade_reason == "llm_error"


async def test_success_returns_coerced_plan_with_recent_tail():
    client = FakeStructuredClient()
    planner = TurnPlanner(client=client, enabled=True)
    turns = [
        PromptContextTurn(role="user", content=f"m{i}") for i in range(10)
    ]
    plan = await planner.plan(user_message="오늘 힘들었어", recent_turns=turns)
    assert plan.degraded is False
    assert plan.situation_tags == ("general",)
    assert plan.elapsed_ms is not None
    # 최근 6턴만 transcript에 실린다 (poc _RECENT_TAIL_FOR_PLANNER=6)
    user_content = client.last_request.messages[1].content
    assert "m4" in user_content and "m3" not in user_content
    assert client.last_request.temperature == 0.0


def test_default_plan_shape():
    assert DEFAULT_PLAN == TurnPlan(
        situation_tags=("general",),
        emotion="neutral",
        skill="answer",
        recall_hints=(),
        degraded=True,
    )
