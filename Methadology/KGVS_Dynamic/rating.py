"""Test 4: do people agree with KGVS's explanations?  Also: reading its mistakes.

    python rating.py sample results/test_gemini_kgvs.jsonl      after test 1 is finished
        writes rating/rater_1.html, rating/rater_2.html (100 verdicts) and rating/mistakes.html (50 answers)
    python rating.py score rating/rater_1.csv rating/rater_2.csv
    python rating.py mistakes rating/mistakes.csv

Each rater opens their own page in a browser, answers three questions per fact and saves a CSV
file at the end. The page keeps the answers, so rating can be split over several days.
The two raters work alone and do not see RAGTruth's labels or each other's answers.
Half of the facts were flagged by KGVS and half accepted, with at most one per answer.
"""
import argparse
import csv
import html
import json
import random
from collections import Counter
from pathlib import Path

from kgvs_dynamic import HALLUCINATED, as_text
from run_ragtruth import HERE, load_ragtruth
from score import kappa, load

QUESTIONS = {
    "verdict": ("Is KGVS's verdict on this fact right?", ["yes", "no", "cannot tell"]),
    "evidence": ("Does the shown evidence and explanation justify the verdict?", ["yes", "partly", "no"]),
    "type": ("What is this fact, compared with the source?",
             ["supported", "contradicts the source", "not in the source", "cannot tell"]),
}
REASONS = {"reason": ("Why did KGVS get this answer wrong?", [
    "fact missed or read wrongly from the answer", "evidence not found", "evidence found but judged wrongly",
    "a code check was wrong", "logic check was wrong", "stricter than the human label", "human label looks wrong",
    "other"])}
KIND = {"CORRECT": "supported", "CONTRADICTED": "contradicts the source", "FABRICATED_FACT": "not in the source"}

PAGE = """<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>__TITLE__</title><style>
body{font:16px/1.5 system-ui,sans-serif;max-width:1100px;margin:auto;padding:16px;color:#1d2430;background:#fff}
header{position:sticky;top:0;background:#fff;border-bottom:1px solid #ccd3dd;padding:8px 0;display:flex;gap:10px;align-items:center;flex-wrap:wrap}
button{font:inherit;padding:6px 14px;border:1px solid #7b8798;border-radius:6px;background:#f4f6f9;cursor:pointer}
.box{white-space:pre-wrap;border:1px solid #ccd3dd;border-radius:6px;padding:10px;margin:4px 0 14px;overflow-wrap:anywhere}
.source{max-height:340px;overflow:auto;background:#fafbfc} h2{font-size:15px;margin:10px 0 2px}
mark{background:#ffe08a} fieldset{border:1px solid #ccd3dd;border-radius:6px;margin:10px 0} label{display:block;padding:3px 0}
#count{margin-left:auto}</style>
<header><button id="back">Back</button><button id="next">Next</button><button id="save">Save CSV</button><span id="count"></span></header>
<main id="main"></main><script>
const items=__ITEMS__, questions=__QUESTIONS__, name=__NAME__;
let at=0, answers={}; try{answers=JSON.parse(localStorage.getItem(name))||{}}catch(e){}
const main=document.getElementById("main");
const full=i=>Object.keys(questions).every(q=>(answers[i.id]||{})[q]);
function show(){const it=items[at];main.innerHTML=it.html;
 for(const [q,[text,options]] of Object.entries(questions)){const f=document.createElement("fieldset"),l=document.createElement("legend");l.textContent=text;f.append(l);
  for(const o of options){const lab=document.createElement("label"),r=document.createElement("input");r.type="radio";r.name=q;r.checked=(answers[it.id]||{})[q]===o;
   r.onchange=()=>{(answers[it.id]??={})[q]=o;try{localStorage.setItem(name,JSON.stringify(answers))}catch(e){}count()};lab.append(r," "+o);f.append(lab)}main.append(f)}
 count();scrollTo(0,0);const m=main.querySelector(".source mark");if(m)m.scrollIntoView({block:"nearest"})}
function count(){document.getElementById("count").textContent=`Item ${at+1} of ${items.length}, ${items.filter(full).length} finished`}
document.getElementById("back").onclick=()=>{if(at){at--;show()}};
document.getElementById("next").onclick=()=>{if(at<items.length-1){at++;show()}};
document.getElementById("save").onclick=()=>{const cell=v=>'"'+String(v??"").replaceAll('"','""')+'"',cols=Object.keys(questions);
 const lines=[["id",...cols].join(",")].concat(items.map(i=>[i.id,...cols.map(c=>(answers[i.id]||{})[c])].map(cell).join(",")));
 const a=document.createElement("a");a.href=URL.createObjectURL(new Blob([lines.join("\\n")],{type:"text/csv"}));a.download=name+".csv";a.click()};
const first=items.findIndex(i=>!full(i));at=first<0?0:first;show();
</script></html>"""


