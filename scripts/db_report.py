"""현재 DB의 구조·관계·실제 데이터를 한 페이지 HTML로 뽑는다.

Docker Postgres(localhost:5432)를 introspect해서 테이블 스키마·FK 관계·실제 행을
자체 완결형 HTML에 임베드한다(외부 의존 없음, mermaid ER 다이어그램은 CDN 사용).

실행:
  uv run python -m scripts.db_report                 # docs/db-explorer.html 생성
  uv run python -m scripts.db_report --open          # 생성 후 브라우저로 열기(macOS)

주의: 실제 데이터가 임베드되므로 산출물은 git에 커밋하지 않는다(.gitignore).
"""

from __future__ import annotations

import argparse
import base64
import datetime as dt
import decimal
import json
import subprocess
from pathlib import Path

from sqlalchemy import create_engine, inspect, select, text
from sqlalchemy import MetaData, Table

from app.config import get_settings

DEFAULT_OUT = Path("docs/db-explorer.html")
ROW_CAP = 500  # 테이블당 임베드 최대 행 수(과대 테이블 방어)


def _jsonable(v):
    if v is None or isinstance(v, (bool, int, float, str)):
        return v
    if isinstance(v, (dt.datetime, dt.date, dt.time)):
        return v.isoformat()
    if isinstance(v, decimal.Decimal):
        return float(v)
    if isinstance(v, (bytes, bytearray, memoryview)):
        return "0x" + base64.b16encode(bytes(v)[:32]).decode()
    return str(v)


def collect(engine) -> dict:
    insp = inspect(engine)
    md = MetaData()
    tables_out = []
    edges = []  # FK 관계 (child, child_col, parent, parent_col)
    table_names = sorted(insp.get_table_names())

    with engine.connect() as conn:
        for name in table_names:
            cols_info = insp.get_columns(name)
            pk = set(insp.get_pk_constraint(name).get("constrained_columns") or [])
            fks = insp.get_foreign_keys(name)
            fk_map = {}
            for fk in fks:
                for i, col in enumerate(fk["constrained_columns"]):
                    ref_col = fk["referred_columns"][i] if i < len(fk["referred_columns"]) else ""
                    fk_map[col] = {"table": fk["referred_table"], "column": ref_col}
                    edges.append(
                        {
                            "child": name,
                            "child_col": col,
                            "parent": fk["referred_table"],
                            "parent_col": ref_col,
                        }
                    )

            columns = [
                {
                    "name": c["name"],
                    "type": str(c["type"]),
                    "nullable": bool(c.get("nullable", True)),
                    "pk": c["name"] in pk,
                    "fk": fk_map.get(c["name"]),
                }
                for c in cols_info
            ]

            total = conn.scalar(text(f'SELECT count(*) FROM "{name}"')) or 0
            tbl = Table(name, md, autoload_with=engine)
            rows_res = conn.execute(select(tbl).limit(ROW_CAP)).mappings().all()
            rows = [{k: _jsonable(v) for k, v in r.items()} for r in rows_res]

            tables_out.append(
                {
                    "name": name,
                    "columns": columns,
                    "row_count": int(total),
                    "shown": len(rows),
                    "rows": rows,
                    "refs_out": sorted({e["parent"] for e in edges if e["child"] == name}),
                }
            )

    # referenced_by 채우기
    ref_by = {}
    for e in edges:
        ref_by.setdefault(e["parent"], set()).add(e["child"])
    for t in tables_out:
        t["refs_in"] = sorted(ref_by.get(t["name"], set()))

    settings = get_settings()
    return {
        "db": f"{settings.postgres_db} @ {settings.postgres_host}:{settings.postgres_port}",
        "tables": tables_out,
        "edges": edges,
    }


def mermaid_er(data: dict) -> str:
    """FK 관계로 mermaid erDiagram 텍스트 생성(엔티티=테이블, 속성=PK/FK 컬럼)."""
    lines = ["erDiagram"]
    for t in data["tables"]:
        attrs = []
        for c in t["columns"]:
            key = "PK" if c["pk"] else ("FK" if c["fk"] else "")
            typ = c["type"].split("(")[0].replace(" ", "_")[:16] or "col"
            attrs.append(f'    {typ} {c["name"]} {key}'.rstrip())
        # PK/FK 없는 테이블도 박스가 보이도록 최소 1개 속성 유지
        shown = [a for a in attrs if a.endswith(("PK", "FK"))] or attrs[:3]
        body = "\n".join(shown)
        lines.append(f"  {t['name']} {{\n{body}\n  }}")
    for e in data["edges"]:
        lines.append(f'  {e["parent"]} ||--o{{ {e["child"]} : "{e["child_col"]}"')
    return "\n".join(lines)


