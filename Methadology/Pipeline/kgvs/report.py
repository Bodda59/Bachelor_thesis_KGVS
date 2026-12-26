"""Stage 6: write the PDF report."""
from .config import REPORTS_DIR
from .utils import _safe_parse_list, _strip_fences


def generate_report_pdf(state: dict) -> dict:
    from reportlab.lib.pagesizes import A4
    from reportlab.lib import colors
    from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
    from reportlab.lib.units import inch, mm
    from reportlab.platypus import (
        SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle,
        HRFlowable, PageBreak, KeepTogether, FrameBreak,
    )
    from reportlab.platypus.flowables import Flowable
    from reportlab.lib.enums import TA_CENTER, TA_LEFT, TA_RIGHT
    from reportlab.pdfgen import canvas as rl_canvas
    import os
    from datetime import datetime

    # ── Parse hallucination_report ────────────────────────────────
    report_raw = state.get("hallucination_report", [])
    if isinstance(report_raw, list):
        verdicts = report_raw
    elif isinstance(report_raw, str) and report_raw.strip():
        # Assuming _safe_parse_list and _strip_fences are defined in your scope
        verdicts = _safe_parse_list(_strip_fences(report_raw), "generate_report_pdf")
    else:
        verdicts = []

    if verdicts and isinstance(verdicts[0], list):
        verdicts = [item for sublist in verdicts for item in sublist]
    verdicts = [v for v in verdicts if isinstance(v, dict)]

    # ── Palette ───────────────────────────────────────────────────
    WHITE     = colors.HexColor("#FFFFFF")
    OFF_WHITE = colors.HexColor("#F8F9FB")
    NAVY_900  = colors.HexColor("#0A1628")
    NAVY_700  = colors.HexColor("#142847")
    NAVY_500  = colors.HexColor("#1E3A5F")
    NAVY_100  = colors.HexColor("#E8EDF5")
    INK_900   = colors.HexColor("#0D1117")
    INK_600   = colors.HexColor("#374151")
    INK_400   = colors.HexColor("#6B7280")
    INK_200   = colors.HexColor("#9CA3AF")
    RULE      = colors.HexColor("#E2E8F0")
    RULE_MID  = colors.HexColor("#CBD5E1")

    VRD = {
        "CORRECT":              ("#065F46", "#ECFDF5", "#6EE7B7"),
        "RULE_VIOLATION":       ("#7F1D1D", "#FEF2F2", "#FCA5A5"),
        "UNVERIFIABLE":         ("#1E40AF", "#EFF6FF", "#93C5FD"),
        "PREDICATE_MISMATCH":   ("#4C1D95", "#F5F3FF", "#C4B5FD"),
        "FABRICATED_FACT":      ("#374151", "#F9FAFB", "#D1D5DB"),
    }
    VERDICT_LABELS = {
        "CORRECT":              "Correct",
        "RULE_VIOLATION":       "Rule Violation",
        "UNVERIFIABLE":         "Unverifiable",
        "PREDICATE_MISMATCH":   "Predicate Mismatch",
        "FABRICATED_FACT":      "Fabricated Fact",
    }
    LEGEND_DESC = {
        "CORRECT":              "All three triple components verified against the knowledge graph.",
        "RULE_VIOLATION":       "One or more components contradict database evidence rule.",
        "UNVERIFIABLE":         "No usable DB evidence found for any component of this triple.",
        "PREDICATE_MISMATCH":   "Subject entity exists, but the stated predicate is not a valid relation.",
        "FABRICATED_FACT":      "Triple asserts a relationship that is in db but the subject, object or subject+object does not supported by db.",
    }
    ALL_VERDICTS = list(VRD.keys())

    SEV = {
        "HIGH":   ("#7F1D1D", "#FEF2F2", "#FCA5A5"),
        "MEDIUM": ("#78350F", "#FFFBEB", "#FCD34D"),
        "LOW":    ("#1E40AF", "#EFF6FF", "#93C5FD"),
    }
    CONF = {
        "HIGH":   ("#065F46", "#ECFDF5", "#6EE7B7"),
        "MEDIUM": ("#78350F", "#FFFBEB", "#FCD34D"),
        "LOW":    ("#7F1D1D", "#FEF2F2", "#FCA5A5"),
    }
    LBL = {
        "factually_consistent":   ("#065F46", "#ECFDF5", "#6EE7B7"),
        "factually_inconsistent": ("#7F1D1D", "#FEF2F2", "#FCA5A5"),
        "logically_inconsistent": ("#4C1D95", "#F5F3FF", "#C4B5FD"),
        "unverifiable":           ("#1E40AF", "#EFF6FF", "#93C5FD"),
    }

    def hex_color(h): return colors.HexColor(h)

    # ── Output path ───────────────────────────────────────────────
    output_path = str(state.get("report_path") or REPORTS_DIR / "hallucination_report.pdf")
    os.makedirs(os.path.dirname(output_path), exist_ok=True)

    # ── Page geometry ─────────────────────────────────────────────
    PAGE_W, PAGE_H = A4
    L_MAR = 0.8 * inch
    R_MAR = 0.8 * inch
    T_MAR = 0.80 * inch
    B_MAR = 0.65 * inch
    W = PAGE_W - L_MAR - R_MAR

    run_time = datetime.now().strftime("%Y-%m-%d  %H:%M UTC")

    def on_page(canv, doc):
        canv.saveState()
        canv.setFillColor(NAVY_900)
        canv.rect(0, PAGE_H - 6, PAGE_W, 6, fill=1, stroke=0)
        canv.setFillColor(hex_color("#2563EB"))
        canv.rect(0, PAGE_H - 9, PAGE_W, 3, fill=1, stroke=0)
        if doc.page > 1:
            canv.setFont("Helvetica", 6)
            canv.setFillColor(INK_400)
            canv.drawString(L_MAR, PAGE_H - 21, "HALLUCINATION DETECTION REPORT")
            canv.drawRightString(PAGE_W - R_MAR, PAGE_H - 21, run_time)
            canv.setStrokeColor(RULE)
            canv.setLineWidth(0.5)
            canv.line(L_MAR, PAGE_H - 25, PAGE_W - R_MAR, PAGE_H - 25)
        canv.setStrokeColor(RULE)
        canv.setLineWidth(0.5)
        canv.line(L_MAR, B_MAR - 6, PAGE_W - R_MAR, B_MAR - 6)
        canv.setFont("Helvetica", 6)
        canv.setFillColor(INK_400)
        canv.drawString(L_MAR, B_MAR - 15, "KGVS: Neuro-Symbolic AI Verification")
        canv.drawRightString(PAGE_W - R_MAR, B_MAR - 15, f"Page {doc.page}")
        canv.restoreState()

    # ── Styles ─────────────────────────────────
    styles = getSampleStyleSheet()
    def S(name, **kw): 
        # Pop the parent out of kwargs if it exists, otherwise default to 'Normal'
        parent_style = kw.pop("parent", styles["Normal"])
        return ParagraphStyle(name, parent=parent_style, **kw)

    # Cover Styles
    cov_uni   = S("CUni", fontSize=14, fontName="Helvetica-Bold", textColor=NAVY_900, alignment=TA_CENTER, spaceAfter=4)
    cov_dept  = S("CDept", fontSize=11, fontName="Helvetica", textColor=INK_600, alignment=TA_CENTER, spaceAfter=8)
    cov_title = S("CTitle", fontSize=26, fontName="Helvetica-Bold", textColor=NAVY_900, alignment=TA_CENTER, leading=32, spaceAfter=12)
    cov_sub   = S("CSub", fontSize=12, fontName="Helvetica-Oblique", textColor=NAVY_500, alignment=TA_CENTER, spaceAfter=40)
    cov_auth  = S("CAuth", fontSize=12, fontName="Helvetica-Bold", textColor=NAVY_900, alignment=TA_CENTER, spaceAfter=4)
    cov_meta  = S("CMeta", fontSize=10, fontName="Helvetica", textColor=INK_400, alignment=TA_CENTER)

    # Body Styles
    note_style  = S("NT", fontSize=8, textColor=INK_400, spaceAfter=8, leading=12)
    p_body      = S("PB", fontSize=9, textColor=INK_900, spaceAfter=10, leading=14, alignment=TA_LEFT)
    cell_style  = S("C",  fontSize=6.5, leading=9.5,  textColor=INK_600, wordWrap="CJK")
    cell_muted  = S("Cm", fontSize=6,   leading=9,    textColor=INK_400, wordWrap="CJK")
    cell_hint   = S("Ch", fontSize=5.5, leading=8,    textColor=INK_200, wordWrap="CJK", fontName="Helvetica-Oblique")
    cell_mono   = S("Mo", fontName="Courier", fontSize=6, textColor=INK_400, leading=9)
    hdr_style   = S("H",  fontSize=6.5, fontName="Helvetica-Bold", textColor=WHITE, alignment=TA_LEFT, leading=9)

    def P(text, style=None, **kw): return Paragraph(str(text), style or cell_style)

    # ── Chip & UI Helpers ───────────────────────────────────────────────
    def chip(label, fg_hex, bg_hex, bd_hex, size=6, bold=True):
        font = "Helvetica-Bold" if bold else "Helvetica"
        para = Paragraph(
            f'<font color="{fg_hex}"><b>{label}</b></font>' if bold else f'<font color="{fg_hex}">{label}</font>',
            S(f"chip_{str(label)[:6]}", fontSize=size, fontName=font, textColor=hex_color(fg_hex), alignment=TA_CENTER, leading=size + 2)
        )
        t = Table([[para]], colWidths=[None])
        t.setStyle(TableStyle([
            ("BACKGROUND",    (0, 0), (-1, -1), hex_color(bg_hex)),
            ("BOX",           (0, 0), (-1, -1), 0.5, hex_color(bd_hex)),
            ("TOPPADDING",    (0, 0), (-1, -1), 2),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 2),
            ("LEFTPADDING",   (0, 0), (-1, -1), 5),
            ("RIGHTPADDING",  (0, 0), (-1, -1), 5),
            ("ROUNDEDCORNERS", [3]),
        ]))
        return t

    def verdict_chip(vrd):
        fg, bg, bd = VRD.get(vrd, ("#374151", "#F9FAFB", "#D1D5DB"))
        return chip(VERDICT_LABELS.get(vrd, vrd), fg, bg, bd)

    def sev_chip(sev):
        fg, bg, bd = SEV.get(sev, ("#374151", "#F9FAFB", "#D1D5DB"))
        return chip(sev, fg, bg, bd)

    def conf_chip(conf):
        fg, bg, bd = CONF.get(conf, ("#374151", "#F9FAFB", "#D1D5DB"))
        return chip(conf, fg, bg, bd)

    def label_chip(lbl, itype=""):
        fg, bg, bd = LBL.get(lbl, ("#374151", "#F9FAFB", "#D1D5DB"))
        text = lbl + ("\n" + itype if itype else "")
        return chip(text, fg, bg, bd, size=5.5)

    def conf_bar(score):
        try:    score = float(score)
        except: score = 0.0
        score  = max(0.0, min(1.0, score))
        filled = round(score * 10)
        return "●" * filled + "○" * (10 - filled) + f"  {score:.2f}"

    def section_heading(text):
        label = Paragraph(text.upper(), S(f"sh_{str(text)[:6]}", fontSize=8, fontName="Helvetica-Bold", textColor=NAVY_500, leading=10, letterSpacing=0.8))
        t = Table([[Spacer(3, 0), label]], colWidths=[3, W - 3])
        t.setStyle(TableStyle([
            ("BACKGROUND",    (0, 0), (0, -1), hex_color("#2563EB")),
            ("TOPPADDING",    (0, 0), (-1, -1), 4),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
            ("LEFTPADDING",   (0, 0), (0, -1),  0),
            ("RIGHTPADDING",  (0, 0), (0, -1),  0),
            ("LEFTPADDING",   (1, 0), (1, -1),  8),
            ("RIGHTPADDING",  (1, 0), (1, -1),  4),
            ("BACKGROUND",    (1, 0), (1, -1), NAVY_100),
            ("VALIGN",        (0, 0), (-1, -1), "MIDDLE"),
        ]))
        return t
    
    def trunc(text, max_chars=300):
        """Truncate long strings so they never blow out a table row."""
        text = str(text or "")
        return text[:max_chars] + "…" if len(text) > max_chars else text

    def std_table_style():
        return TableStyle([
            ("BACKGROUND",    (0, 0), (-1, 0),  NAVY_500),
            ("TOPPADDING",    (0, 0), (-1, -1), 5),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
            ("LEFTPADDING",   (0, 0), (-1, -1), 6),
            ("RIGHTPADDING",  (0, 0), (-1, -1), 6),
            ("VALIGN",        (0, 0), (-1, -1), "TOP"),
            ("LINEBELOW",     (0, 0), (-1, -1), 0.3, RULE),
            ("LINEBEFORE",    (0, 0), (0, -1),  0.3, RULE),
            ("WORDWRAP", (0, 0), (-1, -1), True),
            ("LINEAFTER",     (-1, 0),(-1, -1), 0.3, RULE),
            ("ROWBACKGROUNDS",(0, 1), (-1, -1), [WHITE, OFF_WHITE]),
        ])

    def to_str(val, max_len=100):
        if val is None: return ""
        if isinstance(val, str): return val
        if isinstance(val, (int, float, bool)): return str(val)
        if isinstance(val, dict):
            for key in ["name", "value", "text", "condition", "description", "label"]:
                if key in val: return to_str(val[key], max_len)
            items = [f"{k}: {to_str(v, max_len // 2)}" for k, v in val.items() if not k.startswith("_")]
            result = ", ".join(items)
            return result[:max_len] + "…" if len(result) > max_len else result
        if isinstance(val, list):
            return ";  ".join(to_str(item, max_len) for item in val)
        return str(val)

    def parse_triple(v):
        raw = v.get("triple") or v.get("triple_to_verify")
        if isinstance(raw, dict):
            return (to_str(raw.get("subject", "")), to_str(raw.get("predicate", "")), to_str(raw.get("object", "")))
        if isinstance(raw, list) and len(raw) == 3:
            return to_str(raw[0]), to_str(raw[1]), to_str(raw[2])
        if isinstance(raw, str) and raw.strip():
            cleaned = raw.strip().lstrip("(").rstrip(")")
            for sep in ["|", " -> ", " → ", "\t"]:
                parts = [p.strip() for p in cleaned.split(sep)]
                if len(parts) == 3: return parts[0], parts[1], parts[2]
            return cleaned, "", ""
        if v.get("subject") or v.get("predicate") or v.get("object"):
            return (to_str(v.get("subject", "")), to_str(v.get("predicate", "")), to_str(v.get("object", "")))
        return "", "", ""

    # ── Sanitize verdicts ─────────────────────────────────────────
    clean_verdicts = []
    for v in verdicts:
        subj, pred, obj = parse_triple(v)
        clean_verdicts.append({
            "subject":            subj,
            "predicate":          pred,
            "object":             obj,
            "verdict":            to_str(v.get("verdict",            "UNVERIFIABLE")),
            "match_type":         to_str(v.get("match_type",         "NONE")),
            "violated_component": to_str(v.get("violated_component", "")),
            "confidence":         v.get("confidence", 0.0),
            "evidence":           to_str(v.get("evidence",           "")),
            "explanation":        to_str(v.get("explanation",        "")),
            "label":              to_str(v.get("label",              "")),
            "inconsistency_type": to_str(v.get("inconsistency_type", "")),
        })
    verdicts = clean_verdicts

    extracted_triples       = state.get("extracted_triples",          [])
    canonicalized_triples   = state.get("canonicalized_triples_Before", [])
    logical_inconsistencies = state.get("logical_inconsistencies",    [])
    symbolic_violations     = state.get("symbolic_violations",        [])

    # ── Document ──────────────────────────────────────────────────
    doc = SimpleDocTemplate(
        output_path, pagesize=A4,
        leftMargin=L_MAR, rightMargin=R_MAR,
        topMargin=T_MAR,  bottomMargin=B_MAR,
        title="Hallucination Detection Report",
        author="Mohammed Mahmoud Elnaggar",
    )
    story = []

    # ══════════════════════════════════════════════════════════════
    # PAGE 1 — ACADEMIC COVER PAGE
    # ══════════════════════════════════════════════════════════════
    story.append(Spacer(1, 40))
    story.append(P("German University in Cairo (GUC)", cov_uni))
    story.append(P("Media Engineering and Technology (MET)", cov_dept))
    story.append(Spacer(1, 80))
    
    story.append(P("Automated Hallucination Detection Report", cov_title))
    story.append(P("Neuro-Symbolic Verification via Knowledge Graphs", cov_sub))
    
    story.append(Spacer(1, 100))
    story.append(P("Bachelor Thesis Project Output", cov_meta))
    story.append(Spacer(1, 10))
    story.append(P("Mohammed Mahmoud Elnaggar", cov_auth))
    story.append(Spacer(1, 20))
    story.append(P(f"Generated on: {run_time}", cov_meta))
    
    story.append(PageBreak())

    # ══════════════════════════════════════════════════════════════
    # PAGE 2 — EXECUTIVE SUMMARY & PIPELINE OVERVIEW
    # ══════════════════════════════════════════════════════════════
    story.append(section_heading("Report Overview & Methodology"))
    story.append(Spacer(1, 10))
    
    story.append(P("This document outlines the results of the KGVS verification pipeline, a neuro-symbolic approach designed to enforce domain rules and verify factual consistency in Black-Box Large Language Models (LLMs).", p_body))
    
    story.append(P("<b>Pipeline Stages:</b>", S("PBold", parent=p_body, fontName="Helvetica-Bold")))
    story.append(P("<b>1. Triple Extraction & Canonicalization:</b> Unstructured LLM outputs are decomposed into relational triples (Subject, Predicate, Object) and mapped to the formal schema of the underlying database.", p_body))
    story.append(P("<b>2. Symbolic Constraint Verification:</b> Triples are subjected to rigorous logical constraint checks to identify domain-rule violations prior to graph traversal.", p_body))
    story.append(P("<b>3. Graph-based Factual Verification:</b> Canonicalized triples are queried against the Neo4j Knowledge Graph to categorize them as strictly correct, unverifiable, or explicitly fabricated.", p_body))
    
    story.append(Spacer(1, 20))
    
    # KPI Strip
    counts = {}
    for v in verdicts:
        k = v.get("verdict", "UNVERIFIABLE")
        counts[k] = counts.get(k, 0) + 1

    kpi_items = [
        ("Triples Extracted",    len(extracted_triples),       "#1E3A5F", "#EFF6FF"),
        ("Final Verdicts",       len(verdicts),                "#065F46", "#ECFDF5"),
        ("Logic Inconsistencies",len(logical_inconsistencies), "#78350F", "#FFFBEB"),
        ("Rule Violations",      len(symbolic_violations),     "#7F1D1D", "#FEF2F2"),
    ]
    
    kpi_cells = []
    for label_kpi, val, fg_h, bg_h in kpi_items:
        cell_inner = Table([[Paragraph(
            f'<font size="17" color="{fg_h}"><b>{val}</b></font><br/>'
            f'<font size="7" color="{INK_400.hexval()}">{label_kpi}</font>',
            S(f"kpi_{label_kpi[:4]}", alignment=TA_CENTER, leading=22)
        )]])
        cell_inner.setStyle(TableStyle([
            ("BACKGROUND",    (0, 0), (-1, -1), hex_color(bg_h)),
            ("ALIGN",         (0, 0), (-1, -1), "CENTER"),
            ("VALIGN",        (0, 0), (-1, -1), "MIDDLE"),
            ("TOPPADDING",    (0, 0), (-1, -1), 12),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 12),
            ("BOX",           (0, 0), (-1, -1), 0.5, RULE_MID),
            ("ROUNDEDCORNERS",[5]),
        ]))
        kpi_cells.append(cell_inner)

    kpi_table = Table([kpi_cells], colWidths=[W / 4] * 4)
    kpi_table.setStyle(TableStyle([
        ("INNERGRID",     (0, 0), (-1, -1), 0, WHITE),
        ("LEFTPADDING",   (0, 0), (-1, -1), 3),
        ("RIGHTPADDING",  (0, 0), (-1, -1), 3),
        ("TOPPADDING",    (0, 0), (-1, -1), 0),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 0),
    ]))
    story.append(kpi_table)
    story.append(Spacer(1, 22))

    # Verdict breakdown
    story.append(section_heading("Verdict Distribution"))
    story.append(Spacer(1, 8))

    active_vrds = [v for v in ALL_VERDICTS if counts.get(v, 0) > 0] or ALL_VERDICTS

    def vrd_card(vrd):
        fg_h, bg_h, bd_h = VRD.get(vrd, ("#374151", "#F9FAFB", "#D1D5DB"))
        lbl = VERDICT_LABELS.get(vrd, vrd)
        cnt = counts.get(vrd, 0)
        pct = f"{cnt / max(len(verdicts), 1) * 100:.0f}%" if verdicts else "—"
        inner = Table([[Paragraph(
            f'<font size="20" color="{fg_h}"><b>{cnt}</b></font><br/>'
            f'<font size="6" color="{INK_400.hexval()}">{pct} of verdicts</font><br/>'
            f'<font size="6.5" color="{fg_h}"><b>{lbl}</b></font>',
            S(f"vc_{vrd[:4]}", alignment=TA_CENTER, leading=24)
        )]])
        inner.setStyle(TableStyle([
            ("BACKGROUND",    (0, 0), (-1, -1), hex_color(bg_h)),
            ("ALIGN",         (0, 0), (-1, -1), "CENTER"),
            ("VALIGN",        (0, 0), (-1, -1), "MIDDLE"),
            ("TOPPADDING",    (0, 0), (-1, -1), 14),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 14),
            ("BOX",           (0, 0), (-1, -1), 0.5, hex_color(bd_h)),
            ("ROUNDEDCORNERS",[5]),
        ]))
        return inner

    cols_per_row = 3
    rows = []
    for i in range(0, len(active_vrds), cols_per_row):
        row_cells = [vrd_card(v) for v in active_vrds[i:i + cols_per_row]]
        while len(row_cells) < cols_per_row:
            row_cells.append(Spacer(1, 1))
        rows.append(row_cells)

    vrd_grid = Table(rows, colWidths=[W / cols_per_row] * cols_per_row)
    vrd_grid.setStyle(TableStyle([
        ("INNERGRID",     (0, 0), (-1, -1), 0, WHITE),
        ("LEFTPADDING",   (0, 0), (-1, -1), 4),
        ("RIGHTPADDING",  (0, 0), (-1, -1), 4),
        ("TOPPADDING",    (0, 0), (-1, -1), 4),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
    ]))
    story.append(vrd_grid)
    story.append(PageBreak())

    # ══════════════════════════════════════════════════════════════
    # DATA SECTIONS (The rest remains exactly the same logic, 
    # ensuring your data formatting works perfectly)
    # ══════════════════════════════════════════════════════════════
    
    # ── EXTRACTED TRIPLES ──
    story.append(section_heading("Extracted Triples"))
    story.append(Spacer(1, 5))
    story.append(P("All verifiable triples extracted from the LLM response prior to canonicalization or knowledge-graph checking.", note_style))
    story.append(Spacer(1, 6))

    if extracted_triples:
        ext_data = [[P(h, hdr_style) for h in ["#", "Subject", "Predicate", "Object", "Type", "Predicate Definition"]]]
        for i, t in enumerate(extracted_triples, 1):
            ext_data.append([
                P(str(i), S("idx", fontSize=5.5, textColor=INK_200, alignment=TA_CENTER, leading=9)),
                P(to_str(t.get("subject",              "")), cell_style),
                P(to_str(t.get("predicate",            "")), cell_muted),
                P(to_str(t.get("object",               "")), cell_style),
                P(to_str(t.get("verification_type",    "")), cell_hint),
                P(to_str(t.get("predicate_definition", "")), cell_hint),
            ])
        ext_t = Table(ext_data, colWidths=[W*0.04, W*0.13, W*0.17, W*0.13, W*0.12, W*0.41], repeatRows=1)
        ext_t.setStyle(std_table_style())
        story.append(ext_t)
    else:
        story.append(P("No triples extracted.", cell_muted))
    story.append(Spacer(1, 20))

    # ── CANONICALIZED TRIPLES ──
    story.append(section_heading("Canonicalized Triples"))
    story.append(Spacer(1, 5))
    story.append(P("Predicates normalized against the database schema. The Confidence column reflects alignment quality.", note_style))
    story.append(Spacer(1, 6))

    if canonicalized_triples:
        can_data = [[P(h, hdr_style) for h in ["Subject", "Original Predicate", "Object", "Canonical Predicate", "Conf."]]]
        for item in canonicalized_triples:
            orig  = item.get("original",  {})
            canon = item.get("canonical", {})
            conf  = item.get("match_confidence", "LOW")
            can_data.append([
                P(to_str(orig.get("subject",    "")), cell_style),
                P(to_str(orig.get("predicate",  "")), cell_muted),
                P(to_str(orig.get("object",     "")), cell_style),
                P(to_str(canon.get("predicate", "")), cell_style),
                conf_chip(conf),
            ])
        can_t = Table(can_data, colWidths=[W*0.14, W*0.24, W*0.15, W*0.35, W*0.12], repeatRows=1)
        can_t.setStyle(std_table_style())
        story.append(can_t)
    else:
        story.append(P("No canonicalized triples.", cell_muted))
    story.append(PageBreak())

    # ── LOGICAL INCONSISTENCIES ──
    story.append(section_heading("Logical Inconsistencies"))
    story.append(Spacer(1, 5))
    story.append(P("Contradictions detected between triples within the LLM response, independent of any external knowledge source.", note_style))
    story.append(Spacer(1, 6))

    if logical_inconsistencies:
        TYPE_COLORS = {
            "DIRECT_CONFLICT":        ("#7F1D1D", "#FEF2F2", "#FCA5A5"),
            "MONOTONICITY_VIOLATION": ("#78350F", "#FFFBEB", "#FCD34D"),
            "TIER_ORDER_VIOLATION":   ("#4C1D95", "#F5F3FF", "#C4B5FD"),
        }
        inc_data = [[P(h, hdr_style) for h in ["Label", "Type", "Severity", "Explanation", "Triples Involved"]]]
        for inc in logical_inconsistencies:
            inc_label = inc.get("label", "logically_inconsistent")
            inc_type  = inc.get("type", "")
            triples_text = "\n".join(
                f"{to_str(t.get('subject',''))} -> {to_str(t.get('predicate',''))} -> {to_str(t.get('object',''))}"
                for t in inc.get("triples_involved", [])
            )
            lbl_fg,  lbl_bg,  lbl_bd  = LBL.get(inc_label, ("#374151", "#F9FAFB", "#D1D5DB"))
            type_fg, type_bg, type_bd = TYPE_COLORS.get(inc_type, ("#374151", "#F9FAFB", "#D1D5DB"))
            inc_data.append([
                chip(inc_label, lbl_fg,  lbl_bg,  lbl_bd,  size=5.5),
                chip(inc_type,  type_fg, type_bg, type_bd, size=5.5),
                sev_chip(inc.get("severity", "LOW")),
                P(inc.get("explanation", ""), cell_style),
                P(triples_text.strip(), cell_hint),
            ])
        inc_t = Table(inc_data, colWidths=[W*0.16, W*0.16, W*0.08, W*0.28, W*0.32], repeatRows=1)
        inc_t.setStyle(std_table_style())
        story.append(inc_t)
    else:
        story.append(P("No logical inconsistencies detected.", cell_muted))

    story.append(Spacer(1, 20))

    # ── FACTUALLY INCONSISTENT TRIPLES ──
    story.append(section_heading("Factually Inconsistent Triples"))
    story.append(Spacer(1, 5))
    story.append(P("All triples labelled factually_inconsistent from the combined verification agent. Part A shows Pass-1 symbolic constraint violations. Part B shows Pass-2 hallucination verdicts with full evidence.", note_style))
    story.append(Spacer(1, 10))

    story.append(P("PART A — Symbolic Constraint Violations  (Pass 1)", S("pa", fontSize=7, fontName="Helvetica-Bold", textColor=NAVY_500, leading=10)))
    story.append(Spacer(1, 5))

    if symbolic_violations:
        sym_data = [[P(h, hdr_style) for h in ["Label", "Inconsistency Type", "Subject", "Predicate", "Object", "Constraint ID", "Explanation"]]]
        for sv in symbolic_violations:
            t    = sv.get("triple", {})
            sym_data.append([
                label_chip(sv.get("label", "factually_inconsistent")),
                chip(sv.get("inconsistency_type", "RULE_VIOLATION"), "#7F1D1D", "#FEF2F2", "#FCA5A5", size=5.5),
                P(to_str(t.get("subject", "")), cell_style),
                P(to_str(t.get("predicate", "")),  cell_muted),
                P(to_str(t.get("object", "")),   cell_style),
                P(sv.get("constraint_id", ""),   cell_hint),
                P(sv.get("explanation", ""),  cell_style),
            ])
        sym_t = Table(sym_data, colWidths=[W*0.12, W*0.13, W*0.12, W*0.13, W*0.12, W*0.09, W*0.29], repeatRows=1)
        sym_t.setStyle(std_table_style())
        story.append(sym_t)
    else:
        story.append(P("No symbolic constraint violations detected.", cell_muted))

    story.append(Spacer(1, 14))

    story.append(P("PART B — Hallucination Detection Verdicts  (Pass 2)", S("pb", fontSize=7, fontName="Helvetica-Bold", textColor=NAVY_500, leading=10)))
    story.append(Spacer(1, 5))

    if verdicts:
        col_w = [W*0.10, W*0.10, W*0.09, W*0.11, W*0.13, W*0.12, W*0.06, W*0.06, W*0.10, W*0.13]
        tbl_data = [[P(h, hdr_style) for h in ["Subject", "Predicate", "Object", "Verdict", "Label", "Inconsistency Type", "Match", "Violated", "Conf.", "Explanation"]]]

        for v in verdicts:
            verdict     = v.get("verdict", "UNVERIFIABLE")
            violated    = v.get("violated_component", "") or ""
            evidence    = v.get("evidence", "")
            lbl_val     = v.get("label", "")
            itype_val   = v.get("inconsistency_type", "")

            fg_h = VRD.get(verdict, ("#374151", "#F9FAFB", "#D1D5DB"))[0]
            viol_para = Paragraph(f'<font color="{fg_h}"><b>{violated}</b></font>' if violated else "—", S("vc2", fontSize=6, leading=9, alignment=TA_CENTER, textColor=INK_400))
            # After
            expl_para = P(trunc(v.get("explanation", "")), cell_style)
            expl_cell = [expl_para, Spacer(1, 2), P(trunc(f"Ev: {evidence}", 150), cell_hint)] if evidence else expl_para

            lbl_fg, lbl_bg, lbl_bd = LBL.get(lbl_val, ("#374151", "#F9FAFB", "#D1D5DB"))
            itype_chip = chip(itype_val, "#7F1D1D", "#FEF2F2", "#FCA5A5", size=5.5) if itype_val else P("—", cell_hint)

            tbl_data.append([
                P(v.get("subject",   ""), cell_style),
                P(v.get("predicate", ""), cell_muted),
                P(v.get("object",    ""), cell_style),
                verdict_chip(verdict),
                chip(lbl_val, lbl_fg, lbl_bg, lbl_bd, size=5.5),
                itype_chip,
                P(v.get("match_type", "NONE"), cell_hint),
                viol_para,
                P(conf_bar(v.get("confidence", 0.0)), cell_mono),
                expl_cell,
            ])

        hall_t = Table(tbl_data, colWidths=col_w, repeatRows=1)
        hall_t.setStyle(std_table_style())
        story.append(hall_t)
    else:
        story.append(P("No hallucination verdicts produced.", cell_muted))

    story.append(Spacer(1, 20))
    story.append(PageBreak())

    

    # ── VERDICT LEGEND ──
    story.append(HRFlowable(width="100%", thickness=0.4, color=RULE, spaceAfter=12))
    story.append(section_heading("Verdict Legend"))
    story.append(Spacer(1, 6))

    leg_data = [[P(h, hdr_style) for h in ["Verdict", "Description"]]]
    for vrd in ALL_VERDICTS:
        fg_h, bg_h, bd_h = VRD.get(vrd, ("#374151", "#F9FAFB", "#D1D5DB"))
        leg_data.append([
            Paragraph(f'<font color="{fg_h}"><b>{VERDICT_LABELS.get(vrd, vrd)}</b></font>', S(f"lv_{vrd[:4]}", fontSize=6.5, fontName="Helvetica-Bold", textColor=hex_color(fg_h), leading=10)),
            P(LEGEND_DESC.get(vrd, ""), cell_style),
        ])

    leg_t = Table(leg_data, colWidths=[W*0.26, W*0.74])
    leg_style = std_table_style()
    for i, vrd in enumerate(ALL_VERDICTS, 1):
        _, bg_h, _ = VRD.get(vrd, ("#374151", "#F9FAFB", "#D1D5DB"))
        leg_style.add("BACKGROUND", (0, i), (0, i), hex_color(bg_h))
    leg_t.setStyle(leg_style)
    story.append(leg_t)
    story.append(Spacer(1, 20))

    # ── Build ─────────────────────────────────────────────────────
    doc.build(story, onFirstPage=on_page, onLaterPages=on_page)
    print(f"[generate_report_pdf] Report saved to: {output_path}")
    state["hallucination_report_pdf"] = output_path
    return state
