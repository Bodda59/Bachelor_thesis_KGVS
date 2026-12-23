"""KGVS as a small web app on this computer.

    cd Methadology/KGVS_App
    ../venv/bin/python server.py            then open http://127.0.0.1:8765
    ../venv/bin/python server.py --record   run the examples once and save their results

The app calls the pipeline of ../KGVS_Dynamic and changes nothing in it. Progress is read from the
prompts the pipeline sends. Each model uses only its first key from Methadology/.env, and every
check counts toward that key's daily limit. Texts are sent to the chosen model provider. They are
not saved here: the graph is kept in a temporary folder that is deleted when the server stops.
"""
import argparse
import json
import re
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "KGVS_Dynamic"))
import credit  # noqa: E402
import kgvs_dynamic as kgvs  # noqa: E402
from run_ragtruth import RPM, Keys, Pace, api_keys, is_daily_limit, is_rate_limit, make_llm, model_specs  # noqa: E402

EXAMPLES = HERE / "examples.json"
MAX_SOURCE, MAX_ANSWER, MAX_QUESTION = 20000, 5000, 500
STAGES = {kgvs.GRAPH_PROMPT: "graph", kgvs.ANSWER_PROMPT: "answer", kgvs.EXTRACT_PROMPT: "extract",
          kgvs.COVERAGE_PROMPT: "extract", kgvs.CANONICALIZE_PROMPT: "match", kgvs.LOGIC_PROMPT: "logic",
          kgvs.VERIFY_PROMPT: "verify", kgvs.RECHECK_PROMPT: "second", kgvs.PROOF_PROMPT: "second"}
# Fastest first, with the time a short text needs.
SPEED = {"gemini": "under 1 minute", "groq": "about 1 minute", "openrouter": "5 minutes or more"}
PREFERRED = list(SPEED)
APP_RPM = {**RPM, "groq": 6}  # texts here are short, so Groq's limit on tokens allows more requests


class BadInput(ValueError):
    """Shown to the user as it is."""


class Cancelled(Exception):
    pass


def models():
    """Model names for the page, the preferred one first. Never returns a key."""
    specs = model_specs()
    order = sorted(specs, key=lambda n: PREFERRED.index(specs[n][0]) if specs[n][0] in PREFERRED else 9)
    return [{"id": n, "name": specs[n][1].split("/")[-1], "provider": specs[n][0],
             "speed": SPEED.get(specs[n][0], "")} for n in order]


_llms, _llms_lock = {}, threading.Lock()


def get_llm(name):
    """One model connection per name, so the speed limit holds across checks."""
    with _llms_lock:
        if name not in _llms:
            provider = model_specs()[name][0]
            _llms[name] = make_llm(name, Pace(APP_RPM[provider]), keys=Keys(api_keys(provider)[:1]))
        return _llms[name]


def read_request(data):
    """Check the page's input. Returns the arguments of a check."""
    if not isinstance(data, dict):
        raise BadInput("The request could not be read.")
    text = {k: data.get(k) if isinstance(data.get(k), str) else "" for k in ("source", "answer", "question", "model")}
    source, answer, question = (text[k].strip() for k in ("source", "answer", "question"))
    if not source:
        raise BadInput("Add a source text first.")
    if not answer and not question:
        raise BadInput("Add the answer you want to check, or ask a question.")
    for name, value, limit in (("source", source, MAX_SOURCE), ("answer", answer, MAX_ANSWER),
                               ("question", question, MAX_QUESTION)):
        if len(value) > limit:
            raise BadInput(f"The {name} has {len(value):,} characters. The limit is {limit:,}.")
    if text["model"] not in model_specs():
        raise BadInput("Choose a model.")
    return {"source": source, "answer": answer or None, "question": question, "model": text["model"],
            "use_text": data.get("use_text") is not False, "use_logic": data.get("use_logic") is not False,
            "credit_rules": data.get("credit_rules") is True}


def as_context(source):
    """Structured data is passed on as data, so the pipeline converts it without a model."""
    try:
        value = json.loads(source)
    except ValueError:
        return source
    return value if isinstance(value, (dict, list)) and value else source


