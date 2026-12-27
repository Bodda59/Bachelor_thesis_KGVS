"""Writes docs/KGVS_Test_Plan.pdf.  Run: python docs/make_test_plan.py"""
from pathlib import Path

from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import cm
from reportlab.platypus import (CondPageBreak, KeepTogether, ListFlowable, ListItem, Paragraph, SimpleDocTemplate,
                                Spacer, Table, TableStyle)

INK, BLUE, SOFT, LINE = (colors.HexColor(c) for c in ("#1d2430", "#1f4e8c", "#eef3f9", "#c5cedb"))
base = ParagraphStyle("base", fontName="Helvetica", fontSize=10, leading=14.5, textColor=INK, alignment=TA_LEFT)
P = {"p": ParagraphStyle("p", base, spaceAfter=7),
     "title": ParagraphStyle("title", base, fontName="Helvetica-Bold", fontSize=21, leading=26, textColor=BLUE, spaceAfter=4),
     "sub": ParagraphStyle("sub", base, fontSize=11, textColor=colors.HexColor("#56606e"), spaceAfter=14),
     "h1": ParagraphStyle("h1", base, fontName="Helvetica-Bold", fontSize=14.5, leading=19, textColor=BLUE, spaceBefore=12, spaceAfter=6),
     "h2": ParagraphStyle("h2", base, fontName="Helvetica-Bold", fontSize=10.5, spaceBefore=5, spaceAfter=3),
     "cell": ParagraphStyle("cell", base, fontSize=8.8, leading=11.8),
     "head": ParagraphStyle("head", base, fontName="Helvetica-Bold", fontSize=8.8, leading=11.8, textColor=colors.white),
     "code": ParagraphStyle("code", base, fontName="Courier", fontSize=8.4, leading=12)}
story = []
W = A4[0] - 4 * cm


def h1(t): story.extend([CondPageBreak(5 * cm), Paragraph(t, P["h1"])])
def h2(t): story.extend([CondPageBreak(2.5 * cm), Paragraph(t, P["h2"])])
def p(t): story.append(Paragraph(t, P["p"]))


def bullets(*items):
    story.append(ListFlowable([ListItem(Paragraph(i, base), leftIndent=14, spaceAfter=3) for i in items],
                              bulletType="bullet", bulletFontSize=7, bulletOffsetY=-2, leftIndent=14))
    story.append(Spacer(1, 6))


def table(rows, widths, numeric=()):
    data = [[Paragraph(str(c), P["head" if i == 0 else "cell"]) for c in r] for i, r in enumerate(rows)]
    t = Table(data, colWidths=[w * W for w in widths], repeatRows=1)
    t.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, 0), BLUE), ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, SOFT]),
                           ("LINEBELOW", (0, 0), (-1, -1), 0.4, LINE), ("VALIGN", (0, 0), (-1, -1), "TOP"),
                           ("TOPPADDING", (0, 0), (-1, -1), 4), ("BOTTOMPADDING", (0, 0), (-1, -1), 5)]))
    story.extend([KeepTogether(t), Spacer(1, 10)])


def code(*lines):
    t = Table([[Paragraph("<br/>".join(l.replace(" ", "&nbsp;") for l in lines), P["code"])]], colWidths=[W])
    t.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), SOFT), ("LEFTPADDING", (0, 0), (-1, -1), 8),
                           ("TOPPADDING", (0, 0), (-1, -1), 5), ("BOTTOMPADDING", (0, 0), (-1, -1), 6)]))
    story.extend([KeepTogether(t), Spacer(1, 9)])


story += [Paragraph("KGVS test plan", P["title"]),
          Paragraph("Five tests for the thesis and the paper. Written on 23 December 2026. Test 1 was shortened to 396 answers and test 5 was added the same day.", P["sub"])]
p("KGVS takes the facts out of an answer, checks them against a knowledge graph and the source text, and flags the "
  "answer as hallucinated if any fact is wrong or unsupported. These five tests measure how well it does this, "
  "compared with other methods, and which parts of it matter. The version under test is frozen: the runner refuses "
  "to start the test set if the code of KGVS or the baselines has changed.")
table([["Test", "Question it answers", "Data", "Main result"],
       ["1. RAGTruth", "Does KGVS find hallucinations better than the judge and RAG + NLI?", "396 answers with human labels", "F1 table with 95% intervals"],
       ["2. Ablations", "Which parts of KGVS help?", "The same 396 answers", "F1 without each part"],
       ["3. Explanations", "Do people agree with KGVS's verdicts and reasons?", "100 facts, two raters", "Agreement and Cohen's kappa"],
       ["4. Trained detector", "How far is KGVS from a model trained on RAGTruth?", "The same 396 answers", "F1 of LettuceDetect"],
       ["5. LLM with and without KGVS", "Does KGVS improve the LLM?", "QAGS-C and QAGS-X, 474 news summaries, and RAGTruth", "Gain in balanced accuracy"]],
      [.17, .37, .25, .21])

