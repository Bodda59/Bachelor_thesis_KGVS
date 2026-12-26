"""Test 4: LettuceDetect, a small model trained on RAGTruth's training answers (MIT license).

    python run_ragtruth.py --method lettucedetect --limit 22

It marks every word of the answer as supported or not. Input as in its own code: RAGTruth's
prompt and the answer, shortened to 4,096 tokens on the side of the prompt. An answer is
hallucinated if any word is marked.
The model (0.6 GB) is loaded from Hugging Face once; python trained_detector.py downloads it.
"""
MODEL = "KRLabsOrg/lettucedect-base-modernbert-en-v1"
VERSION = "1"


def load_detector(offline=True):
    """Return detect(prompt, answer) -> [(start, end)]. Runs on this computer."""
    import torch
    from transformers import AutoModelForTokenClassification, AutoTokenizer
    try:
        tok = AutoTokenizer.from_pretrained(MODEL, local_files_only=offline)
        model = AutoModelForTokenClassification.from_pretrained(MODEL, local_files_only=offline)
    except OSError:
        raise SystemExit(f"{MODEL} is not on this computer. Download it (0.6 GB): python trained_detector.py")
    device = "mps" if torch.backends.mps.is_available() else "cuda" if torch.cuda.is_available() else "cpu"
    model = model.float().eval().to(device)

    def detect(prompt, answer):
        enc = tok(prompt, answer, truncation="only_first", max_length=4096,
                  return_offsets_mapping=True, return_tensors="pt")
        offsets, parts = enc.pop("offset_mapping")[0].tolist(), enc.sequence_ids(0)
        with torch.no_grad():
            marks = model(**enc.to(device)).logits[0].argmax(-1).tolist()
        return join([tuple(o) for o, part, mark in zip(offsets, parts, marks) if part == 1 and mark == 1], answer)
    return detect


def join(spans, answer):
    """Neighbouring marked words, with only spaces between them, become one span."""
    out = []
    for a, b in spans:
        if a == b:
            continue
        if out and not answer[out[-1][1]:a].strip():
            out[-1] = (out[-1][0], b)
        else:
            out.append((a, b))
    return out


def trained(ex, detect):
    spans = detect(ex["prompt"], ex["answer"])
    return {"hallucinated": bool(spans), "spans": spans}


if __name__ == "__main__":
    load_detector(offline=False)
    print(f"{MODEL} is ready.")
