#!/usr/bin/env python3
"""Per-problem report: which version solved which task, with tags. One standalone HTML page.

Usage: scripts/report_tasks.py [--open] [--no-kaggle]
Reads: research/tasks/difficulty.csv + split lists, results/autoprompt/*/results.jsonl (cloud 31B),
       results/kaggle_eval/*/results.jsonl (real model on Kaggle vLLM; gold_* = gold-patch gradeability),
       research/autoprompt/results.tsv (ledger verdicts), Kaggle submissions (via the kaggle CLI).
Writes: results/report/tasks.html
"""
import argparse, csv, html, json, re, statistics as st, subprocess, sys
from collections import defaultdict, Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RUN_TS = re.compile(r"_(\d{8})_(\d{6})$|_(\d{6})$")


def esc(x):
    return html.escape(str(x))


def jl(p):
    return [json.loads(l) for l in p.read_text().splitlines() if l.strip()]


# ---------------------------------------------------------------- load
def load_tasks():
    rows = list(csv.DictReader((ROOT / "research/tasks/difficulty.csv").open()))
    splits = {}
    for name in ("train", "val", "holdout", "small_easy"):
        f = ROOT / f"research/tasks/{name}.txt"
        if f.exists():
            for t in f.read_text().split():
                splits.setdefault(t, []).append(name)
    return {r["instance_id"]: r | {"splits": splits.get(r["instance_id"], [])} for r in rows}


def load_runs():
    """-> list of run dicts: {col, bundle, env, when, rows:{task: normalized row}}"""
    runs = []
    for f in sorted((ROOT / "results/autoprompt").glob("*/results.jsonl")):
        name = f.parent.name
        m = RUN_TS.search(name)
        bundle = RUN_TS.sub("", name)
        rows = {}
        for r in jl(f):
            rows[r["instance_id"]] = {"passed": bool(r["passed"]), "calls": r.get("calls"), "minutes": r.get("minutes"),
                                      "stop": r.get("stop"), "patch": r.get("patch_chars"), "error": r.get("error"),
                                      "tests": r.get("tests") or {}}
        runs.append({"bundle": bundle, "env": "cloud-31B", "when": name[len(bundle):].strip("_"), "run": name, "rows": rows})
    for f in sorted((ROOT / "results/kaggle_eval").glob("*/results.jsonl")):
        name = f.parent.name
        mm = re.match(r"(31b|e4b|gold)_?(.*?)_?(\d{8}_\d{6}|\d{6})?$", name)
        model, bundle = mm.group(1), mm.group(2) or "gold"
        rows = {}
        for r in jl(f):
            rows[r["instance_id"]] = {"passed": bool(r["passed"]), "calls": r.get("tool_calls"), "minutes": r.get("minutes"),
                                      "stop": r.get("stop_reason"), "patch": r.get("patch_chars"), "error": r.get("error"),
                                      "tests": {}}
        runs.append({"bundle": bundle, "env": "gold" if model == "gold" else f"kaggle-{model.upper()}",
                     "when": mm.group(3) or "", "run": name, "rows": rows})
    return [r for r in runs if r["rows"]]


def load_ledger():
    f = ROOT / "research/autoprompt/results.tsv"
    out = {}
    if f.exists():
        for r in csv.DictReader(f.open(), delimiter="\t"):
            out[r["bundle"]] = (r["status"], r["passed"] + "/" + r["n"], r["description"])
    return out


def kaggle_subs():
    try:
        out = subprocess.run(["kaggle", "competitions", "submissions", "gemma-4-developer-agent", "--format", "json"],
                             capture_output=True, text=True, timeout=60).stdout
        data = json.loads(out[out.index("["):])
    except Exception:
        return []
    errs = {}
    try:
        py = Path(open(subprocess.run(["which", "kaggle"], capture_output=True, text=True).stdout.strip()).readline().strip("#!\n"))
        code = ("from kaggle.api.kaggle_api_extended import KaggleApi\na=KaggleApi();a.authenticate()\n"
                "import json;print(json.dumps({str(s.ref):s.error_description for s in a.competition_submissions('gemma-4-developer-agent')}))")
        errs = json.loads(subprocess.run([str(py), "-I", "-c", code], capture_output=True, text=True, timeout=60).stdout.strip().splitlines()[-1])
    except Exception:
        pass
    for d in data:
        d["error"] = errs.get(str(d["ref"])) or ""
    return data


