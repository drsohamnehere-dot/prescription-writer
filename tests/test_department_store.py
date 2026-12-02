import unittest

from department_store import classify_department, DEPARTMENTS


class DepartmentClassificationTests(unittest.TestCase):
    def test_all_requested_departments_are_configured(self):
        self.assertEqual(len(DEPARTMENTS), 11)
        self.assertIn("Obstetrics & Gynaecology", DEPARTMENTS)

    def test_clinician_selection_overrides_keyword_suggestion(self):
        payload = {
            "department": "optha",
            "fields": [{"label": "Complaint", "value": "fracture after fall"}],
        }
        self.assertEqual(classify_department(payload), ("Ophthalmology", "clinician_selected"))

    def test_keyword_suggestion_for_orthopaedics(self):
        payload = {"fields": [{"label": "Diagnosis", "value": "distal radius fracture"}]}
        self.assertEqual(classify_department(payload), ("Orthopaedics", "keyword_suggestion"))

    def test_ambiguous_record_requires_review(self):
        self.assertEqual(classify_department({"fields": []}), ("Unclassified", "needs_clinician_review"))


if __name__ == "__main__":
    unittest.main()
