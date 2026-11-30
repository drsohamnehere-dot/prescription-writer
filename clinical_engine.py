"""Local search and evidence retrieval for the RxDesk clinical workbook.

This is deterministic text retrieval, not a validated diagnostic algorithm.
It does not calculate disease probabilities or prescribe treatment.
"""
from __future__ import annotations

import bz2
import io
import json
import math
import re
from collections import Counter
from pathlib import Path
from typing import Any
from openpyxl import load_workbook

DATA_DIR = Path(__file__).resolve().parent / "data"
STOP_WORDS = {
    "the", "and", "for", "with", "from", "that", "this", "there", "have", "has", "had",
    "was", "were", "are", "is", "of", "to", "in", "on", "at", "by", "a", "an", "as",
    "or", "not", "no", "patient", "history", "since", "days", "day", "week", "weeks",
    "month", "months", "year", "years", "complains", "complaint", "presents", "presented",
    "reported", "reports", "show", "shows", "seen", "clinical", "examination", "symptom",
    "symptoms", "sign", "signs", "finding", "findings", "known", "normal", "abnormal",
}
SYNONYMS = {
    "pyrexia": "fever", "febrile": "fever", "dyspnea": "breathlessness", "dyspnoea": "breathlessness",
    "sob": "breathlessness", "shortness": "breathlessness", "emesis": "vomiting", "vomit": "vomiting",
    "diarrhoea": "diarrhea", "loose": "stool", "stools": "stool", "pruritus": "itching",
    "pruritic": "itching", "edema": "swelling", "oedema": "swelling", "icterus": "jaundice",
    "cephalalgia": "headache", "convulsion": "seizure", "convulsions": "seizure", "fits": "seizure",
    "dysuria": "painful", "haematuria": "hematuria", "haemoptysis": "hemoptysis",
    "palpitation": "palpitations", "palpitation": "palpitations", "weakness": "weakness",
    "lethargy": "fatigue", "tiredness": "fatigue", "rash": "rash", "erythema": "redness",
    "anorexia": "appetite", "constipation": "constipation", "syncope": "fainting",
}


def normalize(value: Any) -> str:
    return re.sub(r"[^a-z0-9]+", " ", str(value or "").lower()).strip()


def token_set(value: Any) -> set[str]:
    raw = [w for w in normalize(value).split() if len(w) > 2 and w not in STOP_WORDS]
    expanded = set(raw)
    for word in raw:
        if word in SYNONYMS:
            expanded.add(SYNONYMS[word])
        for source, target in SYNONYMS.items():
            if target == word:
                expanded.add(source)
    return expanded


def load_reference() -> tuple[list[dict[str, Any]], dict[str, Any]]:
    records: list[dict[str, Any]] = []
    for path in sorted(DATA_DIR.glob("clinical_reference_part_*.json.bz2")):
        with bz2.open(path, "rt", encoding="utf-8") as handle:
            chunk = json.load(handle)
            if isinstance(chunk, list):
                records.extend(chunk)
    if not records:
        return [], {
            "loaded": False, "count": 0, "diagnosis_count": 0,
            "distinct_diagnoses": 0, "complete_entries": 0,
            "message": "Upload the Common Clinical Diagnoses .xlsx workbook to load the clinical catalogue.",
        }
    diagnoses = [str(r.get("diagnosis", "")).strip() for r in records if str(r.get("diagnosis", "")).strip()]
    complete = sum(all(str(r.get(k, "")).strip() for k in ("diagnosis", "symptoms", "clinical", "investigation", "final", "treatment")) for r in records)
    status = {
        "loaded": True,
        "count": len(records),
        "diagnosis_count": len(diagnoses),
        "distinct_diagnoses": len(set(diagnoses)),
        "complete_entries": complete,
        "message": "Bundled catalogue loads automatically at startup. Search matches are not diagnostic probabilities.",
    }
    return records, status


def _idf_map(records: list[dict[str, Any]]) -> tuple[dict[str, float], int]:
    df: Counter[str] = Counter()
    for rec in records:
        terms = set()
        for field in ("diagnosis", "symptoms", "clinical", "final", "investigation", "region", "area", "tissue"):
            terms.update(token_set(rec.get(field, "")))
        df.update(terms)
    n = max(1, len(records))
    return ({term: math.log(1 + (n / (1 + freq))) + 1 for term, freq in df.items()}, n)


REFERENCE_RECORDS, REFERENCE_STATUS = load_reference()
_IDF, _DOC_COUNT = _idf_map(REFERENCE_RECORDS)


