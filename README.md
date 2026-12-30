# KGVS: Finding Hallucinations in AI Answers

AI models sometimes write things that sound right but are wrong. These errors are called **hallucinations**.

**KGVS** (Knowledge-Grounded Verification System) finds them. It splits an answer into single facts, checks each fact against the source, and gives **evidence and a reason** for every decision. It needs no training data.

This is my bachelor thesis project at the German University in Cairo.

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

There are two versions. **KGVS 1** checks the facts without a judge. **KGVS 2** adds the judge and fixes the main errors found in KGVS 1.

## Results

The systems were tested on **1,068 answers** from two public datasets in which people marked the errors: [RAGTruth](https://github.com/ParticleMedia/RAGTruth) and [QAGS](https://github.com/W4ngatang/qags). The three systems in the next two tables use the same AI model (Gemini 3.5 Flash-Lite), so the difference comes from the method.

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

### What We Learned

- **KGVS 2 is significantly better than the AI model alone on the new RAGTruth answers.** It raises less than half as many false alarms.
- **The price is a few missed errors.** The AI model alone finds more hallucinations, but it also flags more than half of the correct answers.
- **On QAGS, KGVS 2 is about equal to the AI model alone**, not better.
- **KGVS 2 is better than KGVS 1 on every dataset.** On the new answers, this gain narrowly misses statistical significance.
- **The source text is essential.** In KGVS 1, the graph alone was not enough, and the extra gain from the graph was small and not significant.

### Compared with Other Methods

KGVS 1 on the same 396 RAGTruth answers:

| Method | F1 | Balanced accuracy |
|---|---:|---:|
| LettuceDetect (trained on this dataset) | **75.3%** | **79.4%** |
| **KGVS 1** (no training) | 73.4% | 76.6% |
| AI model alone | 67.7% | 68.3% |
| Passage search + NLI model | 63.8% | 64.6% |

KGVS 1 is significantly better than the two other methods without training on this dataset. The difference to LettuceDetect is not significant.

## Limits

- All results use one AI model and two datasets.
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
| [Technical details](docs/DETAILS.md) | Every stage, all tests and full results, setup |
| [KGVS 2](Methadology/KGVS_Dynamic/docs/KGVS_V2.md) | Why it was built and how it was tested |
| [Code](Methadology/KGVS_Dynamic) | [KGVS 1](Methadology/KGVS_Dynamic/kgvs_dynamic.py) and [KGVS 2](Methadology/KGVS_Dynamic/kgvs_v2.py) |
| [Saved results](Methadology/KGVS_Dynamic/results) | The decision for every tested answer |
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