def box(title, text, extra=""):
    return f"<h2>{html.escape(title)}</h2><div class='box {extra}'>{text}</div>"


def marked(text, spans):
    """The answer with these spans highlighted."""
    out, last = [], 0
    for a, b in sorted(spans):
        a = max(a, last)
        if b > a:
            out += [html.escape(text[last:a]), "<mark>", html.escape(text[a:b]), "</mark>"]
            last = b
    return "".join(out) + html.escape(text[last:])


def page(title, name, items, questions):
    safe = lambda x: json.dumps(x, ensure_ascii=False).replace("</", "<\\/")
    return (PAGE.replace("__TITLE__", html.escape(title)).replace("__NAME__", safe(name))
            .replace("__QUESTIONS__", safe(questions)).replace("__ITEMS__", safe(items)))


def fact_item(row, i, context):
    t = row["triples"][i]
    return {"id": f"{row['id']}-{i}", "html":
            box("Fact taken from the answer", html.escape(str(t.get("claim") or t["quote"])))
            + box("Answer (the fact is marked)", marked(row["answer"], [(t["start"], t["end"])]))
            + box("KGVS says", html.escape(KIND.get(t["verdict"], t["verdict"])))
            + box("KGVS's evidence", html.escape(str(t.get("evidence") or "none")))
            + box("KGVS's explanation", html.escape(str(t.get("explanation") or "none")))
            + box("Source", html.escape(as_text(context)), "source")}


def pick_facts(rows, n, seed=0):
    """n facts, half flagged and half accepted, no more than one per answer."""
    rng, out = random.Random(seed), []
    rows = sorted(rows, key=lambda r: r["id"])
    rng.shuffle(rows)
    used = set()
    for flagged in (True, False):
        count = 0
        for r in rows:
            fits = [i for i, t in enumerate(r["triples"]) if t["verdict"] in KIND
                    and (t["verdict"] in HALLUCINATED) == flagged]
            if fits and r["id"] not in used and count < n // 2:
                used.add(r["id"])
                out.append((r, rng.choice(fits)))
                count += 1
    rng.shuffle(out)
    return out


def mistake_item(row, context):
    facts = [t for t in row["triples"] if t["verdict"] in HALLUCINATED]
    said = "\n\n".join(f"{t['verdict']}: {t.get('claim') or t['quote']}\n{t.get('explanation', '')}" for t in facts)
    said += "".join(f"\n\nSelf-contradiction: {json.dumps(c, ensure_ascii=False)}" for c in row["logical_inconsistencies"])
    human = "\n".join(f"{g['label_type']}: {g['text']}" for g in row["gold"])
    return {"id": row["id"], "html":
            box("Mistake", "false alarm" if row["hallucinated"] else "missed hallucination")
            + box("Answer (human labels are marked)", marked(row["answer"], [(g["start"], g["end"]) for g in row["gold"]]))
            + box("Human labels", html.escape(human or "no hallucination"))
            + box("KGVS flagged", html.escape(said.strip() or "nothing")) + box("Source", html.escape(as_text(context)), "source")}


