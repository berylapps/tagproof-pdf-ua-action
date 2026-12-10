# TagProof PDF/UA Accessibility Gate (GitHub Action)

Run **Official open-source veraPDF** (`ISO 14289-1` PDF/UA-1, `ISO 14289-2:2024` PDF/UA-2, and `WTPDF 1.0` Accessibility `wt1a`) directly inside GitHub Actions to catch broken public PDFs before they ship — ahead of **ADA Title II**, **EN 301 549**, and **WCAG 2.1/2.2 AA** compliance deadlines.

- **100% Free & Offline `check` Mode (Default)**: Runs Official veraPDF locally inside your GitHub Runner in a single batched JVM invocation. **Zero files leave your runner. Zero API key required.**
- **Zero Python Dependencies**: Pure Python 3.10+ stdlib runner (`scripts/run_gate.py`) with automatic `actions/cache@v4` caching for veraPDF.
- **Optional Shift-Left Remediation & W3C EARL 1.0**: Point `api_url` + `api_key` at [TagProof Studio](https://tagproof.berylapps.com) (`/v1/jobs`) to incrementally patch mechanical PDF/UA errors and emit cryptographically bound **W3C EARL 1.0 JSON-LD** reports.

---

## Quick Start: Free Offline PDF/UA Gate (No API Key)

```yaml
name: PDF Accessibility Gate
on: [pull_request]

jobs:
  pdf-ua-check:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4

      - name: Check PDFs against ISO 14289-1 (PDF/UA-1)
        uses: berylapps/tagproof-pdf-ua-action@v1.0.0
        with:
          path: docs/public-pdfs/
          standard: ua1 # ua1 | ua2 | wt1a | both
```

The Action posts a Markdown summary table directly into the GitHub Actions Job Summary and writes a machine-readable JSON report (`tagproof-ci-report.json`).

---

## Optional: Auto-Remediate & Emit W3C EARL 1.0 JSON-LD

```yaml
name: PDF/UA Remediate & Verify
on: [workflow_dispatch]

jobs:
  remediate:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4

      - name: Remediate & verify PDF via TagProof API
        uses: berylapps/tagproof-pdf-ua-action@v1.0.0
        with:
          path: docs/report.pdf
          mode: remediate
          standard: ua1
          fail_on_cant_tell: "true"
          api_url: https://tagproof.berylapps.com
          api_key: ${{ secrets.TAGPROOF_API_KEY }}
          output_pdf: dist/report_accessible.pdf
          earl_path: dist/report.earl.jsonld
```

---

## Inputs

| Input | Required | Default | Description |
| :--- | :---: | :--- | :--- |
| `path` | Yes | — | PDF file or directory (recursively scans `*.pdf`) |
| `mode` | No | `check` | `check` (offline veraPDF by default) or `remediate` (requires `api_url` + `api_key`) |
| `standard` | No | `ua1` | `ua1` (PDF/UA-1), `ua2` (PDF/UA-2), `wt1a` (WTPDF 1.0 Accessibility), or `both` (`ua1` + `ua2`) |
| `lang` | No | `en-US` | BCP-47 language tag used during remediation |
| `fail_on_cant_tell` | No | `false` | Exit with code `2` when W3C ACT `cantTell` human sign-off items remain |
| `verapdf_install_url` | No | `https://software.verapdf.org/releases/verapdf-installer.zip` | Official veraPDF installer ZIP URL |
| `api_url` | No | `""` | Optional TagProof Headless API base URL |
| `api_key` | No | `""` | Optional TagProof Bearer API key |
| `output_pdf` | No | `""` | Output path or directory for remediated PDFs |
| `earl_path` | No | `tagproof-conformance.earl.jsonld` | Output path for W3C EARL 1.0 JSON-LD conformance report |
| `report_path` | No | `tagproof-ci-report.json` | Output path for structured JSON CI report |

## Outputs

| Output | Description |
| :--- | :--- |
| `status` | `COMPLIANT`, `NON_COMPLIANT`, `DRC_CLEAN_NEEDS_SIGNOFF`, or `PARTIAL_FAILED` |
| `exit_code` | CI exit code (`0`, `1`, or `2`) |
| `failed_checks` | Total failed ISO 14289 / veraPDF checks |
| `passed_checks` | Total passed ISO 14289 / veraPDF checks |
| `report_path` | Path to generated JSON CI report |
| `earl_path` | Path to generated W3C EARL 1.0 JSON-LD report |

## CI Exit Codes

| Exit Code | Meaning |
| :---: | :--- |
| `0` | All PDFs passed (`COMPLIANT`, or `DRC_CLEAN_NEEDS_SIGNOFF` when `fail_on_cant_tell` is `false`) |
| `1` | One or more PDFs failed Official veraPDF validation, `PARTIAL_FAILED`, or `REJECTED_TIER_C` |
| `2` | Technical checks passed, but W3C ACT `cantTell` human sign-off waivers remain (`fail_on_cant_tell: "true"`) |

---

## Honest Scope Note

Automated validators (including Official veraPDF) verify **machine-checkable ISO 14289 structural & syntax requirements** (tagged content, `/Lang`, `/DisplayDocTitle`, font embedding, link/annotation structure, PDF/UA XMP). They cannot judge whether figure alternative text is contextually meaningful or whether complex visual reading order matches author intent — those items are explicitly surfaced as human-review (`cantTell`) rather than rubber-stamped.

---

## Links & Support

- Web Evaluator & Remediator (free unlimited veraPDF checks, no signup): [https://tagproof.berylapps.com](https://tagproof.berylapps.com)
- Accessibility Statement: [https://tagproof.berylapps.com/accessibility](https://tagproof.berylapps.com/accessibility)
- Support: `support@berylapps.com`
- License: MIT
