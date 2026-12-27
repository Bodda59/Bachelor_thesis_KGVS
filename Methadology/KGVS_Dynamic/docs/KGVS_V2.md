# KGVS 2

KGVS 2 is KGVS with four edits. It is in `kgvs_v2.py`. Version 1 (`kgvs_dynamic.py`) is frozen and unchanged,
and all results in the thesis come from version 1. **KGVS 2 has not been evaluated yet.**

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
| 3 Recheck | KGVS does not use doubts about facts it accepted | The judge flagged 101 of the 119 missed summaries. In 97 of them KGVS had a fact at that place | Accepted facts that the judge doubts are checked again |
| 4 Logic | A conflict inside the answer is often no error | When only the logic check flagged an answer, it was wrong 6 times and right 3 times | A conflict counts only if the source rejects one of its facts |

Two parts were kept on purpose. **Extraction:** in only 4 of the 101 summaries there was no fact at the doubted
place. **Second look:** without it, false alarms on RAGTruth would rise from 84 to 112 and F1 would fall from 73.4 to 70.6.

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
