"""AI 판단을 실시간으로 보는 개발용 페이지.

통화하면서 "지금 왜 저 영상을 골랐는지"를 옆 화면에 띄워 두고 보기 위한 것이다.
`DEBUG` 일 때만 붙는다 — 운영에서 열려 있으면 대사가 그대로 노출된다.
"""

from fastapi import APIRouter
from fastapi.responses import HTMLResponse

from app.services.observability import ai_log

router = APIRouter(prefix="/api/v1/dev", tags=["dev"])


@router.get("/ai-log")
async def ai_log_json(after: int = 0) -> dict:
    rows = ai_log.recent(after)
    return {"rows": rows, "last": rows[-1]["seq"] if rows else after}


PAGE = """
<!doctype html><meta charset="utf-8"><title>AI 판단 로그</title>
<style>
  :root { color-scheme: dark; }
  body { margin:0; background:#0f1115; color:#e6e8ee;
         font:14px/1.6 -apple-system,BlinkMacSystemFont,"Apple SD Gothic Neo",sans-serif; }
  header { position:sticky; top:0; background:#151823; border-bottom:1px solid #262b3a;
           padding:14px 20px; display:flex; align-items:center; gap:12px; }
  h1 { font-size:15px; margin:0; font-weight:700; letter-spacing:-0.01em; }
  #state { font-size:12px; color:#7f8798; }
  #list { padding:16px 20px 60px; display:flex; flex-direction:column; gap:10px; }
  .row { background:#161a24; border:1px solid #232838; border-radius:10px; padding:12px 14px; }
  .row.new { animation: flash .8s ease-out; }
  @keyframes flash { from { border-color:#3b6ef5; background:#1a2136; } }
  .top { display:flex; align-items:baseline; gap:10px; flex-wrap:wrap; }
  .time { color:#6d7near; color:#6d768a; font-variant-numeric:tabular-nums; font-size:12px; }
  .role { color:#7f8798; font-size:12px; }
  .picks { display:flex; gap:6px; flex-wrap:wrap; margin:8px 0 0; }
  .pick { padding:3px 9px; border-radius:999px; font-size:12px; font-weight:600;
          background:#232838; color:#a9b2c6; }
  .pick.first { background:#1f3a2a; color:#7fe0a4; }
  .judge { margin-top:8px; color:#c9cfdd; }
  .speech { margin-top:6px; color:#8b93a6; font-size:13px; }
  .speech::before { content:"발화 "; color:#5b6377; }
  .empty { color:#6d768a; padding:40px 20px; text-align:center; }
</style>
<header>
  <h1>AI 판단 로그</h1><span id="state">연결 중…</span>
</header>
<div id="list"><div class="empty">통화를 시작하면 여기에 판단이 쌓입니다.</div></div>
<script>
let last = 0, empty = true;
const list = document.getElementById('list'), state = document.getElementById('state');
async function tick() {
  try {
    const r = await fetch('/api/v1/dev/ai-log?after=' + last);
    const d = await r.json();
    state.textContent = '연결됨 · ' + new Date().toLocaleTimeString('ko-KR');
    if (d.rows.length) {
      if (empty) { list.innerHTML = ''; empty = false; }
      for (const row of d.rows) {
        const el = document.createElement('div');
        el.className = 'row new';
        const picks = row.ranked.map((p, i) =>
          `<span class="pick${i === 0 ? ' first' : ''}">${p.key}${p.score ? ' · ' + p.score : ''}</span>`
        ).join('');
        el.innerHTML =
          `<div class="top"><span class="time">${row.at}</span>` +
          `<span class="role">${row.role}</span></div>` +
          `<div class="picks">${picks}</div>` +
          (row.judgement ? `<div class="judge">${esc(row.judgement)}</div>` : '') +
          (row.speech ? `<div class="speech">${esc(row.speech)}</div>` : '');
        list.prepend(el);
      }
      last = d.last;
      while (list.children.length > 200) list.lastChild.remove();
    }
  } catch (e) { state.textContent = '연결 끊김 — 재시도 중'; }
}
function esc(s){ const d=document.createElement('div'); d.textContent=s; return d.innerHTML; }
tick(); setInterval(tick, 1000);
</script>
"""


@router.get("/ai-log/page", response_class=HTMLResponse)
async def ai_log_page() -> str:
    return PAGE