# ---------------------------------------------------------------- analysis
def fail_class(r):
    if r["passed"]:
        return "PASS"
    if r.get("error"):
        return "INFRA"
    if not r.get("patch"):
        return "EMPTY"
    if r.get("stop") in ("max_tool_calls", "max_time", "max_nudges", "max_turns"):
        return "CAP"
    return "BEHAVIOUR"


def build(tasks, runs):
    gold_pass = {t for r in runs if r["env"] == "gold" for t, x in r["rows"].items() if x["passed"]}
    gold_ran = {t for r in runs if r["env"] == "gold" for t in r["rows"]}
    cols = defaultdict(list)          # (bundle, env) -> runs
    for r in runs:
        if r["env"] != "gold":
            cols[(r["bundle"], r["env"])].append(r)
    big = [k for k, rs in cols.items() if sum(len(r["rows"]) for r in rs) >= 8]
    big.sort(key=lambda k: (k[1], min(r["when"] for r in cols[k])))
    return gold_pass, gold_ran, cols, big


def version_stats(cols, big, ledger):
    out = []
    for k in big:
        rs = cols[k]
        # headline = the latest run that covered the most tasks
        best = max(rs, key=lambda r: (len(r["rows"]), r["when"]))
        rows = list(best["rows"].values())
        n, p = len(rows), sum(x["passed"] for x in rows)
        mins = [x["minutes"] for x in rows if x["minutes"] is not None]
        calls = [x["calls"] for x in rows if x["calls"] is not None]
        fc = Counter(fail_class(x) for x in rows)
        out.append({"key": k, "bundle": k[0], "env": k[1], "runs": len(rs), "n": n, "pass": p, "rate": p / n if n else 0,
                    "mins": st.mean(mins) if mins else None, "calls": st.mean(calls) if calls else None,
                    "proj_h": st.mean(mins) * 120 / 60 if mins else None, "fc": fc, "ledger": ledger.get(k[0]) if k[1] == "cloud-31B" else None, "best": best["run"]})
    return out


