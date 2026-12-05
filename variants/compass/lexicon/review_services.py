"""Веб-морда для проверки словаря услуг lexicon/services.jsonl.

    python -X utf8 lexicon/review_services.py            # http://127.0.0.1:8766
    python -X utf8 lexicon/review_services.py --messages путь/к/messages.csv

Варианты названий показаны плашками по источнику (stand, corpus, draft, user). Вариант можно подтвердить
(поле checked), удалить или добавить свой (source: user). Правятся также код, название, вид, can_self и заметка.
«Сохранить» пишет services.jsonl, прошлая версия уходит в services.jsonl.bak.
"""
from __future__ import annotations

import argparse
import csv
import json
import shutil
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
DATA = HERE / "services.jsonl"
RAW = HERE / "services_raw.json"
BOUNDARY = HERE.parent / "eval" / "boundary" / "boundary.jsonl"
MESSAGES = Path(r"C:\Users\ф\Desktop\testovoe\messages.csv")


def evidence_texts(messages: Path) -> dict[str, str]:
    ev = {}
    if messages.is_file():
        with messages.open(encoding="utf-8", newline="") as f:
            for r in csv.DictReader(f):
                ev[r["id"]] = r["text"]
    if BOUNDARY.is_file():
        for line in BOUNDARY.read_text(encoding="utf-8").splitlines():
            if line.strip():
                c = json.loads(line)
                ev["boundary:" + c["id"]] = c["message"]
    return ev


def raw_info() -> dict[str, dict]:
    if not RAW.is_file():
        return {}
    raw = json.loads(RAW.read_text(encoding="utf-8"))
    items = raw if isinstance(raw, list) else raw.get("services", [])
    return {str(x.get("code")): {k: x.get(k) for k in ("price", "period", "description", "sources")} for x in items}


