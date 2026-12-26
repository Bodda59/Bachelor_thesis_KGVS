"""Offline tests with a scripted model. They check the plumbing, not model quality."""
import json
import tempfile
import time
import unittest
from pathlib import Path

import baselines as b
import kgvs_dynamic as k
from run_ragtruth import Pace, is_rate_limit, load_ragtruth
import ablations
import credit
import daily
import qags
import rating
import run_ragtruth
import trained_detector
from score import (balanced_accuracy, best_threshold, false_alarm_rate, holm, interval, kappa, p_value, prf,
                   response_counts, span_counts)


class FakeLLM:
    """Reads "X has P O." sentences and verifies by exact comparison."""

    def __init__(self):
        self.calls = []

    @staticmethod
    def facts(text):
        for line in text.replace(". ", ".\n").splitlines():
            head, sep, rest = line.partition(" has ")
            if sep:
                pred, _, obj = rest.rstrip(".").partition(" ")
                yield head, pred.upper(), obj

    def __call__(self, system, user):
        self.calls.append(system)
        if system == k.GRAPH_PROMPT:
            return json.dumps([dict(zip(("subject", "predicate", "object"), f)) for f in self.facts(user)])
        if system == k.EXTRACT_PROMPT:
            out = []
            for s, p, o in self.facts(user):
                sid, _, s = s.partition("] ")
                out.append({"subject": s, "predicate": p, "object": o, "sentence_id": int(sid[1:]), "quote": o})
            return "```json\n" + json.dumps(out) + "\n```"
        if system == k.CANONICALIZE_PROMPT:
            return json.dumps([{**t, "confidence": "HIGH"} for t in reversed(json.loads(user)["triples"])])
        if system == k.LOGIC_PROMPT:
            return json.dumps([{"group": g["group"], "explanation": "x", "conflict": True} for g in json.loads(user)])
        if system == k.COVERAGE_PROMPT:
            return "[]"
        if system == k.PROOF_PROMPT:
            return "[]"
        if system in (k.VERIFY_PROMPT, k.RECHECK_PROMPT):
            out = []
            for item in json.loads(user)["items"]:
                t = dict(zip(("subject", "predicate", "object"), item["claim"].split(" | ")))
                ev = [e if isinstance(e, dict) else dict(zip(("subject", "predicate", "object"), e.split(" | ")))
                      for e in item["graph_evidence"]]
                same = [e for e in ev if (e["subject"], e["predicate"]) == (t["subject"], t["predicate"])]
                v = ("CORRECT" if any(e["object"] == t["object"] for e in same)
                     else "CONTRADICTED" if same else "FABRICATED_FACT")
                out.append({"id": item["id"], "verdict": v,
                            "evidence": " ".join(t.values()) if v == "CORRECT" else None})
            return json.dumps(out)
        raise AssertionError(system)


