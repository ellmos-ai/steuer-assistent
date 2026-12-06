#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
core.py — Kernlogik des steuer-assistent Moduls
================================================

Öffentliches Modul (MIT). Rechtliche Ersteinschätzung (StBerG, RDG, UWG, BGB,
DSGVO) siehe README.md, Abschnitt "Rechtlicher Rahmen und Betriebsform" —
gilt nur für die dort beschriebene Betriebsform (reine lokale Selbstanwendung).

Extrahiert aus BACH agents/_experts/steuer/ (MIT).
Eigener SQLite-Store; kein Zugriff auf bach.db.

Copyright (c) 2026 ellmos / BACH Contributors — MIT License
"""

from __future__ import annotations

import argparse
import csv
import io
import math
import os
import re
import sqlite3
import stat
import sys
import tempfile
import unicodedata
import zipfile
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation, localcontext
from pathlib import Path
from typing import Optional

_MAX_SQLITE_INT64 = 9_223_372_036_854_775_807
_MAX_AMOUNT_STR_LEN = 64
_CSV_FORMULA_PREFIXES = ("=", "+", "-", "@", "|")
_CSV_RAW_CONTROL_STARTS = ("\t", "\r", "\n", "\x0b", "\x0c", "\x85", "\u2028", "\u2029")
_BIDI_CONTROL_CHARS = frozenset(
    {
        "\u061c",
        "\u200e",
        "\u200f",
        "\u202a",
        "\u202b",
        "\u202c",
        "\u202d",
        "\u202e",
        "\u2066",
        "\u2067",
        "\u2068",
        "\u2069",
    }
)


def _has_unsafe_control_chars(text: str, *, allow_whitespace: bool) -> bool:
    """Erkennt NUL-, C0-, DEL-, C1- und Bidi-Steuerzeichen (z. B. ANSI/OSC/RLO)."""
    for ch in text:
        code = ord(ch)
        if code == 0:
            return True
        if code < 0x20:
            if allow_whitespace and ch in ("\t", "\n", "\r"):
                continue
            return True
        if 0x7F <= code <= 0x9F:
            return True
        if ch in _BIDI_CONTROL_CHARS:
            return True
    return False


def _is_reparse_link(path: Path) -> bool:
    """Erkennt Symlinks und NTFS-Junctions ohne OneDrive-Cloud-Ordner zu blockieren."""
    if path.is_symlink():
        return True
    try:
        os.readlink(path)
        return True
    except OSError:
        return False


def _reject_symlinks_below_home(raw_path: Path, label: str) -> None:
    """Weist Blatt- und Zwischenordner-Symlinks sowie Junctions unterhalb $HOME ab."""
    home_raw = Path.home()
    home_abs = Path(os.path.abspath(home_raw))
    home_resolved = home_raw.resolve(strict=False)

    raw_abs = raw_path if raw_path.is_absolute() else Path.cwd() / raw_path
    norm_abs = Path(os.path.abspath(raw_abs))

    for candidate in (raw_abs, norm_abs):
        for current in (candidate, *candidate.parents):
            if current in (home_raw, home_abs, home_resolved):
                break
            if _is_reparse_link(current):
                raise ValueError(f"{label} darf keinen symbolischen Link enthalten.")
            try:
                if current.exists() and current.samefile(home_resolved):
                    break
            except OSError:
                pass


def _forbid_bach_paths(resolved: Path, home: Path) -> None:
    """Verhindert jeglichen Zugriff auf bach.db oder .bach-Laufzeitpfade."""
    rel = resolved.relative_to(home)
    lowered_parts = {part.lower() for part in rel.parts}
    if resolved.name.lower() == "bach.db" or ".bach" in lowered_parts:
        raise ValueError("Zugriff auf bach.db oder BACH-Laufzeitpfade ist untersagt.")


# ---------------------------------------------------------------------------
# Store-Pfad (userneutral)
# ---------------------------------------------------------------------------

def _store_path(cli_override: str | Path | None = None) -> Path:
    """Gibt einen aufgelösten Store-Pfad unterhalb des Benutzerverzeichnisses zurück."""
    configured: str | None = None
    if cli_override is not None:
        if isinstance(cli_override, bool) or not isinstance(cli_override, (str, Path)):
            raise ValueError("Der Store-Pfad muss eine gültige Pfadangabe sein.")
        raw_cli_full = str(cli_override)
        if _has_unsafe_control_chars(raw_cli_full, allow_whitespace=False):
            raise ValueError("Der Store-Pfad darf nicht leer sein oder Steuerzeichen enthalten.")
        raw_cli = raw_cli_full.strip()
        if not raw_cli:
            raise ValueError("Der Store-Pfad darf nicht leer sein oder Steuerzeichen enthalten.")
        configured = raw_cli
    else:
        env_val = os.environ.get("STEUER_ASSISTENT_DB")
        if env_val is not None and env_val != "":
            if _has_unsafe_control_chars(env_val, allow_whitespace=False):
                raise ValueError("STEUER_ASSISTENT_DB darf keine Steuerzeichen enthalten.")
            raw_env = env_val.strip()
            if not raw_env:
                raise ValueError("STEUER_ASSISTENT_DB darf nicht nur aus Leerzeichen bestehen.")
            configured = raw_env

    raw_path = Path(configured).expanduser() if configured else Path.home() / ".steuer-assistent" / "steuer.db"
    _reject_symlinks_below_home(raw_path, "Der Store")
    home = Path.home().resolve(strict=False)
    path = _require_user_path(raw_path, "Der Store")
    _forbid_bach_paths(path, home)
    if path.exists() and path.is_dir():
        raise ValueError("Der Store-Pfad darf kein Verzeichnis sein.")
    return path


def _require_user_path(path: Path, label: str) -> Path:
    """Verhindert, dass sensible Daten außerhalb oder auf der Wurzel des Benutzerprofils landen."""
    home = Path.home().resolve(strict=False)
    resolved = path.resolve(strict=False)
    try:
        rel = resolved.relative_to(home)
    except ValueError as exc:
        raise ValueError(f"{label} muss im Benutzerverzeichnis liegen.") from exc
    if not rel.parts:
        raise ValueError(f"{label} muss unterhalb des Benutzerverzeichnisses liegen.")
    return resolved


def _validate_iso_date(value: str) -> str:
    if not isinstance(value, str) or len(value) != 10:
        raise ValueError("Datum muss ein gültiges ISO-Datum YYYY-MM-DD sein.")
    try:
        parsed = date.fromisoformat(value)
    except ValueError as exc:
        raise ValueError("Datum muss ein gültiges ISO-Datum YYYY-MM-DD sein.") from exc
    if parsed.year < 1000 or parsed.isoformat() != value:
        raise ValueError("Datum muss ein gültiges ISO-Datum YYYY-MM-DD sein.")
    return value


def _validate_year(value: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError("Jahr muss eine vierstellige Ganzzahl sein.")
    if value < 1000 or value > 9999:
        raise ValueError("Jahr muss eine vierstellige Ganzzahl sein.")
    try:
        date(value, 1, 1)
    except (ValueError, OverflowError) as exc:
        raise ValueError("Jahr muss eine vierstellige Ganzzahl sein.") from exc
    return value


def _money_to_cents(value: object) -> tuple[int, float]:
    if isinstance(value, bool) or not isinstance(value, (int, float, str, Decimal)):
        raise ValueError("Betrag muss eine positive Zahl mit höchstens zwei Nachkommastellen sein.")
    if isinstance(value, int):
        if value <= 0:
            raise ValueError("Betrag muss eine positive Zahl mit höchstens zwei Nachkommastellen sein.")
        if value > _MAX_SQLITE_INT64 // 100:
            raise ValueError("Betrag überschreitet den unterstützten Wertebereich.")
        raw_str: str | None = str(value)
    elif isinstance(value, str):
        raw_str = value.strip()
        if not raw_str or len(raw_str) > _MAX_AMOUNT_STR_LEN:
            raise ValueError("Betrag muss eine positive Zahl mit höchstens zwei Nachkommastellen sein.")
    elif isinstance(value, Decimal):
        raw_str = None
    else:
        raw_str = str(value)

    with localcontext() as ctx:
        ctx.prec = 38
        try:
            amount = value if isinstance(value, Decimal) else Decimal(raw_str)  # type: ignore[arg-type]
        except (InvalidOperation, ValueError) as exc:
            raise ValueError("Betrag muss eine positive Zahl mit höchstens zwei Nachkommastellen sein.") from exc
        if not amount.is_finite() or amount <= 0 or amount.as_tuple().exponent < -2:
            raise ValueError("Betrag muss eine positive Zahl mit höchstens zwei Nachkommastellen sein.")
        if amount.adjusted() > 16:
            raise ValueError("Betrag überschreitet den unterstützten Wertebereich.")
        cents = int(amount * 100)
    if cents > _MAX_SQLITE_INT64:
        raise ValueError("Betrag überschreitet den unterstützten Wertebereich.")
    return cents, cents / 100


def _legacy_eur_to_cents(raw_eur: object, *, allow_zero: bool) -> int:
    """Konvertiert Alt-REAL-Beträge fail-closed in 64-Bit-Integer-Cents."""
    if isinstance(raw_eur, bool) or not isinstance(raw_eur, (int, float)):
        raise ValueError("Korrupte Betragsangabe im bestehenden Datenbestand.")
    if not math.isfinite(raw_eur):
        raise ValueError("Nicht-endliche Betragsangabe im bestehenden Datenbestand.")
    if raw_eur < 0 or (raw_eur == 0 and not allow_zero):
        raise ValueError("Ungültige Betragsangabe im bestehenden Datenbestand.")
    with localcontext() as ctx:
        ctx.prec = 38
        dec = Decimal(str(raw_eur))
        if dec.adjusted() > 16:
            raise ValueError("Betragsangabe im Datenbestand überschreitet den Wertebereich.")
        cents = int((dec * 100).to_integral_value(rounding=ROUND_HALF_UP))
    if cents > _MAX_SQLITE_INT64 or (cents == 0 and not allow_zero):
        raise ValueError("Betragsangabe im Datenbestand außerhalb des zulässigen Bereichs.")
    return cents


def _optional_text(value: Optional[str], *, max_length: int) -> Optional[str]:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError("Text muss eine Zeichenkette sein.")
    text = value.strip()
    if not text:
        return None
    if len(text) > max_length or _has_unsafe_control_chars(text, allow_whitespace=True):
        raise ValueError(
            f"Text darf höchstens {max_length} Zeichen und keine unzulässigen Steuerzeichen enthalten."
        )
    return text


def _csv_safe(value: object) -> object:
    """Neutralisiert Formeleinstiege beim Öffnen der CSV in Tabellenkalkulationen."""
    if not isinstance(value, str) or not value:
        return value
    if value[0] in _CSV_RAW_CONTROL_STARTS:
        return "'" + value
    idx = 0
    length = len(value)
    while idx < length:
        ch = value[idx]
        if ch in _CSV_RAW_CONTROL_STARTS:
            return "'" + value
        if ch.isspace() or unicodedata.category(ch) in {"Cf", "Cc"}:
            idx += 1
            continue
        break
    if idx < length and value[idx:].startswith(_CSV_FORMULA_PREFIXES):
        return "'" + value
    return value


def _console_safe_single_line(value: Optional[str]) -> str:
    """Bereinigt mehrzeilige Notizen für einzeilige Konsolenausgaben gegen Zeileninjektion."""
    if not value:
        return ""
    cleaned = "".join(
        " "
        if (ord(ch) < 0x20 or 0x7F <= ord(ch) <= 0x9F or ch in _BIDI_CONTROL_CHARS)
        else ch
        for ch in value
    )
    return " ".join(cleaned.split())


# ---------------------------------------------------------------------------
# Schema
# ---------------------------------------------------------------------------

_SCHEMA = """
CREATE TABLE IF NOT EXISTS werbungskosten_kategorien (
    kategorie    TEXT PRIMARY KEY,
    beschreibung TEXT,
    aktiv         INTEGER NOT NULL DEFAULT 1 CHECK (aktiv IN (0, 1))
);