PAGE = r"""<!doctype html><html lang="ru"><head><meta charset="utf-8"><title>Проверка словаря услуг</title>
<style>
:root{--bg:#fff;--fg:#1d1d1f;--mut:#6e6e73;--line:#e5e5ea;--acc:#0a66c2;--stand:#e3effc;--corpus:#e8f5e9;--draft:#fff3d6;--user:#efe7fb}
@media(prefers-color-scheme:dark){:root{--bg:#1c1c1e;--fg:#f2f2f7;--mut:#98989f;--line:#38383a;--acc:#4ea1ff;--stand:#1d2d40;--corpus:#1f3324;--draft:#3a3220;--user:#2e2540}}
body{margin:0;font:14px/1.4 system-ui,Segoe UI,sans-serif;background:var(--bg);color:var(--fg)}
header{position:sticky;top:0;background:var(--bg);border-bottom:1px solid var(--line);padding:10px 16px;display:flex;gap:12px;align-items:center;flex-wrap:wrap;z-index:2}
h1{font-size:16px;margin:0 12px 0 0}input,select,button,textarea{font:inherit;color:inherit;background:var(--bg);border:1px solid var(--line);border-radius:6px;padding:3px 6px}
button{cursor:pointer}button.main{background:var(--acc);color:#fff;border-color:var(--acc)}#stat{color:var(--mut);margin-left:auto}
main{padding:8px 16px;display:grid;gap:10px}.card{border:1px solid var(--line);border-radius:8px;padding:10px 12px}
.card.changed{box-shadow:inset 3px 0 var(--acc)}.row{display:flex;gap:8px;flex-wrap:wrap;align-items:center}.row+.row{margin-top:6px}
.mut{color:var(--mut);font-size:12px}.chip{display:inline-flex;align-items:center;gap:4px;border-radius:12px;padding:2px 4px 2px 9px;margin:2px}
.chip.stand{background:var(--stand)}.chip.corpus{background:var(--corpus)}.chip.draft{background:var(--draft)}.chip.user{background:var(--user)}
.chip.checked{outline:2px solid var(--acc)}.chip button{border:0;background:transparent;padding:0 4px;font-size:13px}
.src{font-size:11px;color:var(--mut)}textarea{width:100%;box-sizing:border-box;min-height:34px}.code{width:110px}.name{min-width:260px}
.legend span{border-radius:10px;padding:1px 8px;margin-right:4px}
</style></head><body>
<header><h1>Словарь услуг</h1>
<input id="q" placeholder="поиск по названию и вариантам" size="28">
<label><input type="checkbox" id="fdraft"> есть непроверенные draft</label>
<label><input type="checkbox" id="fnull"> без кода</label>
<span class="legend mut"><span style="background:var(--stand)">stand</span><span style="background:var(--corpus)">corpus</span><span style="background:var(--draft)">draft</span><span style="background:var(--user)">user</span> рамка: подтвержден</span>
<button class="main" id="save">Сохранить</button><span id="stat"></span></header>
<main id="list"></main>
<script>
let D,orig;const $=s=>document.querySelector(s);
const esc=s=>String(s??'').replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
async function load(){D=await (await fetch('/data')).json();orig=JSON.stringify(D.items);render()}
function render(){const q=$('#q').value.toLowerCase(),fd=$('#fdraft').checked,fn=$('#fnull').checked;const o=JSON.parse(orig);let h='';
 D.items.forEach((s,i)=>{const hay=(s.name||'')+' '+(s.note||'')+' '+s.aliases.map(a=>a.text).join(' ');
  if(q&&!hay.toLowerCase().includes(q))return;if(fd&&!s.aliases.some(a=>a.source==='draft'&&!a.checked))return;if(fn&&s.code!==null&&s.code!=='')return;
  const ch=JSON.stringify(s)!==JSON.stringify(o[i]);const r=D.raw[String(s.code)]||{};
  h+=`<div class="card ${ch?'changed':''}"><div class="row">
   <input class="code" data-i="${i}" data-f="code" value="${esc(s.code)}" placeholder="код">
   <input class="name" data-i="${i}" data-f="name" value="${esc(s.name)}" placeholder="официальное название">
   <select data-i="${i}" data-f="kind">${['service','package','subscription','tariff_option','tariff'].map(k=>`<option ${k===s.kind?'selected':''}>${k}</option>`).join('')}</select>
   <label><input type="checkbox" data-i="${i}" data-f="can_self" ${s.can_self?'checked':''}> сам управляет</label>
   <span class="mut">${r.price!=null?esc(r.price)+' ₽':''} ${esc(r.period||'')} ${r.sources?'· '+esc([].concat(r.sources).join(', ')):''}</span></div>
   ${r.description?`<div class="row mut">${esc(r.description)}</div>`:''}
   <div class="row">${s.aliases.map((a,j)=>`<span class="chip ${a.source} ${a.checked?'checked':''}" title="${esc(a.evidence?a.evidence+': '+(D.ev[a.evidence]||'нет текста'):a.source)}">${esc(a.text)} <span class="src">${a.source}</span>
     <button data-ok="${i}:${j}" title="подтвердить">✓</button><button data-del="${i}:${j}" title="удалить">×</button></span>`).join('')}
    <input data-add="${i}" placeholder="+ свой вариант, Enter" size="22"></div>
   <div class="row"><textarea data-i="${i}" data-f="note" placeholder="заметка">${esc(s.note)}</textarea></div></div>`});
 $('#list').innerHTML=h;stat()}
function stat(){const o=JSON.parse(orig);const n=D.items.filter((s,i)=>JSON.stringify(s)!==JSON.stringify(o[i])).length;
 const all=D.items.flatMap(s=>s.aliases);const dr=all.filter(a=>a.source==='draft');
 $('#stat').textContent=`${D.items.length} записей · вариантов ${all.length}, draft ${dr.length}, из них подтверждено ${dr.filter(a=>a.checked).length}`+(n?` · изменено записей ${n}`:'')}
document.addEventListener('change',e=>{const t=e.target;if(t.dataset.i===undefined)return;const s=D.items[+t.dataset.i],f=t.dataset.f;
 if(f==='can_self')s[f]=t.checked;else if(f==='code'){const v=t.value.trim();s.code=v===''?null:(/^\d+$/.test(v)?+v:v)}else s[f]=t.value===''&&f==='name'?null:t.value;render()});
document.addEventListener('click',e=>{const t=e.target;if(t.dataset.ok){const[i,j]=t.dataset.ok.split(':').map(Number);const a=D.items[i].aliases[j];a.checked=!a.checked;if(!a.checked)delete a.checked;render()}
 if(t.dataset.del){const[i,j]=t.dataset.del.split(':').map(Number);D.items[i].aliases.splice(j,1);render()}});
document.addEventListener('keydown',e=>{const t=e.target;if(e.key==='Enter'&&t.dataset.add!==undefined&&t.value.trim()){
 D.items[+t.dataset.add].aliases.push({text:t.value.trim().toLowerCase(),source:'user',evidence:'',checked:true});render()}});
['#q','#fdraft','#fnull'].forEach(s=>$(s).addEventListener('input',render));
$('#save').onclick=async()=>{const r=await fetch('/save',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(D.items)});
 if(r.ok){orig=JSON.stringify(D.items);render();$('#stat').textContent='сохранено · '+$('#stat').textContent}else alert('не сохранилось: '+await r.text())};
window.onbeforeunload=()=>JSON.stringify(D.items)!==orig?true:undefined;load();
</script></body></html>"""


def make_handler(messages: Path):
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
                items = [json.loads(x) for x in DATA.read_text(encoding="utf-8").splitlines() if x.strip()]
                self._send(200, json.dumps({"items": items, "raw": raw_info(), "ev": evidence_texts(messages)}, ensure_ascii=False), "application/json")
            else:
                self._send(200, PAGE, "text/html")

        def do_POST(self):
            if self.path != "/save":
                return self._send(404, "нет такого адреса", "text/plain")
            try:
                items = json.loads(self.rfile.read(int(self.headers["Content-Length"])).decode("utf-8"))
                assert isinstance(items, list) and all(isinstance(x.get("aliases"), list) for x in items)
            except Exception as e:  # noqa: BLE001
                return self._send(400, f"плохие данные: {e}", "text/plain")
            shutil.copyfile(DATA, DATA.with_suffix(".jsonl.bak"))
            DATA.write_text("".join(json.dumps(x, ensure_ascii=False) + "\n" for x in items), encoding="utf-8")
            self._send(200, "ok", "text/plain")

        def log_message(self, *a):
            pass
    return H


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8766)
    ap.add_argument("--messages", default=str(MESSAGES))
    a = ap.parse_args()
    print(f"http://127.0.0.1:{a.port}")
    ThreadingHTTPServer(("127.0.0.1", a.port), make_handler(Path(a.messages))).serve_forever()


if __name__ == "__main__":
    main()