def pick_mistakes(rows, n, seed=0):
    """Half false alarms and half misses, filled up with the other kind if one is short."""
    rng = random.Random(seed)
    rows = sorted(rows, key=lambda r: r["id"])
    alarms = [r for r in rows if r["hallucinated"] and not r["gold"]]
    misses = [r for r in rows if not r["hallucinated"] and r["gold"]]
    rng.shuffle(alarms), rng.shuffle(misses)
    a = min(len(alarms), max(n // 2, n - len(misses)))
    out = alarms[:a] + misses[:n - a]
    rng.shuffle(out)
    return out


def sample(path, folder, facts, mistakes):
    rows = load(path)
    split = rows[0]["config"]["split"]
    contexts = {e["id"]: e["context"] for e in load_ragtruth(HERE / "data" / "ragtruth", split)}
    folder.mkdir(parents=True, exist_ok=True)
    if list(folder.glob("*.html")):
        raise SystemExit(f"{folder} already has rating pages. A new sample would not match finished ratings.")
    chosen = pick_facts(rows, facts)
    items = [fact_item(r, i, contexts[r["id"]]) for r, i in chosen]
    for rater in ("rater_1", "rater_2"):
        (folder / f"{rater}.html").write_text(page(f"KGVS rating, {rater}", rater, items, QUESTIONS), encoding="utf-8")
    key = {f"{r['id']}-{i}": KIND[r["triples"][i]["verdict"]] for r, i in chosen}
    (folder / "key.json").write_text(json.dumps(key, indent=1), encoding="utf-8")
    wrong = [mistake_item(r, contexts[r["id"]]) for r in pick_mistakes(rows, mistakes)]
    (folder / "mistakes.html").write_text(page("KGVS mistakes", "mistakes", wrong, REASONS), encoding="utf-8")
    print(f"{len(items)} facts for each rater and {len(wrong)} mistakes in {folder}")


def read_csv(path):
    with open(path, encoding="utf-8-sig", newline="") as f:
        return {r["id"]: r for r in csv.DictReader(f)}


def score(first, second, key_path):
    a, b = read_csv(first), read_csv(second)
    key = json.loads(Path(key_path).read_text(encoding="utf-8"))
    for q, (text, _) in QUESTIONS.items():
        ids = [i for i in key if a.get(i, {}).get(q) and b.get(i, {}).get(q)]
        if not ids:
            print(f"{text}\n  no facts rated by both\n")
            continue
        x, y = [a[i][q] for i in ids], [b[i][q] for i in ids]
        k = kappa(x, y)
        same = [i for i, u, v in zip(ids, x, y) if u == v]
        print(f"{text}\n  {len(ids)} facts rated by both, same answer {100 * len(same) / len(ids):.0f}%, "
              f"Cohen's kappa {'undefined' if k is None else f'{k:.2f}'}")
        for who, v in (("rater 1", x), ("rater 2", y)):
            print(f"  {who}: " + ", ".join(f"{o} {n}" for o, n in Counter(v).most_common()))
        if q == "type" and same:
            right = sum(a[i][q] == key[i] for i in same)
            print(f"  KGVS gave the type both raters chose: {right} of {len(same)}")
        print()


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="step", required=True)
    p = sub.add_parser("sample")
    p.add_argument("file")
    p.add_argument("--folder", type=Path, default=HERE / "rating")
    p.add_argument("--facts", type=int, default=100)
    p.add_argument("--mistakes", type=int, default=50)
    p = sub.add_parser("score")
    p.add_argument("first"), p.add_argument("second")
    p.add_argument("--key", default=str(HERE / "rating" / "key.json"))
    p = sub.add_parser("mistakes")
    p.add_argument("file")
    args = ap.parse_args()
    if args.step == "sample":
        sample(args.file, args.folder, args.facts, args.mistakes)
    elif args.step == "score":
        score(args.first, args.second, args.key)
    else:
        for reason, n in Counter(r["reason"] or "not rated" for r in read_csv(args.file).values()).most_common():
            print(f"{n:4}  {reason}")


if __name__ == "__main__":
    main()
