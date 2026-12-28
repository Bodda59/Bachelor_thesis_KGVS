"""Offline tests of KGVS 2 with a scripted model. They check the plumbing, not model quality."""
import json
import unittest
from unittest import mock

import baselines as b
import kgvs_dynamic as k
import kgvs_v2 as v

SOURCE = "Ronda Rousey visited the camp of Manny Pacquiao. The camp is in Los Angeles."


def model(facts, first, second=None, quotes=(), conflict=False, log=None):
    """first and second: {object: reply} for the first check and the second look."""
    def llm(system, user):
        if log is not None:
            log.append((system, user))
        if system == k.GRAPH_PROMPT:
            return '[{"subject": "Ronda Rousey", "predicate": "VISITED", "object": "camp"}]'
        if system == k.EXTRACT_PROMPT:
            return json.dumps([{"subject": s, "predicate": p, "object": o, "sentence_id": 0, "quote": q} for s, p, o, q in facts])
        if system == k.CANONICALIZE_PROMPT:
            return json.dumps([{**t, "confidence": "HIGH"} for t in json.loads(user)["triples"]])
        if system == k.LOGIC_PROMPT:
            return json.dumps([{"group": g["group"], "conflict": conflict} for g in json.loads(user)])
        if system == b.JUDGE_PROMPT:
            return json.dumps([{"quote": q, "explanation": "doubt"} for q in quotes])
        if system in (v.VERIFY_PROMPT, v.RECHECK_PROMPT + k.SUSPICION_NOTE, v.DOUBT_PROMPT):
            replies = first if system == v.VERIFY_PROMPT else (second or first)
            return json.dumps([{"id": i["id"], **replies[i["claim"].split(" | ")[2]]} for i in json.loads(user)["items"]])
        return "[]"
    return llm


OK = {"evidence": "The camp is in Los Angeles", "mismatch": None, "explanation": "x", "verdict": "CORRECT"}
BAD = {"evidence": None, "mismatch": "not in the source", "explanation": "x", "verdict": "FABRICATED_FACT"}
WRONG = {**BAD, "mismatch": "another city", "verdict": "CONTRADICTED"}
ONE = [("camp", "IS_IN", "Los Angeles", "Los Angeles")]
ANSWER = "The camp is in Los Angeles and in Texas."


