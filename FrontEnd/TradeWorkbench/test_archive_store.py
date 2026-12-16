from importlib.util import find_spec
from pathlib import Path
from tempfile import TemporaryDirectory
import sqlite3
import unittest

from archive_store import archive_ore, backfill, observations


class ArchiveTests(unittest.TestCase):
    def test_ore_input_formats(self):
        self.assertEqual(list(observations("#comment\n2026-02-16,FX/RATE/EUR/USD,1.1\n20260213 EUR-EURIBOR-6M 0.02")),
                         [("2026-02-16", "FX/RATE/EUR/USD", "1.1"), ("20260213", "EUR-EURIBOR-6M", "0.02")])

    @unittest.skipUnless(find_spec("duckdb"), "Install requirements-archive.txt for integration tests")
    def test_sqlite_backfill_and_ore_archive_round_trip(self):
        import duckdb

        with TemporaryDirectory() as temporary:
            folder = Path(temporary)
            archive = folder / "mm.duckdb"
            book = folder / "book.sqlite"
            with sqlite3.connect(book) as source:
                source.execute("CREATE TABLE bookings(trade_id TEXT,updated_at TEXT,portfolio TEXT,sample_id TEXT,fields_json TEXT)")
                source.execute("INSERT INTO bookings VALUES ('A','now','FX','FX:0','{}')")
                source.execute("CREATE TABLE metadata(key TEXT,value TEXT)")
                source.execute("INSERT INTO metadata VALUES (?, ?)",
                               ("latest_run:2026-02-16", '{"runId":"book-1","valuationDate":"2026-02-16"}'))
            (folder / "ore.xml").write_text(
                "<ORE><Setup><Parameter name='marketDataFile'>quote.csv</Parameter></Setup></ORE>", encoding="utf-8")
            (folder / "portfolio.xml").write_text('<Portfolio><Trade id="A"/></Portfolio>', encoding="utf-8")
            (folder / "quote.csv").write_text("2026-02-16,FX/RATE/EUR/USD,1.1\n", encoding="utf-8")
            run = {"runId":"ore-1", "valuationDate":"2026-02-16", "elapsedMs":4, "tradeId":"A",
                   "reports":{"npv":[{"TradeId":"A", "NPV":12.0}]}}
            for _ in range(2):
                backfill(archive, book, folder / "no-control.sqlite")
                archive_ore(archive, folder, run)
            with duckdb.connect(str(archive), read_only=True) as saved:
                self.assertEqual(saved.execute("SELECT count(*) FROM inputs.trade_versions").fetchone()[0], 1)
                self.assertEqual(saved.execute("SELECT count(*) FROM results.saved_objects").fetchone()[0], 1)
                self.assertEqual(saved.execute(
                    "SELECT numeric_value FROM results.ore_runs JOIN market.observations USING (snapshot_id)"
                ).fetchall(), [(1.1,)])
                self.assertEqual(saved.execute("SELECT row_count FROM results.ore_reports").fetchall(), [(1,)])


if __name__ == "__main__":
    unittest.main()