class Tests(unittest.TestCase):
    def verdicts(self, *a, **kw):
        return [t["verdict"] for t in k.run(*a, **kw)["triples"]]

    def test_each_example_uses_its_own_context(self):
        llm, answer = FakeLLM(), "Paris has population 2 million."
        self.assertEqual(self.verdicts("Paris has population 2 million.", llm, answer), ["CORRECT"])
        self.assertEqual(self.verdicts("Paris has population 9 million.", llm, answer), ["CONTRADICTED"])
        self.assertEqual(self.verdicts("Rome has population 3 million.", llm, answer), ["FABRICATED_FACT"])

    def test_spans_point_at_the_wrong_words(self):
        answer = "Paris has river Seine. Paris has mayor Bob."
        r = k.run("Paris has river Seine. Paris has mayor Ann.", FakeLLM(), answer)
        self.assertEqual([answer[a:b] for a, b in r["spans"]], ["Bob"])

    def test_self_contradiction(self):
        r = k.run("Paris has size 5.", FakeLLM(), "Paris has size 5. Paris has size 6.")
        self.assertEqual(r["logical_inconsistencies"][0]["triples"], [0, 1])

    def test_graph_cached_and_shared_between_answers(self):
        llm = FakeLLM()
        with tempfile.TemporaryDirectory() as d:
            for answer in ("Paris has size 5.", "Paris has size 6."):
                k.run("Paris has size 5.", llm, answer, cache_dir=d)
        self.assertEqual(llm.calls.count(k.GRAPH_PROMPT), 1)

    def test_structured_context_needs_no_model(self):
        llm = FakeLLM()
        g = k.build_graph({"name": "Cafe", "hours": {"Monday": "8-5"}, "attributes": {"WiFi": None}}, llm)
        self.assertEqual(llm.calls, [])
        self.assertEqual(g.lookup({"subject": "cafe", "predicate": "hours monday", "object": ""})[1][0]["object"], "8-5")

    def test_source_passages_reach_the_verifier_unless_graph_only(self):
        for use_text in (True, False):
            seen, fake = [], FakeLLM()
            llm = lambda s, u: (seen.append(json.loads(u)) if s == k.VERIFY_PROMPT else None) or fake(s, u)
            k.run("Paris has size 5.", llm, "Paris has size 5.", use_text=use_text)
            self.assertEqual(seen[0].get("text_evidence"), ["Paris has size 5."] if use_text else None)

    def canonicalized_as(self, predicate, context):
        seen, fake = [], FakeLLM()

        def llm(system, user):
            if system == k.CANONICALIZE_PROMPT:
                return json.dumps([{"id": 0, "subject": "Paris", "predicate": predicate, "confidence": "HIGH"}])
            if system == k.VERIFY_PROMPT:
                seen.append(json.loads(user)["items"][0]["claim"])
            return fake(system, user)
        return k.run(context, llm, "Paris has size 5.")["triples"][0]["predicate"], seen

    def test_verifier_judges_the_claim_as_written_not_the_matched_name(self):
        self.assertEqual(self.canonicalized_as("MAYOR", "Paris has size 5. Paris has mayor Ann."),
                         ("MAYOR", ["Paris | SIZE | 5"]))

    def test_a_match_must_exist_in_the_graph(self):
        self.assertEqual(self.canonicalized_as("LOW", "Paris has size 5."), ("SIZE", ["Paris | SIZE | 5"]))

    def test_uncovered_details_are_asked_for_again(self):
        answer = "The film turned 40 yesterday. It is good."
        fake = FakeLLM()

        def llm(system, user):
            fact = {"subject": "The film", "predicate": "TURNED", "object": "40", "sentence_id": 0, "quote": "turned 40"}
            if system == k.EXTRACT_PROMPT:
                return json.dumps([fact])
            if system == k.COVERAGE_PROMPT:
                gaps = json.loads(user)
                self.assertEqual([(g["sentence_id"], g["missing"]) for g in gaps], [(0, ["yesterday"])])
                return json.dumps([fact, {**fact, "object": "40 yesterday", "quote": "yesterday"}])
            return fake(system, user)
        self.assertEqual([t["object"] for t in k.extract(answer, llm)], ["40", "40 yesterday"])

    def test_second_look_can_clear_a_flagged_fact(self):
        fake = FakeLLM()

        def llm(system, user):
            if system == k.RECHECK_PROMPT:
                self.assertEqual(json.loads(user)["items"][0]["sentence"], "Paris has size 6.")
                return json.dumps([{"id": 0, "verdict": "CORRECT"}])
            return fake(system, user)
        out = k.run("Paris has size 5.", llm, "Paris has size 6.", use_logic=False)
        # the number still differs, so the exact value check has the last word
        t = out["triples"][0]
        self.assertEqual((t["first_verdict"], t["model_verdict"], t["verdict"]),
                         ("CONTRADICTED", "CORRECT", "CONTRADICTED"))

    def test_fragments_are_not_facts(self):
        self.assertTrue(k.only_time("Today"))
        self.assertFalse(k.only_time("40 yesterday"))

    def test_several_absent_things_are_no_conflict(self):
        def group(*objects, predicate="IS_NOT_CLASSIFIED_AS"):
            return [{"subject": "Ambiance", "predicate": predicate, "object": o} for o in objects]

        def reply(conflict):
            return lambda s, u: json.dumps([{"group": 0, "explanation": "x", "conflict": conflict}])
        self.assertEqual(k.logic_check(group("trendy", "casual"), reply(True)), [])
        self.assertEqual(len(k.logic_check(group("casual", "not casual", predicate="IS"), reply(True))), 1)
        self.assertEqual(k.logic_check(group("casual", "loud", predicate="IS"), reply(False)), [])

    def test_evidence_must_exist_in_the_source(self):
        source = k.Source(k.ContextGraph([{"subject": "Paris", "predicate": "HAS_SIZE", "object": "5"}]),
                          ["The film premiered 40 years ago Thursday, making $5 million."], True)
        self.assertTrue(source.holds("premiered 40 years ago Thursday"))
        self.assertTrue(source.holds("Paris | HAS_SIZE | 5"))
        self.assertTrue(source.holds("The film ... making $5 million"))
        self.assertFalse(source.holds("the film turned 40 yesterday"))
        self.assertFalse(source.holds(None))
        self.assertEqual(source.unknown_details({"claim": "Film | TURNED | 40 yesterday"}), ["yesterday"])
        self.assertEqual(source.unknown_details({"claim": "Film | MADE | $5m"}), [])
        self.assertEqual(source.unknown_details({"claim": "Shop | OPEN | 4:30 PM to 9 PM"}), [])

    def accept_with(self, evidence, answer="Paris has size 5."):
        fake = FakeLLM()

        def llm(system, user):
            if system in (k.VERIFY_PROMPT, k.RECHECK_PROMPT):
                return json.dumps([{"id": 0, "evidence": evidence, "verdict": "CORRECT"}])
            return fake(system, user)
        return k.run("Paris has river Seine.", llm, answer)["triples"][0]

    def test_evidence_copied_from_the_answer_is_rejected(self):
        t = self.accept_with("Paris has size 5")
        self.assertEqual((t["verdict"], t["checked_by"]), ("FABRICATED_FACT", "evidence check"))

    def test_paraphrased_evidence_is_kept_but_marked(self):
        t = self.accept_with("the source describes a river", "Paris has river water.")
        self.assertEqual((t["verdict"], t["evidence_found"]), ("CORRECT", False))

    def test_real_evidence_passes(self):
        t = self.accept_with("Paris has river Seine", "Paris has river Seine.")
        self.assertEqual((t["verdict"], t["evidence_found"], "checked_by" in t), ("CORRECT", True, False))

    def judged(self, quote, answer="Paris has size 5. Paris has river Rhine.", verdict="FABRICATED_FACT"):
        """KGVS accepts everything; then the judge points at `quote` and KGVS checks again."""
        context, seen, fake = "Paris has size 5. Paris has river Seine.", [], FakeLLM()

        def llm(system, user):
            if system == k.VERIFY_PROMPT:
                return json.dumps([{"id": i["id"], "evidence": "Paris has river Seine", "verdict": "CORRECT"}
                                   for i in json.loads(user)["items"]])
            if system.startswith(k.RECHECK_PROMPT):
                items = json.loads(user)["items"]
                seen.extend(i for i in items if i.get("suspicion"))
                v = verdict if system.endswith(k.SUSPICION_NOTE) else "CORRECT"
                return json.dumps([{"id": i["id"], "evidence": "Paris has river Seine", "verdict": v} for i in items])
            return fake(system, user)
        base = k.run(context, llm, answer)
        self.assertFalse(base["hallucinated"])
        return base, k.add_judge(base, [{"quote": quote, "explanation": "wrong"}], context, llm), seen

    def test_judge_points_kgvs_decides(self):
        base, out, seen = self.judged("river Rhine")
        self.assertEqual([i["claim"] for i in seen], ["Paris | RIVER | Rhine"])
        self.assertEqual((out["hallucinated_kgvs_alone"], out["hallucinated"]), (False, True))
        self.assertEqual(out["triples"], base["triples"])

    def test_unconfirmed_suspicion_has_no_effect(self):
        _, out, seen = self.judged("river Rhine", verdict="CORRECT")
        self.assertEqual((len(seen), out["hallucinated"], out["spans"]), (1, False, []))

    def test_judge_quotes_are_located(self):
        text = "It has no WiFi, music or parking. It is small."
        self.assertEqual(text[slice(*k.locate("no WiFi", text))], "no WiFi")
        self.assertEqual(text[slice(*k.locate("no ... parking", text))], "parking")
        self.assertEqual(text[slice(*k.locate("the place is small", text))], "It is small.")
        self.assertIsNone(k.locate("xyz", text))

    def test_logic_check_reads_the_claim_not_the_matched_name(self):
        rows = [{"subject": "Ambiance", "predicate": "IS_CHARACTERIZED_AS", "object": o,
                 "claim": f"Ambiance | IS_NOT | {o}"} for o in ("trendy", "casual")]
        self.assertEqual(k.logic_check(rows, lambda s, u: self.fail("nothing to ask")), [])

    def test_remarks_about_the_text_are_skipped(self):
        def skipped(s, p, o):
            return k.about_text({"subject": s, "predicate": p, "object": o})
        for t in (("CNN", "PUBLISHED", "article delving into history"), ("article", "DELVE_INTO", "history"),
                  ("The publication", "DISCUSSES", "significance"), ("user", "FOLLOW", "steps 4 and 5"),
                  ("provided passages", "DO_NOT_CONTAIN", "pricing")):
            self.assertTrue(skipped(*t), t)
        for t in (("The article", "STATES", "the film cost $5m"), ("Lincoln", "WROTE", "a letter"),
                  ("Shop", "PROVIDES", "WiFi"), ("NOAA", "PUBLISHED", "Winter Outlook"), ("user", "TAKES", "two steps")):
            self.assertFalse(skipped(*t), t)

    def test_general_remarks_pass_but_specific_claims_do_not(self):
        def verdict(kind, answer, verdict="FABRICATED_FACT"):
            fake = FakeLLM()

            def llm(system, user):
                if system == k.RECHECK_PROMPT:
                    return json.dumps([{"id": 0, "evidence": None, "kind": kind, "verdict": verdict}])
                return fake(system, user)
            return k.run("Paris has river Seine.", llm, answer)["triples"][0]["verdict"]
        self.assertEqual(verdict("general", "Paris has lasting charm."), "CORRECT")
        self.assertEqual(verdict("specific", "Paris has lasting charm."), "FABRICATED_FACT")
        self.assertEqual(verdict("general", "Paris has size 7."), "FABRICATED_FACT")
        self.assertEqual(verdict("general", "Paris has lasting charm.", "CONTRADICTED"), "CONTRADICTED")

    def test_specific_claim_without_evidence_is_rejected(self):
        def result(kind, evidence=None):
            fake = FakeLLM()

            def llm(system, user):
                if system in (k.VERIFY_PROMPT, k.RECHECK_PROMPT):
                    return json.dumps([{"id": 0, "evidence": evidence, "kind": kind, "verdict": "CORRECT"}])
                return fake(system, user)
            return k.run("Paris has river Seine.", llm, "Paris has lasting charm.")["triples"][0]
        t = result("specific")
        self.assertEqual((t["verdict"], t["model_verdict"], t["checked_by"]),
                         ("FABRICATED_FACT", "CORRECT", "evidence check"))
        self.assertEqual(result(None)["verdict"], "FABRICATED_FACT")
        self.assertEqual(result("general")["verdict"], "CORRECT")
        self.assertEqual(result("specific", "Paris has river Seine")["verdict"], "CORRECT")

    def test_list_numbers_are_not_facts(self):
        def fact(s, o):
            return {"subject": s, "predicate": "IS", "object": o, "sentence_id": 0, "quote": o}
        kept = k.read_facts([fact("5", "5"), fact("Rate", "5")], "5. The rate is 5.", [(0, 17)])
        self.assertEqual([t["subject"] for t in kept], ["Rate"])

    def test_real_evidence_is_searched_before_rejecting(self):
        answer = "Paris has river Seine water."

        def result(proof, context="Paris has river Seine. Rome has hills."):
            fake, seen = FakeLLM(), []

            def llm(system, user):
                if system in (k.VERIFY_PROMPT, k.RECHECK_PROMPT):
                    return json.dumps([{"id": 0, "evidence": answer, "kind": "specific", "verdict": "CORRECT"}])
                if system == k.PROOF_PROMPT:
                    seen.append(json.loads(user)[0])
                    return json.dumps([{"id": 0, "explanation": "x", "proof": proof}])
                return fake(system, user)
            return k.run(context, llm, answer)["triples"][0], seen
        t, seen = result([0])
        self.assertEqual(seen[0]["sentences"][0], "[0] Paris has river Seine.")
        self.assertNotIn("quote", seen[0])
        self.assertEqual((t["verdict"], t["evidence"], t["evidence_found"]),
                         ("CORRECT", ["Paris has river Seine."], True))
        for nothing in ([], [99], "0", None):
            self.assertEqual(result(nothing)[0]["verdict"], "FABRICATED_FACT")

    def test_changed_code_is_noticed_after_the_freeze(self):
        import run_ragtruth as r
        from unittest import mock
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "frozen.json"
            with mock.patch.object(r, "FROZEN", path):
                self.assertTrue(r.changed_since_freeze())
                path.write_text(json.dumps({"files": {"kgvs_dynamic.py": r.fingerprint("kgvs_dynamic.py")}}))
                self.assertEqual(r.changed_since_freeze(), [])
                path.write_text(json.dumps({"files": {"kgvs_dynamic.py": "other"}}))
                self.assertEqual(r.changed_since_freeze(), ["kgvs_dynamic.py"])

    def test_value_conflict(self):
        def check(predicate, value, claim, quote="", obj=None, **kw):
            r = {"predicate": predicate, "claim": claim, "quote": quote, "object": obj or claim.split(" | ")[2],
                 "strategy": "subject+predicate", "confidence": "HIGH", **kw}
            return bool(k.value_conflict(r, [{"object": value}]))
        self.assertTrue(check("WIFI", "no", "X | HAS | WiFi", "offers WiFi"))
        self.assertFalse(check("WIFI", "no", "X | HAS_NO | WiFi", "no WiFi"))
        self.assertFalse(check("WIFI", "no", "X | HAS | good food", "good food"))
        self.assertFalse(check("OUTDOORSEATING", "True", "X | HAS | indoor and outdoor seating"))
        self.assertTrue(check("WIFI", "not specified", "X | HAS | WiFi"))
        self.assertTrue(check("WIFI", "not specified", "X | DOES_NOT_OFFER | WiFi"))
        self.assertFalse(check("WIFI", "not specified", "X | WIFI | not specified"))
        self.assertTrue(check("BUSINESS_STARS", "3.5", "X | RATED | 4 stars"))
        self.assertFalse(check("BUSINESS_STARS", "3.5", "X | RATED | 3.5 stars"))
        self.assertFalse(check("BUSINESS_STARS", "3.5", "X | RATED | 3.5 out of 5 stars"))
        self.assertFalse(check("REVIEW_STARS", "5.0", "X | BASED_ON | 3 reviews"))
        hours = ("HOURS_MONDAY", "11:0-21:0")
        self.assertFalse(check(*hours, "X | HOURS_MONDAY | 11 AM to 9 PM"))
        self.assertFalse(check(*hours, "X | HOURS_MONDAY | 11:00 - 9:00"))
        self.assertTrue(check(*hours, "X | HOURS_MONDAY | 11 AM to 10 PM"))

    def test_next_key_only_after_a_daily_limit(self):
        import run_ragtruth as r
        from types import SimpleNamespace
        from unittest import mock
        errors, used = {"a": "429 RequestsPerDay", "b": None, "c": None}, []

        def model(provider, name, temperature=0, key=None):
            def invoke(_):
                used.append(key)
                if errors[key]:
                    raise RuntimeError(errors[key])
                return SimpleNamespace(content="ok")
            return SimpleNamespace(invoke=invoke)
        with mock.patch.object(r, "make_model", model), \
                mock.patch.object(r, "model_specs", lambda: {"gemini": ("gemini", "m")}), \
                mock.patch("builtins.print"):
            llm = r.make_llm("gemini", r.Pace(1e9), keys=r.Keys(["a", "b", "c"]))
            self.assertEqual([llm("", ""), llm("", "")], ["ok", "ok"])
            self.assertEqual(used, ["a", "b", "b"])
            errors["b"] = "429 RequestsPerMinute"
            self.assertRaises(RuntimeError, llm, "", "")
            self.assertEqual(used[-1], "b")
            errors["b"] = errors["c"] = "429 RequestsPerDay"
            self.assertRaises(RuntimeError, llm, "", "")
            self.assertEqual(used[-1], "c")

    def test_missing_verdict_is_unverifiable_not_correct(self):
        fake = FakeLLM()
        llm = lambda s, u: "[]" if s == k.VERIFY_PROMPT else fake(s, u)
        self.assertEqual(self.verdicts("Paris has size 5.", llm, "Paris has size 5."), ["UNVERIFIABLE"])

    def test_bad_json_is_raised(self):
        with self.assertRaises(ValueError):
            k.run("Paris has size 5.", lambda s, u: "sorry", "Paris has size 5.")

    def test_more_than_one_batch_and_rules(self):
        text = " ".join(f"E{i} has size {i}." for i in range(23))
        rule = lambda t: "too big" if int(t["object"]) > 21 else None
        self.assertEqual(self.verdicts(text, FakeLLM(), text, rules=[rule]), ["CORRECT"] * 22 + ["RULE_VIOLATION"])

    def test_chunks_lose_nothing(self):
        text = "\n".join(f"Sentence number {i} is here." for i in range(500))
        parts = k.chunks(text, 300)
        self.assertGreater(len(parts), 10)
        self.assertEqual("".join("".join(parts).split()), "".join(text.split()))

    def test_ragtruth_loader(self):
        src = [{"source_id": "1", "task_type": "QA", "source_info": {"question": "q", "passages": "p"}},
               {"source_id": "2", "task_type": "Summary", "source_info": "article"},
               {"source_id": "3", "task_type": "Summary", "source_info": "other"}]
        res = [{"id": str(i), "source_id": s, "model": "m", "labels": [], "split": sp, "quality": q, "response": "r"}
               for i, (s, sp, q) in enumerate([("1", "test", "good"), ("2", "test", "good"), ("2", "test", "truncated"),
                                               ("3", "test", "good"), ("2", "train", "good")])]
        with tempfile.TemporaryDirectory() as d:
            for name, rows in (("source_info", src), ("response", res)):
                Path(d, name + ".jsonl").write_text("\n".join(map(json.dumps, rows)))
            got = list(load_ragtruth(d))
            one = {e["source_id"] for e in load_ragtruth(d, limit=1)}
        self.assertEqual([(e["id"], e["context"], e["question"]) for e in got],
                         [("0", "p", "q"), ("1", "article", ""), ("2", "article", ""), ("3", "other", "")])
        self.assertEqual(len(one), 2)  # one source per task
        self.assertIn("1", one)

    def test_score(self):
        gold = [{"start": 0, "end": 4}]
        rows = [{"task": "QA", "gold": gold, "hallucinated": True, "spans": [[2, 6]]},
                {"task": "QA", "gold": gold, "hallucinated": False, "spans": []},
                {"task": "QA", "gold": [], "hallucinated": True, "spans": [[0, 2]]},
                {"task": "QA", "gold": [], "hallucinated": False, "spans": []}]
        self.assertEqual(response_counts(rows), (1, 1, 1))
        self.assertEqual(span_counts(rows), (2, 4, 6))
        self.assertEqual(prf(1, 1, 1), (0.5, 0.5, 0.5))
        self.assertEqual(prf(0, 0, 0), (0, 0, 0))

    EX = {"context": "Paris has size 5.", "question": "", "prompt": "Describe Paris.",
          "answer": "Paris has size 5. Paris has size 6."}

    def test_claims_skip_what_states_nothing(self):
        text = "Sure! Here is the list:\n1. Mix the eggs.\n2. Bake it.\nUnable to answer based on given passages."
        self.assertEqual([text[x:y] for x, y in b.claims(text)],
                         ["Here is the list:", "1. Mix the eggs.", "2. Bake it."])
        self.assertEqual(b.claims("Unable to answer based on given passages."), [])

    def test_judge(self):
        r = b.judge(self.EX, lambda s, u: '[{"quote": "size 6"}]')
        self.assertEqual((r["hallucinated"], r["spans"]), (True, [(28, 34)]))
        self.assertFalse(b.judge(self.EX, lambda s, u: "[]")["hallucinated"])
        r = b.judge(self.EX, lambda s, u: '[{"quote": "not in the answer"}]')
        self.assertEqual((r["hallucinated"], r["spans"]), (True, []))

    def test_selfcheck_never_sees_the_source(self):
        seen = []

        def llm(system, user):
            seen.append(user)
            return '[{"id": 1, "supported": [false, false, true]}, {"id": 0, "supported": [true, true, true]}]'
        r = b.selfcheck(self.EX, llm, ["a", "b", "c"])
        self.assertEqual(r["spans"], [(18, 35)])
        self.assertNotIn("context", seen[0])
        with self.assertRaises(ValueError):
            b.selfcheck(self.EX, lambda s, u: '[{"id": 0, "supported": [true]}]', ["a", "b", "c"])

    def test_samples_are_shared(self):
        calls = []
        sampler = lambda s, u: calls.append(u) or f"sample {len(calls)}"
        with tempfile.TemporaryDirectory() as d:
            first, second = (b.sample_answers(self.EX, sampler, d) for _ in range(2))
        self.assertEqual((first, len(calls)), (second, 3))

    def test_nli(self):
        r = b.nli(self.EX, lambda pairs: [0.9 if h in p else 0.1 for p, h in pairs])
        self.assertEqual(r["spans"], [(18, 35)])

    def test_threshold_and_statistics(self):
        rows = [{"gold": [1], "units": [[0, 1, 0.4]]}, {"gold": [], "units": [[0, 1, 0.2]]}]
        self.assertAlmostEqual(best_threshold(rows), 0.3)
        good, bad = [(1, 0, 0)] * 12, [(0, 1, 1)] * 12
        self.assertEqual(interval(good), (1, 1))
        self.assertLess(p_value(good, bad), 0.01)
        self.assertEqual(p_value(good, good), 1)

    def test_pace_spaces_out_requests(self):
        pace, start = Pace(1200), time.monotonic()  # one every 0.05 s
        for _ in range(4):
            pace.wait()
        self.assertGreaterEqual(time.monotonic() - start, 0.14)

    def test_rate_limit_is_recognised(self):
        self.assertTrue(is_rate_limit(RuntimeError("Error code: 429")))
        self.assertFalse(is_rate_limit(ValueError("no JSON array")))