def pieces(evidence):
    """The model's evidence as a list of texts. It comes as text, a list or an object."""
    if isinstance(evidence, dict):
        evidence = [" ".join(map(str, evidence.values()))]
    if not isinstance(evidence, list):
        evidence = [evidence]
    out = [" ".join(map(str, e.values())) if isinstance(e, dict) else str(e) for e in evidence if e]
    return [e for e in (x.strip() for x in out) if e and e.lower() != "null"]


def places(texts, source):
    """Where the evidence stands in the source, as (start, end). Only exact words count."""
    out = []
    for text in texts:
        text = re.sub(r"^the source gives \w+ = ", "", text)  # the value check names the value
        for part in re.split(r"\.{3}|\u2026", text):
            words = re.findall(r"[^\W_]+", part)
            if len(words) < 2 and not (words and len(words[0]) > 3):
                continue
            hit = re.search(r"[\W_]+".join(map(re.escape, words)), source, re.I)
            if hit:
                out.append(list(hit.span()))
    return out


def browser_place(text, at):
    """A position as the browser counts it: an emoji takes two places there, one in Python."""
    return at + sum(ord(c) > 0xFFFF for c in text[:at])


def for_page(result, graph, source):
    """What the page shows."""
    answer = result["answer"]
    index = {(t["subject"], t["predicate"], t["object"]): i for i, t in enumerate(graph.triples)}
    facts = []
    for t in result["triples"]:
        strategy, found = graph.lookup(t)
        evidence = pieces(t["evidence"])
        by_code = t["verdict"] == "RULE_VIOLATION" or t.get("checked_by")
        facts.append({
            "claim": t["claim"].split(" | ", 2), "quote": t["quote"],
            "start": browser_place(answer, t["start"]), "end": browser_place(answer, t["end"]), "verdict": t["verdict"], "wrong": t["verdict"] in kgvs.HALLUCINATED,
            "reason": t["explanation"], "evidence": evidence, "places": [[browser_place(source, x) for x in p] for p in places(evidence, source)],
            "graph": [index[g["subject"], g["predicate"], g["object"]] for g in found]
            if strategy == "subject+predicate" else [],
            "first": t.get("first_verdict"), "by": ("domain rule" if t["verdict"] == "RULE_VIOLATION" else t["checked_by"])
            if by_code else None})
    return {"answer": result["answer"], "hallucinated": result["hallucinated"], "facts": facts,
            "conflicts": [{"facts": c["triples"], "reason": c["explanation"]} for c in result["logical_inconsistencies"]],
            "skipped": len(result["skipped"]), "graph": graph.triples}


def check(args, llm, report, cache):
    """Run the pipeline and tell report(event) which stage is working."""
    count, stages = 0, []

    def watched(system, user):
        nonlocal count
        count += 1
        if STAGES.get(system) not in stages:
            stages.append(STAGES.get(system))
        report({"stage": STAGES.get(system, "verify"), "requests": count})
        return llm(system, user)

    context = as_context(args["source"])
    # The graph is built first, so the page can show it before the answer is checked.
    report({"stage": "graph", "requests": 0})
    graph = kgvs.build_graph(context, watched, cache, args["model"])
    report({"graph": graph.triples})
    answer = args["answer"]
    if answer is None:
        report({"stage": "answer", "requests": count})
        answer = watched(kgvs.ANSWER_PROMPT, f"Context:\n{kgvs.as_text(context)}\n\nQuestion: {args['question']}").strip()
        if not answer:
            raise BadInput("The model gave no answer. Try another question.")
        report({"answer": answer})
    report({"stage": "extract", "requests": count})
    result = kgvs.run(context, watched, answer=answer, rules=[credit.broken_rule] if args["credit_rules"] else (),
                      use_text=args["use_text"], use_logic=args["use_logic"], cache_dir=cache, cache_tag=args["model"])
    return {**for_page(result, graph, args["source"]), "requests": count, "stages": stages, "model": model_specs()[args["model"]][1]}


def explain(error):
    """An error in words for the page. Provider messages can hold account details, so they stay here."""
    if isinstance(error, BadInput):
        return str(error)
    if is_daily_limit(error):
        return "This model has no free requests left today. Choose another model or try again tomorrow."
    if is_rate_limit(error):
        return "The model is getting too many requests right now. Wait a minute or choose another model."
    if isinstance(error, ValueError):
        return "The model's reply could not be read. Try again or choose another model."
    return "The model could not be reached. Check your connection or choose another model."


