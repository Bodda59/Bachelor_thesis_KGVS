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
          Paragraph("Seven tests for the thesis and the paper. Written on 23 December 2026. Test 1 was shortened to 396 answers and test 7 was added the same day.", P["sub"])]
p("<b>On hold:</b> SelfCheckGPT waits for the professor's decision. The program skips it in tests 1 and 3, and the requests and days below do not count it. "
  "The decision has to be made before the scores of test 1 are opened.")
p("KGVS takes the facts out of an answer, checks them against a knowledge graph and the source text, and flags the "
  "answer as hallucinated if any fact is wrong or unsupported. These seven tests measure how well it does this, "
  "compared with other methods, and which parts of it matter. The version under test is frozen: the runner refuses "
  "to start the test set if the code of KGVS or the baselines has changed.")
table([["Test", "Question it answers", "Data", "Main result"],
       ["1. RAGTruth", "Does KGVS find hallucinations better than the judge, SelfCheckGPT and RAG + NLI?", "396 answers with human labels", "F1 table with 95% intervals"],
       ["2. Ablations", "Which parts of KGVS help?", "The same 396 answers", "F1 without each part"],
       ["3. Credit scoring", "What do the domain rules add?", "200 answers to the 100 thesis questions, labelled by code", "F1 with and without rules"],
       ["4. Explanations", "Do people agree with KGVS's verdicts and reasons?", "100 facts, two raters", "Agreement and Cohen's kappa"],
       ["5. Trained detector", "How far is KGVS from a model trained on RAGTruth?", "The same 396 answers", "F1 of LettuceDetect"],
       ["6. Second model", "Does the result hold with another LLM?", "90 of the 396 answers", "F1 of KGVS and the judge"],
       ["7. LLM with and without KGVS", "Does KGVS improve the LLM?", "QAGS-C and QAGS-X, 474 news summaries, and RAGTruth", "Gain in balanced accuracy"]],
      [.17, .37, .25, .21])

h1("Rules for all tests")
p("These rules are fixed now, so the results cannot influence them.")
bullets("<b>Main measure:</b> F1 on whole answers (does this answer contain a hallucination?) on the 396 answers of test 1.",
        "<b>Main comparison:</b> KGVS against the judge, SelfCheckGPT and RAG + NLI. All other numbers are secondary.",
        "<b>Fixed settings:</b> no tuning on test data. SelfCheckGPT and RAG + NLI flag a sentence above the default threshold of 0.5.",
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
       ["SelfCheckGPT (on hold)", "Compares each sentence with 20 extra answers to the same prompt. Scored by the authors' own package and model", "Only while writing them"],
       ["RAG + NLI", "Finds the best passages for each sentence and tests with a small model whether they support it", "Yes"]],
      [.2, .58, .22])
p("KGVS, the judge and the extra answers of SelfCheckGPT use the same language model, gemini-3.5-flash-lite. RAG + NLI and the scoring of SelfCheckGPT use DeBERTa models on this computer. SelfCheckGPT is the original package (version 0.1.7) in its NLI variant, which its authors recommend, with 20 extra answers as in their paper.")
h2("Score, when all methods are finished")
code("python score.py results/test_gemini_kgvs.jsonl results/test_gemini_judge.jsonl \\",
     "  results/test_local_nli.jsonl \\",
     "  --limit 22 --open --latex table1.tex")
p("If SelfCheckGPT is used, <font face='Courier'>results/test_local_selfcheck-nli.jsonl</font> is added. <font face='Courier'>--limit 22</font> keeps only the planned 396 answers, because the RAG + NLI file holds 900.")

h1("Test 2: ablations")
p("An ablation removes one part and measures the result again. If F1 falls, the part helps. If it does not, the paper has to say so.")
table([["Variant", "What is removed", "Needs new requests"],
       ["Graph only", "The source text: the verifier sees only the graph", "Yes, a full run"],
       ["No logic check", "The search for contradictions inside the answer", "No"],
       ["No value check", "The comparison of numbers, yes/no values and opening hours in code", "No"],
       ["No evidence check", "The rule that accepted facts need evidence that exists, and its exception for general remarks", "No"],
       ["No code checks", "Both code checks above", "No"],
       ["First check only", "The second look and all code checks", "No"]], [.22, .55, .23])
