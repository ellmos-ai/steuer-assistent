"""Regressionstests fuer Datenintegritaet, Privacy und sichere Exporte."""

from __future__ import annotations

import csv
import io
import json
import math
import os
import sqlite3
import sys
import tempfile
import time
import unittest
import zipfile
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, redirect_stderr, redirect_stdout
import decimal
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).parent.parent))

import steuer_assistent
from steuer_assistent.core import SteuerAssistent, _csv_safe, _is_reparse_link, _store_path, main

ROOT = Path(__file__).parent.parent


def _declared_version() -> str:
    """Die eine Quelle der Wahrheit fuer die Version: pyproject.toml."""
    for line in (ROOT / "pyproject.toml").read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if stripped.startswith("version"):
            return stripped.split("=", 1)[1].strip().strip('"').strip("'")
    raise AssertionError("Keine version in pyproject.toml gefunden")


class HardeningCase(unittest.TestCase):
    def setUp(self) -> None:
        # dir=Path.home(): Das Modul laesst Store und Export nur innerhalb des
        # Benutzerverzeichnisses zu (_require_user_path) -- eine gewollte
        # Schutzregel. Unter Windows liegt das Temp-Verzeichnis ohnehin dort
        # (%LOCALAPPDATA%\Temp), unter Linux dagegen in /tmp, also ausserhalb.
        # Ohne diese Angabe scheitern die Tests auf Linux an der eigenen
        # Schutzregel des Moduls statt an einem echten Fehler.
        self.tmp = tempfile.TemporaryDirectory(dir=Path.home())
        # Aufgeloest, weil das Modul jeden Pfad aufloest (siehe _store_path).
        # Auf Windows liefert tempfile teilweise die 8.3-Kurzform
        # (C:\Users\RUNNER~1\...), das Modul die Langform — ein Vergleich
        # unaufgeloester Pfade schlaegt dann fehl, obwohl beide dasselbe
        # Verzeichnis meinen. Genau so auf den GitHub-Windows-Runnern passiert.
        self.root = Path(self.tmp.name).resolve()
        self.db_path = self.root / "steuer.db"
        self.sa = SteuerAssistent(self.db_path)
        self.sa.connect()

    def tearDown(self) -> None:
        self.sa.close()
        self.tmp.cleanup()

    def test_add_rejects_unknown_category(self) -> None:
        with self.assertRaisesRegex(ValueError, "Unbekannte Kategorie"):
            self.sa.add_beleg("Privatvergnuegen", 10, datum="2026-01-01")

    def test_add_rejects_invalid_amounts(self) -> None:
        for value in (0, -1, math.nan, math.inf, "1.001", "kein-betrag", 10**100):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    self.sa.add_beleg("Arbeitsmittel", value, datum="2026-01-01")

    def test_add_rejects_invalid_date(self) -> None:
        for value in ("2026-02-30", "01.02.2026", "2026-1-1"):
            with self.subTest(value=value):
                with self.assertRaisesRegex(ValueError, "ISO-Datum"):
                    self.sa.add_beleg("Arbeitsmittel", 10, datum=value)

    def test_money_is_stored_and_aggregated_as_cents(self) -> None:
        for _ in range(10):
            self.sa.add_beleg("Arbeitsmittel", 0.1, datum="2026-01-01")
        agg = self.sa.werbungskosten(2026)
        self.assertEqual(agg["gesamt_eur"], 1.0)
        self.assertEqual(agg["gesamt_cent"], 100)
        cents = self.sa.connect().execute(
            "SELECT SUM(betrag_cent) FROM belege"
        ).fetchone()[0]
        self.assertEqual(cents, 100)

    def test_numbers_are_not_reused_after_delete(self) -> None:
        first = self.sa.add_beleg("Arbeitsmittel", 10, datum="2026-01-01")
        second = self.sa.add_beleg("Arbeitsmittel", 10, datum="2026-01-01")
        self.assertTrue(self.sa.delete_beleg(second["nummer"]))
        third = self.sa.add_beleg("Arbeitsmittel", 10, datum="2026-01-01")
        self.assertEqual(first["nummer"], "B-20260101-001")
        self.assertEqual(third["nummer"], "B-20260101-003")

    def test_parallel_writers_get_unique_numbers(self) -> None:
        self.sa.close()

        def add_one(_: int) -> str:
            with SteuerAssistent(self.db_path) as assistant:
                return assistant.add_beleg(
                    "Arbeitsmittel", 1, datum="2026-01-02"
                )["nummer"]

        with ThreadPoolExecutor(max_workers=4) as pool:
            numbers = list(pool.map(add_one, range(8)))
        self.assertEqual(len(set(numbers)), 8)
        self.assertEqual(min(numbers), "B-20260102-001")
        self.assertEqual(max(numbers), "B-20260102-008")

    def test_legacy_real_amounts_are_migrated_to_cents(self) -> None:
        self.sa.close()
        legacy = self.root / "legacy.db"
        with closing(sqlite3.connect(legacy)) as conn:
            conn.executescript(
                """
                CREATE TABLE belege (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    nummer TEXT NOT NULL UNIQUE,
                    datum TEXT NOT NULL,
                    kategorie TEXT NOT NULL,
                    betrag_eur REAL NOT NULL,
                    notiz TEXT,
                    beleg_datei TEXT,
                    erstellt_am TEXT NOT NULL DEFAULT (datetime('now'))
                );
                INSERT INTO belege
                    (nummer, datum, kategorie, betrag_eur)
                VALUES ('B-20260101-007', '2026-01-01', 'Arbeitsmittel', 12.34);
                """
            )
            conn.commit()
        with SteuerAssistent(legacy) as migrated:
            row = migrated.connect().execute(
                "SELECT betrag_cent FROM belege WHERE nummer = ?",
                ("B-20260101-007",),
            ).fetchone()
            self.assertEqual(row[0], 1234)
            added = migrated.add_beleg("Arbeitsmittel", 1, datum="2026-01-01")
            self.assertEqual(added["nummer"], "B-20260101-008")

    def test_export_is_neutral_private_bundle_and_formula_safe(self) -> None:
        self.sa.add_beleg(
            "Arbeitsmittel",
            49.9,
            datum="2026-03-15",
            notiz='=HYPERLINK("https://example.invalid")',
        )
        out = self.root / "STEUER_UNTERLAGEN_2026.zip"
        result = self.sa.export_steuerunterlagen(2026, out)
        self.assertEqual(result, out)
        with zipfile.ZipFile(out) as archive:
            self.assertIsNone(archive.testzip())
            self.assertEqual(
                set(archive.namelist()),
                {
                    "HINWEIS.txt",
                    "belege_2026.csv",
                    "zusammenfassung_2026.txt",
                },
            )
            notice = archive.read("HINWEIS.txt").decode("utf-8")
            self.assertIn("kein ELSTER", notice)
            self.assertIn("nicht zur direkten Übermittlung", notice)
            csv_text = archive.read("belege_2026.csv").decode("utf-8-sig")
            self.assertIn("'=HYPERLINK", csv_text)

    def test_export_refuses_overwrite_and_leaves_no_temp_file(self) -> None:
        self.sa.add_beleg("Arbeitsmittel", 10, datum="2026-01-01")
        out = self.root / "STEUER_UNTERLAGEN_2026.zip"
        out.write_bytes(b"bestehend")
        with self.assertRaises(FileExistsError):
            self.sa.export_steuerunterlagen(2026, out)
        self.assertEqual(out.read_bytes(), b"bestehend")
        self.assertEqual(list(self.root.glob(".steuer-export-*.tmp")), [])
        self.assertEqual(self.sa.status()["anzahl_exporte"], 0)

    def test_failed_export_leaves_no_target_or_temp_file(self) -> None:
        self.sa.add_beleg("Arbeitsmittel", 10, datum="2026-01-01")
        out = self.root / "STEUER_UNTERLAGEN_2026.zip"
        with mock.patch.object(zipfile.ZipFile, "writestr", side_effect=OSError("boom")):
            with self.assertRaises(OSError):
                self.sa.export_steuerunterlagen(2026, out)
        self.assertFalse(out.exists())
        self.assertEqual(list(self.root.glob(".steuer-export-*.tmp")), [])
        self.assertEqual(self.sa.status()["anzahl_exporte"], 0)

    def test_store_and_export_must_stay_below_user_home(self) -> None:
        outside = Path(Path.home().anchor) / "steuer-assistent-outside" / "test.db"
        with self.assertRaisesRegex(ValueError, "Benutzerverzeichnis"):
            SteuerAssistent(outside)

        outside_zip = outside.with_suffix(".zip")
        with self.assertRaisesRegex(ValueError, "Benutzerverzeichnis"):
            self.sa.export_steuerunterlagen(2026, outside_zip)

    def test_cli_redacts_notes_and_store_path_by_default(self) -> None:
        self.sa.add_beleg(
            "Arbeitsmittel", 10, datum="2026-01-01", notiz="VERTRAULICHE-NOTIZ"
        )
        self.sa.close()
        list_stdout = io.StringIO()
        with redirect_stdout(list_stdout):
            self.assertEqual(main(["--store", str(self.db_path), "list"]), 0)
        self.assertNotIn("VERTRAULICHE-NOTIZ", list_stdout.getvalue())

        status_stdout = io.StringIO()
        with redirect_stdout(status_stdout):
            self.assertEqual(main(["--store", str(self.db_path), "status"]), 0)
        self.assertNotIn(str(self.db_path), status_stdout.getvalue())

    def test_api_ergonomics_and_aliases(self) -> None:
        # Test betrag kwarg
        beleg = self.sa.add_beleg("Arbeitsmittel", betrag=42.50, datum="2026-05-10", notiz="Tastatur")
        self.assertEqual(beleg["betrag_eur"], 42.50)
        self.assertEqual(beleg["kategorie"], "Arbeitsmittel")

        # Test get_werbungskosten alias
        agg = self.sa.get_werbungskosten(2026)
        self.assertEqual(agg["gesamt_eur"], 42.50)
        self.assertEqual(len(agg["kategorien"]), 1)

        # Test export_arbeitsunterlage alias
        out = self.root / "STEUER_UNTERLAGEN_2026.zip"
        res = self.sa.export_arbeitsunterlage(2026, out)
        self.assertEqual(res, out)
        self.assertTrue(out.is_file())

    def test_add_beleg_rejects_missing_amount(self) -> None:
        with self.assertRaisesRegex(ValueError, "Betrag in Euro"):
            self.sa.add_beleg("Arbeitsmittel", datum="2026-05-10")

    def test_export_runs_preserves_exact_cents_without_float_truncation(self) -> None:
        # 0.29 * 100 == 28.999999999999996 in IEEE-754 float (CWE-682).
        self.sa.add_beleg("Arbeitsmittel", "0.29", datum="2026-04-01")
        out = self.root / "STEUER_UNTERLAGEN_2026_CENT.zip"
        self.sa.export_steuerunterlagen(2026, out)
        row = self.sa.connect().execute(
            "SELECT summe_cent, summe_eur FROM export_runs WHERE datei = ?",
            (out.name,),
        ).fetchone()
        self.assertEqual(row["summe_cent"], 29)
        self.assertAlmostEqual(row["summe_eur"], 0.29)

    def test_money_to_cents_blocks_huge_exponent_dos_and_bool_or_conflicting_kwargs(self) -> None:
        t0 = time.perf_counter()
        for bad in (
            "1e99999999",
            "99999999999999999.99",
            "92233720368547758.08",
            True,
            False,
            [10],
            {"betrag": 10},
            "1" * 65,
        ):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    self.sa.add_beleg("Arbeitsmittel", bad, datum="2026-01-01")
        elapsed = time.perf_counter() - t0
        self.assertLess(elapsed, 0.5, "Decimal exponent guard must run in O(1)")

        with self.assertRaisesRegex(ValueError, "nicht beides gleichzeitig"):
            self.sa.add_beleg("Arbeitsmittel", 10.0, betrag=20.0, datum="2026-01-01")

    def test_store_and_export_reject_home_root_bach_paths_and_preserve_parent_mode(self) -> None:
        with self.assertRaisesRegex(ValueError, "Benutzerverzeichnis"):
            SteuerAssistent(Path.home())
        with self.assertRaisesRegex(ValueError, "bach.db|BACH"):
            SteuerAssistent(self.root / "bach.db")
        with self.assertRaisesRegex(ValueError, "bach.db|BACH"):
            SteuerAssistent(self.root / ".bach" / "steuer.db")
        with self.assertRaisesRegex(ValueError, "Verzeichnis"):
            SteuerAssistent(self.root)
        with self.assertRaisesRegex(ValueError, "bach.db|BACH"):
            self.sa.export_steuerunterlagen(2026, self.root / ".bach" / "out.zip")
        with self.assertRaisesRegex(ValueError, r"\.zip"):
            self.sa.export_steuerunterlagen(2026, self.root / ".zip")

        bach_dummy = self.root / "bach.db"
        bach_dummy.write_text("dummy", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "bach.db|BACH"):
            self.sa.add_beleg(
                "Arbeitsmittel", 10, datum="2026-01-01", beleg_datei=str(bach_dummy)
            )

        # Pre-existing parent directory must NOT be re-permissioned via os.chmod.
        existing_sub = self.root / "shared_dir"
        existing_sub.mkdir()
        with mock.patch.object(os, "chmod") as chmod_mock:
            with SteuerAssistent(existing_sub / "custom.db"):
                pass
        chmod_targets = [Path(call.args[0]) for call in chmod_mock.call_args_list]
        self.assertNotIn(existing_sub, chmod_targets)

    def test_csv_formula_shield_covers_bom_zero_width_and_pipe_triggers(self) -> None:
        payloads = [
            '\ufeff=HYPERLINK("https://example.invalid")',
            "\u200b+SUM(1,2)",
            "|calc.exe",
        ]
        for idx, note in enumerate(payloads, start=1):
            self.sa.add_beleg(
                "Arbeitsmittel", 5.0, datum=f"2026-06-0{idx}", notiz=note
            )
        # Leading tab in add_beleg is stripped by _optional_text and still shielded as '=1+1
        self.sa.add_beleg("Arbeitsmittel", 5.0, datum="2026-06-04", notiz="\t=1+1")
        out = self.root / "STEUER_UNTERLAGEN_2026_SHIELD.zip"
        self.sa.export_steuerunterlagen(2026, out)
        with zipfile.ZipFile(out) as archive:
            csv_text = archive.read("belege_2026.csv").decode("utf-8-sig")
        parsed_notes = [row["notiz"] for row in csv.DictReader(io.StringIO(csv_text))]
        self.assertEqual(
            parsed_notes,
            ["'" + note for note in payloads] + ["'=1+1"],
        )
        # Direct defense-in-depth check on unstripped legacy DB values
        self.assertEqual(_csv_safe("\t=1+1"), "'\t=1+1")
        self.assertEqual(_csv_safe("\n@SUM(A1)"), "'\n@SUM(A1)")

    def test_control_characters_and_ansi_escapes_rejected_and_multiline_cli_sanitized(self) -> None:
        for bad_note in ("abc\x00def", "\x1b[31mRED\x1b[0m", "\x9b2J", "del\x7fchar"):
            with self.subTest(bad_note=bad_note):
                with self.assertRaises(ValueError):
                    self.sa.add_beleg(
                        "Arbeitsmittel", 10, datum="2026-01-01", notiz=bad_note
                    )
        with self.assertRaises(ValueError):
            self.sa.get_beleg("B-20260101-001\x00")
        with self.assertRaises(ValueError):
            self.sa.delete_beleg("B-20260101-001\x00")
        with self.assertRaises(ValueError):
            self.sa.list_belege(kategorie="Arbeitsmittel\x00")

        self.sa.add_beleg(
            "Arbeitsmittel",
            15.0,
            datum="2026-01-05",
            notiz="Zeile 1\nFAKE-BELEG-ZEILE",
        )
        self.sa.close()
        out_buf = io.StringIO()
        with redirect_stdout(out_buf):
            self.assertEqual(
                main(["--store", str(self.db_path), "list", "--mit-notiz"]), 0
            )
        lines = [ln for ln in out_buf.getvalue().splitlines() if ln.strip()]
        self.assertEqual(len(lines), 1)
        self.assertIn("Zeile 1 FAKE-BELEG-ZEILE", lines[0])

    def test_validate_year_rejects_bool_and_integer_overflow_cleanly(self) -> None:
        for bad_year in (True, False, 999, 10000, -2026, 10**30):
            with self.subTest(bad_year=bad_year):
                with self.assertRaisesRegex(ValueError, "vierstellige Ganzzahl"):
                    self.sa.werbungskosten(bad_year)  # type: ignore[arg-type]

        self.sa.close()
        err_buf = io.StringIO()
        with redirect_stderr(err_buf):
            rc = main(
                [
                    "--store",
                    str(self.db_path),
                    "werbungskosten",
                    "--jahr",
                    "100000000000000000000",
                ]
            )
        self.assertEqual(rc, 2)
        self.assertIn("vierstellige Ganzzahl", err_buf.getvalue())

    def test_symlinks_and_parent_symlinks_rejected_across_store_receipt_and_export(self) -> None:
        real_dir = self.root / "real_dir"
        real_dir.mkdir()
        real_doc = real_dir / "doc.pdf"
        real_doc.write_text("beleg", encoding="utf-8")
        self.assertFalse(_is_reparse_link(real_dir))

        fake_links = {"link_dir", "leaf_doc.pdf", "link_out.zip", "link_store.db"}
        with mock.patch(
            "steuer_assistent.core._is_reparse_link",
            side_effect=lambda p: Path(p).name in fake_links,
        ):
            with self.assertRaisesRegex(ValueError, "symbolischen Link"):
                SteuerAssistent(self.root / "link_store.db")
            with self.assertRaisesRegex(ValueError, "symbolischen Link"):
                SteuerAssistent(self.root / "link_dir" / "nested.db")
            with self.assertRaisesRegex(ValueError, "symbolischen Link"):
                SteuerAssistent(self.root / "nonexistent" / ".." / "link_dir" / "nested.db")
            with self.assertRaisesRegex(ValueError, "symbolischen Link"):
                self.sa.add_beleg(
                    "Arbeitsmittel", 10, datum="2026-01-01", beleg_datei=str(self.root / "leaf_doc.pdf")
                )
            with self.assertRaisesRegex(ValueError, "symbolischen Link"):
                self.sa.add_beleg(
                    "Arbeitsmittel", 10, datum="2026-01-01", beleg_datei=str(self.root / "link_dir" / "doc.pdf")
                )
            with self.assertRaisesRegex(ValueError, "symbolischen Link"):
                self.sa.export_steuerunterlagen(2026, self.root / "link_out.zip")
            with self.assertRaisesRegex(ValueError, "symbolischen Link"):
                self.sa.export_steuerunterlagen(2026, self.root / "link_dir" / "out.zip")

        # Additional unmocked OS-level symlink check where privileges permit (Linux/macOS/Dev-Mode Windows)
        link_dir = self.root / "os_link_dir"
        leaf_link = self.root / "os_leaf_doc.pdf"
        symlink_created = False
        try:
            os.symlink(real_dir, link_dir, target_is_directory=True)
            os.symlink(real_doc, leaf_link)
            symlink_created = True
        except OSError:
            symlink_created = False

        if symlink_created:
            self.assertTrue(_is_reparse_link(link_dir))
            self.assertTrue(_is_reparse_link(leaf_link))
            with self.assertRaisesRegex(ValueError, "symbolischen Link"):
                SteuerAssistent(link_dir / "escape.db")
            with self.assertRaisesRegex(ValueError, "symbolischen Link"):
                self.sa.add_beleg(
                    "Arbeitsmittel", 10, datum="2026-01-01", beleg_datei=str(leaf_link)
                )
            with self.assertRaisesRegex(ValueError, "symbolischen Link"):
                self.sa.export_steuerunterlagen(2026, link_dir / "escape.zip")

    def test_corrupt_legacy_database_values_fail_closed_without_type_or_overflow_crash(self) -> None:
        legacy_amounts = [
            ("null_eur.db", "NULL"),
            ("str_eur.db", "'kein-betrag'"),
            ("neg_eur.db", "-5.0"),
            ("zero_eur.db", "0.0"),
            ("inf_eur.db", "1e309"),
        ]
        for filename, sql_literal in legacy_amounts:
            with self.subTest(case=filename):
                db_file = self.root / filename
                with closing(sqlite3.connect(db_file)) as conn:
                    conn.executescript(
                        f"""
                        CREATE TABLE belege (
                            id INTEGER PRIMARY KEY AUTOINCREMENT,
                            nummer TEXT NOT NULL UNIQUE,
                            datum TEXT NOT NULL,
                            kategorie TEXT NOT NULL,
                            betrag_eur REAL,
                            notiz TEXT,
                            beleg_datei TEXT,
                            erstellt_am TEXT NOT NULL DEFAULT (datetime('now'))
                        );
                        INSERT INTO belege (nummer, datum, kategorie, betrag_eur)
                        VALUES ('B-20260101-001', '2026-01-01', 'Arbeitsmittel', {sql_literal});
                        """
                    )
                    conn.commit()
                candidate = SteuerAssistent(db_file)
                with self.assertRaises(ValueError):
                    candidate.connect()
                self.assertIsNone(candidate._conn)

        bad_modern = [
            (
                "bad_cent_type.db",
                "INSERT INTO belege (nummer, datum, kategorie, betrag_eur, betrag_cent) "
                "VALUES ('B-20260101-001', '2026-01-01', 'Arbeitsmittel', 10.0, 'abc');",
            ),
            (
                "bad_export_cent.db",
                "INSERT INTO export_runs (jahr, datei, anzahl_belege, summe_eur, summe_cent) "
                "VALUES (2026, 'x.zip', 1, 10.0, -1);",
            ),
            (
                "bad_nummer_int.db",
                "INSERT INTO belege (nummer, datum, kategorie, betrag_eur, betrag_cent) "
                "VALUES (12345, '2026-01-01', 'Arbeitsmittel', 10.0, 1000);",
            ),
            (
                "bad_seq_overflow.db",
                "INSERT INTO belege (nummer, datum, kategorie, betrag_eur, betrag_cent) "
                "VALUES ('B-20260101-99999999999999999999999999', '2026-01-01', 'Arbeitsmittel', 10.0, 1000);",
            ),
        ]
        for filename, insert_sql in bad_modern:
            with self.subTest(case=filename):
                db_file = self.root / filename
                with closing(sqlite3.connect(db_file)) as conn:
                    conn.executescript(
                        f"""
                        CREATE TABLE werbungskosten_kategorien (
                            kategorie TEXT PRIMARY KEY,
                            beschreibung TEXT,
                            aktiv INTEGER NOT NULL DEFAULT 1
                        );
                        INSERT INTO werbungskosten_kategorien VALUES ('Arbeitsmittel', 'Seed', 1);
                        CREATE TABLE belege (
                            id INTEGER PRIMARY KEY AUTOINCREMENT,
                            nummer BLOB NOT NULL UNIQUE,
                            datum TEXT NOT NULL,
                            kategorie TEXT NOT NULL,
                            betrag_eur REAL NOT NULL,
                            betrag_cent BLOB NOT NULL,
                            notiz TEXT,
                            beleg_datei TEXT,
                            erstellt_am TEXT NOT NULL DEFAULT (datetime('now'))
                        );
                        CREATE TABLE export_runs (
                            id INTEGER PRIMARY KEY AUTOINCREMENT,
                            jahr INTEGER NOT NULL,
                            datei TEXT NOT NULL,
                            erzeugt_am TEXT NOT NULL DEFAULT (datetime('now')),
                            anzahl_belege INTEGER NOT NULL,
                            summe_eur REAL NOT NULL,
                            summe_cent BLOB NOT NULL
                        );
                        {insert_sql}
                        """
                    )
                    conn.commit()
                candidate = SteuerAssistent(db_file)
                with self.assertRaises(ValueError):
                    candidate.connect()
                self.assertIsNone(candidate._conn)

    def test_unicode_format_csv_shield_whitespace_env_iso_year_and_decimal_context(self) -> None:
        for tricky in ("\u00a0\u200b=1+1", "\u00ad+SUM(A1)", " \tfoo", "\u2028=1+1"):
            with self.subTest(tricky=tricky):
                shielded = _csv_safe(tricky)
                self.assertIsInstance(shielded, str)
                self.assertTrue(str(shielded).startswith("'"))

        with self.assertRaises(ValueError):
            self.sa.add_beleg("Arbeitsmittel", 10, datum="2026-01-01", notiz="\u202eevil")
        with self.assertRaisesRegex(ValueError, "ISO-Datum"):
            self.sa.add_beleg("Arbeitsmittel", 10, datum="0999-12-31")
        with self.assertRaisesRegex(ValueError, "vorhandene Datei"):
            self.sa.add_beleg("Arbeitsmittel", 10, datum="2026-01-01", beleg_datei="   ")

        with mock.patch.dict(os.environ, {"STEUER_ASSISTENT_DB": "   "}):
            with self.assertRaisesRegex(ValueError, "STEUER_ASSISTENT_DB"):
                _store_path(None)
        with mock.patch.dict(os.environ, {"STEUER_ASSISTENT_DB": ""}):
            expected_default = (Path.home() / ".steuer-assistent" / "steuer.db").resolve(strict=False)
            self.assertEqual(_store_path(None), expected_default)

        ctx = decimal.getcontext()
        old_prec = ctx.prec
        try:
            ctx.prec = 3
            added = self.sa.add_beleg("Arbeitsmittel", "12345.67", datum="2026-07-01", notiz="\u00ad=1+1")
        finally:
            ctx.prec = old_prec
        self.assertEqual(added["betrag_eur"], 12345.67)
        self.assertEqual(len(self.sa.list_belege(kategorie="")), 1)

        out = self.root / "STEUER_UNTERLAGEN_2026_ROUND2.zip"
        self.sa.export_steuerunterlagen(2026, out)
        with zipfile.ZipFile(out) as archive:
            csv_text = archive.read("belege_2026.csv").decode("utf-8-sig")
        rows = list(csv.DictReader(io.StringIO(csv_text)))
        self.assertEqual(rows[0]["notiz"], "'\u00ad=1+1")

    def test_failed_first_connect_keeps_store_created_by_other_process(self) -> None:
        """Ein Store, den ein anderer Prozess zwischen Prüfung und Anlage erzeugt, bleibt erhalten."""
        raced = self.root / "raced.db"
        late = SteuerAssistent(raced)
        real_open = os.open
        real_init_schema = SteuerAssistent._init_schema
        state: dict = {"other": None}

        def other_process_creates_store_first(path, flags, *args, **kwargs):
            if Path(path) == raced and flags & os.O_CREAT and state["other"] is None:
                state["other"] = SteuerAssistent(raced)
                state["other"].add_beleg("Arbeitsmittel", "12.34", datum="2026-01-01")
            return real_open(path, flags, *args, **kwargs)

        def init_schema_fails_for_late_process(instance: SteuerAssistent) -> None:
            if instance is late:
                raise sqlite3.OperationalError("database is locked")
            real_init_schema(instance)

        with mock.patch.object(os, "open", other_process_creates_store_first):
            with mock.patch.object(SteuerAssistent, "_init_schema", init_schema_fails_for_late_process):
                with self.assertRaises(sqlite3.OperationalError):
                    late.connect()
        try:
            self.assertIsNotNone(state["other"])
            self.assertTrue(raced.is_file())
            self.assertEqual(len(state["other"].list_belege(jahr=2026)), 1)
        finally:
            if state["other"] is not None:
                state["other"].close()

    def test_failed_first_connect_removes_own_empty_store(self) -> None:
        fresh = self.root / "fresh.db"
        sa = SteuerAssistent(fresh)
        with mock.patch.object(SteuerAssistent, "_init_schema", side_effect=sqlite3.OperationalError("boom")):
            with self.assertRaises(sqlite3.OperationalError):
                sa.connect()
        self.assertFalse(fresh.exists())