class ScoreExtras(unittest.TestCase):
    def test_rates_and_corrections(self):
        rows = [{"gold": [1], "hallucinated": True}, {"gold": [1], "hallucinated": False},
                {"gold": [], "hallucinated": True}, {"gold": [], "hallucinated": False}]
        self.assertEqual(false_alarm_rate(rows), 0.5)
        self.assertEqual(balanced_accuracy([{**r, "hallucinated": True} for r in rows]), 0.5)
        self.assertEqual(holm({"a": 0.01, "b": 0.04, "c": 0.03}), {"a": 0.03, "c": 0.06, "b": 0.06})
        self.assertAlmostEqual(kappa(["y", "y", "n", "n"], ["y", "n", "n", "n"]), 0.5)
        self.assertEqual(kappa(["y", "n"], ["y", "n"]), 1)
        self.assertIsNone(kappa(["y"], ["y"]))


class Ablations(unittest.TestCase):
    ROW = {"hallucinated": True, "spans": [], "logical_inconsistencies": [], "triples": [
        {"start": 0, "end": 4, "verdict": "CONTRADICTED", "model_verdict": "CORRECT", "first_verdict": "CORRECT",
         "checked_by": "value check", "evidence_found": True}]}

    def test_a_removed_check_gives_back_the_model_verdict(self):
        got = {n: ablations.without(self.ROW, *v)["hallucinated"] for n, v in ablations.VARIANTS.items()}
        self.assertEqual(got, {"no logic check": True, "no value check": False, "no evidence check": True,
                               "no code checks": False, "first check only": False})

    def test_logic_only_flag(self):
        row = {**self.ROW, "triples": [], "logical_inconsistencies": [{"a": 1}]}
        self.assertFalse(ablations.without(row, *ablations.VARIANTS["no logic check"])["hallucinated"])
        self.assertTrue(ablations.without(row, *ablations.VARIANTS["no value check"])["hallucinated"])