CREATE TABLE IF NOT EXISTS belege (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    nummer      TEXT NOT NULL UNIQUE,
    datum       TEXT NOT NULL CHECK (datum GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]'),
    kategorie   TEXT NOT NULL,
    betrag_eur  REAL NOT NULL,
    betrag_cent INTEGER NOT NULL CHECK (betrag_cent > 0),
    notiz       TEXT,
    beleg_datei TEXT,
    erstellt_am TEXT NOT NULL DEFAULT (datetime('now')),
    FOREIGN KEY (kategorie) REFERENCES werbungskosten_kategorien(kategorie)
);

CREATE TABLE IF NOT EXISTS beleg_sequences (
    tag        TEXT PRIMARY KEY,
    last_value INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS export_runs (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    jahr          INTEGER NOT NULL,
    datei         TEXT NOT NULL,
    erzeugt_am    TEXT NOT NULL DEFAULT (datetime('now')),
    anzahl_belege INTEGER NOT NULL,
    summe_eur     REAL NOT NULL,
    summe_cent    INTEGER NOT NULL
);
"""

_KATEGORIEN_SEED = [
    ("Arbeitsmittel",  "Vom Nutzer erfasste Arbeitsmittel", 1),
    ("Fahrtkosten",    "Vom Nutzer erfasste berufliche Fahrten", 1),
    ("Fortbildung",    "Vom Nutzer erfasste Fortbildungen", 1),
    ("Homeoffice",     "Vom Nutzer erfasste Homeoffice-Aufwendungen", 1),
    ("Kommunikation",  "Vom Nutzer erfasste berufliche Kommunikation", 1),
    ("Sonstiges",      "Vom Nutzer sonstig erfasste Werbungskosten", 1),
]


# ---------------------------------------------------------------------------
# SteuerAssistent
# ---------------------------------------------------------------------------

class SteuerAssistent:
    """Private Beleg-Arbeitsunterlage ohne Steuerberatung oder ELSTER-Übermittlung."""

    def __init__(self, db_path: str | Path | None = None):
        self.db_path = _store_path(db_path)
        default_dir = (Path.home() / ".steuer-assistent").resolve(strict=False)
        parent_existed = self.db_path.parent.exists()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        if not parent_existed or self.db_path.parent == default_dir:
            try:
                os.chmod(self.db_path.parent, stat.S_IRUSR | stat.S_IWUSR | stat.S_IXUSR)
            except OSError:
                pass
        self._conn: sqlite3.Connection | None = None

    # ------------------------------------------------------------------
    # Verbindung
    # ------------------------------------------------------------------

    def connect(self) -> sqlite3.Connection:
        if self._conn is None:
            _reject_symlinks_below_home(self.db_path, "Der Store")
            # O_EXCL: Nur wer die Datei selbst angelegt hat, darf sie im
            # Fehlerfall wieder entfernen. Legt ein zweiter Prozess den Store
            # zwischen Prüfung und Anlage an, bleibt dessen Datei unberührt.
            created_db = False
            if not self.db_path.exists():
                flags = os.O_CREAT | os.O_EXCL | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0)
                try:
                    fd = os.open(self.db_path, flags, stat.S_IRUSR | stat.S_IWUSR)
                except FileExistsError:
                    pass
                else:
                    os.close(fd)
                    created_db = True
            conn = sqlite3.connect(str(self.db_path), timeout=5.0)
            try:
                conn.row_factory = sqlite3.Row
                conn.execute("PRAGMA busy_timeout = 5000")
                conn.execute("PRAGMA foreign_keys = ON")
                conn.execute("PRAGMA secure_delete = ON")
                conn.execute("PRAGMA trusted_schema = OFF")
                self._conn = conn
                self._init_schema()
                try:
                    os.chmod(self.db_path, stat.S_IRUSR | stat.S_IWUSR)
                except OSError:
                    pass
            except Exception:
                conn.close()
                self._conn = None
                if created_db:
                    self.db_path.unlink(missing_ok=True)
                raise
        return self._conn

    def close(self) -> None:
        if self._conn:
            self._conn.close()
            self._conn = None

    def __enter__(self) -> "SteuerAssistent":
        self.connect()
        return self

    def __exit__(self, *_) -> None:
        self.close()

    def _init_schema(self) -> None:
        conn = self._conn
        assert conn is not None
        conn.executescript(_SCHEMA)

        columns = {
            row["name"] for row in conn.execute("PRAGMA table_info(belege)").fetchall()
        }
        if "betrag_cent" not in columns:
            conn.execute("ALTER TABLE belege ADD COLUMN betrag_cent INTEGER")
        legacy_belege = conn.execute(
            "SELECT id, betrag_eur FROM belege WHERE betrag_cent IS NULL"
        ).fetchall()
        for row in legacy_belege:
            cents = _legacy_eur_to_cents(row["betrag_eur"], allow_zero=False)
            conn.execute(
                "UPDATE belege SET betrag_cent = ? WHERE id = ?",
                (cents, row["id"]),
            )
        invalid_belege = conn.execute(
            "SELECT 1 FROM belege WHERE typeof(betrag_cent) != 'integer' OR betrag_cent <= 0 LIMIT 1"
        ).fetchone()
        if invalid_belege is not None:
            raise ValueError("Ungültige Cent-Beträge im bestehenden Datenbestand.")

        category_columns = {
            row["name"]
            for row in conn.execute(
                "PRAGMA table_info(werbungskosten_kategorien)"
            ).fetchall()
        }
        if "aktiv" not in category_columns:
            conn.execute(
                "ALTER TABLE werbungskosten_kategorien "
                "ADD COLUMN aktiv INTEGER NOT NULL DEFAULT 1"
            )

        export_columns = {
            row["name"]
            for row in conn.execute("PRAGMA table_info(export_runs)").fetchall()
        }
        if "summe_cent" not in export_columns:
            conn.execute("ALTER TABLE export_runs ADD COLUMN summe_cent INTEGER")
        legacy_exports = conn.execute(
            "SELECT id, summe_eur FROM export_runs WHERE summe_cent IS NULL"
        ).fetchall()
        for row in legacy_exports:
            cents = _legacy_eur_to_cents(row["summe_eur"], allow_zero=True)
            conn.execute(
                "UPDATE export_runs SET summe_cent = ? WHERE id = ?",
                (cents, row["id"]),
            )
        invalid_exports = conn.execute(
            "SELECT 1 FROM export_runs WHERE typeof(summe_cent) != 'integer' OR summe_cent < 0 LIMIT 1"
        ).fetchone()
        if invalid_exports is not None:
            raise ValueError("Ungültige Export-Summen im bestehenden Datenbestand.")

        # Die Seed-Texte enthalten bewusst keine Aussage zur Abziehbarkeit.
        conn.executemany(
            """
            INSERT INTO werbungskosten_kategorien (kategorie, beschreibung, aktiv)
            VALUES (?, ?, ?)
            ON CONFLICT(kategorie) DO UPDATE SET
                beschreibung = excluded.beschreibung,
                aktiv = excluded.aktiv
            """,
            _KATEGORIEN_SEED,
        )

        # Bestehende Nummern initialisieren die monotone Tagessequenz.
        maxima: dict[str, int] = {}
        for row in conn.execute("SELECT nummer FROM belege"):
            raw_nummer = row["nummer"]
            if not isinstance(raw_nummer, str):
                raise ValueError("Korrupte Belegnummer im bestehenden Datenbestand.")
            match = re.fullmatch(r"B-(\d{8})-(\d+)", raw_nummer)
            if match:
                tag, raw_seq = match.groups()
                seq_val = int(raw_seq)
                if seq_val < 0 or seq_val >= _MAX_SQLITE_INT64:
                    raise ValueError(
                        "Belegsequenz im Datenbestand außerhalb des zulässigen Bereichs."
                    )
                maxima[tag] = max(maxima.get(tag, 0), seq_val)
        for tag, last_value in maxima.items():
            conn.execute(
                """
                INSERT INTO beleg_sequences (tag, last_value) VALUES (?, ?)
                ON CONFLICT(tag) DO UPDATE SET
                    last_value = MAX(beleg_sequences.last_value, excluded.last_value)
                """,
                (tag, last_value),
            )
        conn.commit()

    # ------------------------------------------------------------------
    # Beleg-Nummer (B-YYYYMMDD-NNN)
    # ------------------------------------------------------------------

    @staticmethod
    def _reserve_beleg_nummer(conn: sqlite3.Connection, datum: str) -> str:
        tag = datum.replace("-", "")
        conn.execute(
            "INSERT OR IGNORE INTO beleg_sequences (tag, last_value) VALUES (?, 0)",
            (tag,),
        )
        current = conn.execute(
            "SELECT last_value FROM beleg_sequences WHERE tag = ?", (tag,)
        ).fetchone()[0]
        if not isinstance(current, int) or current < 0 or current >= _MAX_SQLITE_INT64:
            raise ValueError("Tagessequenz überschreitet den zulässigen Wertebereich.")
        conn.execute(
            "UPDATE beleg_sequences SET last_value = last_value + 1 WHERE tag = ?",
            (tag,),
        )
        seq = conn.execute(
            "SELECT last_value FROM beleg_sequences WHERE tag = ?", (tag,)
        ).fetchone()[0]
        return f"B-{tag}-{seq:03d}"

    # ------------------------------------------------------------------
    # CRUD
    # ------------------------------------------------------------------

    def add_beleg(
        self,
        kategorie: str,
        betrag_eur: object = None,
        datum: Optional[str] = None,
        notiz: Optional[str] = None,
        beleg_datei: Optional[str] = None,
        *,
        betrag: object = None,
    ) -> dict:
        """Erfasst eine vom Nutzer eingeordnete private Belegposition."""
        if betrag_eur is not None and betrag is not None:
            raise ValueError(
                "Bitte entweder 'betrag_eur' oder 'betrag' angeben, nicht beides gleichzeitig."
            )
        raw_amount = betrag if betrag_eur is None else betrag_eur
        if raw_amount is None:
            raise ValueError("Ein Betrag in Euro muss angegeben werden.")
        if datum is None:
            datum = date.today().isoformat()
        datum = _validate_iso_date(datum)
        cents, normalized_eur = _money_to_cents(raw_amount)
        if not isinstance(kategorie, str) or _has_unsafe_control_chars(
            kategorie, allow_whitespace=False
        ):
            raise ValueError("Unbekannte Kategorie. Bitte eine vordefinierte Kategorie verwenden.")
        kategorie = kategorie.strip()
        notiz = _optional_text(notiz, max_length=4000)

        conn = self.connect()
        known = conn.execute(
            "SELECT 1 FROM werbungskosten_kategorien WHERE kategorie = ? AND aktiv = 1",
            (kategorie,),
        ).fetchone()
        if not known:
            raise ValueError("Unbekannte Kategorie. Bitte eine vordefinierte Kategorie verwenden.")

        stored_receipt: Optional[str] = None
        if beleg_datei is not None and beleg_datei != "":
            if isinstance(beleg_datei, bool) or not isinstance(beleg_datei, (str, Path)):
                raise ValueError("Die Beleg-Datei muss eine vorhandene Datei sein.")
            raw_receipt_full = str(beleg_datei)
            if _has_unsafe_control_chars(raw_receipt_full, allow_whitespace=False):
                raise ValueError("Die Beleg-Datei darf keine Steuerzeichen enthalten.")
            raw_receipt_str = raw_receipt_full.strip()
            if not raw_receipt_str:
                raise ValueError("Die Beleg-Datei muss eine vorhandene Datei sein.")
            raw_receipt = Path(raw_receipt_str).expanduser()
            _reject_symlinks_below_home(raw_receipt, "Die Beleg-Datei")
            try:
                receipt = raw_receipt.resolve(strict=True)
            except OSError as exc:
                raise ValueError("Die Beleg-Datei muss eine vorhandene Datei sein.") from exc
            home = Path.home().resolve(strict=False)
            receipt = _require_user_path(receipt, "Die Beleg-Datei")
            _forbid_bach_paths(receipt, home)
            if not receipt.is_file():
                raise ValueError("Die Beleg-Datei muss eine vorhandene Datei sein.")
            stored_receipt = str(receipt.relative_to(home))

        conn.execute("BEGIN IMMEDIATE")
        try:
            nummer = self._reserve_beleg_nummer(conn, datum)
            conn.execute(
                """
                INSERT INTO belege
                    (nummer, datum, kategorie, betrag_eur, betrag_cent, notiz, beleg_datei)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (nummer, datum, kategorie, normalized_eur, cents, notiz, stored_receipt),
            )
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        return {
            "nummer": nummer,
            "datum": datum,
            "kategorie": kategorie,
            "betrag_eur": normalized_eur,
            "notiz": notiz,
        }

    def list_belege(
        self,
        jahr: Optional[int] = None,
        kategorie: Optional[str] = None,
    ) -> list[dict]:
        conn = self.connect()
        sql = "SELECT * FROM belege WHERE 1=1"
        params: list = []
        if jahr is not None:
            jahr = _validate_year(jahr)
            sql += " AND strftime('%Y', datum) = ?"
            params.append(str(jahr))
        if kategorie is not None:
            if not isinstance(kategorie, str) or _has_unsafe_control_chars(
                kategorie, allow_whitespace=False
            ):
                raise ValueError("Kategorie muss eine gültige Zeichenkette sein.")
            if kategorie != "":
                sql += " AND kategorie = ?"
                params.append(kategorie.strip())
        sql += " ORDER BY datum ASC, id ASC"
        rows = conn.execute(sql, params).fetchall()
        result = []
        for row in rows:
            item = dict(row)
            item["betrag_eur"] = item["betrag_cent"] / 100
            result.append(item)
        return result

    def get_beleg(self, nummer: str) -> Optional[dict]:
        if not isinstance(nummer, str) or _has_unsafe_control_chars(
            nummer, allow_whitespace=False
        ):
            raise ValueError("Belegnummer muss eine gültige Zeichenkette sein.")
        conn = self.connect()
        row = conn.execute("SELECT * FROM belege WHERE nummer = ?", (nummer,)).fetchone()
        if not row:
            return None
        item = dict(row)
        item["betrag_eur"] = item["betrag_cent"] / 100
        return item

    def delete_beleg(self, nummer: str) -> bool:
        if not isinstance(nummer, str) or _has_unsafe_control_chars(
            nummer, allow_whitespace=False
        ):
            raise ValueError("Belegnummer muss eine gültige Zeichenkette sein.")
        conn = self.connect()
        cur = conn.execute("DELETE FROM belege WHERE nummer = ?", (nummer,))
        conn.commit()
        return cur.rowcount > 0

    # ------------------------------------------------------------------
    # Werbungskosten-Aggregation
    # ------------------------------------------------------------------

    def werbungskosten(self, jahr: int) -> dict:
        """Aggregiert die vom Nutzer als Werbungskosten erfassten Positionen."""
        jahr = _validate_year(jahr)
        conn = self.connect()
        unknown = conn.execute(
            """
            SELECT COUNT(*)
            FROM belege b
            LEFT JOIN werbungskosten_kategorien k ON b.kategorie = k.kategorie
            WHERE strftime('%Y', b.datum) = ?
              AND (k.kategorie IS NULL OR k.aktiv != 1)
            """,
            (str(jahr),),
        ).fetchone()[0]
        if unknown:
            raise ValueError(
                "Der Datenbestand enthält unbekannte Kategorien; Aggregation wurde abgebrochen."
            )
        rows = conn.execute(
            """
            SELECT b.kategorie, SUM(b.betrag_cent) AS summe_cent, COUNT(*) AS anzahl
            FROM belege b
            JOIN werbungskosten_kategorien k ON b.kategorie = k.kategorie
            WHERE strftime('%Y', b.datum) = ? AND k.aktiv = 1
            GROUP BY b.kategorie
            ORDER BY summe_cent DESC
            """,
            (str(jahr),),
        ).fetchall()
        categories = [
            {
                "kategorie": row["kategorie"],
                "summe": int(row["summe_cent"]) / 100,
                "anzahl": row["anzahl"],
            }
            for row in rows
        ]
        total_cents = sum(int(row["summe_cent"]) for row in rows)
        return {
            "jahr": jahr,
            "gesamt_eur": total_cents / 100,
            "gesamt_cent": total_cents,
            "kategorien": categories,
        }

    def get_werbungskosten(self, jahr: int) -> dict:
        """Ergonomischer Alias für werbungskosten()."""
        return self.werbungskosten(jahr)

    # ------------------------------------------------------------------
    # Export-Bundle (private Arbeitsunterlage, kein amtliches Format)
    # ------------------------------------------------------------------

    def export_steuerunterlagen(self, jahr: int, out_path: str | Path | None = None) -> Path:
        """Erstellt ein lokales ZIP als private Arbeitsunterlage."""
        jahr = _validate_year(jahr)
        if out_path is None:
            raw_out = self.db_path.parent / f"STEUER_UNTERLAGEN_{jahr}.zip"
        else:
            if isinstance(out_path, bool) or not isinstance(out_path, (str, Path)):
                raise ValueError("Der Exportpfad muss eine gültige Pfadangabe sein.")
            raw_out_full = str(out_path)
            if _has_unsafe_control_chars(raw_out_full, allow_whitespace=False):
                raise ValueError("Der Exportpfad darf nicht leer sein oder Steuerzeichen enthalten.")
            raw_out_str = raw_out_full.strip()
            if not raw_out_str:
                raise ValueError("Der Exportpfad darf nicht leer sein oder Steuerzeichen enthalten.")
            raw_out = Path(raw_out_str).expanduser()

        _reject_symlinks_below_home(raw_out, "Der Export")
        home = Path.home().resolve(strict=False)
        target_path = _require_user_path(raw_out, "Der Export")
        _forbid_bach_paths(target_path, home)
        if target_path.suffix.lower() != ".zip" or not target_path.stem:
            raise ValueError("Der Exportpfad muss auf .zip enden.")
        if target_path.exists() or _is_reparse_link(target_path):
            raise FileExistsError(f"Exportdatei existiert bereits: {target_path.name}")
        parent_existed = target_path.parent.exists()
        target_path.parent.mkdir(parents=True, exist_ok=True)
        if not parent_existed:
            try:
                os.chmod(target_path.parent, stat.S_IRUSR | stat.S_IWUSR | stat.S_IXUSR)
            except OSError:
                pass

        belege = self.list_belege(jahr=jahr)
        agg = self.werbungskosten(jahr)
        total_cents = int(agg["gesamt_cent"])
        if total_cents > _MAX_SQLITE_INT64:
            raise ValueError("Gesamtsumme überschreitet den unterstützten Wertebereich.")

        # CSV
        csv_buf = io.StringIO()
        writer = csv.DictWriter(
            csv_buf,
            fieldnames=["nummer", "datum", "kategorie", "betrag_eur", "notiz"],
            extrasaction="ignore",
            lineterminator="\n",
        )
        writer.writeheader()
        writer.writerows(
            {key: _csv_safe(value) for key, value in beleg.items()}
            for beleg in belege
        )

        # Zusammenfassung
        lines = [
            f"PRIVATE ARBEITSUNTERLAGE: ERFASSTE WERBUNGSKOSTEN {jahr}",
            "=" * 60,
            "",
        ]
        for k in agg["kategorien"]:
            lines.append(f"  {k['kategorie']:<20} {k['anzahl']:>3} Belege   {k['summe']:>9.2f} EUR")
        lines += [
            "",
            f"  {'GESAMT':<20} {sum(k['anzahl'] for k in agg['kategorien']):>3} Belege   {agg['gesamt_eur']:>9.2f} EUR",
        ]
        lines += [
            "",
            "Die Einordnung stammt vom Nutzer und ist keine steuerliche Prüfung.",
            f"Erzeugt: {datetime.now().isoformat(timespec='seconds')}",
        ]
        summary = "\n".join(lines)

        notice = (
            "PRIVATE STEUER-ARBEITSUNTERLAGE\n"
            "================================\n\n"
            "Dieses ZIP ist kein ELSTER- oder Finanzamt-Übermittlungsformat und nicht zur direkten Übermittlung bestimmt.\n"
            "Es führt ausschließlich die vom Nutzer erfassten Angaben auf.\n"
            "Es ersetzt weder Steuerberatung noch die Prüfung der Abziehbarkeit.\n"
            "Für eine elektronische Abgabe oder Belegnachreichung sind die offiziellen ELSTER-Wege zu verwenden.\n"
        )

        temp_name: Optional[str] = None
        try:
            with tempfile.NamedTemporaryFile(
                prefix=".steuer-export-",
                suffix=".tmp",
                dir=target_path.parent,
                delete=False,
            ) as handle:
                temp_name = handle.name

            try:
                os.chmod(temp_name, stat.S_IRUSR | stat.S_IWUSR)
            except OSError:
                pass

            with zipfile.ZipFile(temp_name, "w", zipfile.ZIP_DEFLATED) as zf:
                zf.writestr("HINWEIS.txt", notice)
                zf.writestr(f"belege_{jahr}.csv", "\ufeff" + csv_buf.getvalue())
                zf.writestr(f"zusammenfassung_{jahr}.txt", summary)

            with open(temp_name, "r+b") as handle:
                os.fsync(handle.fileno())

            # Hardlink-Publikation ist auf demselben Dateisystem atomar und
            # scheitert, wenn der Zielname zwischenzeitlich angelegt wurde.
            try:
                os.link(temp_name, target_path)
            except FileExistsError as exc:
                raise FileExistsError(
                    f"Exportdatei existiert bereits: {target_path.name}"
                ) from exc
            except OSError as exc:
                raise RuntimeError(
                    "Der Export konnte auf diesem Dateisystem nicht atomar veröffentlicht werden."
                ) from exc
            conn = self.connect()
            try:
                conn.execute(
                    """
                    INSERT INTO export_runs
                        (jahr, datei, anzahl_belege, summe_eur, summe_cent)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (
                        jahr,
                        target_path.name,
                        len(belege),
                        total_cents / 100,
                        total_cents,
                    ),
                )
                conn.commit()
            except Exception:
                conn.rollback()
                target_path.unlink(missing_ok=True)
                raise
        finally:
            if temp_name:
                Path(temp_name).unlink(missing_ok=True)
        return target_path

    def export_finanzamt(self, jahr: int, out_path: str | Path | None = None) -> Path:
        """Rückwärtskompatibler Alias; erzeugt ebenfalls nur eine Arbeitsunterlage."""
        return self.export_steuerunterlagen(jahr, out_path)

    def export_arbeitsunterlage(self, jahr: int, out_path: str | Path | None = None) -> Path:
        """Ergonomischer Alias für export_steuerunterlagen()."""
        return self.export_steuerunterlagen(jahr, out_path)

    # ------------------------------------------------------------------
    # Status
    # ------------------------------------------------------------------

    def status(self) -> dict:
        conn = self.connect()
        total = conn.execute("SELECT COUNT(*) FROM belege").fetchone()[0]
        exporte = conn.execute("SELECT COUNT(*) FROM export_runs").fetchone()[0]
        return {
            "db_path": str(self.db_path),
            "anzahl_belege": total,
            "anzahl_exporte": exporte,
        }


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        prog="steuer-assistent",
        description="Private Beleg-Arbeitsunterlage (keine Steuerberatung)",
    )
    parser.add_argument(
        "--store",
        help="SQLite-Datenbank im Benutzerverzeichnis (überschreibt STEUER_ASSISTENT_DB)",
    )
    sub = parser.add_subparsers(dest="cmd", required=True)

    # add
    p_add = sub.add_parser("add", help="Beleg hinzufügen")
    p_add.add_argument("--kategorie", required=True)
    p_add.add_argument("--betrag", required=True, help="Positiver Euro-Betrag mit maximal zwei Nachkommastellen")
    p_add.add_argument("--datum", help="ISO-Datum (Standard: heute)")
    p_add.add_argument("--notiz")
    p_add.add_argument("--datei", help="Pfad zur Beleg-Datei (lokal)")

    # list
    p_list = sub.add_parser("list", help="Belege anzeigen")
    p_list.add_argument("--jahr", type=int)
    p_list.add_argument("--kategorie")
    p_list.add_argument(
        "--mit-notiz",
        action="store_true",
        help="Vertrauliche Notiz explizit mit ausgeben",
    )

    # werbungskosten
    p_wb = sub.add_parser("werbungskosten", help="Werbungskosten aggregieren")
    p_wb.add_argument("--jahr", type=int, default=date.today().year)

    # export
    p_exp = sub.add_parser("export", help="Private Steuer-Arbeitsunterlage exportieren")
    p_exp.add_argument("--jahr", type=int, default=date.today().year)
    p_exp.add_argument(
        "--out",
        help="ZIP im Benutzerverzeichnis (Standard: ~/.steuer-assistent/STEUER_UNTERLAGEN_<jahr>.zip)",
    )

    # status
    p_status = sub.add_parser("status", help="Store-Status anzeigen")
    p_status.add_argument(
        "--mit-pfad",
        action="store_true",
        help="Vertraulichen absoluten Store-Pfad explizit mit ausgeben",
    )

    args = parser.parse_args(argv)

    try:
        with SteuerAssistent(db_path=args.store) as sa:
            if args.cmd == "add":
                b = sa.add_beleg(
                    kategorie=args.kategorie,
                    betrag_eur=args.betrag,
                    datum=args.datum,
                    notiz=args.notiz,
                    beleg_datei=args.datei,
                )
                print(f"Beleg {b['nummer']} hinzugefügt: {b['betrag_eur']:.2f} EUR ({b['kategorie']})")

            elif args.cmd == "list":
                belege = sa.list_belege(jahr=args.jahr, kategorie=args.kategorie)
                if not belege:
                    print("Keine Belege gefunden.")
                else:
                    for beleg in belege:
                        line = (
                            f"  {beleg['nummer']}  {beleg['datum']}  "
                            f"{beleg['kategorie']:<20}  {beleg['betrag_eur']:>8.2f} EUR"
                        )
                        if args.mit_notiz:
                            line += f"  {_console_safe_single_line(beleg['notiz'])}"
                        print(line)

            elif args.cmd == "werbungskosten":
                agg = sa.werbungskosten(args.jahr)
                print(f"\nVom Nutzer erfasste Werbungskosten {agg['jahr']}")
                print("-" * 50)
                for k in agg["kategorien"]:
                    print(f"  {k['kategorie']:<22} {k['anzahl']:>3} Belege   {k['summe']:>9.2f} EUR")
                print("-" * 50)
                print(
                    f"  {'GESAMT':<22} {sum(k['anzahl'] for k in agg['kategorien']):>3} Belege   "
                    f"{agg['gesamt_eur']:>9.2f} EUR\n"
                )

            elif args.cmd == "export":
                out = sa.export_steuerunterlagen(args.jahr, out_path=args.out)
                print(f"Private Arbeitsunterlage erstellt: {out.name}")

            elif args.cmd == "status":
                status = sa.status()
                if args.mit_pfad:
                    print(f"  Store     : {status['db_path']}")
                print(f"  Belege    : {status['anzahl_belege']}")
                print(f"  Exporte   : {status['anzahl_exporte']}")
    except (ValueError, FileExistsError, RuntimeError) as exc:
        print(f"Fehler: {exc}", file=sys.stderr)
        return 2
    except (OSError, sqlite3.Error):
        print("Fehler: Lokaler Datei- oder Datenbankzugriff fehlgeschlagen.", file=sys.stderr)
        return 2

    return 0


if __name__ == "__main__":
    sys.exit(main())
