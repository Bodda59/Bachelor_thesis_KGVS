# KGVS: Finding Hallucinations in AI Answers

AI models sometimes write things that sound right but are wrong. These errors are called **hallucinations**.

**KGVS** (Knowledge-Grounded Verification System) finds them. It splits an answer into single facts, checks each fact against the source, and gives **evidence and a reason** for every decision. It needs no training data.

This is my bachelor thesis project at the German University in Cairo.

**Contents:** [Example](#example) · [How it works](#how-it-works) · [What is new](#what-is-new) · [How the project developed](#how-the-project-developed) · [Tests and results](#tests-and-results) · [Limits](#limits) · [Try it](#try-it) · [Learn more](#learn-more)

## Example

> **Source:** a restaurant record says `WiFi: no` and `Stars: 4.5`.<br>
> **AI answer:** "The restaurant is rated 4.5 stars and offers free WiFi."

| Fact in the answer | Evidence in the source | Result |
|---|---|---|
| Rated 4.5 stars | `Stars: 4.5` | ✅ Correct |
| Offers free WiFi | `WiFi: no` | ❌ Hallucination |

## How It Works

1. **Read the source** and turn it into a knowledge graph.
2. **Split the answer** into single facts.
3. **Ask an AI judge** which parts of the answer look doubtful.
4. **Check each fact** against the graph and the source text.
5. **Flag the answer** only if a fact fails the check **and** the judge doubts the same place.

<p align="center">
  <img src="Methadology/Pipeline/Archeticture_V3.png" alt="KGVS 2: an AI judge lists doubtful places, KGVS checks each fact against the graph and the source text, and an answer is flagged only if a rejected fact is also doubted by the judge" width="750">
</p>

## What Is New

**A rejected fact counts only if the AI judge doubts the same place in the answer.**

- **Two separate opinions.** The judge reads the whole answer, and the fact check looks up each fact in the source. Neither sees the other's first decision.
- **A fixed rule decides,** not another AI model. So every decision can be traced back to a fact, its evidence and a reason.
- **Doubts are used again.** If the judge doubts a fact that passed, KGVS checks it once more and rejects it only if the source contradicts it.

| Way of checking | Examples |
|---|---|
| One check | [GraphEval](https://arxiv.org/abs/2407.10793), [RefChecker](https://arxiv.org/abs/2405.14486), [LettuceDetect](https://arxiv.org/abs/2502.17125) |
| One step after the other | [TeQHallu](https://arxiv.org/abs/2609.05025), [MSA](https://arxiv.org/abs/2505.20880) |
| Separate signals, then combined | [HALO](https://arxiv.org/abs/2607.17883), [Z-FMN](https://arxiv.org/abs/2611.37979) |
| **Separate opinions that must agree on the same fact** | **KGVS** |

**Not new:** knowledge graphs, splitting answers into facts, AI judges, and combining several signals. The contribution is this rule and the tests of its effect. To the best of our knowledge, no earlier system uses it. We searched about 4,200 papers by keyword and checked the closest ones, but a search cannot prove that none exists.

## How the Project Developed

| Version | What it does | What we learned |
|---|---|---|
| **Original system** | Checks answers about credit scores against a fixed graph and domain rules | It works for one domain only |
| **KGVS 1** | Builds a graph from any source and checks each fact against the graph and the text | Too many correct answers are flagged |
| **KGVS 2** | Adds the AI judge, the agreement rule and the second check of doubted facts | Far fewer false alarms |

In the paper, KGVS 2 is called **KGVS** and KGVS 1 is called **KGVS-base**.

## Tests and Results

The systems were tested on **1,068 answers** from two public datasets in which people marked the errors: [RAGTruth](https://github.com/ParticleMedia/RAGTruth) (594 answers) and [QAGS](https://github.com/W4ngatang/qags) (474 news summaries).

| Test | Question | Answer |
|---|---|---|
| [1](#test-1-kgvs-against-the-ai-model-alone) | Is KGVS better than the AI model alone? | Yes on RAGTruth, about equal on QAGS |
| [2](#test-2-other-methods) | How does it compare with other methods? | Similar to a detector trained on this data |
| [3](#test-3-which-parts-of-kgvs-2-help) | Which parts of KGVS 2 help? | On RAGTruth, mostly the agreement rule |
| [4](#test-4-graph-or-text) | Does it need the graph or the text? | The text is essential, the graph's gain is not proven |

### Test 1: KGVS Against the AI Model Alone

All three systems use the same AI model (Gemini 3.5 Flash-Lite), so the difference comes from the method.

**Balanced accuracy** (50% = guessing, 100% = perfect):

| Dataset | Answers | AI model alone | KGVS 1 | KGVS 2 |
|---|---:|---:|---:|---:|
| **RAGTruth, new answers** ⭐ | 198 | 73.0% | 76.9% | **82.6%** |
| RAGTruth | 396 | 68.3% | 76.6% | **81.0%** |
| QAGS | 474 | **78.2%** | 72.4% | 77.3% |

⭐ The most important test: no version had seen these answers before. The other answers were also used to find the weaknesses of KGVS 1, so they are not independent proof for KGVS 2.

**What happened on the 198 new answers** (74 with hallucinations, 124 correct):

| | AI model alone | KGVS 1 | KGVS 2 |
|---|---:|---:|---:|
| Hallucinations found (higher is better) | **74 of 74** | 69 of 74 | 65 of 74 |
| Correct answers wrongly flagged (lower is better) | 67 of 124 | 49 of 124 | **28 of 124** |

**What this shows**

- **KGVS 2 is significantly better than the AI model alone on the new RAGTruth answers.** It raises less than half as many false alarms.
- **The price is a few missed errors.** The AI model alone finds more hallucinations, but it also flags more than half of the correct answers.
- **On QAGS, KGVS 2 is about equal to the AI model alone**, not better.
- **KGVS 2 is better than KGVS 1 on every dataset.** On the new answers, this gain narrowly misses statistical significance.

### Test 2: Other Methods

The same 396 RAGTruth answers for every method:

| Method | F1 | Balanced accuracy |
|---|---:|---:|
| **KGVS 2** (no training) | **77.5%** | **81.0%** |
| LettuceDetect (trained on this dataset) | 75.3% | 79.4% |
| **KGVS 1** (no training) | 73.4% | 76.6% |
| AI model alone | 67.7% | 68.3% |
| Passage search + NLI model | 63.8% | 64.6% |

KGVS 2 was designed after looking at errors on these answers, so this does not prove that it is better than LettuceDetect. It shows that KGVS reaches a similar level **without training a model**.

### Test 3: Which Parts of KGVS 2 Help?

One part was removed at a time (balanced accuracy):

| Version | RAGTruth, new ⭐ | RAGTruth | QAGS-C | QAGS-X |
|---|---:|---:|---:|---:|
| **KGVS 2** | **82.6%** | **81.0%** | **78.1%** | **76.6%** |
| Without the agreement rule | 76.6% | 74.6% | 76.3% | 75.7% |
| Without the second check of doubted facts | 81.5% | 80.5% | 74.5% | 73.4% |
| Without the new logic rule | 82.6% | 80.7% | 78.1% | 76.6% |

The agreement rule matters most on RAGTruth, and the second check matters most on QAGS. The new logic rule changes almost nothing.

### Test 4: Graph or Text?

This was tested with KGVS 1 on 396 RAGTruth answers:

| Evidence | Balanced accuracy |
|---|---:|
| **Graph and text** | **76.6%** |
| Text only | 74.0% |
| Graph only | 56.4% |

The source text is essential. The extra gain from the graph is small and not significant. [More small tests](docs/DETAILS.md#results-of-kgvs-1) of KGVS 1 found no other part with a proven effect.

## Limits

- All results use one AI model and two datasets, and only the 198 new answers are an independent test.
- The agreement rule has not yet been compared with an AI model that makes the final decision.
- KGVS 2 has not been tested without the graph.
- KGVS needs several AI requests per answer, while the AI model alone needs one.
- KGVS 2 cannot find an error that the judge does not notice, unless it breaks a rule set for the domain.

## Try It

A small web app runs KGVS 1 on your own texts. After the [setup](docs/DETAILS.md#setup):

```bash
cd Methadology/KGVS_App
python server.py
```

Then open <http://127.0.0.1:8765>, paste a source and an answer, and see the result for every fact.

## Learn More

| | |
|---|---|
| [Interactive presentation](Methadology/KGVS_Meeting.pdf) | The whole project in pictures. Download it and click through the pages |
| [Short report](Methadology/KGVS_Report.pdf) | The method and all result tables on 5 pages |
| [Technical details](docs/DETAILS.md) | Every stage, all tests and full results, setup |
| [KGVS 2](Methadology/KGVS_Dynamic/docs/KGVS_V2.md) | Why it was built and how it was tested |
| [Code](Methadology/KGVS_Dynamic) | [KGVS 1](Methadology/KGVS_Dynamic/kgvs_dynamic.py) and [KGVS 2](Methadology/KGVS_Dynamic/kgvs_v2.py) |
| [Saved results](Methadology/KGVS_Dynamic/results) | The decision for every tested answer |
| [Paper draft](Research_Paper_Draft) | The research paper, still being written |
| [Original system](docs/DETAILS.md#original-system-credit-scoring) | The first version, made for credit scoring |

## Citation

If you use this methodology in academic work, cite the accompanying bachelor thesis:

```bibtex
@thesis{kgvs_bachelor_thesis,
  title  = {LLM Hallucination Detection via Knowledge-Grounded Fact Verification},
  author = {Mohammed Mahmoud Elnaggar},
  school = {Bachelor Thesis},
  year   = {2026}
}
```