class CreditRules(unittest.TestCase):
    T = credit.read_table()

    def test_table(self):
        self.assertEqual(sorted(self.T), list(range(300, 851, 5)))
        self.assertTrue(all(len(row) == 10 for row in self.T.values()))
        self.assertEqual((self.T[395]["approval odds"], self.T[395]["down payment"]), ("13", "22.1"))

    def rule(self, s, p, o, claim=None):
        return credit.broken_rule({"subject": s, "predicate": p, "object": o, "quote": "", "claim": claim or f"{s} | {p} | {o}"})

    def test_rules(self):
        self.assertTrue(self.rule("credit score 900", "INTEREST_RATE", "4%"))
        self.assertTrue(self.rule("credit score 318", "APPROVAL_ODDS", "150%"))
        self.assertTrue(self.rule("credit score 303", "LOAN_TERM", "120 months"))
        self.assertTrue(self.rule("credit score 619", "RISK_TIER", "near prime"))
        self.assertIsNone(self.rule("credit score 900", "INTEREST_RATE", "not available"))
        self.assertIsNone(self.rule("credit score 633", "INTEREST_RATE", "12%"))  # wrong, but no rule knows it
        self.assertIsNone(self.rule("credit score 658", "LOAN_TERM", "36 to 48 months"))

    def test_rules_never_reject_a_right_answer(self):
        for s, row in self.T.items():
            for a, v in row.items():
                self.assertIsNone(self.rule(f"credit score {s}", a.replace(" ", "_").upper(), credit.show(a, v)), (s, a, v))


