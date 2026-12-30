# KGVS 2

KGVS 2 is KGVS with four edits. It is in `kgvs_v2.py`. Version 1 (`kgvs_dynamic.py`) is frozen and unchanged,
and tests 1 to 5 in the thesis belong to version 1. **KGVS 2 is frozen and all its tests are finished.**

## Architecture

```mermaid
flowchart TD
    S[Source] --> G[1 Build graph]
    A[Answer] --> E[2 Extract facts + coverage check]
    G --> C[3 Match names to the graph]
    E --> C
    C --> L[4 Logic check: conflicts between facts]
    S --> J[5 Judge reads source and answer: list of doubts - NEW]
    A --> J
    C --> V[6 First check: whole sentence + named mismatch - CHANGED]
    J -->|doubts where no fact was taken| V
    V --> T[7 Second look, proof search, code checks]
    T --> R[8 Recheck accepted facts that are in doubt - NEW]
    J -->|doubts| R
    L -->|conflicts| R
    R --> D{9 Decision: rejected by KGVS AND doubted by the judge? - NEW}
    D -->|yes, for at least one fact| H[Hallucinated]
    D -->|no| O[Not hallucinated]
```

A fact that breaks a domain rule counts without the judge, because the judge does not know the rules.
Facts that only KGVS rejects are still saved with their reason, but they do not flag the answer.

## Why each edit was made

The reasons come from the wrong answers of version 1: 396 RAGTruth answers and 474 QAGS summaries.

| Edit | Problem in version 1 | Evidence | Change |
|---|---|---|---|
| 1 Confirm | Too many false alarms on RAGTruth | 84 of 237 correct answers were flagged. The judge doubted the same place in only 37 of them, but in 131 of the 141 answers that were flagged rightly | A rejected fact counts only if the judge doubts the same place |
| 2 Strict | Errors are accepted at the right place | In 99 of the 119 missed QAGS summaries, no fact was ever rejected. In 7 of 24 that were read, the explanation or its evidence showed the mismatch, but the verdict was CORRECT | The first check sees the whole sentence and must name any mismatch. A fact with a mismatch cannot be CORRECT |
| 3 Recheck | KGVS does not use doubts about facts it accepted | The judge flagged 101 of the 119 missed summaries. In 97 of them KGVS had a fact at that place | Accepted facts that the judge doubts are checked again. The check must first say whether the doubt is right. It rejects a fact only if the source contradicts it (since round 3) |
| 4 Logic | A conflict inside the answer is often no error | When only the logic check flagged an answer, it was wrong 6 times and right 3 times | A conflict counts only if the source rejects one of its facts |

Two parts were kept on purpose. **Extraction:** in only 4 of the 101 summaries there was no fact at the doubted
place. **Second look:** without it, false alarms on RAGTruth would rise from 84 to 112 and F1 would fall from 73.4 to 70.6.

## Development rounds

**Round 1**, 60 QAGS summaries (`results/v2/round1_dev-qags_v2.jsonl`), 30 hallucinated and 30 correct:

| | Caught | False alarms | F1 | Balanced accuracy |
|---|---|---|---|---|
| Gemini alone | 25/30 | 6/30 | 82.0 | 81.7 |
| KGVS 1 | 13/30 | 0/30 | 60.5 | 71.7 |
| KGVS 2, round 1 | 19/30 | 3/30 | 73.1 | 76.7 |

KGVS 2 missed 11. The judge saw nothing in 5. In 5, the recheck accepted the fact without answering the doubt. In 1,
the right fact was rejected but did not count, because it was marked at another place in the sentence.

**Changes for round 2:**

1. **The recheck answers the doubt.** It must say what the evidence says about the doubted words and whether the
   doubt is right. If it is, code rejects the fact. All doubts about a fact are passed on, not only the first.
2. **A doubt also matches a fact whose claim holds the doubted words**, if both are in the same sentence.

Both changes were made after reading these 60 summaries, so a better score on them is expected and proves little.
`dev-ragtruth` was not used for these two changes.

**Round 2** on both development sets (balanced accuracy, caught / false alarms):

