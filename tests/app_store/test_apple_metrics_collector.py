import importlib.util
import pathlib
import sqlite3
import tempfile
import time
import unittest

SCRIPT = pathlib.Path(__file__).resolve().parents[2] / "integrations" / "app-stores" / "apple" / "collect_macos_content_cache.py"
SPEC = importlib.util.spec_from_file_location("apple_cache_collector", SCRIPT)
COLLECTOR = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(COLLECTOR)


class AppleMetricsCollectorTests(unittest.TestCase):
    def setUp(self):
        self.tempdir = tempfile.TemporaryDirectory()
        self.db = pathlib.Path(self.tempdir.name) / "Metrics.db"
        connection = sqlite3.connect(self.db)
        connection.execute(
            """
            CREATE TABLE ZMETRIC (
                Z_PK INTEGER PRIMARY KEY,
                ZCREATIONDATE REAL NOT NULL,
                ZBYTESFROMCACHETOCLIENT INTEGER,
                ZBYTESFROMORIGINTOCLIENT INTEGER,
                ZBYTESFROMPARENTTOCLIENT INTEGER,
                ZBYTESFROMPEERTOCLIENT INTEGER,
                ZBYTESPURGEDTOTAL INTEGER,
                ZREQUESTSREJECTEDFORNOSPACE INTEGER
            )
            """
        )
        self.connection = connection
        self.original_db = COLLECTOR.METRICS_DB
        COLLECTOR.METRICS_DB = self.db

    def tearDown(self):
        self.connection.close()
        COLLECTOR.METRICS_DB = self.original_db
        self.tempdir.cleanup()

    def insert_row(self, cache=0, origin=0, parent=0, peer=0):
        core_data_date = time.time() - COLLECTOR.CORE_DATA_EPOCH
        self.connection.execute(
            """
            INSERT INTO ZMETRIC (
                ZCREATIONDATE, ZBYTESFROMCACHETOCLIENT,
                ZBYTESFROMORIGINTOCLIENT, ZBYTESFROMPARENTTOCLIENT,
                ZBYTESFROMPEERTOCLIENT, ZBYTESPURGEDTOTAL,
                ZREQUESTSREJECTEDFORNOSPACE
            ) VALUES (?, ?, ?, ?, ?, 0, 0)
            """,
            (core_data_date, cache, origin, parent, peer),
        )
        self.connection.commit()

    def test_sums_cache_and_origin_bytes_and_computes_ratio(self):
        self.insert_row(cache=300, origin=100, parent=0, peer=0)
        metrics, _ = COLLECTOR.read_metrics(10)
        self.assertEqual(metrics["bytes_from_cache_to_client"], 300)
        self.assertEqual(metrics["bytes_from_origin_to_client"], 100)
        self.assertEqual(metrics["bytes_served_to_client"], 400)
        self.assertEqual(metrics["cache_hit_ratio_basis_points"], 7500)
        self.assertEqual(metrics["metric_rows"], 1)

    def test_combines_multiple_native_metrics_rows(self):
        self.insert_row(cache=100, origin=100)
        self.insert_row(cache=200, origin=0, parent=50)
        metrics, _ = COLLECTOR.read_metrics(10)
        self.assertEqual(metrics["bytes_from_cache_to_client"], 300)
        self.assertEqual(metrics["bytes_from_origin_to_client"], 100)
        self.assertEqual(metrics["bytes_from_parent_to_client"], 50)
        self.assertEqual(metrics["bytes_served_to_client"], 450)
        self.assertEqual(metrics["cache_hit_ratio_basis_points"], 6667)

    def test_empty_window_is_not_reported_as_zero(self):
        with self.assertRaisesRegex(RuntimeError, "No Apple metrics rows"):
            COLLECTOR.read_metrics(10)


if __name__ == "__main__":
    unittest.main()
