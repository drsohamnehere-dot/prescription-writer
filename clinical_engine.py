"""Search helper for the uploaded clinical catalogue. Text retrieval only; not a validated diagnostic model."""
from __future__ import annotations
import bz2, io, json, math, re
from collections import Counter
from pathlib import Path
from typing import Any
from openpyxl import load_workbook

DATA_DIR = Path(__file__).resolve().parent / "data"
STOP_WORDS = set("the and for with from that this there have has had was were are is of to in on at by a an as or not no patient history since days day week weeks month months year years complaints complaint presents presented reported reports show shows seen clinical examination symptom symptoms sign signs finding findings known normal abnormal".split())
SYNONYMS = {
    "pyrexia":"fever", "febrile":"fever", "dyspnea":"breathlessness", "dyspnoea":"breathlessness",
    "sob":"breathlessness", "shortness":"breathlessness", "emesis":"vomiting", "vomit":"vomiting",
    "diarrhoea":"diarrhea", "loose":"stool", "stools":"stool", "pruritus":"itching", "pruritic":"itching",
    "edema":"swelling", "oedema":"swelling", "icterus":"jaundice", "cephalalgia":"headache",
    "convulsion":"seizure", "convulsions":"seizure", "fits":"seizure", "dysuria":"painful",
    "haematuria":"hematuria", "haemoptysis":"hemoptysis", "palpitation":"palpitations",
    "lethargy":"fatigue", "tiredness":"fatigue", "erythema":"redness", "anorexia":"appetite",
    "syncope":"fainting"
}

def normalize(value: Any) -> str:
    return re.sub(r"[^a-z0-9]+", " ", str(value or "").lower()).strip()

def token_set(value: Any) -> set[str]:
    words = [w for w in normalize(value).split() if len(w) > 2 and w not in STOP_WORDS]
    out = set(words)
    for word in words:
        if word in SYNONYMS:
            out.add(SYNONYMS[word])
        out.update(src for src, target in SYNONYMS.items() if target == word)
    return out

def _idf_map(records):
    df = Counter()
    for rec in records:
        terms = set()
        for field in ("diagnosis","symptoms","clinical","final","investigation","region","area","tissue"):
            terms.update(token_set(rec.get(field, "")))
        df.update(terms)
    n = max(1, len(records))
    return ({term: math.log(1 + n / (1 + freq)) + 1 for term, freq in df.items()}, n)

def _load_bundled():
    rows = []
    for path in sorted(DATA_DIR.glob("clinical_reference_part_*.json.bz2")):
        with bz2.open(path, "rt", encoding="utf-8") as f:
            chunk = json.load(f)
            if isinstance(chunk, list):
                rows.extend(chunk)
    labels = [str(r.get("diagnosis","")).strip() for r in rows if str(r.get("diagnosis","")).strip()]
    complete = sum(all(str(r.get(k,"")).strip() for k in ("diagnosis","symptoms","clinical","investigation","final","treatment")) for r in rows)
    status = {"loaded":bool(rows),"count":len(rows),"diagnosis_count":len(labels),
              "distinct_diagnoses":len(set(labels)),"complete_entries":complete,
              "message":"Bundled catalogue is available. Search matches are not diagnostic probabilities." if rows else
              "Upload the Common Clinical Diagnoses .xlsx workbook to load the clinical catalogue."}
    return rows, status

REFERENCE_RECORDS, REFERENCE_STATUS = _load_bundled()
_IDF, _DOC_COUNT = _idf_map(REFERENCE_RECORDS)

def rank_reference(features: dict[str, Any] | str, limit: int = 10):
    """Rank catalogue rows by text overlap. Scores are not probabilities."""
    if isinstance(features, str):
        features = {"presentation":features}
    groups = {
        "symptoms":token_set(features.get("symptoms","")),
        "signs":token_set(features.get("signs","")),
        "presentation":token_set(features.get("presentation","")),
        "history":token_set(features.get("history","")),
        "onset_duration":token_set(" ".join(str(features.get(k,"")) for k in ("onset","duration")))
    }
    field_weights = {"diagnosis":2.8,"symptoms":3.8,"clinical":2.6,"final":2.3,
                     "investigation":0.9,"area":0.45,"region":0.3,"tissue":0.25}
    query_weights = {"symptoms":1.45,"signs":1.6,"presentation":0.7,"history":0.65,"onset_duration":0.45}
    if not any(groups.values()):
        return []
    scored = []
    for rec in REFERENCE_RECORDS:
        score, matched = 0.0, set()
        for qname, qterms in groups.items():
            if not qterms: continue
            for field, weight in field_weights.items():
                overlap = qterms.intersection(token_set(rec.get(field,"")))
                if overlap:
                    matched.update(overlap)
                    score += query_weights[qname] * weight * sum(_IDF.get(t,1.0) for t in overlap)
        if score:
            scored.append((score,len(matched),rec,sorted(matched)))
    scored.sort(key=lambda x:(x[0],x[1]),reverse=True)
    result = []
    for score,count,rec,matched in scored[:max(1,min(limit,20))]:
        item = dict(rec)
        item["match_score"] = round(score,2)
        item["matched_terms"] = matched[:16]
        item["match_strength"] = "Higher text overlap" if count >= 8 else "Some text overlap" if count >= 4 else "Limited text overlap"
        result.append(item)
    return result

def replace_reference_from_xlsx(file_bytes: bytes, filename: str):
    """Read first sheet, preserve Excel row numbers and update shared status in place."""
    global REFERENCE_RECORDS, _IDF, _DOC_COUNT
    wb = load_workbook(io.BytesIO(file_bytes), read_only=True, data_only=True)
    try:
        ws = wb[wb.sheetnames[0]]
        it = ws.iter_rows(values_only=True)
        headers = [normalize(x).replace(" ","_") for x in next(it)]
        def pick(row, name):
            key = normalize(name).replace(" ","_")
            if key not in headers: return ""
            i = headers.index(key)
            return str(row[i]).strip() if i < len(row) and row[i] is not None else ""
        records = []
        for rownum,row in enumerate(it,start=2):
            diagnosis = pick(row,"Diagnosis")
            if not diagnosis: continue
            records.append({
                "source_row":rownum,"region":pick(row,"REGION"),"area":pick(row,"Area"),
                "tissue":pick(row,"Tissue"),"diagnosis":diagnosis,"symptoms":pick(row,"Symptoms"),
                "clinical":pick(row,"Clinical"),"investigation":pick(row,"Investigation"),
                "final":pick(row,"Final"),"treatment":pick(row,"Treatment"),
                "counselling":pick(row,"counselling")
            })
    finally:
        wb.close()
    if not records:
        raise ValueError("No rows with a Diagnosis value were found in the first worksheet.")
    REFERENCE_RECORDS = records
    labels = [r["diagnosis"] for r in records]
    complete = sum(all(str(r.get(k,"")).strip() for k in ("diagnosis","symptoms","clinical","investigation","final","treatment")) for r in records)
    REFERENCE_STATUS.clear()
    REFERENCE_STATUS.update({
        "loaded":True,"count":len(records),"diagnosis_count":len(labels),
        "distinct_diagnoses":len(set(labels)),"complete_entries":complete,
        "filename":str(filename)[:180],
        "message":"Workbook loaded in this running server instance. Re-upload after an ephemeral instance restart. Search matches are not diagnostic probabilities."
    })
    _IDF, _DOC_COUNT = _idf_map(REFERENCE_RECORDS)
    return REFERENCE_STATUS
