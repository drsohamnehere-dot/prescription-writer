import os
import sys
import types
import unittest
from unittest.mock import patch

import app


class AnalyticsDatabaseFallbackTests(unittest.TestCase):
    def test_clinical_database_fallback_requires_opt_in_and_uses_separate_connection(self):
        calls = []
        expected_connection = object()

        def fake_connect(url, **kwargs):
            calls.append(url)
            if url == "postgresql://analytics-invalid":
                raise OSError("analytics database unavailable")
            if url == "postgresql://rxdesk-dedicated":
                return expected_connection
            raise AssertionError("Unexpected database URL")

        fake_psycopg = types.ModuleType("psycopg")
        fake_psycopg.connect = fake_connect

        with (
            patch.object(app, "ANALYTICS_DATABASE_URL", ""),
            patch.object(app, "ANALYTICS_CONFIGURED_DATABASE_URL", "postgresql://analytics-invalid"),
            patch.object(app, "CLINICAL_DATABASE_URL", "postgresql://rxdesk-dedicated"),
            patch.object(app, "USE_CLINICAL_DATABASE_FOR_ANALYTICS", True),
            patch.object(app, "_ACTIVE_ANALYTICS_DATABASE_URL", ""),
            patch.dict(os.environ, {"RENDER": "true"}),
            patch.dict(sys.modules, {"psycopg": fake_psycopg}),
        ):
            connection = app._analytics_connection()

        self.assertIs(connection, expected_connection)
        self.assertEqual(calls, ["postgresql://analytics-invalid", "postgresql://rxdesk-dedicated"])

    def test_clinical_database_is_not_used_without_explicit_opt_in(self):
        fake_psycopg = types.ModuleType("psycopg")
        fake_psycopg.connect = lambda *args, **kwargs: self.fail("Database connection must not be attempted")

        with (
            patch.object(app, "ANALYTICS_DATABASE_URL", ""),
            patch.object(app, "ANALYTICS_CONFIGURED_DATABASE_URL", ""),
            patch.object(app, "CLINICAL_DATABASE_URL", "postgresql://rxdesk-dedicated"),
            patch.object(app, "USE_CLINICAL_DATABASE_FOR_ANALYTICS", False),
            patch.object(app, "_ACTIVE_ANALYTICS_DATABASE_URL", ""),
            patch.dict(os.environ, {"RENDER": "true"}),
            patch.dict(sys.modules, {"psycopg": fake_psycopg}),
        ):
            with self.assertRaisesRegex(RuntimeError, "not configured"):
                app._analytics_connection()


if __name__ == "__main__":
    unittest.main()