class Rating(unittest.TestCase):
    def test_sample_is_balanced_and_one_per_answer(self):
        t = lambda v: {"verdict": v}
        rows = [{"id": str(i), "triples": [t("CORRECT"), t("CONTRADICTED"), t("RULE_VIOLATION")]} for i in range(30)]
        picked = rating.pick_facts(rows, 20)
        self.assertEqual(len({r["id"] for r, _ in picked}), 20)
        self.assertEqual(sum(r["triples"][i]["verdict"] == "CORRECT" for r, i in picked), 10)

    def test_page_cannot_be_broken_by_text(self):
        self.assertNotIn("</script><b>", rating.page("t", "n", [{"id": "1", "html": "</script><b>"}], rating.QUESTIONS))
        self.assertEqual(rating.marked("a<b c", [(0, 3), (1, 3)]), "<mark>a&lt;b</mark> c")


class TrainedDetector(unittest.TestCase):
    def test_marked_words_are_joined(self):
        self.assertEqual(trained_detector.join([(0, 3), (4, 7), (10, 12), (12, 12)], "The cat sat on it"), [(0, 7), (10, 12)])


class Daily(unittest.TestCase):
    def test_parts_write_different_files(self):
        files = [p["file"] for p in daily.PARTS]
        self.assertEqual(len(files), len(set(files)))