h1("Rules for all tests")
p("These rules are fixed now, so the results cannot influence them.")
bullets("<b>Main measure:</b> F1 on whole answers (does this answer contain a hallucination?) on the 396 answers of test 1.",
        "<b>Main comparison:</b> KGVS against the judge and RAG + NLI. All other numbers are secondary.",
        "<b>Fixed settings:</b> no tuning on test data. RAG + NLI flags a sentence above the default threshold of 0.5.",
        "<b>Scores stay closed</b> until all methods of a test are finished. The scoring script asks for <font face='Courier'>--open</font> and refuses if a method is incomplete.",
        "<b>All results are reported,</b> also the ones where KGVS loses.",
        "<b>If KGVS is changed</b> after the scores are opened, it needs answers that were not used here for a new test.")
story.append(CondPageBreak(9 * cm))
h2("Measures")
table([["Measure", "Meaning"],
       ["Precision", "Of the answers a method flagged, how many are really hallucinated"],
       ["Recall", "Of the hallucinated answers, how many the method flagged"],
       ["F1", "One number that combines precision and recall"],
       ["False alarm rate", "Share of correct answers that were flagged"],
       ["Balanced accuracy", "Mean of the recall and the share of correct answers passed. Flagging everything gives only 50"],
       ["Span F1", "Overlap between the words a method marks and the words people marked"],
       ["95% interval", "Range in which F1 plausibly lies. Whole sources are resampled, because six answers share one source"],
       ["p-value", "Tests the F1 difference to KGVS on the same answers, with Holm's correction because several methods are compared"]],
      [.22, .78])
p("Every table also has a line for <b>flagging everything</b>. A method that does not beat this line has not learned to separate good from bad answers.")

h1("Test 1: RAGTruth, the main test")
p("RAGTruth is a public dataset of answers written by six language models. People marked every hallucinated part. "
  "The sample has 22 sources for each of three tasks (question answering, summaries, and descriptions of structured data), with "
  "six answers per source: 396 answers from the official test split, drawn with a fixed random seed.")
table([["Method", "How it decides", "Sees the source"],
       ["KGVS", "Checks each fact against the graph and the source, then code checks evidence and numbers", "Yes"],
       ["LLM as a judge", "One prompt with the source and the answer", "Yes"],
       ["RAG + NLI", "Finds the best passages for each sentence and tests with a small model whether they support it", "Yes"]],
      [.2, .58, .22])
p("KGVS and the judge use the same language model, gemini-3.5-flash-lite. RAG + NLI uses a DeBERTa model on this computer.")
h2("Score, when all methods are finished")
code("python score.py results/test_gemini_kgvs.jsonl results/test_gemini_judge.jsonl \\",
     "  results/test_local_nli.jsonl \\",
     "  --limit 22 --open --latex table1.tex")
p("<font face='Courier'>--limit 22</font> keeps only the planned 396 answers, because the RAG + NLI file holds 900.")

h1("Test 2: ablations")
p("An ablation removes one part and measures the result again. If F1 falls, the part helps. If it does not, the paper has to say so.")
table([["Variant", "What is removed", "Needs new requests"],
       ["Text only", "The graph: the verifier sees only the source text. Matching names to the graph and the value check then have nothing to use", "Yes, a full run"],
       ["Graph only", "The source text: the verifier sees only the graph", "Yes, a full run"],
       ["No logic check", "The search for contradictions inside the answer", "No"],
       ["No value check", "The comparison of numbers, yes/no values and opening hours in code", "No"],
       ["No evidence check", "The rule that accepted facts need evidence that exists, and its exception for general remarks", "No"],
       ["No code checks", "Both code checks above", "No"],
       ["First check only", "The second look and all code checks", "No"]], [.22, .55, .23])
p("KGVS saves the verdict from before each check, so five variants are computed from the results of test 1.")
code("python ablations.py results/test_gemini_kgvs.jsonl \\",
     "  --with results/test_gemini_kgvs-text-only.jsonl \\",
     "  results/test_gemini_kgvs-graph-only.jsonl --open --latex table2.tex")
p("<b>Text only</b> shows whether the graph adds anything, and <b>graph only</b> whether the source text does. Both are new runs, so small differences can also come from the model answering slightly differently.")
p("One limit: these five variants show the effect on the final verdict. They do not show how the model would have answered if the part had never existed.")