# ---------------------------------------------------------------- html
CSS = """
:root{--bg:#fff;--card:#f6f7f9;--ink:#15181d;--mut:#5b6472;--line:#dde1e7;--bar:#2a6fdb;--good:#1a7f37;--goodbg:#dcf3e2;--bad:#b42318;--badbg:#fde4e1;--mid:#9a6700;--midbg:#fff1c2;--none:#8a93a0;--chip:#e9edf3}
@media(prefers-color-scheme:dark){:root:not([data-t=light]){--bg:#14161a;--card:#1c1f25;--ink:#e8eaee;--mut:#9aa3b0;--line:#2c313a;--bar:#6aa3ff;--good:#56d364;--goodbg:#12301b;--bad:#ff7b72;--badbg:#3a1714;--mid:#e3b341;--midbg:#3a2f0b;--none:#6c7683;--chip:#2a2f38}}
:root[data-t=dark]{--bg:#14161a;--card:#1c1f25;--ink:#e8eaee;--mut:#9aa3b0;--line:#2c313a;--bar:#6aa3ff;--good:#56d364;--goodbg:#12301b;--bad:#ff7b72;--badbg:#3a1714;--mid:#e3b341;--midbg:#3a2f0b;--none:#6c7683;--chip:#2a2f38}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:14px/1.5 system-ui,sans-serif}
main{max-width:1500px;margin:auto;padding:24px}h1{font-size:22px;margin:0 0 4px}h2{font-size:16px;margin:28px 0 8px}
.sub{color:var(--mut);margin-bottom:16px}.cards{display:flex;gap:12px;flex-wrap:wrap}
.card{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:10px 16px;min-width:150px}.card b{font-size:22px;display:block}.card span{color:var(--mut);font-size:12px}
table{border-collapse:collapse;width:100%;font-size:13px}th,td{border-bottom:1px solid var(--line);padding:5px 8px;text-align:left;vertical-align:middle}
th{color:var(--mut);font-weight:600;position:sticky;top:0;background:var(--bg);z-index:2}td.num,th.num{text-align:right;font-variant-numeric:tabular-nums}
.bar{display:inline-block;height:8px;background:var(--bar);border-radius:4px;vertical-align:middle;margin-right:6px}
.chip{display:inline-block;background:var(--chip);border-radius:10px;padding:0 9px;font-size:12px;margin:1px 3px 1px 0;cursor:pointer;border:1px solid transparent;white-space:nowrap}
.chip.on{border-color:var(--ink);font-weight:600}.chip i{font-style:normal;color:var(--mut)}
.t-keep,.t-candidate{color:var(--good)}.t-discard{color:var(--bad)}.t-anchor,.t-baseline-run{color:var(--mut)}
.cell{display:inline-block;min-width:36px;text-align:center;border-radius:5px;padding:0 4px;font-weight:600;font-size:12px}
.c-pass{background:var(--goodbg);color:var(--good)}.c-fail{background:var(--badbg);color:var(--bad)}.c-mix{background:var(--midbg);color:var(--mid)}.c-none{color:var(--none)}
.ctrl{display:flex;gap:10px;flex-wrap:wrap;align-items:center;margin:10px 0}.ctrl input,.ctrl select{padding:5px 8px;border:1px solid var(--line);border-radius:6px;background:var(--card);color:var(--ink)}
tr.task{cursor:pointer}tr.task:hover{background:var(--card)}tr.det td{background:var(--card)}tr.det table{font-size:12px}.hide{display:none}
.sticky{overflow:auto;max-height:78vh;border:1px solid var(--line);border-radius:8px}
.err{color:var(--bad)}.mut{color:var(--mut)}code{font-size:12px}
.chip.ex{border-color:var(--bad);text-decoration:line-through;color:var(--bad)}
button,.btn{border:1px solid var(--line);background:var(--card);color:var(--ink);border-radius:6px;padding:3px 10px;cursor:pointer;font:inherit}
button:hover{border-color:var(--ink)}th.sortable{cursor:pointer;user-select:none}th.sortable:hover{color:var(--ink)}
.colhide{display:none}th.focus,td.focus{outline:2px solid var(--bar);outline-offset:-2px}
.cmp{display:inline-block;font-size:11px;border-radius:8px;padding:0 7px;margin-left:6px;border:1px solid var(--line)}
.cmp-a{background:var(--goodbg);color:var(--good)}.cmp-b{background:var(--midbg);color:var(--mid)}.cmp-both{color:var(--mut)}.cmp-none{background:var(--badbg);color:var(--bad)}
.mx td{text-align:center;cursor:pointer}.mx td:first-child{text-align:left;cursor:default}.mx td:hover{outline:2px solid var(--bar);outline-offset:-2px}
.prog{height:14px;background:var(--card);border:1px solid var(--line);border-radius:8px;overflow:hidden;margin:6px 0}.prog div{height:100%;background:var(--good)}
.goal{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:12px 16px;margin:16px 0}
.sec{margin-top:6px}.row2{display:flex;gap:8px;flex-wrap:wrap;align-items:center;margin:6px 0}.kbd{font-size:11px;border:1px solid var(--line);border-radius:4px;padding:0 5px;color:var(--mut)}
"""

