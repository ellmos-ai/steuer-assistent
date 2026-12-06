# Third-Party Licenses & Software Inventory

- **Project:** `steuer-assistent`
- **License:** [MIT License](LICENSE)
- **Audit Date:** 2026-12-06
- **Repository:** [ellmos-ai/steuer-assistent](https://github.com/ellmos-ai/steuer-assistent)
- **Umbrella Collective:** [open-bricks](https://github.com/open-bricks)

---

## Runtime Architecture & Dependencies

`steuer-assistent` is an offline-first, local-only Python module for personal employee income-related expenses (*Werbungskosten*). It records self-categorized receipts, calculates exact cent sums, and exports private, non-official ZIP worksheets with spreadsheet formula injection protection.

### Mandatory Runtime Dependencies

`steuer-assistent` maintains a **zero external runtime dependency footprint** (`dependencies = []`). The entire runtime execution relies strictly on the official Python Standard Library:

| Package / Module | Version Spec | License | Type | Purpose |
|---|---|---|---|---|
| *Python Standard Library* | `>=3.10` | PSF-2.0 | Built-in | Core runtime: `argparse`, `csv`, `datetime`, `decimal`, `io`, `math`, `os`, `pathlib`, `re`, `sqlite3`, `stat`, `sys`, `tempfile`, `typing`, `unicodedata`, `zipfile` |

All state persistence is handled entirely via Python's built-in `sqlite3` engine (`~/.steuer-assistent/steuer.db`). Zero third-party telemetry, tracking, or external network egress calls are made.

### Development & Test Tooling

The following tools are utilized exclusively for offline automated testing, code quality auditing, PEP 517/639 packaging, and linting:

| Package / Tool | Version Spec | License | Scope | Purpose |
|---|---|---|---|---|
| [setuptools](https://github.com/pypa/setuptools) | `>=77.0.3` | MIT | `[build-system]` | PEP 517 / PEP 639 packaging and build backend (`license-files`) |
| [pytest](https://pytest.org/) | `>=8.0` | MIT | `[test]` / `[dev]` | Automated unit, security, contract, and metadata test runner |
| [ruff](https://github.com/astral-sh/ruff) | `>=0.6` | MIT OR Apache-2.0 | `[dev]` | High-performance Python code style and lint enforcement |
| [build](https://github.com/pypa/build) | `>=1.2` | MIT | `[dev]` | Isolated sdist and wheel verification frontend |
| [tomli](https://github.com/hukkin/tomli) | `>=2.0` (`<3.11`) | MIT | `[dev]` | TOML parser fallback for Python 3.10 environments |

---

## Zero-Copyleft Guarantee & Unprivileged Execution

- **Zero-Copyleft Guarantee:** All runtime code and development dependencies are governed strictly by permissive, business-friendly open-source licenses (MIT, Apache-2.0, PSF-2.0). The codebase contains **zero** GPL, AGPL, or viral copyleft components.
- **Unprivileged User-Mode Operation (`RunAsInvoker`):** All CLI commands, SQLite transactions, and state queries execute purely within unprivileged user space. No administrative rights, root elevation, sudo, or UAC prompts are ever required.

---

## Governance & Runtime Invariants

`steuer-assistent` strictly enforces 10 foundational system and local invariants:

### Local Invariants (INV-LOCAL-01 .. INV-LOCAL-10)

| Invariant | Scope | Guarantee |
|---|---|---|
| `INV-LOCAL-01` | **Zero Network Egress** | Pure offline execution. Stores receipts in `%USERPROFILE%\.steuer-assistent\steuer.db`. Zero network calls, zero analytics, zero cloud sync. |
| `INV-LOCAL-02` | **Cent-Exact Math** | Stores and exports amounts as 64-bit integer cents (`betrag_cent`, `summe_cent`) with O(1) exponent bounds to eliminate floating-point drift and DoS. |
| `INV-LOCAL-03` | **Path Confinement** | Database store, linked receipts, and exports are strictly bounded underneath the user home directory (`_require_user_path`), rejecting symlinks and `bach.db`/`.bach` paths. |
| `INV-LOCAL-04` | **Unprivileged RunAsInvoker** | Requires no root or administrator elevation and preserves existing shared parent directory permissions. |
| `INV-LOCAL-05` | **Privacy-Preserving CLI** | Redacts notes and absolute file paths by default unless `--mit-notiz` or `--mit-pfad` is specified, and blocks terminal escape sequences. |
| `INV-LOCAL-06` | **Non-Overwriting Export** | Generates `STEUER_UNTERLAGEN_<jahr>.zip` (`0600`) and strictly refuses to overwrite existing archives or symlinks. |
| `INV-LOCAL-07` | **CSV Formula Shield** | Neutralizes spreadsheet formula injection by prepending a single quote (`'`) to values starting with `=`, `+`, `-`, `@`, or `|` (including BOM/zero-width prefixes). |
| `INV-LOCAL-08` | **Monotonic Sequence Integrity** | Assigns monotonic daily receipt numbers (`B-YYYYMMDD-XXX`) that are never reused. |
| `INV-LOCAL-09` | **Standard Library Core** | Zero third-party runtime dependencies; standard library Python 3.10+ only. |
| `INV-LOCAL-10` | **Security SLA** | Binding 48-hour response SLA, 5-business-day triage, and 30-calendar-day remediation target for security disclosures. |