class App(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, port, llm_for=get_llm):
        super().__init__(("127.0.0.1", port), Handler)
        self.llm_for, self.busy = llm_for, threading.Lock()
        self.folder = tempfile.TemporaryDirectory(prefix="kgvs_app_")

    def server_close(self):
        super().server_close()
        self.folder.cleanup()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def allowed(self):
        """Only this computer's own page may use the app, not another website open in the browser."""
        port = self.server.server_address[1]
        hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
        origin = self.headers.get("Origin")
        return self.headers.get("Host") in hosts and (origin is None or origin in {f"http://{h}" for h in hosts})

    def reply(self, code, body, kind="application/json"):
        body = body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", f"{kind}; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'self'; style-src 'unsafe-inline'; "
                         "script-src 'unsafe-inline'; frame-ancestors 'self'")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if not self.allowed():
            return self.reply(403, {"error": "Not allowed."})
        if self.path == "/":
            return self.reply(200, (HERE / "index.html").read_bytes(), "text/html")
        if self.path == "/api/start":
            saved = json.loads(EXAMPLES.read_text(encoding="utf-8")) if EXAMPLES.exists() else []
            return self.reply(200, {"models": models(), "examples": saved,
                                    "limits": {"source": MAX_SOURCE, "answer": MAX_ANSWER, "question": MAX_QUESTION}})
        self.reply(404, {"error": "Not found."})

    def do_POST(self):
        if not self.allowed() or self.headers.get_content_type() != "application/json":
            return self.reply(403, {"error": "Not allowed."})
        size = int(self.headers.get("Content-Length") or 0)
        if self.path != "/api/check" or size > 200000:
            return self.reply(404 if size <= 200000 else 413, {"error": "The text is too long." if size > 200000 else "Not found."})
        try:
            args = read_request(json.loads(self.rfile.read(size)))
        except BadInput as e:
            return self.reply(400, {"error": str(e)})
        except ValueError:
            return self.reply(400, {"error": "The request could not be read."})
        if not self.server.busy.acquire(blocking=False):
            return self.reply(409, {"error": "Another check is still running. Wait until it is finished."})
        try:
            self.stream(args)
        finally:
            self.server.busy.release()

    def stream(self, args):
        """One JSON object per line: stages while it works, then the result or an error."""
        self.send_response(200)
        self.send_header("Content-Type", "application/x-ndjson; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()

        def report(event):
            try:
                self.wfile.write(json.dumps(event, ensure_ascii=False).encode() + b"\n")
                self.wfile.flush()
            except OSError as e:  # the page was closed or the check was stopped
                raise Cancelled from e
        try:
            report({"result": check(args, self.server.llm_for(args["model"]), report, self.server.folder.name)})
        except Cancelled:
            pass
        except Exception as e:
            print(f"Check failed: {type(e).__name__}", flush=True)
            try:
                report({"error": explain(e)})
            except Cancelled:
                pass


def record(name, only=None):
    """Run the examples with a real model and save what it said."""
    saved = json.loads(EXAMPLES.read_text(encoding="utf-8"))
    with tempfile.TemporaryDirectory() as cache:
        for e in saved:
            if only and e["title"] != only:
                continue
            print(e["title"], flush=True)
            args = read_request({**e, "model": name})
            e["result"] = check(args, get_llm(name), lambda x: print("  ", x.get("stage", ""), flush=True) if "stage" in x else None, cache)
            saved_now = json.loads(EXAMPLES.read_text(encoding="utf-8"))
            next(x for x in saved_now if x["title"] == e["title"])["result"] = e["result"]
            EXAMPLES.write_text(json.dumps(saved_now, ensure_ascii=False, indent=1), encoding="utf-8")
            print("  ", [(f["quote"], f["verdict"]) for f in e["result"]["facts"]], flush=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--record", action="store_true", help="save real results for the examples")
    ap.add_argument("--model", help="for --record (default: the first on the page)")
    ap.add_argument("--only", help="for --record: only the example with this title")
    args = ap.parse_args()
    if args.record:
        return record(args.model or models()[0]["id"], args.only)
    app = App(args.port)
    print(f"KGVS is ready: http://127.0.0.1:{args.port}  (stop with Ctrl+C)", flush=True)
    try:
        app.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")
    finally:
        app.server_close()


if __name__ == "__main__":
    main()