JS = """
const inc=new Set(), exc=new Set(); let mode='and', focusCol=null, sortDir=1;
const $=(q,r=document)=>r.querySelector(q), $$=(q,r=document)=>[...r.querySelectorAll(q)];
const rows=()=>$$('tr.task');
function saveHash(){const o={i:[...inc],e:[...exc],m:mode,q:$('#q').value,a:$('#cmpA').value,b:$('#cmpB').value,h:$$('.colchip.off').map(x=>x.dataset.col)};
 history.replaceState(null,'','#'+encodeURIComponent(JSON.stringify(o)))}
function loadHash(){try{const o=JSON.parse(decodeURIComponent(location.hash.slice(1)));(o.i||[]).forEach(t=>inc.add(t));(o.e||[]).forEach(t=>exc.add(t));
 mode=o.m||'and';$('#q').value=o.q||'';$('#cmpA').value=o.a||'';$('#cmpB').value=o.b||'';(o.h||[]).forEach(c=>$('.colchip[data-col="'+c+'"]')?.classList.add('off'))}catch(e){}}
function cmpOf(r){const a=$('#cmpA').value,b=$('#cmpB').value;if(a===''||b==='')return null;const v=r.dataset.v.split(',');
 const A=v[a]==='1',B=v[b]==='1',na=v[a]==='-',nb=v[b]==='-';if(na||nb)return 'na';return A&&B?'both':A?'a':B?'b':'none'}
function apply(){const q=$('#q').value.toLowerCase();let n=0;const cf=$('#cmpFilter').value;
 rows().forEach(r=>{const tags=r.dataset.tags.split(' ');
  const incOk=!inc.size||(mode==='and'?[...inc].every(t=>tags.includes(t)):[...inc].some(t=>tags.includes(t)));
  const excOk=![...exc].some(t=>tags.includes(t));
  const c=cmpOf(r);const cmpOk=!cf||c===cf;
  const ok=incOk&&excOk&&cmpOk&&(!q||r.dataset.id.includes(q)||r.dataset.tags.includes(q));
  r.classList.toggle('hide',!ok);const d=r.nextElementSibling;if(!ok)d.classList.add('hide');if(ok)n++;
  const old=$('.cmp',r);if(old)old.remove();
  if(c&&c!=='na'){const s=document.createElement('span');s.className='cmp cmp-'+c;s.textContent={a:'A only',b:'B only',both:'both',none:'neither'}[c];$('td',r).appendChild(s)}});
 $('#cnt').textContent=n;$$('.chip[data-tag]').forEach(x=>{x.classList.toggle('on',inc.has(x.dataset.tag));x.classList.toggle('ex',exc.has(x.dataset.tag))});
 $('#mode').textContent=mode.toUpperCase();saveHash()}
$$('.chip[data-tag]').forEach(c=>c.onclick=e=>{const t=c.dataset.tag;
 if(e.shiftKey||e.altKey){inc.delete(t);exc.has(t)?exc.delete(t):exc.add(t)}else{exc.delete(t);inc.has(t)?inc.delete(t):inc.add(t)}apply()});
$('#mode').onclick=()=>{mode=mode==='and'?'or':'and';apply()};
$('#clear').onclick=()=>{inc.clear();exc.clear();$('#q').value='';$('#cmpFilter').value='';apply()};
$('#q').oninput=apply;['cmpA','cmpB','cmpFilter'].forEach(i=>$('#'+i).onchange=apply);
rows().forEach(r=>r.onclick=()=>r.nextElementSibling.classList.toggle('hide'));
$('#expand').onclick=()=>rows().forEach(r=>{if(!r.classList.contains('hide'))r.nextElementSibling.classList.remove('hide')});
$('#collapse').onclick=()=>$$('tr.det').forEach(d=>d.classList.add('hide'));
function sortRows(key,dir){const tb=$('#tb');const rs=rows().map(r=>[r,r.nextElementSibling]);
 const val=r=>key==='id'?r.dataset.id:key.startsWith('col')?({'1':3,'h':2,'0':1,'-':0}[r.dataset.v.split(',')[+key.slice(3)]]):+r.dataset[key];
 rs.sort((a,b)=>{const x=val(a[0]),y=val(b[0]);return (typeof x==='string'?x.localeCompare(y):y-x)*dir});rs.forEach(([a,b])=>{tb.appendChild(a);tb.appendChild(b)})}
$('#sort').onchange=e=>sortRows(e.target.value,1);
$$('th[data-col]').forEach(th=>{th.classList.add('sortable');th.onclick=()=>{sortDir=-sortDir;sortRows('col'+th.dataset.col,sortDir);setFocus(th.dataset.col)}});
function setFocus(c){focusCol=c;$$('.focus').forEach(x=>x.classList.remove('focus'));if(c!==null)$$('.col'+c).forEach(x=>x.classList.add('focus'))}
function colVis(){$$('.colchip').forEach(ch=>{const c=ch.dataset.col;$$('.col'+c).forEach(x=>x.classList.toggle('colhide',ch.classList.contains('off')))})}
$$('.colchip').forEach(ch=>ch.onclick=()=>{ch.classList.toggle('off');colVis();saveHash()});
$$('.mx td[data-col]').forEach(td=>td.onclick=()=>{inc.clear();exc.clear();inc.add(td.dataset.tag);apply();sortRows('col'+td.dataset.col,1);setFocus(td.dataset.col);
 $('#tb').scrollIntoView({behavior:'smooth'})});
$$('table.sortable th').forEach((th,i)=>th.onclick=()=>{const t=th.closest('table');const b=[...t.querySelectorAll('tr')].slice(1);const asc=th.dataset.asc!=='1';th.dataset.asc=asc?'1':'0';
 const key=r=>{const x=r.children[i].dataset.k??r.children[i].textContent;const n=parseFloat(x);return isNaN(n)?x:n};
 b.sort((x,y)=>{const a=key(x),c=key(y);return (typeof a==='number'&&typeof c==='number'?a-c:String(a).localeCompare(String(c)))*(asc?1:-1)});b.forEach(r=>t.appendChild(r))});
$('#csv').onclick=()=>{const h=['task','tags',...$$('th[data-col]').map(t=>t.dataset.name)];const out=[h];
 rows().filter(r=>!r.classList.contains('hide')).forEach(r=>out.push([r.dataset.id,r.dataset.tags,...r.dataset.v.split(',').map(v=>({'1':'pass','0':'fail','h':'some','-':'not run'}[v]))]));
 const a=document.createElement('a');a.href=URL.createObjectURL(new Blob([out.map(r=>r.map(x=>'"'+x+'"').join(',')).join('\\n')],{type:'text/csv'}));a.download='tasks.csv';a.click()};
$('#theme').onclick=()=>{const d=document.documentElement;d.dataset.t=d.dataset.t==='dark'?'light':'dark'};
addEventListener('keydown',e=>{if(e.key==='/'&&document.activeElement.tagName!=='INPUT'){e.preventDefault();$('#q').focus()}if(e.key==='Escape'){$('#clear').click();document.activeElement.blur()}});
loadHash();colVis();apply();
"""


