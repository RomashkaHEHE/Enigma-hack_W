"""Веб-морда для проверки эталона в eval/boundary/boundary.jsonl рядом с ответами моделей.

    python -X utf8 bench/review_boundary.py            # http://127.0.0.1:8765

Показывает сообщения, эталон (можно править), ответы моделей из bench/results/boundary-*.json.
Кнопка «Сохранить» пишет boundary.jsonl, прошлая версия уходит в boundary.jsonl.bak.
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "agent"))
from motiv_agent.intents import LABELS, TITLES  # noqa: E402

DATA = ROOT / "eval" / "boundary" / "boundary.jsonl"
RESULTS = ROOT / "bench" / "results"


def payload() -> dict:
    cases = [json.loads(x) for x in DATA.read_text(encoding="utf-8").splitlines() if x.strip()]
    runs = {}
    for f in sorted(RESULTS.glob("boundary-*.json")):
        d = json.loads(f.read_text(encoding="utf-8"))
        name = f.stem.removeprefix("boundary-").replace("__", "/", 1).replace("/cascade", " + каскад").replace("__cascade", " + каскад")
        runs[name] = {r["id"]: r["preds"] for r in d["rows"]}
    return {"cases": cases, "runs": runs, "labels": LABELS, "titles": TITLES}


PAGE = r"""<!doctype html><html lang="ru"><head><meta charset="utf-8"><title>Проверка эталона: границы намерений</title>
<style>
:root{--bg:#fff;--fg:#1d1d1f;--mut:#6e6e73;--line:#e5e5ea;--ok:#e8f5e9;--bad:#fdecea;--mix:#fff6e0;--acc:#0a66c2}
@media(prefers-color-scheme:dark){:root{--bg:#1c1c1e;--fg:#f2f2f7;--mut:#98989f;--line:#38383a;--ok:#1f3324;--bad:#3a2222;--mix:#3a3220;--acc:#4ea1ff}}
body{margin:0;font:14px/1.4 system-ui,Segoe UI,sans-serif;background:var(--bg);color:var(--fg)}
header{position:sticky;top:0;background:var(--bg);border-bottom:1px solid var(--line);padding:10px 16px;display:flex;gap:12px;align-items:center;flex-wrap:wrap;z-index:2}
h1{font-size:16px;margin:0 12px 0 0}select,input,button{font:inherit;color:inherit;background:var(--bg);border:1px solid var(--line);border-radius:6px;padding:4px 6px}
button{cursor:pointer}button.main{background:var(--acc);color:#fff;border-color:var(--acc)}
#stat{color:var(--mut);margin-left:auto}table{border-collapse:collapse;width:100%}
th,td{border-bottom:1px solid var(--line);padding:6px 8px;text-align:left;vertical-align:top}th{color:var(--mut);font-weight:500;position:sticky;top:53px;background:var(--bg)}
td.msg{max-width:420px}.id{color:var(--mut);font-size:12px;white-space:nowrap}.pr{font-size:12px;border-radius:4px;padding:2px 5px;display:inline-block;margin:1px}
.ok{background:var(--ok)}.bad{background:var(--bad)}.mix{background:var(--mix)}tr.pairstart td{border-top:2px solid var(--line)}
tr.changed td:first-child{box-shadow:inset 3px 0 var(--acc)}.note input{width:100%;box-sizing:border-box}
footer{color:var(--mut);font-size:12px;padding:12px 16px}
</style></head><body>
<header><h1>Эталон границ</h1>
<label>граница <select id="fb"><option value="">все</option></select></label>
<label><input type="checkbox" id="ferr"> только расхождения с моделями</label>
<label><input type="checkbox" id="fdis"> только спорные</label>
<button class="main" id="save">Сохранить</button><span id="stat"></span></header>
<table><thead><tr id="hd"></tr></thead><tbody id="tb"></tbody></table>
<footer>Зеленый: все прогоны совпали с эталоном, красный: все мимо, желтый: модель плавает. Синяя полоса слева: строка изменена и не сохранена. Сохранение пишет eval/boundary/boundary.jsonl, прошлая версия лежит в .bak.</footer>
<script>
let D,orig;const $=s=>document.querySelector(s);
const esc=s=>String(s).replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
async function load(){D=await (await fetch('/data')).json();orig=JSON.stringify(D.cases);
 [...new Set(D.cases.map(c=>c.boundary))].forEach(b=>$('#fb').insertAdjacentHTML('beforeend',`<option>${b}</option>`));
 $('#hd').innerHTML='<th>id</th><th>сообщение</th><th>эталон</th><th>спорное</th>'+Object.keys(D.runs).map(r=>`<th>${esc(r)}</th>`).join('')+'<th>заметка</th>';
 render()}
function cls(preds,gold){if(!preds)return'';const k=preds.filter(p=>p===gold).length;return k===preds.length?'ok':k===0?'bad':'mix'}
function render(){const fb=$('#fb').value,fe=$('#ferr').checked,fd=$('#fdis').checked;const o=JSON.parse(orig);let rows='',prev='';
 D.cases.forEach((c,i)=>{if(fb&&c.boundary!==fb)return;if(fd&&!c.disputed)return;
  const cl=Object.values(D.runs).map(r=>cls(r[c.id],c.expect));if(fe&&cl.every(x=>x==='ok'||x===''))return;
  const ch=JSON.stringify(c)!==JSON.stringify(o[i]);const ps=c.pair&&c.pair!==prev;prev=c.pair;
  rows+=`<tr class="${ch?'changed':''} ${ps?'pairstart':''}"><td class="id">${esc(c.id)}<br>${esc(c.boundary)}</td><td class="msg">${esc(c.message)}</td>
  <td><select data-i="${i}" data-f="expect">${D.labels.map(l=>`<option value="${l}" ${l===c.expect?'selected':''}>${l} · ${esc(D.titles[l]||'')}</option>`).join('')}</select></td>
  <td><input type="checkbox" data-i="${i}" data-f="disputed" ${c.disputed?'checked':''}></td>`+
  Object.values(D.runs).map((r,j)=>`<td>${(r[c.id]||[]).map(p=>`<span class="pr ${cl[j]}">${esc(p)}</span>`).join(' ')}</td>`).join('')+
  `<td class="note"><input data-i="${i}" data-f="note" value="${esc(c.note||'')}"></td></tr>`});
 $('#tb').innerHTML=rows;stat()}
function stat(){const o=JSON.parse(orig);const n=D.cases.filter((c,i)=>JSON.stringify(c)!==JSON.stringify(o[i])).length;
 const parts=Object.entries(D.runs).map(([k,r])=>{const ok=D.cases.filter(c=>{const p=r[c.id]||[];const v={};p.forEach(x=>v[x]=(v[x]||0)+1);
  return Object.entries(v).sort((a,b)=>b[1]-a[1])[0]?.[0]===c.expect}).length;return `${k}: ${ok}/${D.cases.length}`});
 $('#stat').textContent=(n?`изменено ${n} · `:'')+parts.join(' · ')+' (по текущему эталону, метка большинством)'}
document.addEventListener('change',e=>{const t=e.target;if(t.dataset.i===undefined)return;const c=D.cases[+t.dataset.i];
 c[t.dataset.f]=t.type==='checkbox'?t.checked:t.value;render()});
['#fb','#ferr','#fdis'].forEach(s=>$(s).addEventListener('change',render));
$('#save').onclick=async()=>{const r=await fetch('/save',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(D.cases)});
 if(r.ok){orig=JSON.stringify(D.cases);render();$('#stat').textContent='сохранено · '+$('#stat').textContent}else alert('не сохранилось: '+await r.text())};
window.onbeforeunload=()=>JSON.stringify(D.cases)!==orig?true:undefined;load();
</script></body></html>"""


class H(BaseHTTPRequestHandler):
    def _send(self, code: int, body: str, ctype: str):
        b = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype + "; charset=utf-8")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def do_GET(self):
        if self.path == "/data":
            self._send(200, json.dumps(payload(), ensure_ascii=False), "application/json")
        else:
            self._send(200, PAGE, "text/html")

    def do_POST(self):
        if self.path != "/save":
            return self._send(404, "нет такого адреса", "text/plain")
        try:
            cases = json.loads(self.rfile.read(int(self.headers["Content-Length"])).decode("utf-8"))
            assert isinstance(cases, list) and all("id" in c and c.get("expect") in LABELS for c in cases)
        except Exception as e:  # noqa: BLE001
            return self._send(400, f"плохие данные: {e}", "text/plain")
        shutil.copyfile(DATA, DATA.with_suffix(".jsonl.bak"))
        DATA.write_text("".join(json.dumps(c, ensure_ascii=False) + "\n" for c in cases), encoding="utf-8")
        self._send(200, "ok", "text/plain")

    def log_message(self, *a):
        pass


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8765)
    a = ap.parse_args()
    print(f"http://127.0.0.1:{a.port}")
    ThreadingHTTPServer(("127.0.0.1", a.port), H).serve_forever()


if __name__ == "__main__":
    main()