class MetadataContractCase(unittest.TestCase):
    def test_versions_and_visibility_are_synchronized(self) -> None:
        # Seit der Veroeffentlichung 2026-07-23 ist "public" der verbindliche
        # Soll-Zustand fuer beide Metadatendateien; sensible Datenklassifikation
        # und Netzwerk-Abstinenz bleiben unveraendert.
        #
        # Die Versionen werden gegen pyproject.toml geprueft, nicht gegen ein
        # Literal: Ein fest eingetragener Wert bestaetigt jede spaetere Drift,
        # statt sie zu melden (real passiert zwischen 0.2.0 und 0.2.2 —
        # pyproject und llms.txt wanderten, Manifeste und __version__ nicht).
        expected = _declared_version()
        legacy = json.loads((ROOT / "ellmos-module.json").read_text(encoding="utf-8"))
        current = json.loads((ROOT / "ellmos-module.v2.json").read_text(encoding="utf-8"))
        self.assertEqual(legacy["version"], expected)
        self.assertEqual(current["version"], expected)
        self.assertEqual(steuer_assistent.__version__, expected)
        self.assertEqual(legacy["visibility"], "public")
        self.assertEqual(current["visibility"], "public")
        self.assertEqual(current["boundaries"]["network"], "none")
        self.assertEqual(current["boundaries"]["data"], "sensitive")
        self.assertIn("domain.tax.workpaper_export", current["provides"])

    def test_documentation_does_not_claim_official_export_or_deductibility(self) -> None:
        for name in ("AGENTS.md", "README.md", "README_de.md", "SKILL.md", "SKILL.en.md", "pyproject.toml"):
            with self.subTest(name=name):
                text = (ROOT / name).read_text(encoding="utf-8")
                self.assertNotIn("FINANZAMT.zip", text)
                self.assertNotIn("1=absetzbar", text)

    def test_llms_api_example_uses_neutral_export_alias(self) -> None:
        text = (ROOT / "llms.txt").read_text(encoding="utf-8")
        self.assertIn("sa.export_arbeitsunterlage(jahr=2026)", text)
        self.assertNotIn("sa.export_finanzamt(", text)

    def test_multilingual_docs_exist_and_consistent(self) -> None:
        readme_en = (ROOT / "README.md").read_text(encoding="utf-8")
        readme_de = (ROOT / "README_de.md").read_text(encoding="utf-8")
        skill_de = (ROOT / "SKILL.md").read_text(encoding="utf-8")
        skill_en = (ROOT / "SKILL.en.md").read_text(encoding="utf-8")

        self.assertIn("README_de.md", readme_en)
        self.assertIn("README.md", readme_de)
        expected = _declared_version()
        self.assertIn(f"version: {expected}", skill_de)
        self.assertIn(f"version: {expected}", skill_en)


if __name__ == "__main__":
    unittest.main()
