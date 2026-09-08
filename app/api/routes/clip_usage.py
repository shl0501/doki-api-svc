"""어떤 단계의 어떤 영상이 실제로 쓰였는지 세어 보는 화면.

세트는 캐릭터·단계마다 30~60편인데, 그중 실제로 화면에 나가는 건 일부다.
어떤 클립이 한 번도 안 쓰이는지, 어떤 것만 반복해서 나오는지 알아야
다음 세트를 만들 때 무엇을 더 굽고 무엇을 빼야 할지 정할 수 있다.

수치는 `event_log` 의 `clip.pick` 행을 센 것이다 — 규칙 계층까지 거친
**최종 선택**이지, 모델이 제출한 순위가 아니다.
"""

from fastapi import APIRouter, Depends, Query
from fastapi.responses import HTMLResponse
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import get_db

router = APIRouter(prefix="/api/v1/dev", tags=["dev"])


@router.get("/clip-usage.json")
async def clip_usage_json(
    days: int = Query(default=30, ge=1, le=365),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """캐릭터·단계·클립별 사용 횟수. 아직 안 쓰인 클립은 0 으로 함께 낸다.

    한 번도 안 쓰인 것이야말로 보고 싶은 값이라, 사용 기록이 아니라
    **클립 목록**을 기준으로 왼쪽 조인한다.
    """
    rows = (await db.execute(text("""
        WITH used AS (
            SELECT character_id,
                   (detail->>'stage')::int   AS stage,
                   detail->>'clip_key'       AS clip_key,
                   count(*)                  AS n,
                   max(at)                   AS last_at
            FROM event_log
            WHERE kind = 'clip.pick'
              AND at > now() - make_interval(days => :days)
            GROUP BY 1, 2, 3
        ),
        pool AS (
            SELECT DISTINCT s.character_id, s.stage_no AS stage, c.clip_key
            FROM character_clip c JOIN character_stage s ON s.id=c.character_stage_id
            JOIN character_clip_slot s ON s.clip_id = c.id AND s.is_active
            WHERE c.status = 'live' AND s.play_type IN ('reaction', 'followup', 'action')
        )
        SELECT ch.id AS character_id, ch.name, p.stage, p.clip_key,
               coalesce(u.n, 0) AS n, u.last_at
        FROM pool p
        JOIN character ch ON ch.id = p.character_id
        LEFT JOIN used u
               ON u.character_id = p.character_id
              AND u.stage = p.stage
              AND u.clip_key = p.clip_key
        ORDER BY ch.name, p.stage, coalesce(u.n, 0) DESC, p.clip_key
    """), {"days": days})).mappings().all()

    # 목록에 없는 키(말하기로 떨어진 none 등)도 빠뜨리지 않는다.
    extra = (await db.execute(text("""
        SELECT ch.id AS character_id, ch.name,
               (e.detail->>'stage')::int AS stage,
               e.detail->>'clip_key'     AS clip_key,
               count(*) AS n, max(e.at) AS last_at
        FROM event_log e
        JOIN character ch ON ch.id = e.character_id
        WHERE e.kind = 'clip.pick'
          AND e.at > now() - make_interval(days => :days)
          AND e.detail->>'clip_key' = 'none'
        GROUP BY 1, 2, 3, 4
    """), {"days": days})).mappings().all()

    items = [dict(r) for r in rows] + [dict(r) for r in extra]
    for it in items:
        it["last_at"] = it["last_at"].isoformat() if it["last_at"] else None
    return {"days": days, "items": items, "total": sum(i["n"] for i in items)}


PAGE = """
<!doctype html><meta charset="utf-8"><title>클립 사용 횟수</title>
<style>
  :root { color-scheme: dark; }
  body { margin:0; background:#0f1115; color:#e6e8ee;
         font:14px/1.6 -apple-system,BlinkMacSystemFont,"Apple SD Gothic Neo",sans-serif; }
  header { position:sticky; top:0; z-index:2; background:#151823; border-bottom:1px solid #262b3a;
           padding:14px 20px; display:flex; align-items:center; gap:14px; flex-wrap:wrap; }
  h1 { font-size:15px; margin:0; font-weight:700; letter-spacing:-0.01em; }
  #state { font-size:12px; color:#7f8798; }
  select { background:#1b2030; color:#e6e8ee; border:1px solid #2b3245; border-radius:7px;
           padding:5px 9px; font-size:12px; }
  main { padding:16px 20px 60px; display:flex; flex-direction:column; gap:22px; }
  .grp { background:#161a24; border:1px solid #232838; border-radius:12px; padding:14px 16px; }
  .grp h2 { font-size:14px; margin:0 0 4px; font-weight:700; }
  .meta { font-size:12px; color:#6d768a; margin-bottom:10px; }
  .bars { display:flex; flex-direction:column; gap:5px; }
  .bar { display:grid; grid-template-columns:190px 1fr 46px; align-items:center; gap:10px; }
  .key { font-size:12px; color:#c9cfdd; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }
  .key.zero { color:#5b6377; }
  .track { background:#1b2030; border-radius:5px; height:16px; overflow:hidden; }
  .fill { height:100%; background:linear-gradient(90deg,#2f7d5b,#46b083); border-radius:5px; }
  .fill.zero { background:#232838; }
  .n { text-align:right; font-variant-numeric:tabular-nums; font-size:12px; color:#a9b2c6; }
  .n.zero { color:#4d5566; }
  .empty { color:#6d768a; padding:40px 20px; text-align:center; }
</style>
<header>
  <h1>클립 사용 횟수</h1>
  <select id="days">
    <option value="1">최근 1일</option><option value="7">최근 7일</option>
    <option value="30" selected>최근 30일</option><option value="365">전체</option>
  </select>
  <span id="state">불러오는 중…</span>
</header>
<main id="root"><div class="empty">통화를 하면 여기에 쌓입니다.</div></main>
<script>
const root = document.getElementById('root');
const state = document.getElementById('state');
const daysSel = document.getElementById('days');

function render(data) {
  if (!data.total) {
    root.innerHTML = '<div class="empty">아직 기록이 없습니다. 통화를 한 번 해보세요.</div>';
    return;
  }
  const groups = new Map();
  for (const it of data.items) {
    const k = it.character_id + '/' + it.stage;
    if (!groups.has(k)) groups.set(k, { name: it.name, stage: it.stage, rows: [] });
    groups.get(k).rows.push(it);
  }
  const html = [];
  for (const g of groups.values()) {
    g.rows.sort((a, b) => b.n - a.n || a.clip_key.localeCompare(b.clip_key));
    const max = Math.max(1, ...g.rows.map(r => r.n));
    const used = g.rows.filter(r => r.n > 0).length;
    const total = g.rows.reduce((s, r) => s + r.n, 0);
    html.push(`<div class="grp"><h2>${g.name} · STAGE ${g.stage}</h2>
      <div class="meta">${total}회 · 쓰인 클립 ${used}/${g.rows.length}종</div>
      <div class="bars">` + g.rows.map(r => {
        const z = r.n === 0 ? ' zero' : '';
        return `<div class="bar">
          <span class="key${z}" title="${r.clip_key}">${r.clip_key}</span>
          <span class="track"><span class="fill${z}" style="width:${r.n / max * 100}%"></span></span>
          <span class="n${z}">${r.n}</span></div>`;
      }).join('') + '</div></div>');
  }
  root.innerHTML = html.join('');
}

async function tick() {
  try {
    const r = await fetch(`/api/v1/dev/clip-usage.json?days=${daysSel.value}`);
    const data = await r.json();
    render(data);
    state.textContent = `합계 ${data.total}회 · ${new Date().toLocaleTimeString()} 갱신`;
  } catch (e) {
    state.textContent = '연결 끊김 — 다시 시도 중';
  }
}
daysSel.onchange = tick;
tick();
setInterval(tick, 5000);
</script>
"""


@router.get("/clip-usage", response_class=HTMLResponse)
async def clip_usage_page() -> HTMLResponse:
    return HTMLResponse(PAGE)
