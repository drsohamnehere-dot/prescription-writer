"""Short RxDesk prescription PDF. Generated in memory; no case data is persisted."""
import re
import io
from datetime import datetime
from pathlib import Path
from xml.sax.saxutils import escape
from devanagari_reportlab import Shaper, FALLBACK_CHARS

def plain(value, limit=900):
    text = str(value or "").strip().replace("**", "")
    # Keep mathematical symbols printable even in PDF readers with limited glyph fallback.
    text = (text.replace("×", " x ").replace("÷", " / ").replace("√", "sqrt")
                .replace("²", "^2").replace("³", "^3").replace("≥", ">=")
                .replace("≤", "<=").replace("—", "-").replace("–", "-").replace("’", "'"))
    text = re.sub(r"(?m)^\s*(?:[-*•]+|\d+[.)])\s*", "", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text[:limit]

def find_field(fields, terms):
    for term in terms:
        wanted = re.sub(r"[^a-z0-9]+", " ", term.lower()).strip()
        for item in fields:
            if not isinstance(item, dict):
                continue
            labels = [str(item.get(k) or "") for k in ("label", "id", "name", "placeholder")]
            labels = [re.sub(r"[^a-z0-9]+", " ", x.lower()).strip() for x in labels]
            value = str(item.get("value") or "").strip()
            field_type = str(item.get("type") or "").lower()
            if field_type in ("checkbox", "radio", "file", "button", "submit"):
                continue
            if value and any(wanted == key or re.search(r"(?<![a-z0-9])" + re.escape(wanted) + r"(?![a-z0-9])", key) for key in labels if key):
                return value[:1200]
    return ""

def get_section(text, number, limit=800):
    active = False
    lines = []
    pattern = re.compile(r"^\s*(?:#{1,6}\s*)?(\d{1,2})[.)]\s*")
    for line in str(text or "").splitlines():
        match = pattern.match(line)
        if match:
            n = int(match.group(1))
            if active and n != number:
                break
            active = n == number
            continue
        if active:
            lines.append(line)
    return plain(" ".join(lines), limit)

def build_short_prescription_pdf(payload):
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont

    fields = payload.get("fields") if isinstance(payload.get("fields"), list) else []
    analysis = str(payload.get("analysis") or "")[:18000]
    medicines = payload.get("medicationRows") if isinstance(payload.get("medicationRows"), list) else []
    output = io.BytesIO()

    # Do not silently fall back to Helvetica for Devanagari text.
    shaper = Shaper()
    shaped_styles = shaper.styles()
    font = shaped_styles["body"].fontName
    bold = shaped_styles["heading"].fontName

    styles = getSampleStyleSheet()
    styles.add(ParagraphStyle(name="RxTitle", parent=styles["Title"], fontName=bold, fontSize=16, leading=19, textColor=colors.HexColor("#164B63"), alignment=0, spaceAfter=2))
    styles.add(ParagraphStyle(name="RxSub", parent=styles["Normal"], fontName=font, fontSize=7.2, leading=9, textColor=colors.HexColor("#526273")))
    styles.add(ParagraphStyle(name="RxSection", parent=styles["Heading3"], fontName=bold, fontSize=8.3, leading=9.8, textColor=colors.HexColor("#147267"), spaceBefore=4.5, spaceAfter=2, keepWithNext=True))
    styles.add(ParagraphStyle(name="RxBody", parent=styles["BodyText"], fontName=font, fontSize=7.8, leading=9.7, textColor=colors.HexColor("#1D2939"), spaceAfter=1))
    styles.add(ParagraphStyle(name="RxTiny", parent=styles["BodyText"], fontName=font, fontSize=6.6, leading=8, textColor=colors.HexColor("#344054")))
    styles.add(ParagraphStyle(name="RxHead", parent=styles["BodyText"], fontName=bold, fontSize=6.6, leading=8, textColor=colors.HexColor("#475467")))
    styles.add(ParagraphStyle(name="RxWarn", parent=styles["BodyText"], fontName=bold, fontSize=6.5, leading=8, textColor=colors.HexColor("#9A3412")))

    def p(value, style="RxBody"):
        source = plain(value, 1400)
        # missing_glyphs() reports characters absent from the Devanagari font.
        # The library's Latin fallback (Helvetica) intentionally handles English
        # letters and common punctuation, so exclude those before rejecting a run.
        missing = set(shaper.missing_glyphs(source))
        unsupported = missing - set(FALLBACK_CHARS)
        if unsupported:
            codes = ", ".join("U+%04X" % ord(ch) for ch in sorted(unsupported)[:8])
            raise ValueError("PDF cannot render characters outside the bundled Devanagari and Latin fallback fonts (%s). Remove those symbols or add the required script font." % codes)
        return shaper.paragraph(source, styles[style])

    def add_section(story, title, text, limit=650):
        text = plain(text, limit)
        if text:
            story.extend([p(title.upper(), "RxSection"), p(text)])

    patient = {
        "name": find_field(fields, ["patient name", "name of patient"]),
        "age": find_field(fields, ["age"]),
        "sex": find_field(fields, ["gender", "sex"]),
        "dob": find_field(fields, ["date of birth", "dob"]),
        "date": find_field(fields, ["consultation date", "date"]) or datetime.now().strftime("%d-%m-%Y"),
        "mobile": find_field(fields, ["mobile number", "phone number", "mobile", "phone"]),
        "address": find_field(fields, ["address"]),
    }
    doctor = find_field(fields, ["doctor name", "consulting doctor", "doctor"])
    reg_no = find_field(fields, ["registration number", "reg no", "medical council number"])
    vitals = [
        ("BP", find_field(fields, ["blood pressure", "bp"])),
        ("Pulse", find_field(fields, ["pulse", "heart rate"])),
        ("SpO2", find_field(fields, ["spo2", "oxygen saturation"])),
        ("Temp", find_field(fields, ["temperature", "temp"])),
        ("RR", find_field(fields, ["respiratory rate", "resp rate"])),
        ("Weight", find_field(fields, ["weight"])),
    ]
    problem = find_field(fields, ["chief complaint", "presenting complaint", "complaints", "symptoms"])
    if not problem:
        problem = find_field(fields, ["patient narrative", "presentation", "history of present illness", "hpi", "history"])
    if not problem:
        problem = get_section(analysis, 2) or get_section(analysis, 3)
    signs = find_field(fields, ["clinical signs", "signs", "examination findings", "examination"])
    diagnosis = find_field(fields, ["working diagnosis", "provisional diagnosis", "diagnosis", "clinical impression"])
    differentials = get_section(analysis, 4, 550)
    investigations = find_field(fields, ["investigations suggested", "investigations", "tests advised"]) or get_section(analysis, 8, 550)
    treatment_notes = get_section(analysis, 9, 600)
    dose_calculation_notes = plain(payload.get("doseCalculationNotes", ""), 1800)
    triage = get_section(analysis, 1, 300)
    safety = get_section(analysis, 11, 250)
    advice = find_field(fields, ["prognosis advice", "advice", "follow up", "follow-up", "plan"]) or get_section(analysis, 7, 300)

    story = [p("RxDesk", "RxTitle"), p("CLINICAL PRESCRIPTION  |  CLINICIAN-REVIEWED DOCUMENT", "RxSub"), Spacer(1, 4)]
    patient_data = [
        [p("DOCTOR", "RxHead"), p(doctor or "________________________", "RxTiny"), p("REG. NO.", "RxHead"), p(reg_no or "________________", "RxTiny")],
        [p("PATIENT", "RxHead"), p(patient["name"] or "________________________", "RxTiny"), p("DATE", "RxHead"), p(patient["date"], "RxTiny")],
        [p("AGE / SEX", "RxHead"), p(" / ".join(x for x in (patient["age"], patient["sex"]) if x) or "-", "RxTiny"), p("DOB", "RxHead"), p(patient["dob"] or "-", "RxTiny")],
        [p("MOBILE", "RxHead"), p(patient["mobile"] or "-", "RxTiny"), p("ADDRESS", "RxHead"), p(patient["address"] or "-", "RxTiny")],
    ]
    pt = Table(patient_data, colWidths=[22*mm, 66*mm, 19*mm, 63*mm])
    pt.setStyle(TableStyle([
        ("BACKGROUND", (0,0), (-1,-1), colors.HexColor("#F5F8FB")),
        ("BOX", (0,0), (-1,-1), .5, colors.HexColor("#D8E2EA")),
        ("INNERGRID", (0,0), (-1,-1), .3, colors.HexColor("#E3EAF0")),
        ("VALIGN", (0,0), (-1,-1), "MIDDLE"),
        ("LEFTPADDING", (0,0), (-1,-1), 4), ("RIGHTPADDING", (0,0), (-1,-1), 4),
        ("TOPPADDING", (0,0), (-1,-1), 3), ("BOTTOMPADDING", (0,0), (-1,-1), 3),
    ]))
    story.extend([pt, Spacer(1, 2)])

    shown_vitals = [[p(k.upper(), "RxHead"), p(v, "RxTiny")] for k, v in vitals if v]
    if shown_vitals:
        story.append(p("VITALS", "RxSection"))
        vt = Table(shown_vitals, colWidths=[20*mm, 34*mm], hAlign="LEFT")
        vt.setStyle(TableStyle([("BOX", (0,0), (-1,-1), .4, colors.HexColor("#D8E2EA")), ("INNERGRID", (0,0), (-1,-1), .3, colors.HexColor("#E3EAF0")), ("VALIGN", (0,0), (-1,-1), "MIDDLE"), ("LEFTPADDING", (0,0), (-1,-1), 4), ("RIGHTPADDING", (0,0), (-1,-1), 4), ("TOPPADDING", (0,0), (-1,-1), 2), ("BOTTOMPADDING", (0,0), (-1,-1), 2)]))
        story.append(vt)

    add_section(story, "Problem statement (C/O)", problem, 600)
    add_section(story, "Clinical signs / examination", signs, 350)
    add_section(story, "Clinician-entered diagnosis / impression", diagnosis, 400)
    add_section(story, "Differential diagnosis", differentials, 500)
    add_section(story, "Investigations suggested", investigations, 500)

    story.append(p("PRESCRIPTION / TREATMENT", "RxSection"))
    med_data = [[p("DRUG / INTERVENTION", "RxHead"), p("DOSE / DETAIL", "RxHead"), p("ROUTE", "RxHead"), p("FREQUENCY / DURATION", "RxHead"), p("INSTRUCTIONS", "RxHead")]]
    for row in medicines[:8]:
        if not isinstance(row, dict):
            continue
        values = [
            plain(row.get("medicine") or row.get("drug") or row.get("name"), 90),
            plain(row.get("dose") or row.get("strength"), 60),
            plain(row.get("route"), 35),
            " / ".join(x for x in (plain(row.get("frequency"), 50), plain(row.get("duration"), 50)) if x),
            plain(row.get("instructions") or row.get("instruction") or row.get("quantity"), 80),
        ]
        if any(values):
            med_data.append([p(x, "RxTiny") for x in values])
    if len(med_data) == 1:
        med_data.append([p("No clinician-entered medicine", "RxTiny"), p("-", "RxTiny"), p("-", "RxTiny"), p("-", "RxTiny"), p("Complete and verify Rx before signing", "RxTiny")])
    mt = Table(med_data, colWidths=[38*mm, 26*mm, 17*mm, 44*mm, 45*mm], repeatRows=1)
    mt.setStyle(TableStyle([("BACKGROUND", (0,0), (-1,0), colors.HexColor("#EAF2F5")), ("BOX", (0,0), (-1,-1), .5, colors.HexColor("#D4DEE6")), ("INNERGRID", (0,0), (-1,-1), .3, colors.HexColor("#E0E7ED")), ("VALIGN", (0,0), (-1,-1), "TOP"), ("LEFTPADDING", (0,0), (-1,-1), 3), ("RIGHTPADDING", (0,0), (-1,-1), 3), ("TOPPADDING", (0,0), (-1,-1), 3), ("BOTTOMPADDING", (0,0), (-1,-1), 3)]))
    story.extend([mt, Spacer(1, 2)])
    add_section(story, "Dose calculation record — clinician verified", dose_calculation_notes, 1100)
    add_section(story, "Treatment discussion - clinician review only", treatment_notes, 400)
    add_section(story, "Advice / follow-up", advice, 300)
    add_section(story, "Triage / safety notes", " ".join(x for x in (triage, safety) if x), 380)

    story.append(Spacer(1, 5))
    warning = "AI-generated suggestions are not a confirmed diagnosis or prescription. Verify patient identity, allergies, current medicines, age/weight, pregnancy status where relevant, comorbidities, investigations, drug choice and dose. Clinician must review, edit and sign."
    story.append(p(warning, "RxWarn"))
    story.append(Spacer(1, 9))
    signature = Table([[p("Consulting doctor signature: ______________________________", "RxTiny"), p("Date: ______________", "RxTiny")], [p("Patient / attendant: _______________________________________", "RxTiny"), p("Reg. No.: ___________", "RxTiny")]], colWidths=[112*mm, 58*mm])
    signature.setStyle(TableStyle([("LINEABOVE", (0,0), (-1,-1), .4, colors.HexColor("#D8E2EA")), ("TOPPADDING", (0,0), (-1,-1), 6)]))
    story.append(signature)

    def footer(canvas, doc):
        canvas.saveState()
        canvas.setStrokeColor(colors.HexColor("#D9E3EA"))
        canvas.line(20*mm, 14*mm, A4[0]-20*mm, 14*mm)
        canvas.setFont("Helvetica", 6.5)
        canvas.setFillColor(colors.HexColor("#667085"))
        canvas.drawString(20*mm, 9*mm, "RxDesk | Confidential clinical document")
        canvas.drawRightString(A4[0]-20*mm, 9*mm, "Page %s" % doc.page)
        canvas.restoreState()

    doc = SimpleDocTemplate(output, pagesize=A4, rightMargin=20*mm, leftMargin=20*mm, topMargin=13*mm, bottomMargin=18*mm, title="RxDesk Clinical Prescription", author="RxDesk")
    doc.build(story, onFirstPage=footer, onLaterPages=footer)
    safe_name = re.sub(r"[^A-Za-z0-9_-]+", "_", patient["name"]).strip("_")[:48] or "patient"
    filename = "RxDesk_%s_%s.pdf" % (safe_name, datetime.now().strftime("%Y%m%d"))
    return output.getvalue(), filename