h1("Test 3: do people agree with the explanations?")
p("KGVS gives evidence and a reason for every verdict, which the baselines do only partly or not at all. This test checks whether these reasons are good.")
bullets("100 facts from the finished run of test 1: 50 that KGVS flagged and 50 it accepted, at most one per answer.",
        "Two raters work alone, each with their own page in the browser. They do not see RAGTruth's labels.",
        "Three questions per fact: Is the verdict right? Does the evidence justify it? Is the fact supported, contradicted, or not in the source?",
        "Reported: the share of positive ratings, the agreement of both raters, and Cohen's kappa, which corrects for agreement by chance.")
code("python rating.py sample results/test_gemini_kgvs.jsonl",
     "python rating.py score rating/rater_1.csv rating/rater_2.csv")
p("The first command also writes a page with 50 wrong verdicts of KGVS. Reading them and choosing a reason for each gives the error analysis of the paper. "
  "That page does show the human labels, so a rater should open it only after finishing the 100 facts. The 50/50 split means the ratings describe the two groups, not the average KGVS verdict.")

h1("Test 4: a detector trained on RAGTruth")
p("LettuceDetect is a small public model trained on the 15,090 training answers of RAGTruth. It learned from thousands of labelled examples of this dataset; KGVS is not trained at all. "
  "It shows how large the distance to a trained method is, and it is reported in a separate table for this reason.")
bullets("Model: lettucedect-base-modernbert-en-v1, MIT license, 0.6 GB. Runs on this computer without requests.",
        "Its authors report an F1 of 76.1 on the full test split of 2,700 answers. Our number will differ, because we use fewer answers.")
code("python score.py results/test_gemini_kgvs.jsonl results/test_local_lettucedetect.jsonl \\",
     "  --limit 22 --open")

h1("Test 5: does KGVS improve the LLM?")
p("The LLM alone is compared with the same LLM plus KGVS, on two more public datasets. \"Alone\" is the judge: one prompt with the source and the answer. "
  "Both sides use the same model, so the difference shows what the KGVS pipeline adds. The GraphEval paper (Sansford et al., 2024) tests its method in the same way, with and without it.")
table([["Dataset", "Summaries", "Articles from", "Average length"],
       ["QAGS-C", "235", "CNN/DailyMail", "49 words"],
       ["QAGS-X", "239", "XSum", "18 words"]], [.22, .2, .34, .24])
bullets("<b>Data:</b> all 474 summaries of QAGS (Wang et al., 2020), written by two older summarization models.",
        "<b>Labels:</b> three people judged each sentence and the majority counts. A summary is correct only if all its sentences are.",
        "<b>Main measure:</b> the gain in balanced accuracy, with KGVS minus alone, for each dataset with a 95% interval and a p-value.",
        "<b>Average gain:</b> Gemini on RAGTruth, QAGS-C and QAGS-X, weighted by the number of answers.",
        "<b>Row from another test:</b> RAGTruth with Gemini (test 1).",
        "<b>KGVS stays frozen,</b> also after the scores of test 1 are known. A gain near zero or below zero is reported too.")
code("python daily.py run gemini --only 5",
     "python qags.py --score --open --latex table5.tex")

h1("Requests and time")
p("The free limits decide the speed, not the computer. Gemini allows 500 requests per day for each project. "
  "KGVS numbers are estimates from the small runs, at about 6.5 requests per answer on RAGTruth.")
table([["Test", "Part", "Runs on", "Requests"],
       ["1", "Judge, 396 answers", "Gemini", "396"],
       ["1", "KGVS, 396 answers", "Gemini", "about 2,600"],
       ["1 and 4", "RAG + NLI and LettuceDetect", "This computer", "0 (finished)"],
       ["2", "Text only, 396 answers", "Gemini", "about 1,900"],
       ["2", "Graph only, 396 answers", "Gemini", "about 2,500"],
       ["2", "Other ablations", "Saved results", "0"],
       ["3", "Rating by two people", "Browser", "0"],
       ["5", "KGVS, 474 summaries", "Gemini", "about 3,100"],
       ["5", "LLM alone (judge), 474 summaries", "Gemini", "474"],
       ["<b>Total</b>", "", "", "<b>about 11,000</b>"]], [.12, .4, .22, .26])
p("With one free Gemini key, test 1 takes <b>about 6 to 7 days</b> and all Gemini parts <b>about 22 days</b>, with about 40 minutes of running per day. "
  "With a paid key it is probably a few days. Several keys must not be combined: Google's terms forbid getting around the limit.")

h1("Daily plan")
p("Every part continues where it stopped, so each day needs only the same commands. Progress is shown without any score.")
code("cd Methadology/KGVS_Dynamic", "",
     "# what is finished",
     "../venv/bin/python daily.py", "",
     "# Gemini with one key, after 10:00",
     "GEMINI_API_KEY_2= GEMINI_API_KEY_3= GEMINI_API_KEY_4= \\",
     "  caffeinate -i ../venv/bin/python daily.py run gemini")