class Qags(unittest.TestCase):
    ARTICLE = "Ann has age 30. Bob has job cook."

    def folder(self, tmp):
        def row(*sentences):
            return {"article": self.ARTICLE, "summary_sentences": [
                {"sentence": s, "responses": [{"worker_id": i, "response": v} for i, v in enumerate(votes)]}
                for s, votes in sentences]}
        rows = [row(("Ann has age 30.", ("yes", "yes", "no")), ("Bob has job pilot.", ("no", "no", "yes"))),
                row(("Bob has job cook.", ("yes", "yes", "yes")))]
        for file, _ in qags.FILES.values():
            (Path(tmp) / file).write_text("\n".join(map(json.dumps, rows)), encoding="utf-8")

    def test_majority_labels_and_places(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.folder(tmp)
            got = list(qags.load_qags(tmp))
        self.assertEqual([e["id"] for e in got], ["QAGS-C-0", "QAGS-C-1", "QAGS-X-0", "QAGS-X-1"])
        self.assertEqual([bool(e["gold"]) for e in got], [True, False, True, False])
        g = got[0]["gold"][0]
        self.assertEqual(got[0]["answer"][g["start"]:g["end"]], "Bob has job pilot.")

    @staticmethod
    def rows(verdicts):
        """Two answers per source, the first hallucinated, the second correct."""
        return [{"id": str(i), "source_id": str(i // 2), "gold": [] if i % 2 else [1], "hallucinated": v}
                for i, v in enumerate(verdicts)]

    def test_gain_interval_and_p_value(self):
        alone, ours = self.rows([True, True] * 30), self.rows([True, False] * 30)
        pairs = qags.pair_counts(alone, ours)
        self.assertEqual((qags.accuracy([p[0] for p in pairs]), qags.accuracy([p[1] for p in pairs])), (0.5, 1))
        self.assertEqual(qags.gain(pairs), 0.5)
        self.assertEqual(qags.middle(qags.gains(pairs, 200)), (0.5, 0.5))
        self.assertLess(qags.p_value(pairs), 0.01)
        self.assertEqual(qags.p_value(qags.pair_counts(alone, alone)), 1)

    def test_accuracy_agrees_with_score(self):
        rows = self.rows([True, False, False, True, True, False, False, False, True, True])
        self.assertAlmostEqual(qags.accuracy([p[0] for p in qags.pair_counts(rows, rows)]), balanced_accuracy(rows))

    def test_average_is_weighted_by_answers(self):
        mean, span = qags.average([{"n": 3, "gain": 0.1, "draws": [0.1] * 40}, {"n": 1, "gain": -0.1, "draws": [-0.1] * 40}])
        self.assertAlmostEqual(mean, 0.05)
        self.assertAlmostEqual(span[0], 0.05)

    def test_table_stays_closed_until_complete(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "a.jsonl"
            path.write_text("\n".join(map(json.dumps, self.rows([True, False]))), encoding="utf-8")
            with self.assertRaises(SystemExit):
                qags.compare([("X", "Gemini", ["0", "1", "2"], path, path)])
            self.assertEqual(qags.compare([("X", "Gemini", ["0", "1"], path, path)])[0]["gain"], 0)

    def test_files_match_the_daily_plan(self):
        parts = [p for p in daily.PARTS if p["test"] == 5]
        self.assertEqual([p["file"] for p in parts], [qags.output(m) for m in qags.METHODS])


class TextOnlyTest(unittest.TestCase):
    """The ablation without the graph. KGVS itself is frozen and must not notice."""

    def answers(self, method, context, folder):
        seen = []

        def llm(system, user):
            seen.append((system, user))
            if system == k.GRAPH_PROMPT:
                return '[{"subject": "Cafe", "predicate": "OPENED_IN", "object": "1998"}]'
            if system == k.EXTRACT_PROMPT:
                return ('[{"subject": "Cafe", "predicate": "HAS_WIFI", "object": "yes", "quote": "The cafe has wifi",'
                        ' "sentence_id": 0}]')
            if system == k.VERIFY_PROMPT:
                return '[{"id": 0, "verdict": "CORRECT", "evidence": "wifi", "explanation": ""}]'
            return "[]"
        check = run_ragtruth.make_checker(method, llm, None, folder, "tag")
        return check({"context": context, "answer": "The cafe has wifi."}), seen

    def test_no_graph_reaches_the_model_but_the_text_does(self):
        for context in ("The cafe opened in 1998 and has wifi.", {"name": "Cafe", "wifi": "yes"}):
            with tempfile.TemporaryDirectory() as folder:
                full, _ = self.answers("kgvs", context, folder)  # a saved graph must not be picked up
                self.assertGreater(full["graph_size"], 0)
                result, seen = self.answers("kgvs-text-only", context, folder)
                self.assertEqual(result["graph_size"], 0)
                self.assertNotIn(k.GRAPH_PROMPT, [s for s, _ in seen])
                self.assertNotIn(k.CANONICALIZE_PROMPT, [s for s, _ in seen])
                payload = json.loads(next(u for s, u in seen if s == k.VERIFY_PROMPT))
                self.assertEqual([i["graph_evidence"] for i in payload["items"]], [[]])
                self.assertIn("wifi", " ".join(payload["text_evidence"]))
                again, _ = self.answers("kgvs", context, folder)  # and the empty one stays out of KGVS
                self.assertEqual(again["graph_size"], full["graph_size"])


class TooLargeTest(unittest.TestCase):
    """Groq refuses requests over 8,000 tokens, so the runner sends them in parts."""

    class Refused(Exception):
        status_code = 413

    def limited(self, most, seen):
        def llm(system, user):
            payload = json.JSONDecoder().raw_decode(user)[0]
            facts = payload.get("items") or payload.get("triples") if isinstance(payload, dict) else payload
            if len(facts) > most:
                raise self.Refused("Request too large")
            seen.append((system, payload, user))
            return json.dumps([{"id": f["id"], "verdict": f"v{f['id']}"} for f in facts])
        return run_ragtruth.split_if_too_large(llm)

    def test_every_fact_is_answered_once_with_the_same_evidence(self):
        items = [{"id": i, "claim": f"c{i}", "graph_evidence": [i]} for i in range(10)]
        for payload in ({"items": items, "text_evidence": ["é", "b"]},
                        {"entities": ["e"], "predicates": ["P"], "triples": items}, items):
            seen = []
            reply = json.loads(self.limited(3, seen)("prompt", json.dumps(payload) + "\n\nReturn only JSON."))
            self.assertEqual([(r["id"], r["verdict"]) for r in reply], [(i, f"v{i}") for i in range(10)])
            sent = []
            for system, part, user in seen:
                self.assertEqual(system, "prompt")
                self.assertTrue(user.endswith("Return only JSON."))
                if isinstance(part, dict):
                    field = "items" if "items" in part else "triples"
                    sent += part.pop(field)
                    self.assertEqual(part, {k: v for k, v in payload.items() if k != field})
                else:
                    sent += part
            self.assertEqual(sent, items)

    def test_small_requests_are_not_changed(self):
        seen, user = [], json.dumps([{"id": 0}, {"id": 1}])
        self.limited(5, seen)("prompt", user)
        self.assertEqual([u for _, _, u in seen], [user])

    def test_what_cannot_be_split_still_fails(self):
        def refuse(system, user):
            raise self.Refused("Request too large")
        for user in ("plain text", json.dumps([{"id": 0}]), json.dumps({"items": [{"id": 0}]})):
            with self.assertRaises(self.Refused):
                run_ragtruth.split_if_too_large(refuse)("prompt", user)

    def test_other_errors_are_not_split(self):
        calls = []

        def busy(system, user):
            calls.append(user)
            raise RuntimeError("429 rate limit per day")
        with self.assertRaises(RuntimeError):
            run_ragtruth.split_if_too_large(busy)("prompt", json.dumps([{"id": 0}, {"id": 1}]))
        self.assertEqual(len(calls), 1)


if __name__ == "__main__":
    unittest.main()