def rank_reference(features: dict[str, Any] | str, limit: int = 10) -> list[dict[str, Any]]:
    """Rank workbook rows by weighted text overlap; never interpret as probability."""
    if isinstance(features, str):
        features = {"presentation": features}
    query_groups = {
        "symptoms": token_set(features.get("symptoms", "")),
        "signs": token_set(features.get("signs", "")),
        "presentation": token_set(features.get("presentation", "")),
        "history": token_set(features.get("history", "")),
        "onset_duration": token_set(" ".join(str(features.get(k, "")) for k in ("onset", "duration"))),
    }
    # Age, sex and raw vitals are carried to the AI prompt but not text-scored.
    weights = {
        "diagnosis": 2.8, "symptoms": 3.8, "clinical": 2.6, "final": 2.3,
        "investigation": 0.9, "area": 0.45, "region": 0.3, "tissue": 0.25,
    }
    if not any(query_groups.values()):
        return []
    scored: list[tuple[float, int, dict[str, Any], list[str]]] = []
    for rec in REFERENCE_RECORDS:
        score = 0.0
        matched: set[str] = set()
        for qname, qterms in query_groups.items():
            if not qterms:
                continue
            qweight = {"symptoms": 1.45, "signs": 1.6, "presentation": 0.7, "history": 0.65, "onset_duration": 0.45}[qname]
            for field, fweight in weights.items():
                overlap = qterms.intersection(token_set(rec.get(field, "")))
                if overlap:
                    matched.update(overlap)
                    score += qweight * fweight * sum(_IDF.get(term, 1.0) for term in overlap)
        if score > 0:
            scored.append((score, len(matched), rec, sorted(matched)))
    scored.sort(key=lambda x: (x[0], x[1]), reverse=True)
    results = []
    for score, count, rec, matched in scored[: max(1, min(limit, 20))]:
        out = dict(rec)
        out["match_score"] = round(score, 2)
        out["matched_terms"] = matched[:16]
        out["match_strength"] = "Higher text overlap" if count >= 8 else "Some text overlap" if count >= 4 else "Limited text overlap"
        results.append(out)
    return results


def replace_reference_from_xlsx(file_bytes: bytes, filename: str) -> dict[str, Any]:
    """Load the user workbook into this running process, preserving worksheet row numbers."""
    global REFERENCE_RECORDS, REFERENCE_STATUS, _IDF, _DOC_COUNT
    workbook = load_workbook(io.BytesIO(file_bytes), read_only=True, data_only=True)
    try:
        worksheet = workbook[workbook.sheetnames[0]]
        iterator = worksheet.iter_rows(values_only=True)
        headers = [normalize(value).replace(" ", "_") for value in next(iterator)]
        def pick(row: tuple[Any, ...], *names: str) -> str:
            for name in names:
                key = normalize(name).replace(" ", "_")
                if key in headers:
                    index = headers.index(key)
                    if index < len(row):
                        value = row[index]
                        return str(value).strip() if value is not None else ""
            return ""
        records: list[dict[str, Any]] = []
        for row_number, row in enumerate(iterator, start=2):
            diagnosis = pick(row, "Diagnosis")
            if not diagnosis:
                continue
            records.append({
                "source_row": row_number, "region": pick(row, "REGION", "Region"),
                "area": pick(row, "Area"), "tissue": pick(row, "Tissue"),
                "diagnosis": diagnosis, "symptoms": pick(row, "Symptoms"),
                "clinical": pick(row, "Clinical"), "investigation": pick(row, "Investigation"),
                "final": pick(row, "Final"), "treatment": pick(row, "Treatment"),
                "counselling": pick(row, "counselling", "Counselling"),
            })
    finally:
        workbook.close()
    if not records:
        raise ValueError("No rows with a Diagnosis value were found in the first worksheet.")
    REFERENCE_RECORDS = records
    diagnoses = [r["diagnosis"] for r in records]
    complete = sum(all(str(r.get(k, "")).strip() for k in ("diagnosis", "symptoms", "clinical", "investigation", "final", "treatment")) for r in records)
    REFERENCE_STATUS = {
        "loaded": True, "count": len(records), "diagnosis_count": len(diagnoses),
        "distinct_diagnoses": len(set(diagnoses)), "complete_entries": complete,
        "filename": filename[:180],
        "message": "Workbook loaded in this running server instance. Re-upload after an ephemeral instance restart. Search matches are not diagnostic probabilities.",
    }
    _IDF, _DOC_COUNT = _idf_map(REFERENCE_RECORDS)
    return REFERENCE_STATUS