| | RAGTruth, 108 answers (42 hallucinated) | QAGS, 60 summaries (30 hallucinated) |
|---|---|---|
| Gemini alone | 66.1 (39 / 40) | 81.7 (25 / 6) |
| KGVS 1 | 75.0 (35 / 22) | 71.7 (13 / 0) |
| KGVS 2, round 2 | 74.0 (38 / 28) | 85.0 (24 / 3) |
| KGVS 2, round 2 without the recheck | 83.2 (33 / 8) | 73.3 (14 / 0) |
| **KGVS 2, round 3** | **81.4 (34 / 12)** | **83.3 (20 / 0)** |

The recheck agreed with the judge too easily. On RAGTruth, 25 answers were flagged only because of it, 5 rightly and
20 wrongly. Most of the wrong ones were small additions that the source does not mention, such as "local restaurant".

**Change for round 3:** a doubt of the judge rejects a fact only if the verdict is `CONTRADICTED`. That the source
does not mention something is left to the first check. The same holds for facts that were added for a doubt. Only the
decision changed, so the saved verdicts of round 2 were scored again without new requests.

This rule was picked from four variants on these same 168 answers, so its scores here are optimistic. It costs
detections: 4 fewer on each set than in round 2. The gain over KGVS 1 on RAGTruth is +6.4 (-1.2 to +13.5). On
RAGTruth alone, no recheck at all would be better, on QAGS it would be much worse.

## Results

Balanced accuracy, with caught / false alarms:

| Data | Gemini alone | KGVS 1 | KGVS 2 |
|---|---|---|---|
| **`new`, 198 answers (independent)** | 73.0 (74 / 67) | 76.9 (69 / 49) | **82.6 (65 / 28)** |
| `same-ragtruth`, 396 | 68.3 (156 / 146) | 76.6 (141 / 84) | **81.0 (134 / 53)** |
| `same-qags`, QAGS-C, 235 | **79.1 (113 / 39)** | 72.8 (62 / 6) | 78.1 (75 / 6) |
| `same-qags`, QAGS-X, 239 | **77.4 (113 / 43)** | 72.1 (64 / 9) | 76.6 (77 / 11) |

On `new`, the gain is +9.6 over Gemini alone (+3.5 to +15.3, p = 0.007) and +5.8 over KGVS 1 (+0.1 to +11.3,
p = 0.057), with Holm's correction for the two comparisons.

Balanced accuracy without single edits:

| | `same-ragtruth` | QAGS-C | QAGS-X | `new` |
|---|---|---|---|---|
| KGVS 2 | 81.0 | 78.1 | 76.6 | 82.6 |
| Without confirm | 74.6 | 76.3 | 75.7 | 76.6 |
| Without recheck | 80.5 | 74.5 | 73.4 | 81.5 |
| Without logic | 80.7 | 78.1 | 76.6 | 82.6 |
| Recheck of round 2 | 77.3 | 83.4 | 80.6 | 77.5 |

## Limits

- The edits were chosen by looking at **test answers**. Numbers computed on those answers (for example F1 80.1 for
  edit 1 on RAGTruth) are not results of KGVS 2 and must not be reported as such.
- With edit 1, KGVS 2 cannot flag an error that the judge does not see. The judge saw 156 of 159 on RAGTruth and
  226 of 245 on QAGS.
- The logic edit has a price: on QAGS, 3 of the 4 answers flagged only by the logic check were real errors.

## Tests

Version 2 starts from version 1's saved facts, conflicts and graphs and from the judge's saved answers, so all
methods are compared on the same facts.

| Step | `--data` | Answers | Requests (estimate) |
|---|---|---|---|
| 1 Development | `dev-qags` | 60 | 84 to 206 |
| 1 Development | `dev-ragtruth` | 108 | judge 108, v1 756, then v2 |
| 2 Freeze | `python kgvs_v2.py --freeze` | – | 0 |
| 3 Same setup as version 1 | `same-ragtruth` | 396 | 1,345 to 2,345 |
| 3 Same setup as version 1 | `same-qags` | 474 | 708 to 1,798 |
| 4 Independent test | `new` | 198 | judge 198, v1 1,386, then v2 |

Step 3 shows what the edits do on the data they were designed on. **Only step 4 is an independent test.** The 60
summaries of `dev-qags` are part of `same-qags`.

```
python kgvs_v2.py --data dev-qags
python kgvs_v2.py --data dev-qags --score
```
