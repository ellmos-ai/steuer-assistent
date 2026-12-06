# Security Policy — steuer-assistent

`steuer-assistent` is an offline-first, local-only Python module for personal employee income-related expenses (*Werbungskosten*). It executes exclusively on local user hardware with zero network connections, zero cloud uploads, and zero third-party telemetry.

## Supported Versions

| Version | Supported | Notes |
|:---|:---:|:---|
| `0.2.x` | :white_check_mark: | Current active release branch |
| `< 0.2.0` | :x: | Legacy / unmaintained |

## Security & Privacy Invariants

1. **Zero Egress (INV-LOCAL-01):** No network sockets, HTTP requests, or external telemetry are instantiated under any circumstances.
2. **Cent-Exact Math (INV-LOCAL-02):** Monetary values and export logs are computed and stored strictly as 64-bit integer cents (`betrag_cent`, `summe_cent`), rejecting overflowing or excessive-exponent inputs before integer materialization.
3. **Path Confinement & BACH Isolation (INV-LOCAL-03):** Database storage, receipt links, and export outputs must reside strictly underneath the user home directory (`%USERPROFILE%` or `$HOME`), rejecting home-root paths, symlinks, directories, and any `bach.db` / `.bach` runtime paths.
4. **Non-Overwriting Atomic Export (INV-LOCAL-06):** Export archives are built with restrictive permissions (`0600`), refuse to overwrite existing target files or symlinks, and publish atomically via hardlink.
5. **Formula & Control-Character Defense (INV-LOCAL-07 & INV-LOCAL-05):** Exported CSV files neutralize spreadsheet formula triggers (`=`, `+`, `-`, `@`, `|`, including leading BOM/zero-width format prefixes), while input and console handlers reject NUL/ANSI/OSC control sequences and redact notes and absolute paths by default (`--mit-notiz`, `--mit-pfad`).

## Reporting a Vulnerability (English)

We take the security and privacy of user financial records seriously. If you identify a security vulnerability or privacy violation, please report it through private disclosure channels rather than public issues.

### Primary Active Disclosure Channel (Direct Email)
Send an encrypted or direct email report to:
- **Project Security:** `security@ellmos.ai`
- **Umbrella Security:** `security@open-bricks.org`
- **Maintainer Escalation:** `lukas@open-bricks.org` / `support@lukasgeiger.com`

### GitHub Security Advisories Status
- Repository advisory endpoint: [GitHub Private Vulnerability Reporting](https://github.com/ellmos-ai/steuer-assistent/security/advisories/new) *(Note: GitHub Private Vulnerability Reporting is currently `enabled: false` on this repository; please use the direct email contacts above until organization-level PVR is enabled).*

### Response Service Level Agreement (SLA — INV-LOCAL-10)
- **Initial Response:** Within **48 hours** acknowledging receipt of your report.
- **Triage & Severity Assessment:** Within **5 business days** with status update.
- **Remediation Target:** Within **30 calendar days** for confirmed security vulnerabilities, followed by coordinated disclosure crediting the reporter (if desired).

Please include reproduction steps, affected environment/version, and an assessment of the security impact. Please do not open public GitHub issues for security vulnerabilities.

---

## Sicherheitsrichtlinie (Deutsch)

`steuer-assistent` ist ein rein lokales Offline-First-Python-Modul für selbst erfasste Arbeitnehmer-Werbungskosten. Die Ausführung erfolgt ausschließlich auf der lokalen Hardware des Nutzers — ohne Netzwerkverbindungen, ohne Cloud-Uploads und ohne Drittanbieter-Telemetrie.

### Unterstützte Versionen

| Version | Unterstützt | Hinweis |
|:---|:---:|:---|
| `0.2.x` | :white_check_mark: | Aktiver Release-Zweig |
| `< 0.2.0` | :x: | Veraltet / nicht mehr gepflegt |

### Sicherheitslücken melden

Bitte melden Sie Sicherheitslücken oder Datenschutzverstöße **nicht** über öffentliche GitHub-Issues, sondern vertraulich über unsere privaten Meldewege:

1. **Primärer aktiver Meldeweg (E-Mail):**
   - **Projekt-Sicherheit:** `security@ellmos.ai`
   - **Umbrella-Sicherheit:** `security@open-bricks.org`
   - **Maintainer-Eskalation:** `lukas@open-bricks.org` / `support@lukasgeiger.com`
2. **GitHub Security Advisories:** [GitHub Private Vulnerability Reporting](https://github.com/ellmos-ai/steuer-assistent/security/advisories/new) *(Hinweis: Private Vulnerability Reporting ist auf diesem Repository derzeit noch deaktiviert [`enabled: false`]; bitte nutzen Sie bis zur Freischaltung die oben genannten E-Mail-Kontakte).*

### Verbindliche Reaktions- und Behebungsfristen (SLA — INV-LOCAL-10)
- **Eingangsbestätigung:** Innerhalb von **48 Stunden** (`48h`).
- **Triage & Schweregradeinschätzung:** Innerhalb von **5 Werktagen**.
- **Behebungsziel (Remediation):** Innerhalb von **30 Kalendertagen** für bestätigte Sicherheitslücken inklusive koordinierter Offenlegung.