def cell(rs, task):
    got = [r["rows"][task] for r in rs if task in r["rows"]]
    if not got:
        return '<span class="cell c-none" title="not run">·</span>', None
    p = sum(x["passed"] for x in got)
    tip = "; ".join(f'{r["when"]}: ' + ("pass" if r["rows"][task]["passed"] else fail_class(r["rows"][task]))
                    for r in rs if task in r["rows"])
    if p == len(got):
        return f'<span class="cell c-pass" title="{esc(tip)}">✓ pass{"" if len(got) == 1 else f" {p}/{len(got)}"}</span>', 1
    if p == 0:
        cls = Counter(fail_class(x) for x in got).most_common(1)[0][0]
        return f'<span class="cell c-fail" title="{esc(tip)}">✗ {cls.lower()}</span>', 0
    return f'<span class="cell c-mix" title="{esc(tip)}">◐ {p}/{len(got)}</span>', 0.5


def tag_of_static(t):
    return {t["repo"].split("/")[1], t["difficulty"], *t["splits"]} | ({"rest"} if not t["splits"] else set())


def page(tasks, runs, subs, ledger):
    gold_pass, gold_ran, cols, big = build(tasks, runs)
    vs = version_stats(cols, big, ledger)
    ever = {t for r in runs if r["env"] != "gold" for t, x in r["rows"].items() if x["passed"]}
    ran = {t for r in runs if r["env"] != "gold" for t in r["rows"]}
    cards = [(len(tasks), "tasks in pool"), (len(ran), "tasks tried"), (len(ever), "ever solved"),
             (len(ran - ever), "tried, never solved"), (f"{len(gold_pass)}/{len(gold_ran)}", "gradeable by gold patch"),
             (len(runs) - sum(r["env"] == "gold" for r in runs), "eval runs")]
    out = [f'<!doctype html><meta charset="utf-8"><title>Gemma-4 dev agent: per-problem report</title><style>{CSS}</style><main>',
           '<h1>Per-problem report</h1><div class="sub">Which version solved which task. Sources: cloud-31B autoprompt runs, '
           'real-model Kaggle vLLM runs, gold-patch gradeability, Kaggle submissions.</div><div class="cards">']
    out += [f'<div class="card"><b>{a}</b><span>{esc(b)}</span></div>' for a, b in cards]
    out.append("</div>")

    out.append('<h2>Versions (headline = its biggest run) <span class="mut" style="font-weight:400;font-size:12px">click a header to sort</span></h2><div class="sticky"><table class="sortable"><tr><th>version</th><th>where</th><th class="num">runs</th>'
               '<th>passed</th><th class="num">avg calls</th><th class="num">avg min/task</th><th class="num">120 tasks ≈</th>'
               '<th>failures</th><th>ledger verdict</th></tr>')
    for v in sorted(vs, key=lambda v: (v["env"], -v["rate"])):
        led = v["ledger"]
        verdict = f'<span class="t-{esc(led[0])}">{esc(led[0])}</span> <span class="mut">{esc(led[2][:70])}</span>' if led else '<span class="mut">no ledger row</span>' if v["env"] == "cloud-31B" else '<span class="mut">n/a (ledger is cloud-31B)</span>'
        proj = v["proj_h"]
        projc = ' class="err"' if proj and proj > 12 else ""
        out.append(f'<tr><td><b>{esc(v["bundle"])}</b></td><td>{esc(v["env"])}</td><td class="num">{v["runs"]}</td>'
                   f'<td><span class="bar" style="width:{v["rate"] * 120:.0f}px"></span>{v["pass"]}/{v["n"]} ({v["rate"] * 100:.0f}%)</td>'
                   f'<td class="num">{v["calls"] and round(v["calls"], 1)}</td><td class="num">{v["mins"] and round(v["mins"], 1)}</td>'
                   f'<td class="num"{projc}>{proj and f"{proj:.1f} h"}{" ⚠ over 12 h" if proj and proj > 12 else ""}</td>'
                   f'<td class="mut">{", ".join(f"{k.lower()} {c}" for k, c in v["fc"].most_common() if k != "PASS")}</td><td>{verdict}</td></tr>')
    out.append("</table></div>")
    out.append('<div class="sub" style="margin-top:6px">Cloud-31B = hosted gemma4:31b (fast loop). Kaggle-* = the real competition model on vLLM. '
               '“120 tasks ≈” = mean minutes per task × 120; the Kaggle limit is 12 h for all tasks (those runs ran 6 tasks in parallel, so it is a rough guide).</div>')

    # --- easy-goal tracker: latest version, easy tasks
    latest = max(big, key=lambda k: max(r["when"] for r in cols[k]))
    lrun = max(cols[latest], key=lambda r: r["when"])
    easy_ids = [t for t, x in tasks.items() if x["difficulty"] == "easy"]
    got = [(t, lrun["rows"][t]) for t in easy_ids if t in lrun["rows"]]
    npass = sum(x["passed"] for _, x in got)
    out.append(f'<div class="goal"><b>Goal: solve every easy task.</b> Latest version <b>{esc(latest[0])}</b> ({esc(latest[1])}, run {esc(lrun["run"])}): '
               f'<b>{npass}/{len(got)}</b> easy tasks solved ({len(easy_ids) - len(got)} not run yet)'
               f'<div class="prog"><div style="width:{(npass / max(len(easy_ids), 1)) * 100:.0f}%"></div></div><div>'
               + "".join(f'<span class="chip" data-tag="{esc(t)}" title="{esc(fail_class(x))}">✗ {esc(t)} <i>{esc(fail_class(x).lower())}</i></span>'
                         for t, x in got if not x["passed"]) + "</div></div>")
    # --- pass rate by tag matrix
    tagset = ["easy", "medium", "hard", "fastapi", "rich", "requests", "train", "val", "rest", "holdout"]
    out.append('<h2>Pass rate by tag <span class="mut" style="font-weight:400;font-size:12px">click a cell: filters the table below and sorts by that version</span></h2>'
               '<div class="sticky"><table class="mx"><tr><th>version</th>' + "".join(f"<th>{t}</th>" for t in tagset) + "</tr>")
    for v in sorted(vs, key=lambda v: (v["env"], -v["rate"])):
        ci = big.index(v["key"])
        run = max(cols[v["key"]], key=lambda r: (len(r["rows"]), r["when"]))
        cells = ""
        for tg in tagset:
            ids = [t for t in run["rows"] if tg in tag_of_static(tasks[t])] if all(t in tasks for t in run["rows"]) else []
            if not ids:
                cells += '<td class="mut">·</td>'
                continue
            pp = sum(run["rows"][t]["passed"] for t in ids)
            r_ = pp / len(ids)
            cls = "c-pass" if r_ >= .6 else "c-mix" if r_ >= .25 else "c-fail"
            cells += f'<td data-tag="{tg}" data-col="{ci}" title="{esc(v["bundle"])} · {tg}"><span class="cell {cls}">{pp}/{len(ids)}</span></td>'
        out.append(f'<tr><td><b>{esc(v["bundle"])}</b> <span class="mut">{esc(v["env"])}</span></td>{cells}</tr>')
    out.append("</table></div>")

    if subs:
        out.append('<h2>Kaggle submissions</h2><div class="sticky"><table><tr><th>ref</th><th>date</th><th>description</th><th>status</th><th>public score</th><th>error</th></tr>')
        for s in subs:
            sc = s.get("publicScore") or ""
            out.append(f'<tr><td>{esc(s["ref"])}</td><td>{esc(s["date"][:16])}</td><td>{esc(s["description"] or "(none)")}</td>'
                       f'<td>{esc(s["status"].split(".")[-1])}</td><td>{esc(sc) if sc else "—"}</td><td class="err">{esc(s["error"][:120])}</td></tr>')
        out.append("</table></div>")

    # tags
    tag_of, counts = {}, Counter()
    for tid, t in tasks.items():
        tags = {t["repo"].split("/")[1], t["difficulty"]}
        tags |= set(t["splits"])
        if t["unguessable_names"] not in ("0", ""):
            tags.add("unguessable-names")
        tags.add("gold-passes" if tid in gold_pass else "gold-fails" if tid in gold_ran else "gold-not-run")
        if tid not in ran:
            tags.add("never-run")
        else:
            nsol = sum(1 for k in big if any(tid in r["rows"] and r["rows"][tid]["passed"] for r in cols[k]))
            tags.add("never-solved" if tid not in ever else "solved")
            if tid in ever and nsol == 1:
                tags.add("solved-by-one-version")
            if nsol >= max(3, len(big) // 2):
                tags.add("easy-for-us")
            flaky = any(len({r["rows"][tid]["passed"] for r in cols[k] if tid in r["rows"]}) > 1 for k in big)
            if flaky:
                tags.add("flaky")
            fcs = Counter(fail_class(x["rows"][tid]) for r in runs if r["env"] != "gold" for x in [r] if tid in x["rows"] and not x["rows"][tid]["passed"])
            if fcs:
                tags.add("fails:" + fcs.most_common(1)[0][0].lower())
        tag_of[tid] = tags
        counts.update(tags)

    out.append('<h2>Problems</h2><div class="ctrl"><input id="q" placeholder="search task id…"><select id="sort">'
               '<option value="solved">sort: most solved</option><option value="id">sort: id</option><option value="tries">sort: most tried</option></select>'
               '<button id="mode" title="how included tags combine">AND</button><button id="clear">clear</button>'
               '<button id="expand">expand all</button><button id="collapse">collapse all</button><button id="csv">export CSV</button><button id="theme">theme</button>'
               '<span class="mut"><b id="cnt">0</b> shown · click tag = include, shift-click = exclude · click row = run history · <span class="kbd">/</span> search · <span class="kbd">Esc</span> clear</span></div>'
               '<div class="row2"><b>Compare</b> A <select id="cmpA"><option value="">–</option>' + "".join(f'<option value="{i}">{esc(k[0])} ({esc(k[1])})</option>' for i, k in enumerate(big)) + '</select>'
               ' vs B <select id="cmpB"><option value="">–</option>' + "".join(f'<option value="{i}">{esc(k[0])} ({esc(k[1])})</option>' for i, k in enumerate(big)) + '</select>'
               ' show <select id="cmpFilter"><option value="">all</option><option value="a">A only (A wins)</option><option value="b">B only (B wins)</option><option value="both">both solve</option><option value="none">neither</option></select></div>'
               '<div class="row2"><b>Columns</b> ' + "".join(f'<span class="chip colchip" data-col="{i}" title="show/hide">{esc(k[0])} <i>{esc(k[1])}</i></span>' for i, k in enumerate(big)) + '</div><div>')
    for tg, c in sorted(counts.items(), key=lambda x: (-x[1], x[0])):
        out.append(f'<span class="chip" data-tag="{esc(tg)}">{esc(tg)} <i>{c}</i></span>')
    out.append('</div><div class="sticky" style="margin-top:8px"><table><thead><tr><th>task</th><th>tags</th>')
    for ci, k in enumerate(big):
        out.append(f'<th class="col{ci}" data-col="{ci}" data-name="{esc(k[0])} ({esc(k[1])})" title="click to sort by this version">{esc(k[0])}<br><span class="mut">{esc(k[1])}</span></th>')
    out.append('</tr></thead><tbody id="tb">')
    for tid, t in sorted(tasks.items()):
        tags = tag_of[tid]
        cells, solved, tries = [], 0, 0
        vcodes = []
        for ci, k in enumerate(big):
            c, v = cell(cols[k], tid)
            cells.append(f'<td class="col{ci}">{c}</td>')
            vcodes.append("-" if v is None else "1" if v == 1 else "h" if v == 0.5 else "0")
            if v is not None:
                tries += 1
                solved += 1 if v == 1 else 0
        chips = "".join(f'<span class="chip">{esc(x)}</span>' for x in sorted(tags) if x not in ("train", "val", "solved"))
        out.append(f'<tr class="task" data-id="{esc(tid)}" data-tags="{esc(" ".join(sorted(tags)))}" data-solved="{solved}" data-tries="{tries}" data-v="{",".join(vcodes)}">'
                   f'<td><b>{esc(tid)}</b><div class="mut">{esc(t["reason"][:70])}</div></td><td>{chips}</td>{"".join(cells)}</tr>')
        hist = [f'<tr class="det hide"><td colspan="{2 + len(big)}"><table><tr><th>run</th><th>env</th><th>result</th><th class="num">calls</th>'
                '<th class="num">min</th><th>stop</th><th class="num">patch chars</th><th>tests (pass/fail/err)</th></tr>']
        for r in sorted(runs, key=lambda r: (r["env"], r["run"])):
            if tid in r["rows"]:
                x = r["rows"][tid]
                te = x["tests"]
                tstr = f'{te.get("passed", "")}/{te.get("failed", "")}/{te.get("errors", "")}' if te else "—"
                res = '<span class="cell c-pass">✓ pass</span>' if x["passed"] else f'<span class="cell c-fail">✗ {fail_class(x).lower()}</span>'
                hist.append(f'<tr><td>{esc(r["run"])}</td><td>{esc(r["env"])}</td><td>{res}</td><td class="num">{x["calls"]}</td>'
                            f'<td class="num">{x["minutes"]}</td><td>{esc(x["stop"])}</td><td class="num">{x["patch"]}</td><td>{tstr}</td></tr>')
        if len(hist) == 1:
            hist.append('<tr><td colspan="8" class="mut">never run</td></tr>')
        out.append("".join(hist) + "</table></td></tr>")
    out.append(f'</tbody></table></div></main><script>{JS}apply();</script>')
    return "".join(out)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--open", action="store_true")
    ap.add_argument("--no-kaggle", action="store_true", help="skip fetching Kaggle submissions")
    a = ap.parse_args()
    tasks, runs, ledger = load_tasks(), load_runs(), load_ledger()
    subs = [] if a.no_kaggle else kaggle_subs()
    out = ROOT / "results/report/tasks.html"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(page(tasks, runs, subs, ledger))
    print(f"{len(tasks)} tasks, {len(runs)} runs, {len(subs)} kaggle submissions -> {out}")
    if a.open:
        subprocess.run(["open", str(out)])


if __name__ == "__main__":
    main()