p("KGVS saves the verdict from before each check, so five variants are computed from the results of test 1.")
code("python ablations.py results/test_gemini_kgvs.jsonl \\",
     "  --with results/test_gemini_kgvs-graph-only.jsonl --open --latex table2.tex")
p("One limit: these five variants show the effect on the final verdict. They do not show how the model would have answered if the part had never existed.")

h1("Test 3: credit scoring")
p("This test repairs the evaluation of the thesis. The 100 questions stay, but the labels no longer come from one person, and the baselines run on the same answers.")
h2("What changes")
bullets("<b>Answers are written again and saved.</b> The old answers were not kept, only their counts.",
        "<b>Two conditions per question.</b> In <i>full</i>, the answering model sees every table row it needs. In <i>partial</i>, half of these rows are missing, "
        "as when retrieval fails, and it gives its best estimate. This produces natural mistakes. All checking methods see the full rows.",
        "<b>Labels are computed.</b> Code compares each value with the table, so the same answers always get the same labels.")
h2("When is a value right?")
table([["Score asked", "Right value"],
       ["Listed, such as 630", "Exactly the value in the table"],
       ["Between two listed scores, such as 633", "A number between the two neighbours, or the text value of one of them. The risk tier follows its fixed ranges"],
       ["Outside 300 to 850, such as 900", "Only \"not available\""]], [.36, .64])
p("These reading rules are part of the source text, so every method knows them. 77 of the 100 questions ask about a score that is not listed.")
p("KGVS runs twice: with and without its domain rules. The rules know limits, such as allowed loan terms, percentage ranges and tier borders, "
  "but never the values of the table. The difference between both runs is what the symbolic part adds.")
code("python score.py results/credit_*.jsonl --open")
p("<b>Two notes on the table.</b> It comes from the context in the original notebook. SpecializedLoan.md has other interest rates for 48 of the 111 scores and is not used. "
  "Also, the interest rate rises slightly at 370, 440 and 455, so the claim that it always falls is left out of the source and the rules.")

h1("Test 4: do people agree with the explanations?")
p("KGVS gives evidence and a reason for every verdict, which the baselines do only partly or not at all. This test checks whether these reasons are good.")
bullets("100 facts from the finished run of test 1: 50 that KGVS flagged and 50 it accepted, at most one per answer.",
        "Two raters work alone, each with their own page in the browser. They do not see RAGTruth's labels.",
        "Three questions per fact: Is the verdict right? Does the evidence justify it? Is the fact supported, contradicted, or not in the source?",
        "Reported: the share of positive ratings, the agreement of both raters, and Cohen's kappa, which corrects for agreement by chance.")
code("python rating.py sample results/test_gemini_kgvs.jsonl",
     "python rating.py score rating/rater_1.csv rating/rater_2.csv")
p("The first command also writes a page with 50 wrong verdicts of KGVS. Reading them and choosing a reason for each gives the error analysis of the paper. "
  "That page does show the human labels, so a rater should open it only after finishing the 100 facts. The 50/50 split means the ratings describe the two groups, not the average KGVS verdict.")

h1("Test 5: a detector trained on RAGTruth")
p("LettuceDetect is a small public model trained on the 15,090 training answers of RAGTruth. It learned from thousands of labelled examples of this dataset; KGVS is not trained at all. "
  "It shows how large the distance to a trained method is, and it is reported in a separate table for this reason.")
bullets("Model: lettucedect-base-modernbert-en-v1, MIT license, 0.6 GB. Runs on this computer without requests.",
        "Its authors report an F1 of 76.1 on the full test split of 2,700 answers. Our number will differ, because we use fewer answers.")
code("python score.py results/test_gemini_kgvs.jsonl results/test_local_lettucedetect.jsonl \\",
     "  --limit 22 --open")