table([["Day", "Gemini (500 requests per day)", "Next to it"],
       ["Done", "Test 1 and its scores", "Test 4, five ablations of test 2, rating pages of test 3"],
       ["1 to 9", "Test 2: text only, then graph only", "Test 3: both raters. Reading the 50 mistakes"],
       ["10 to 17", "Test 5: LLM alone, then KGVS", "Open test 2. Kappa for test 3. Tables for the thesis"],
       ["18", "Open test 5", "Last table for the thesis"]],
      [.12, .44, .44])
p("Gemini's limit resets at about 10:00 local time. "
  "<font face='Courier'>caffeinate</font> keeps the Mac awake; the laptop has to stay open and connected to power.")

h1("What the paper has to say openly")
bullets("The prompts and checks of KGVS were improved on 20 training answers of RAGTruth. No test answer was used.",
        "The plan first had 900 answers. It was cut to 396 on 23 December 2026 because of the request limits, before KGVS ran on any test answer. No answers are added after the scores are known.",
        "When the plan was cut, two scores were already open: LettuceDetect on all 900 answers and the judge with gpt-oss-120b on 88 answers. The scores of RAG + NLI were not open.",
        "The score of LettuceDetect (76.7 F1 on 900 answers) was opened on 23 December 2026, before KGVS ran on the test answers. KGVS was already frozen and stays unchanged.",
        "The text-only variant of test 2 was added on 26 December 2026, after the scores of test 1 and of the five computed variants were opened, and before it ran on any answer.",
        "A test with a second language model (gpt-oss-120b, 90 answers) was started and then removed on 26 December 2026, after the scores of test 1 were opened. The judge had finished and its score was open (F1 75.0). KGVS had not finished, and its scores were never opened. All results shown here therefore come from one language model.",
        "The score of KGVS was looked at five times during test 1, at 53, 58, 142, 221 and 257 of 396 answers. From the second look on, the baselines were also scored, only on the same answers (58 summaries, then 132 summaries with 10, 89 and 125 data-to-text answers). Their scores on the 396 answers stayed closed. KGVS was not changed afterwards, and the sample stays at 396.",
        "Test 5 was added on 23 December 2026, after that look at KGVS and before the final scores of test 1 were opened. KGVS had not run on QAGS.",
        "The score of the LLM alone on QAGS was opened on 26 December 2026, when KGVS had finished 9 of the 474 summaries. The score of KGVS on QAGS was looked at on 27 December 2026, at 86 of 474 summaries, all from QAGS-C, and again on the same day at 447 and at 473 of 474. Nothing is changed because of these looks, and all 474 summaries will be run.",
        "Test 5 was first planned as a comparison with a rebuilt GraphEval. This was changed the same day, before anything ran on QAGS. QAGS has only news summaries.",
        "20 of the 474 QAGS articles also appear in RAGTruth. None belongs to the 20 development answers, and one belongs to the 396 answers of test 1.",
        "SelfCheckGPT was first planned as another baseline. It was put on hold on 23 December 2026 and removed on 26 December 2026, after the scores of test 1 were opened. It never ran on a test answer, so no result was left out.",
        "KGVS is stricter than the human labels in some cases: it flags details that the source does not state but people accepted.",
        "KGVS needs about six to seven requests per answer, the judge one. The cost belongs in the results table.",
        "In small runs KGVS and the judge were close. KGVS may not have the best F1, and the plan is useful in that case too: tests 2 and 3 show what the parts of KGVS and the explanations add.",
        "A test of the domain rules on the 100 credit-score questions of the thesis was planned. It was removed on 26 December 2026, after the scores of test 1 were opened, and never ran in full: three questions (6, 53 and 58) had been used to check that it works. The effect of the domain rules is therefore not measured here.")


def footer(c, d):
    c.saveState()
    c.setFont("Helvetica", 8)
    c.setFillColor(colors.HexColor("#56606e"))
    c.drawString(2 * cm, 1.2 * cm, "KGVS test plan")
    c.drawRightString(A4[0] - 2 * cm, 1.2 * cm, f"Page {d.page}")
    c.restoreState()


out = Path(__file__).with_name("KGVS_Test_Plan.pdf")
SimpleDocTemplate(str(out), pagesize=A4, leftMargin=2 * cm, rightMargin=2 * cm, topMargin=1.8 * cm, bottomMargin=2 * cm,
                  title="KGVS test plan", author="Mohammed Elnaggar").build(story, onFirstPage=footer, onLaterPages=footer)
print(out)
