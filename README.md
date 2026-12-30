# KGVS: Knowledge-Graph Verification for LLM Hallucination Detection

**KGVS** detects hallucinations in answers written by Large Language Models (LLMs). It splits an answer into single facts, compares each fact with a knowledge graph and the source text, applies symbolic checks, and gives **evidence and a reason for every fact**.

The repository holds three versions:

| | Original system | KGVS 1 | KGVS 2 |
|---|---|---|---|
| Knowledge | One fixed credit-score graph in Neo4j | A new graph for every source, in memory | Same as KGVS 1 |
| Input | Credit-score questions | Any source (text or structured data) and an answer | Same as KGVS 1 |
| Main idea | Check facts against a domain graph | Check facts against graph and source text | An LLM judge points to doubtful places, KGVS verifies them |
| Tested on | 100 own questions, 4 LLMs | RAGTruth and QAGS, public datasets with human labels | RAGTruth, QAGS and 198 new RAGTruth answers |
| Code | [kgvs/](Methadology/Pipeline/kgvs) | [kgvs_dynamic.py](Methadology/KGVS_Dynamic/kgvs_dynamic.py) | [kgvs_v2.py](Methadology/KGVS_Dynamic/kgvs_v2.py) |

**Contents:** [Architecture](#architecture-kgvs-1) · [What changed](#what-changed-from-the-original-system) · [What we compare](#what-we-compare) · [Results of KGVS 1](#results-of-kgvs-1) · [Limitations found](#limitations-found-in-kgvs-1) · [KGVS 2](#kgvs-2-enhancements) · [Try it](#try-it-in-the-browser) · [Running the tests](#running-the-tests) · [Original system](#original-system-credit-scoring)

## Research Objective

LLM hallucinations are hard to detect when an answer is fluent and plausible but contains small factual errors. KGVS uses a **structured verification pipeline** instead of one confidence score, so a person can follow why an answer was flagged.

## Architecture (KGVS 1)

<p align="center">
  <img src="Methadology/KGVS_Dynamic/docs/KGVS_Architecture.png" alt="KGVS 1: the source becomes a graph, the answer is split into facts, and each fact is matched, checked for contradictions, compared with evidence and verified in five steps" width="850">
</p>

The main stages of the original system are still there: extraction, canonicalization, logic check, evidence and verification. **NEW** marks stages that were added or extended. The code is in [kgvs_dynamic.py](Methadology/KGVS_Dynamic/kgvs_dynamic.py).

### 1. Build the graph

The source becomes a graph of `(subject, predicate, object)` facts.

- **Text** is read by the LLM in parts of about 3,000 characters. It may only use facts the text states.
- **Structured data** (such as a business record) is converted by code, so no model can add errors. Only long text fields inside it go to the LLM.
- The graph is kept in memory and reused for all answers to the same source.

### 2. Extract the facts of the answer

The LLM splits the answer into single facts. Wrong facts are kept as they are, and lists are split, so "no WiFi or parking" gives two facts.

- **Coverage check:** code looks for numbers, names and other details that no fact mentions, and the LLM is asked for those again. A missed detail could otherwise hide a hallucination.
- **Position:** every fact keeps its place in the answer, so KGVS can mark the exact words that are wrong.
- **Filter:** remarks about the text itself ("the article discusses ...") contain nothing to check and are set aside.

### 3. Canonicalization

Subjects and predicates are matched to the names used in this graph, with **HIGH**, **MEDIUM** or **LOW** confidence.

- A match counts only if the name really exists in the graph.
- The match is used to **find** evidence. What gets judged is always the original claim, so a wrong match cannot change its meaning.

### 4. Logical consistency

Facts with the same subject and predicate but different values are grouped, and the LLM decides whether they can all be true together. Several opening days can; two birth dates cannot. This stage uses only the answer, not the source. The monotonicity and tier-order checks of the original system are specific to credit scoring and are not part of it.

### 5. Evidence retrieval

Each fact gets evidence from two places:

| Evidence | How it is found |
|---|---|
| **Graph** | Four searches in this order: subject + predicate, subject, object + predicate, object |
| **Source text** | The passages that share the most words with the fact |

Support from either one is enough. The text was added because a graph never captures everything, and a fact it missed should not be called fabricated.

### 6. Verification

| Step | What happens | Why it is needed |
|---|---|---|
| **a. Domain rules** (optional) | Code tests symbolic limits, such as allowed loan terms | Impossible values are found without a model. Used for credit scoring, not for RAGTruth |
| **b. First check** | The LLM compares each fact with its evidence. It explains first and then decides | The verdict has to follow from the explanation |
| **c. Second look** | Rejected facts, and accepted facts with doubtful evidence, are checked again with more evidence | Reduces false alarms and careless approvals |
| **d. Proof search** | For accepted facts that still lack evidence, the LLM points at numbered source sentences | It cannot quote the answer as its own proof |
| **e. Code checks** | Code checks that the evidence exists in the source and compares numbers, yes/no values and opening hours | The last word does not depend on a model |

Each fact ends with one verdict:

| Verdict | Meaning | Counts as hallucination |
|---|---|:---:|
| `CORRECT` | The source supports it | No |
| `CONTRADICTED` | The source gives a different value | **Yes** |
| `FABRICATED_FACT` | The source does not contain it | **Yes** |
| `RULE_VIOLATION` | It breaks a domain rule | **Yes** |
| `UNVERIFIABLE` | No valid decision was possible | No |

An answer is flagged if **at least one fact** counts as a hallucination, or if the answer contradicts itself.

### Example

> **Source:** the business record says `WiFi: no`, `Stars: 4.5`.<br>
> **Answer:** "The restaurant is rated 4.5 stars and offers free WiFi."

| Fact | Evidence | Verdict |
|---|---|---|
| restaurant, RATING, 4.5 stars | `Stars: 4.5` | `CORRECT` |
| restaurant, OFFERS, free WiFi | `WiFi: no` | `CONTRADICTED` |

The answer is flagged, and "offers free WiFi" is marked.

## What Changed from the Original System

| Problem in the original system | Enhancement in KGVS 1 |
|---|---|
| One fixed graph, so it worked for one domain only | A graph is built from each source |
| Only the graph counted as evidence | Graph **and** source text |
| Details missed during extraction were never checked | Coverage check |
| A wrong name match could change a claim | The original claim is judged, and only names in the graph are accepted |
| One verdict by the model was final | Second look, proof search and code checks |
| The model could give the answer itself as evidence | Code checks that the evidence is really in the source |
| "Not specified" could be read as "no" | Treated as unknown |
| No position of the error | The wrong words are marked in the answer |
| Rules tied to credit scoring | Rules are an optional add-on for any domain |

**The cost:** KGVS 1 needs about 6 to 7 LLM requests per answer, while an LLM judge needs one.

## What We Compare

The main test runs every method on the **same 396 answers** of [RAGTruth](https://github.com/ParticleMedia/RAGTruth): 132 each for question answering, summaries and descriptions of structured data. People marked every hallucinated part.

| Method | How it decides | Code and model | Role | Status |
|---|---|---|---|---|
| **KGVS 1** | Checks each fact against the graph and the source | Ours, Gemini 3.5 Flash-Lite | **Our system** | Finished |
| **LLM as a judge** | Reads source and answer once and marks what is wrong | Ours, same Gemini model | Main baseline | Finished |
| **RAG + NLI** | Finds passages for each sentence and tests whether they support it | Ours, public DeBERTa model | Main baseline | Finished |
| **LettuceDetect** | Small model trained on RAGTruth, marks unsupported words | Official model | Separate table, because it was trained on this dataset | Finished |

KGVS and the judge use the same LLM, so a difference between them comes from the method. Every table also shows **"flag everything"**, the result of calling every answer hallucinated.

**Measures:** F1 on whole answers is the main one. Precision, recall, false alarm rate, balanced accuracy and the overlap with the marked words are also reported, with 95% intervals and corrected significance tests.

### The Tests of KGVS 1

| Test | Question | Status |
|---|---|---|
| 1. RAGTruth | Does KGVS find hallucinations better than the baselines? | Finished |
| 2. Ablations | Which parts of KGVS help? | Finished |
| 4. Trained detector | How far is KGVS from LettuceDetect? | Finished |
| 5. LLM with and without KGVS | Does KGVS improve the LLM? The LLM alone against the same LLM + KGVS on RAGTruth and [QAGS](https://github.com/W4ngatang/qags) (QAGS-C and QAGS-X, 474 news summaries, gain in balanced accuracy) | Finished |

The numbers are the ones `daily.py` uses. Test 3, a rating of the explanations by two people, was planned and removed before it started.

KGVS 1 was developed on 20 training answers and then frozen: the test runner refuses to start if [the frozen version](Methadology/KGVS_Dynamic/frozen/frozen.json) has changed. All rules and settings are in the [test plan](Methadology/KGVS_Dynamic/docs/KGVS_Test_Plan.pdf).

## Results of KGVS 1

All numbers are percentages for whole answers.

**Test 1: RAGTruth, 396 answers (159 hallucinated, 237 correct)**

| Method | F1 | Balanced accuracy | Precision | Recall | False alarms | p against KGVS 1 |
|---|---:|---:|---:|---:|---:|---:|
| **KGVS 1** | **73.4** | **76.6** | **62.7** | 88.7 | **35.4** | |
| LLM as a judge | 67.7 | 68.3 | 51.7 | **98.1** | 61.6 | 0.023 |
| RAG + NLI | 63.8 | 64.6 | 50.2 | 87.4 | 58.2 | 0.001 |
| Flag everything | 57.3 | 50.0 | 40.2 | 100.0 | 100.0 | 0.001 |

**Test 4: a detector trained on RAGTruth.** LettuceDetect reaches an F1 of 75.3 and a balanced accuracy of 79.4 on the same answers. The difference in F1 to KGVS 1 is not significant (p = 0.533).

**Test 5: the same LLM alone and with KGVS 1, in balanced accuracy**

| Dataset | Answers | LLM alone | LLM + KGVS 1 | Gain | 95% interval | p |
|---|---:|---:|---:|---:|---:|---:|
| RAGTruth | 396 | 68.3 | **76.6** | **+8.4** | +3.0 to +13.6 | 0.021 |
| QAGS-C | 235 | **79.1** | 72.8 | -6.3 | -12.5 to +0.3 | 0.216 |
| QAGS-X | 239 | **77.4** | 72.1 | -5.3 | -11.3 to +0.6 | 0.216 |
| Average | 870 | | | +0.7 | -2.5 to +3.9 | |

**What this shows**

- KGVS 1 raises fewer false alarms than the same LLM alone on all three datasets.
- It is significantly better than the LLM alone on RAGTruth.
- **It does not improve the LLM on QAGS.** The drop there is not significant, and the average gain over all 870 answers is close to zero.

**Test 2: which parts help?** The same 396 answers, with one part removed.

| Version | F1 | Balanced accuracy | False alarms | p against KGVS 1 |
|---|---:|---:|---:|---:|
| **KGVS 1 (graph + text)** | 73.4 | 76.6 | 35.4 | |
| Text only (no graph) | 71.1 | 74.0 | 40.1 | 0.832 |
| Graph only (no text) | 60.2 | 56.4 | 84.0 | **0.004** |
| No logic check | 74.4 | 77.7 | 33.3 | 0.677 |
| No value check | 72.8 | 76.0 | 35.4 | 1.000 |
| No evidence check | 74.9 | 78.3 | 29.5 | 0.832 |
| No code checks | 74.2 | 77.7 | 29.5 | 1.000 |
| First check only | 70.1 | 72.9 | 40.9 | 0.435 |

- **The source text is essential.** The graph misses details, so with the graph alone KGVS flags 353 of 396 answers.
- **The gain from the graph is not significant overall.** It seems to help on structured data (data-to-text: 74.8 against 62.3 without it) but not on question answering (77.8 against 82.3).
- No other part has a proven effect.

## Limitations Found in KGVS 1

The two methods make opposite errors:

| | LLM as a judge | KGVS 1 |
|---|---:|---:|
| Hallucinations missed, RAGTruth | **3 of 159** | 18 of 159 |
| Hallucinations missed, QAGS | **19 of 245** | 119 of 245 |
| False alarms, RAGTruth | 146 of 237 | **84 of 237** |
| False alarms, QAGS | 82 of 229 | **15 of 229** |

For every wrong decision, the saved verdicts were used to find the stage that caused it:

| Limitation | Evidence |
|---|---|
| **1. Too many false alarms on long answers** | 84 of 237 correct RAGTruth answers were flagged. The judge doubted the same place in only 37 of them, but in 131 of the 141 correct detections |
| **2. Errors are accepted** | In 99 of the 119 missed QAGS summaries, no fact was ever rejected. In 7 of 24 that were read, the explanation or its evidence showed the mismatch, but the verdict was `CORRECT` |
| **3. Doubts of the judge are not used** | The judge flagged 101 of the 119 missed summaries. In 97 of them, KGVS 1 had accepted a fact at the doubted place |
| **4. Contradictions inside an answer are often not errors** | When only the logic check flagged an answer, it was wrong in all 5 cases on RAGTruth, but right in 3 of 4 on QAGS. This change may therefore also cost some correct detections |

Other limits: KGVS 1 needs 6 to 7 LLM requests per answer, all results come from one LLM, and it is sometimes stricter than the human labels.

## KGVS 2: Enhancements

KGVS 2 combines both strengths: **the judge finds doubtful places, and KGVS verifies them against evidence.** Each change answers one limitation above.

<p align="center">
  <img src="Methadology/Pipeline/Archeticture_V3.png" alt="KGVS 2: an LLM judge lists doubtful places, KGVS checks the facts against graph and source text, checks doubted facts again, and flags an answer only if KGVS rejects a fact that the judge doubts" width="800">
</p>

| Limitation | KGVS 1 | Change in KGVS 2 |
|---|---|---|
| **1. False alarms** | One rejected fact flags the answer | A rejected fact counts only if the judge doubts the same place |
| **2. Errors accepted** | The first check sees the fact and a short quote | It sees the whole sentence and must name any mismatch. A fact with a mismatch cannot be `CORRECT` |
| **3. Doubts not used** | An accepted fact stays accepted | Accepted facts that the judge doubts are checked again, and the check must first say whether the doubt is right. It rejects a fact only if the source contradicts it. If there is no fact at a doubted place, one is added |
| **4. Contradictions** | A contradiction flags the answer directly | It counts only if the source rejects one of its facts |

Triple extraction was not changed, because in only 4 of the 101 summaries there was no fact at the doubted place.

### Results of KGVS 2

KGVS 2 was frozen before these runs.

| Balanced accuracy (F1) | Answers | LLM alone | KGVS 1 | KGVS 2 |
|---|---:|---:|---:|---:|
| **RAGTruth, new answers (independent test)** | 198 | 73.0 (68.8) | 76.9 (71.9) | **82.6 (77.8)** |
| RAGTruth | 396 | 68.3 (67.7) | 76.6 (73.4) | **81.0 (77.5)** |
| QAGS-C | 235 | **79.1 (82.5)** | 72.8 (65.3) | 78.1 (73.9) |
| QAGS-X | 239 | **77.4 (81.0)** | 72.1 (65.3) | 76.6 (73.0) |

| Caught / false alarms | LLM alone | KGVS 1 | KGVS 2 |
|---|---:|---:|---:|
| RAGTruth, new (74 hallucinated, 124 correct) | 74 / 67 | 69 / 49 | 65 / 28 |
| RAGTruth (159, 237) | 156 / 146 | 141 / 84 | 134 / 53 |
| QAGS (245, 229) | 226 / 82 | 126 / 15 | 152 / 17 |

**Only the 198 new answers are an independent test.** The changes were chosen after looking at errors on the other answers.

- **Better than the LLM alone on the new answers:** +9.6 points of balanced accuracy (p = 0.007).
- **Better than KGVS 1 on every dataset**, but on the new answers the gain of +5.8 narrowly misses significance (p = 0.057).
- **Not better than the LLM alone on QAGS.**
- **It still misses more errors than the LLM alone.** The lower number of false alarms has this price.
- On the new question answering answers it was worse than KGVS 1 (72.2 against 82.5), with only 9 hallucinated answers in this group.

**Known limit of the design:** an error that the judge does not see cannot be flagged, unless it breaks a domain rule.

Reasons, tests and commands are in [KGVS_V2.md](Methadology/KGVS_Dynamic/docs/KGVS_V2.md).

## Try It in the Browser

A small web app runs KGVS 1 on your own texts. Paste a source and an answer, or ask a question about the source and let the model answer it first. The page shows each pipeline stage as it runs, marks the problems in the answer and shows the evidence for every fact.

```bash
cd Methadology/KGVS_App
../venv/bin/python server.py
```

Then open <http://127.0.0.1:8765>. The app needs the `.env` file from [Setup](#setup).

- It uses the pipeline of `KGVS_Dynamic` unchanged. Two parts can be switched off to see their effect: the source text as evidence, and the logic check.
- Each check uses about 6 to 7 requests of the chosen model's daily limit, the same limit the tests use.
- Texts are sent to the chosen model provider. The app runs only on your own computer.

## Running the Tests

1. Create the environment and `.env` file as described in [Setup](#setup).
2. Put `response.jsonl` and `source_info.jsonl` from [RAGTruth](https://github.com/ParticleMedia/RAGTruth) into `Methadology/KGVS_Dynamic/data/ragtruth/`, and `mturk_cnndm.jsonl` and `mturk_xsum.jsonl` from [QAGS](https://github.com/W4ngatang/qags) into `data/qags/` next to it.
3. Run from `Methadology/KGVS_Dynamic`:

```bash
python daily.py                                    # progress of all tests
python daily.py run gemini --only 1                # test 1, continues where it stopped
python run_ragtruth.py --method kgvs --limit 1 --split train   # small trial on training answers
python -m unittest                                 # offline tests, no model needed
```

| File | Purpose |
|---|---|
| `kgvs_dynamic.py` | KGVS 1 (frozen) |
| `kgvs_v2.py` | KGVS 2 and its tests |
| `baselines.py`, `trained_detector.py` | The methods it is compared with |
| `run_ragtruth.py`, `qags.py` | Run a method on RAGTruth or on QAGS |
| `credit.py` | The credit-score rules, an example of domain rules (used by the web app) |
| `score.py`, `ablations.py` | Results, effect of each part |

## Original System: Credit Scoring

The first system of the thesis. It checks answers about credit scores against a fixed Neo4j graph.

<p align="center">
  <img src="Methadology/Pipeline/Archeticture_V1.png" alt="Architecture of the original credit-scoring system" width="800">
</p>

### 1. Domain Dataset

The knowledge base represents the United States credit-score lending domain using a deterministic score spectrum:

- **111** distinct score bands
- Scores range from **300 to 850**
- Band increment: **5 points**
- **8** financial attributes per score band
- **5** risk tiers

The five tiers are:

| Risk tier | Score range |
|---|---:|
| Deep subprime | 300-579 |
| Subprime | 580-619 |
| Near prime | 620-659 |
| Prime | 660-739 |
| Super prime | 740-850 |

The modeled attributes include annual interest rate, approval odds, maximum debt-to-income ratio, loan term, down payment, credit-limit multiplier, default probability, and collateral/lender information.

The domain definition is stored in [SpecializedLoan.md](Methadology/Evaluation/SpecializedLoan.md).

### 2. Triple Extraction

The first stage asks an LLM to transform the unstructured answer into verifiable triples:

```text
(Subject, Predicate, Object)
```

For example:

```text
(580, HAS_INTEREST_RATE, 11.91)
```

The extraction prompt distinguishes:

- Explicit statements
- Logical extrapolations
- Estimates
- Calculation steps, which are excluded
- Statements that assert no answer or unknown information

Each extracted item also receives a natural-language definition of the predicate.

### 3. Predicate Canonicalization

Extracted predicates are mapped to the formal Neo4j relationship vocabulary. For example, `HAS_INTEREST_RATE` may be canonicalized to a longer database predicate:

```text
INTEREST_RATE_CHARGED_AS_ANNUAL_BORROWING_COST_PERCENTAGE
```

Canonicalization is responsible for:

- Mapping predicate synonyms
- Normalizing the subject to a credit score
- Standardizing object values
- Assigning **HIGH**, **MEDIUM**, or **LOW** match confidence
- Separating unknown predicates from known predicates

This stage prevents equivalent facts written in different natural-language forms from being misclassified merely because they use different wording.

### 4. Logical Consistency Check

The system next searches for contradictions inside the answer itself. Three comparisons are used:

1. **Same subject and predicate**
   - Example: the same score is assigned two different interest rates.
2. **Same subject and object**
   - Used to detect conflicting relationships or duplicate claims.
3. **All triples**
   - Used to identify monotonicity or risk-tier ordering violations.

This pass uses no external knowledge: a contradiction must be visible from the answer's own triples.

Detected inconsistency types include:

- Direct conflicts
- Monotonicity violations
- Tier-order violations

### 5. Neo4j Evidence Retrieval

Every canonical triple is checked against the Neo4j graph using four candidate-search strategies:

| Strategy | Evidence retrieved |
|---|---|
| Subject + predicate | Relationship between a matching subject and a matching predicate |
| Subject only | Other relationships associated with the subject |
| Object + predicate | Incoming relationships to the stated object |
| Object only | Other graph connections involving the object |

Low-confidence triples are not searched and are instead classified through the predicate-known/fact classification logic.

### 6. Symbolic Constraint and Factual Verification

The final verification stage has two passes.

**Pass 1: symbolic constraints**

Triples are checked against domain rules selected by their exact canonical predicate. The implementation applies constraints such as:

- Interest rate: **0-30% inclusive**
- Approval odds: **0-100% inclusive**
- Down payment: **0-50% inclusive**
- Maximum debt-to-income ratio: **28-52% inclusive**
- Default probability: **0-100% inclusive**
- Allowed loan-term values
- Risk-tier score boundaries
- Monotonic or ordered relationships

Constraint violations are removed from further factual checking and labeled as factual inconsistencies.

**Pass 2: factual verification**

The remaining triples are compared with Neo4j evidence and classified as:

| Classification | Meaning |
|---|---|
| `CORRECT` | The triple is supported by graph evidence |
| `RULE_VIOLATION` | The triple violates one domain constraint |
| `MULTI_RULE_VIOLATION` | The triple violates multiple domain constraints |
| `PREDICATE_MISMATCH` | The subject exists, but the stated predicate is invalid |
| `FABRICATED_FACT` | The subject/object relationship is unsupported or contradicted |
| `UNVERIFIABLE` | No usable evidence was found |

LLM calls are batched in groups of **10 triples**, reducing the number of separate verification requests.

### 7. Report Generation

The pipeline produces a structured JSON state for each answer and generates a PDF report containing:

- Extracted triples
- Canonicalization results
- Logical inconsistencies
- Neo4j evidence
- Symbolic violations
- Final per-triple verification verdicts
- A human-readable legend for each classification

### Side Evaluation of the Original System

The repository contains two experimental question datasets:

| Dataset | Questions | Main purpose |
|---|---:|---|
| First dataset | 40 | Single-attribute and interpolation tasks |
| Second dataset | 60 | Multi-attribute reasoning and threshold comparisons |
| **Combined** | **100** | Cross-model hallucination evaluation |

The question design covers interpolation, risk tiers, approval odds, DTI limits, loan terms, lender pools, default probability, collateral, down payment, and credit-limit multipliers.

The evaluation files contain 100 model-answer records for each of:

- GPT
- GLM
- Llama
- Mistral

This creates **400 model-answer records in total**. System-level detector judgments are stored separately in [System_Detect.json](Methadology/Evaluation/System_Detect.json).

The labels were made by one person, and the original answers were not saved, only their counts. The thesis therefore reports these results only as a **side evaluation on a created dataset**.

## Repository Structure

```text
.
├── README.md
├── Bachelor Thesis /Bachelor_Thesis.pdf
├── Evaluation/
│   └── Hallucination_Detection_Evaluation_Report.pdf
├── Literature Review/
│   └── Papers and weekly review materials
├── Methadology/
│   ├── Evaluation/
│   │   ├── SpecializedLoan.md
│   │   ├── Questions_Dataset_First.json
│   │   ├── Questios_Dataset_Second.json
│   │   ├── GPT_Answer.json
│   │   ├── GLM_Answer.json
│   │   ├── LLAMA_Answer.json
│   │   ├── Mistral_Answer.json
│   │   └── System_Detect.json
│   ├── Pipeline/
│   │   ├── kgvs/                     # the system, one file per stage
│   │   │   ├── config.py             # keys, Neo4j connection, models
│   │   │   ├── prompts.py            # all prompts
│   │   │   ├── extraction.py         # stage 1: answer and triples
│   │   │   ├── canonicalization.py   # stage 2
│   │   │   ├── logic.py              # stage 3
│   │   │   ├── evidence.py           # stage 4: Neo4j lookup
│   │   │   ├── verification.py       # stage 5
│   │   │   ├── report.py             # stage 6: PDF report
│   │   │   ├── pipeline.py           # runs all stages
│   │   │   ├── state.py
│   │   │   └── utils.py
│   │   ├── data/credit_score_context.txt
│   │   ├── notebooks/
│   │   │   ├── 01_run_one_question.ipynb
│   │   │   └── 02_stage_by_stage.ipynb
│   │   ├── Detect_Hallucination.ipynb  # original single notebook
│   │   ├── Archeticture_V1.png       # original system
│   │   ├── Archeticture_V2.png       # KGVS 1
│   │   ├── Archeticture_V3.png       # KGVS 2
│   │   └── Reports_EX/
│   ├── llm_models.py                 # models from .env, shared by both systems
│   ├── KGVS_Dynamic/                 # KGVS 1, KGVS 2 and all tests
│   │   ├── kgvs_dynamic.py           # KGVS 1
│   │   ├── kgvs_v2.py                # KGVS 2
│   │   ├── baselines.py              # judge, RAG + NLI
│   │   ├── daily.py                  # runs the tests day by day, shows progress
│   │   ├── score.py                  # results and statistics
│   │   ├── frozen/                   # the version under test
│   │   ├── results/                  # one line per checked answer
│   │   └── docs/                     # test plan and architecture diagram
│   ├── KGVS_App/                     # web app to try KGVS
│   └── Tests/
│       ├── Test_Parts/
│       ├── Test_Before/
│       ├── Second_Test/
│       └── Third_Test/
├── PDFs/                             # weekly reports and drafts
├── Bachelor_Thesis_LATEX/            # thesis source, main file main.tex
└── Presentation/
```

## Key Files

- [kgvs_dynamic.py](Methadology/KGVS_Dynamic/kgvs_dynamic.py) — KGVS 1
- [kgvs_v2.py](Methadology/KGVS_Dynamic/kgvs_v2.py) — KGVS 2
- [KGVS_V2.md](Methadology/KGVS_Dynamic/docs/KGVS_V2.md) — reasons for KGVS 2 and its tests
- [KGVS_Test_Plan.pdf](Methadology/KGVS_Dynamic/docs/KGVS_Test_Plan.pdf) — the five tests, commands and schedule
- [kgvs/](Methadology/Pipeline/kgvs) — original system, one file per stage
- [01_run_one_question.ipynb](Methadology/Pipeline/notebooks/01_run_one_question.ipynb) — run the full pipeline on one question
- [02_stage_by_stage.ipynb](Methadology/Pipeline/notebooks/02_stage_by_stage.ipynb) — run and inspect each stage
- [Detect_Hallucination.ipynb](Methadology/Pipeline/Detect_Hallucination.ipynb) — the original single notebook
- [SpecializedLoan.md](Methadology/Evaluation/SpecializedLoan.md) — credit-domain context and constraints
- [Questions_Dataset_First.json](Methadology/Evaluation/Questions_Dataset_First.json) — 40 single-task and interpolation questions
- [Questios_Dataset_Second.json](Methadology/Evaluation/Questios_Dataset_Second.json) — 60 combined reasoning questions
- [System_Detect.json](Methadology/Evaluation/System_Detect.json) — system-level model detection output
- [Evaluation.pdf](Methadology/Evaluation/Evaluation.pdf) — evaluation report
- [Bachelor Thesis.pdf](Bachelor%20Thesis%20/Bachelor_Thesis.pdf) — thesis document
- Architecture images: [original system](Methadology/Pipeline/Archeticture_V1.png), [KGVS 1](Methadology/Pipeline/Archeticture_V2.png), [KGVS 2](Methadology/Pipeline/Archeticture_V3.png)

## Setup

### 1. Create a Python environment

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install python-dotenv openai neo4j langgraph langchain-core langchain-ollama langchain-openai langchain-google-genai langchain-groq langchain-mistralai pydantic reportlab jupyter
```

The local baselines also need `torch transformers sentencepiece`.

### 2. Start Neo4j (original system only)

Start a local or remote Neo4j instance and ensure the credit-score knowledge graph is loaded.

### 3. Configure environment variables

Create a `.env` file inside `Methadology/`:

```env
NEO4J_URI=neo4j://127.0.0.1:7687
NEO4J_USER=neo4j
NEO4J_PASSWORD=your_password

LLM_MODELS=groq:openai/gpt-oss-120b,gemini:gemini-3.5-flash-lite,openrouter:nvidia/nemotron-3.5-lightning:free
GROQ_API_KEY=your_groq_key
GEMINI_API_KEY=your_gemini_key
OPENROUTER_API_KEY=your_openrouter_key
```

Both systems use only the models in `LLM_MODELS`, and each listed model needs its key. Order matters:

- **First model:** extraction, canonicalization, constraint check and verification. The RAGTruth runner uses one model for every step, chosen with `--model`.
- **Second model:** logic check, fallback for the constraint check, and the default answering model.

The results in the thesis were produced with GPT-4.1, GLM-4.7, Llama 3.3 70B and Mistral Large, so new runs are not directly comparable with them.

`Methadology/llm_models.py` connects to the models.

### 4. Run the notebook of the original system

```bash
jupyter notebook Methadology/Pipeline/notebooks/01_run_one_question.ipynb
```

Run the cells in order. The pipeline expects:

1. A running Neo4j database
2. API credentials for configured hosted models
3. The knowledge graph and its relationship constraints

## General Limitations

- A verdict is only as good as the source and the extracted facts.
- `UNVERIFIABLE` means that no decision was possible. It does not prove that a claim is false.
- KGVS 1 and KGVS 2 were tested on 1,068 answers from two public datasets, with one LLM. For KGVS 2, only 198 of them are an independent test.
- The credit-score table is the thesis's own. Its values should be reviewed by an expert before real use.

## Next Steps

1. Compare KGVS with a similar system that checks facts one by one, such as RefChecker.
2. Test KGVS 2 on a further dataset that had no influence on its design.
3. Reduce the number of LLM requests per answer.

## Citation

If you use this methodology in academic work, cite the accompanying bachelor thesis:

```bibtex
@thesis{kgvs_bachelor_thesis,
  title  = {LLM Hallucination Detection via Knowledge Augmentation},
  author = {Mohammed Mahmoud Elnaggar},
  school = {Bachelor Thesis},
  year   = {2026}
}
```