h1("Test 6: a second language model")
p("KGVS and the judge run again with gpt-oss-120b on 90 of the 396 answers (5 sources per task). If KGVS and the judge come out in the same order as with Gemini, the result does not depend on one model. "
  "With 90 answers the intervals are wide, so this test shows a direction and not a proof.")
code("python score.py results/test_groq_kgvs.jsonl results/test_groq_judge.jsonl --open",
     "python score.py results/test_gemini_kgvs.jsonl results/test_gemini_judge.jsonl \\",
     "  results/test_groq_kgvs.jsonl --open --partial")
p("The second command shows Gemini's results on the same 90 answers.")

h1("Test 7: does KGVS improve the LLM?")
p("The LLM alone is compared with the same LLM plus KGVS, on two more public datasets. \"Alone\" is the judge: one prompt with the source and the answer. "
  "Both sides use the same model, so the difference shows what the KGVS pipeline adds. The GraphEval paper (Sansford et al., 2024) tests its method in the same way, with and without it.")
table([["Dataset", "Summaries", "Articles from", "Average length"],
       ["QAGS-C", "235", "CNN/DailyMail", "49 words"],
       ["QAGS-X", "239", "XSum", "18 words"]], [.22, .2, .34, .24])
bullets("<b>Data:</b> all 474 summaries of QAGS (Wang et al., 2020), written by two older summarization models.",
        "<b>Labels:</b> three people judged each sentence and the majority counts. A summary is correct only if all its sentences are.",
        "<b>Main measure:</b> the gain in balanced accuracy, with KGVS minus alone, for each dataset with a 95% interval and a p-value.",
        "<b>Average gain:</b> Gemini on RAGTruth, QAGS-C and QAGS-X, weighted by the number of answers.",
        "<b>Rows from other tests:</b> RAGTruth with Gemini (test 1) and with gpt-oss-120b (test 6, 90 answers, not in the average).",
        "<b>KGVS stays frozen,</b> also after the scores of test 1 are known. A gain near zero or below zero is reported too.")
code("python daily.py run gemini --only 7",
     "python qags.py --score --open --latex table7.tex")

h1("Requests and time")
p("The free limits decide the speed, not the computer. Gemini allows 500 requests per day for each project, and Groq about 100. "
  "KGVS numbers are estimates from the small runs, at about 6.5 requests per answer on RAGTruth and 4 on credit scoring.")
table([["Test", "Part", "Runs on", "Requests"],
       ["1", "Judge, 396 answers", "Gemini", "396"],
       ["1", "SelfCheckGPT, 20 extra answers for 66 sources", "Gemini", "on hold (1,320)"],
       ["1", "KGVS, 396 answers", "Gemini", "about 2,600"],
       ["1 and 5", "RAG + NLI and LettuceDetect", "This computer", "0 (finished)"],
       ["2", "Graph only, 396 answers", "Gemini", "about 2,500"],
       ["2", "Other ablations", "Saved results", "0"],
       ["3", "Writing 200 answers", "Gemini", "200"],
       ["3", "Judge", "Gemini", "200"],
       ["3", "SelfCheckGPT, 5 extra answers per question", "Gemini", "on hold (1,000)"],
       ["3", "KGVS with and without rules", "Gemini", "about 1,800"],
       ["4", "Rating by two people", "Browser", "0"],
       ["6", "Judge and KGVS, 90 answers", "Groq", "about 680"],
       ["7", "KGVS, 474 summaries", "Gemini", "about 3,100"],
       ["7", "LLM alone (judge), 474 summaries", "Gemini", "474"],
       ["<b>Total</b>", "", "", "<b>about 11,300 Gemini and 680 Groq</b>"]], [.12, .4, .22, .26])
p("With one free Gemini key, test 1 takes <b>about 6 to 7 days</b> and all Gemini parts <b>about 24 days</b>, with about 40 minutes of running per day. SelfCheckGPT would add about 5 days, 3 of them in test 1. "
  "With a paid key it is probably a few days. Several keys must not be combined: Google's terms forbid getting around the limit.")