HTML_TEMPLATE = r"""<!DOCTYPE html>
<html lang="ko">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>DB Explorer — __DB__</title>
<style>
  :root { --bg:#0f1115; --panel:#171a21; --panel2:#1e222b; --border:#2a2f3a; --text:#e7e9ee;
    --muted:#9aa1ad; --accent:#6d8bff; --pk:#f5a623; --fk:#22c55e; --chip:#262b36; }
  @media (prefers-color-scheme: light) { :root { --bg:#f5f6f8; --panel:#fff; --panel2:#f0f2f5;
    --border:#e2e5ea; --text:#1a1d23; --muted:#6b7280; --accent:#3b5bff; --chip:#eef0f4; } }
  * { box-sizing:border-box; }
  body { margin:0; background:var(--bg); color:var(--text);
    font-family:-apple-system,BlinkMacSystemFont,"Segoe UI","Apple SD Gothic Neo",sans-serif; }
  header { position:sticky; top:0; z-index:20; background:var(--panel); border-bottom:1px solid var(--border);
    padding:12px 20px; display:flex; gap:14px; align-items:center; flex-wrap:wrap; }
  header h1 { font-size:16px; margin:0; margin-right:auto; }
  header .db { font-size:12px; color:var(--muted); }
  input#q { background:var(--panel2); border:1px solid var(--border); color:var(--text);
    border-radius:8px; padding:7px 10px; width:220px; font:inherit; }
  .layout { display:flex; align-items:flex-start; }
  nav { position:sticky; top:57px; width:240px; flex:0 0 240px; height:calc(100vh - 57px);
    overflow:auto; border-right:1px solid var(--border); padding:12px; background:var(--panel); }
  nav a { display:flex; justify-content:space-between; gap:8px; padding:5px 9px; border-radius:7px;
    color:var(--text); text-decoration:none; font-size:13px; }
  nav a:hover { background:var(--panel2); }
  nav a .cnt { color:var(--muted); font-variant-numeric:tabular-nums; }
  nav a.empty { opacity:.5; }
  main { flex:1; min-width:0; padding:20px; }
  .section-title { font-size:13px; color:var(--muted); text-transform:uppercase; letter-spacing:.05em;
    margin:8px 0 12px; }
  .erd { background:var(--panel); border:1px solid var(--border); border-radius:12px; padding:12px;
    overflow:auto; margin-bottom:26px; max-height:560px; }
  .erd .fallback { color:var(--muted); font-size:13px; }
  .card { background:var(--panel); border:1px solid var(--border); border-radius:12px; margin-bottom:18px;
    overflow:hidden; scroll-margin-top:70px; }
  .card > h2 { font-size:15px; margin:0; padding:12px 14px; border-bottom:1px solid var(--border);
    display:flex; gap:10px; align-items:center; }
  .card > h2 .rows { font-size:12px; color:var(--muted); font-weight:400; }
  .rel { padding:8px 14px; font-size:12px; color:var(--muted); border-bottom:1px dashed var(--border);
    display:flex; flex-wrap:wrap; gap:6px 14px; }
  .rel b { color:var(--text); font-weight:600; }
  .rel .none { opacity:.6; }
  table { border-collapse:collapse; width:100%; font-size:12.5px; }
  .scroll { overflow-x:auto; }
  th,td { text-align:left; padding:6px 10px; border-bottom:1px solid var(--border); white-space:nowrap; }
  th { position:sticky; top:0; background:var(--panel2); color:var(--muted); font-weight:600; }
  .schema td { vertical-align:top; }
  .badge { font-size:10px; padding:1px 6px; border-radius:999px; margin-left:5px; }
  .badge.pk { background:color-mix(in srgb,var(--pk) 22%,transparent); color:var(--pk); }
  .badge.fk { background:color-mix(in srgb,var(--fk) 22%,transparent); color:var(--fk); }
  .badge.nn { background:var(--chip); color:var(--muted); }
  .type { color:var(--muted); font-family:ui-monospace,Menlo,monospace; }
  .fkref { color:var(--fk); }
  .data { margin-top:2px; }
  .data .cap { padding:6px 14px; font-size:11px; color:var(--muted); }
  .null { color:var(--muted); font-style:italic; opacity:.7; }
  .empty-data { padding:14px; color:var(--muted); font-size:13px; }
  td .val { display:inline-block; max-width:360px; overflow:hidden; text-overflow:ellipsis; vertical-align:bottom; }
  .hidden { display:none; }
</style>
</head>
<body>
<header>
  <h1>DB Explorer</h1>
  <span class="db">__DB__ · __NTABLES__ tables · __NROWS__ rows</span>
  <input id="q" placeholder="테이블·컬럼 검색…" />
</header>
<div class="layout">
  <nav id="nav"></nav>
  <main>
    <div class="section-title">관계도 (ER Diagram)</div>
    <div class="erd"><pre class="mermaid" id="erd">__MERMAID__</pre>
      <div class="fallback" id="erdFallback" style="display:none">
        ER 다이어그램 렌더에 실패했어요(오프라인일 수 있음). 아래 테이블별 관계·데이터는 정상 표시됩니다.
      </div>
    </div>
    <div class="section-title">테이블 (__NTABLES__)</div>
    <div id="tables"></div>
  </main>
</div>

<script>
const DATA = __DATA__;

function el(html){ const t=document.createElement('template'); t.innerHTML=html.trim(); return t.content.firstChild; }
function esc(s){ return (s??'').toString().replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c])); }

// 좌측 nav
const nav = document.getElementById('nav');
for (const t of DATA.tables) {
  const a = el(`<a href="#t-${t.name}" class="${t.row_count?'':'empty'}"><span>${esc(t.name)}</span><span class="cnt">${t.row_count}</span></a>`);
  nav.appendChild(a);
}

// 테이블 카드
const host = document.getElementById('tables');
for (const t of DATA.tables) {
  const schemaRows = t.columns.map(c => `
    <tr>
      <td><b>${esc(c.name)}</b>${c.pk?'<span class="badge pk">PK</span>':''}${c.fk?'<span class="badge fk">FK</span>':''}${!c.nullable&&!c.pk?'<span class="badge nn">NOT NULL</span>':''}</td>
      <td class="type">${esc(c.type)}</td>
      <td>${c.fk?`<span class="fkref">→ ${esc(c.fk.table)}.${esc(c.fk.column)}</span>`:''}</td>
    </tr>`).join('');

  const dataCols = t.columns.map(c=>c.name);
  const dataHead = dataCols.map(c=>`<th>${esc(c)}</th>`).join('');
  const dataBody = t.rows.map(r => `<tr>${dataCols.map(c=>{
      const v=r[c];
      return `<td>${v===null||v===undefined?'<span class="null">null</span>':`<span class="val">${esc(v)}</span>`}</td>`;
    }).join('')}</tr>`).join('');

  const relOut = t.refs_out.length ? t.refs_out.map(x=>`<b>${esc(x)}</b>`).join(', ') : '<span class="none">없음</span>';
  const relIn = t.refs_in.length ? t.refs_in.map(x=>`<b>${esc(x)}</b>`).join(', ') : '<span class="none">없음</span>';

  const card = el(`
    <div class="card" id="t-${t.name}" data-name="${t.name}" data-cols="${dataCols.join(' ')}">
      <h2>${esc(t.name)} <span class="rows">${t.row_count} rows${t.shown<t.row_count?` (상위 ${t.shown} 표시)`:''}</span></h2>
      <div class="rel"><span>→ 참조: ${relOut}</span><span>← 피참조: ${relIn}</span></div>
      <div class="scroll"><table class="schema">
        <thead><tr><th>컬럼</th><th>타입</th><th>관계</th></tr></thead>
        <tbody>${schemaRows}</tbody>
      </table></div>
      <div class="data">
        ${t.rows.length ? `<div class="cap">데이터 (${t.shown}행)</div><div class="scroll"><table><thead><tr>${dataHead}</tr></thead><tbody>${dataBody}</tbody></table></div>`
                        : `<div class="empty-data">데이터 없음 (0행)</div>`}
      </div>
    </div>`);
  host.appendChild(card);
}

// 검색 필터(테이블명 또는 컬럼명)
const q = document.getElementById('q');
q.addEventListener('input', () => {
  const term = q.value.trim().toLowerCase();
  for (const card of host.children) {
    const hay = (card.dataset.name + ' ' + card.dataset.cols).toLowerCase();
    card.classList.toggle('hidden', term && !hay.includes(term));
  }
  for (const a of nav.children) {
    a.style.display = (!term || a.textContent.toLowerCase().includes(term)) ? '' : 'none';
  }
});
</script>
<script type="module">
  try {
    const mod = await import('https://cdn.jsdelivr.net/npm/mermaid@11/dist/mermaid.esm.min.mjs');
    const dark = matchMedia('(prefers-color-scheme: dark)').matches;
    mod.default.initialize({ startOnLoad:true, theme: dark?'dark':'neutral', er:{ useMaxWidth:false } });
    await mod.default.run();
  } catch (e) {
    document.getElementById('erd').style.display='none';
    document.getElementById('erdFallback').style.display='block';
  }
</script>
</body>
</html>
"""


def render(data: dict) -> str:
    total_rows = sum(t["row_count"] for t in data["tables"])
    html = HTML_TEMPLATE
    html = html.replace("__DB__", data["db"])
    html = html.replace("__NTABLES__", str(len(data["tables"])))
    html = html.replace("__NROWS__", str(total_rows))
    html = html.replace("__MERMAID__", mermaid_er(data))
    html = html.replace("__DATA__", json.dumps(data, ensure_ascii=False))
    return html


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="db_report", description=__doc__)
    parser.add_argument("--out", default=str(DEFAULT_OUT), help="출력 HTML 경로")
    parser.add_argument("--open", action="store_true", help="생성 후 브라우저로 열기(macOS)")
    args = parser.parse_args(argv)

    engine = create_engine(get_settings().database_url_sync)
    data = collect(engine)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(render(data), encoding="utf-8")

    total = sum(t["row_count"] for t in data["tables"])
    print(f"✓ 생성: {out} · {len(data['tables'])}개 테이블 · {total} rows · FK {len(data['edges'])}개")
    if args.open:
        subprocess.run(["open", str(out)], check=False)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