class V2(unittest.TestCase):
    def test_confirm_needs_the_same_place(self):
        for quotes, flagged in ((["Los Angeles"], True), (["Texas"], False), ([], False)):
            r = v.run(SOURCE, model(ONE, {"Los Angeles": BAD}, quotes=quotes), ANSWER)
            self.assertEqual(r["hallucinated"], flagged, quotes)
            self.assertTrue(v.decide(r, confirm=False)["hallucinated"])

    def test_correct_with_a_mismatch_is_rejected(self):
        odd = {**OK, "mismatch": "Rousey visited, not Pacquiao"}
        r = v.run(SOURCE, model(ONE, {"Los Angeles": odd}, quotes=["Los Angeles"]), ANSWER)
        self.assertEqual((r["triples"][0]["checked_by"], r["hallucinated"]), ("mismatch check", True))

    def test_second_look_can_clear_a_mismatch(self):
        r = v.run(SOURCE, model(ONE, {"Los Angeles": {**OK, "mismatch": "x"}}, {"Los Angeles": OK}), ANSWER)
        self.assertEqual(r["triples"][0]["verdict"], "CORRECT")

    def test_empty_mismatch_words(self):
        for text in (None, "", "null", "None", "N/A", "no mismatch", "No mismatch."):
            self.assertIsNone(v.mismatch(text), text)
        self.assertTrue(v.mismatch("No date is given in the evidence"))

    def test_judge_reopens_an_accepted_fact(self):
        r = v.run(SOURCE, model(ONE, {"Los Angeles": OK}, {"Los Angeles": WRONG}, quotes=["Los Angeles"]), ANSWER)
        self.assertTrue(r["hallucinated"])
        self.assertEqual(r["triples"][0]["before_recheck"], "CORRECT")
        self.assertFalse(v.decide(r, recheck=False)["hallucinated"])

    def test_recheck_needs_a_contradiction(self):
        r = v.run(SOURCE, model(ONE, {"Los Angeles": OK}, {"Los Angeles": BAD}, quotes=["Los Angeles"]), ANSWER)
        self.assertEqual((r["hallucinated"], r["spans"]), (False, []))
        self.assertTrue(v.decide(r, contradicted=False)["hallucinated"])
        self.assertFalse(v.decide(r, contradicted=False, recheck=False)["hallucinated"])

    def test_fact_added_for_a_doubt_needs_a_contradiction(self):
        for verdict, flagged in (("FABRICATED_FACT", False), ("CONTRADICTED", True)):
            fact = {"verdict": verdict, "origin": "judge", "judge_agrees": True, "start": 0, "end": 4}
            r = {"triples": [fact], "logical_inconsistencies": []}
            self.assertEqual(v.decide(r)["hallucinated"], flagged)
            self.assertTrue(v.decide(r, contradicted=False)["hallucinated"])

    def test_doubt_alone_is_not_enough(self):
        r = v.run(SOURCE, model(ONE, {"Los Angeles": OK}, quotes=["Los Angeles"]), ANSWER)
        self.assertFalse(r["hallucinated"])
        self.assertEqual(r["triples"][0]["recheck_passed"], "judge")

    def test_a_confirmed_doubt_rejects_the_fact(self):
        for doubt, flagged in (("right", True), ("wrong", False), ("maybe", False)):
            reply = {**OK, "doubt": doubt, "doubt_reason": "the source does not name it"}
            r = v.run(SOURCE, model(ONE, {"Los Angeles": OK}, {"Los Angeles": reply}, quotes=["Los Angeles"]), ANSWER)
            self.assertEqual(r["triples"][0]["verdict"] in k.HALLUCINATED, flagged, doubt)
            self.assertFalse(r["hallucinated"])  # not mentioned, but not contradicted

    def test_recheck_gets_every_doubt(self):
        log = []
        v.run(SOURCE, model(ONE, {"Los Angeles": OK}, quotes=["Los Angeles", "in Los"], log=log), ANSWER)
        asked = [json.loads(u)["items"] for s, u in log if s == v.DOUBT_PROMPT]
        self.assertEqual(len(asked), 1)
        self.assertIn('"Los Angeles": doubt / "in Los": doubt', asked[0][0]["suspicion"])

    def test_logic_conflict_uses_the_other_prompt(self):
        two, log = [*ONE, ("camp", "IS_IN", "Texas", "Texas")], []
        v.run(SOURCE, model(two, {"Los Angeles": OK, "Texas": OK}, conflict=True, log=log), ANSWER)
        used = {s for s, _ in log}
        self.assertIn(v.RECHECK_PROMPT + k.SUSPICION_NOTE, used)
        self.assertNotIn(v.DOUBT_PROMPT, used)

    def test_doubted_words_inside_the_claim(self):
        answer = "A plan for 100,000 homes has been delayed. Another 100,000 came."
        t = {"start": 25, "end": 41, "sentence": [0, 42], "claim": "A plan for 100,000 homes | HAS_BEEN | delayed"}
        self.assertTrue(v.concerns(t, (11, 18), answer))        # in the claim, same sentence
        self.assertFalse(v.concerns(t, (51, 58), answer))       # same words, other sentence
        self.assertFalse(v.concerns({**t, "claim": "plan | HAS_BEEN | delayed"}, (11, 18), answer))
        self.assertFalse(v.concerns({**t, "claim": "1100,000 homes | HAS_BEEN | delayed"}, (11, 18), answer))

    def test_accepted_fact_without_doubt_is_not_rechecked(self):
        log = []
        v.run(SOURCE, model(ONE, {"Los Angeles": OK}, log=log), ANSWER)
        self.assertFalse({v.RECHECK_PROMPT + k.SUSPICION_NOTE, v.DOUBT_PROMPT} & {s for s, _ in log})

    def test_conflict_needs_the_source(self):
        two = [*ONE, ("camp", "IS_IN", "Texas", "Texas")]
        r = v.run(SOURCE, model(two, {"Los Angeles": OK, "Texas": OK}, conflict=True, quotes=["Texas"]), ANSWER)
        self.assertEqual((r["hallucinated"], r["logical_inconsistencies"][0]["confirmed"]), (False, False))
        self.assertTrue(v.decide(r, logic=False)["hallucinated"])

    def test_first_check_sees_the_sentence(self):
        log = []
        v.run(SOURCE, model(ONE, {"Los Angeles": OK}, log=log), ANSWER)
        item = json.loads(next(u for s, u in log if s == v.VERIFY_PROMPT))["items"][0]
        self.assertEqual(item["sentence"], ANSWER)

    def test_rule_violation_needs_no_judge(self):
        r = v.run(SOURCE, model(ONE, {}), ANSWER, rules=[lambda t: "out of range"])
        self.assertTrue(r["hallucinated"])

    def test_data_sets(self):
        old = {e["source_id"] for e in v.examples("same-ragtruth")}
        for data, size, used in (("dev-ragtruth", 108, v.used_sources()), ("new", 198, old), ("dev-qags", 60, set()),
                                 ("same-ragtruth", 396, set()), ("same-qags", 474, set())):
            rows = v.examples(data)
            self.assertEqual(len({e["id"] for e in rows}), size, data)
            self.assertFalse({e["source_id"] for e in rows} & used, data)

    def test_saved_steps_give_the_same_result(self):
        two = [*ONE, ("camp", "IS_IN", "Texas", "Texas")]
        args = (two, {"Los Angeles": OK, "Texas": BAD}), {"conflict": True, "quotes": ["Texas"]}
        old = k.run(SOURCE, lambda s, u: model(*args[0], **args[1])(
            {k.VERIFY_PROMPT: v.VERIFY_PROMPT, k.RECHECK_PROMPT: v.RECHECK_PROMPT + k.SUSPICION_NOTE}.get(s, s), u), answer=ANSWER)
        judged = b.judge({"context": SOURCE, "question": "", "answer": ANSWER}, model(*args[0], **args[1]))
        log = []
        reused = v.run(SOURCE, model(*args[0], **args[1], log=log), ANSWER, saved=v.saved_steps(old, judged))
        self.assertEqual(reused, v.run(SOURCE, model(*args[0], **args[1]), ANSWER))
        self.assertFalse({k.EXTRACT_PROMPT, k.LOGIC_PROMPT, b.JUDGE_PROMPT} & {s for s, _ in log})

    def test_test_data_needs_the_freeze(self):
        with mock.patch.object(v, "is_frozen", return_value=False), mock.patch("sys.argv", ["x", "--data", "same-qags"]):
            with self.assertRaises(SystemExit) as stop:
                v.main()
        self.assertIn("freeze", str(stop.exception))

    def test_score_of_version_1_matches_test_5(self):
        rows = [r for r in v.results("same-qags", "v1").values() if r["task"] == "QAGS-C"]
        self.assertRegex(v.line("KGVS 1", rows), r"62/122 +6/113 +91\.2 +65\.3 +72\.8")


if __name__ == "__main__":
    unittest.main()