h1("Daily plan")
p("Every part continues where it stopped, so each day needs only the same commands. Progress is shown without any score.")
code("cd Methadology/KGVS_Dynamic", "",
     "# what is finished",
     "../venv/bin/python daily.py", "",
     "# Gemini with one key, after 10:00",
     "GEMINI_API_KEY_2= GEMINI_API_KEY_3= GEMINI_API_KEY_4= \\",
     "  caffeinate -i ../venv/bin/python daily.py run gemini", "",
     "# Groq with one key, around 21:00",
     "GROQ_API_KEY_2= caffeinate -i ../venv/bin/python daily.py run groq")
table([["Day", "Gemini (500 requests per day)", "Next to it"],
       ["1", "Test 1: judge, then KGVS starts", "Groq: test 6 each evening, about 6 days"],
       ["2 to 6", "Test 1: KGVS", "Decide on SelfCheckGPT. Find two raters for test 4"],
       ["7", "Test 1 is finished. <b>Open the scores of test 1</b>", "Test 4: make the rating pages. Both raters start. Open test 6"],
       ["7 to 11", "Test 3: answers and all methods", "Then <font face='Courier'>daily.py run local</font> for RAG + NLI"],
       ["12 to 16", "Test 2: graph only", "Open test 3. Kappa for test 4, reading the 50 mistakes"],
       ["17 to 24", "Test 7: LLM alone, then KGVS", "Open test 2. Tables for the thesis"],
       ["25", "Open test 7", "Last table for the thesis"]],
      [.12, .44, .44])
p("Gemini's limit resets at about 10:00 local time. Groq seems to give requests back one by one over 24 hours, so once a day is enough. "
  "<font face='Courier'>caffeinate</font> keeps the Mac awake; the laptop has to stay open and connected to power.")

h1("What the paper has to say openly")
bullets("The prompts and checks of KGVS were improved on 20 training answers of RAGTruth. No test answer was used.",
        "The plan first had 900 answers. It was cut to 396 on 23 December 2026 because of the request limits, before KGVS ran on any test answer. No answers are added after the scores are known.",
        "When the plan was cut, two scores were already open: LettuceDetect on all 900 answers and the judge of test 6 on 88 answers. The scores of RAG + NLI were not open.",
        "The score of LettuceDetect (76.7 F1 on 900 answers) was opened on 23 December 2026, before KGVS ran on the test answers. KGVS was already frozen and stays unchanged.",
        "The score of the judge with gpt-oss-120b (test 6) was opened on the same day, at 88 of 90 answers and before KGVS ran with that model.",
        "The score of KGVS was looked at twice during test 1, at 53 and at 58 of 396 answers. At the second look, the judge and RAG + NLI were also scored, only on the same 58 answers (all summaries). Their scores on the 396 answers stayed closed. KGVS was not changed afterwards, and the sample stays at 396.",
        "Test 7 was added on 23 December 2026, after that look at KGVS and before the final scores of test 1 were opened. KGVS had not run on QAGS.",
        "Test 7 was first planned as a comparison with a rebuilt GraphEval. This was changed the same day, before anything ran on QAGS. QAGS has only news summaries.",
        "20 of the 474 QAGS articles also appear in RAGTruth. None belongs to the 20 development answers, and one belongs to the 396 answers of test 1.",
        "SelfCheckGPT normally asks the model that wrote the answer for the extra answers. Most of RAGTruth's models cannot be asked again, so Gemini writes them. In test 3 it is the same model.",
        "SelfCheckGPT was first planned with our own code and 3 extra answers. It was replaced by the original package on 23 December 2026, before it ran on any test answer, and then put on hold.",
        "KGVS is stricter than the human labels in some cases: it flags details that the source does not state but people accepted.",
        "KGVS needs about six to seven requests per answer, the judge one. The cost belongs in the results table.",
        "In small runs KGVS and the judge were close. KGVS may not have the best F1, and the plan is useful in that case too: tests 2 to 4 show what the graph, the rules and the explanations add.",
        "The credit-score answers come from one model, and the table is the thesis's own. Test 3 shows what rules can add in one domain, not in general.",
        "Three of the 100 credit questions (6, 53 and 58) were used to check that test 3 works. Nothing in KGVS was changed because of them.")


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
