#!/usr/bin/env python3
"""TagProof PDF/UA Accessibility Gate — Standalone Stdlib-Only CI Runner.

Supports two execution modes using Python 3.10+ standard library ONLY:
  1. Offline local check (default: mode=check, api_url=""):
     Runs Official open-source veraPDF CLI locally inside the CI runner in a
     single batched JVM invocation per profile (ua1, ua2, wt1a). Zero files
     leave the runner; no API key required.
  2. Remote TagProof Headless API (api_url provided, mode=check or remediate):
     Uploads PDFs via stdlib multipart/form-data to POST /v1/jobs with Bearer
     auth, downloads remediated PDF and W3C EARL 1.0 JSON-LD artifacts, and
     propagates CI exit codes (0=pass, 1=fail, 2=cantTell human sign-off).

License: MIT (Copyright (c) 2026 BerylApps)
"""

from __future__ import annotations

import argparse
import json
import mimetypes
import os
import shutil
import subprocess
import sys
import urllib.error
import urllib.request
import uuid
from pathlib import Path
from typing import Any


SUPPORTED_STANDARDS = ("ua1", "ua2", "wt1a", "both")
FLAVOUR_MAP: dict[str, list[str]] = {
    "ua1": ["ua1"],
    "ua2": ["ua2"],
    "wt1a": ["wt1a"],
    "both": ["ua1", "ua2"],
}


def _with_fast_jvm_opts(env: dict[str, str], max_heap: str = "256m") -> dict[str, str]:
    cur = env.get("JAVA_TOOL_OPTIONS", "").strip()
    extras: list[str] = []
    if "-Xmx" not in cur:
        extras.append(f"-Xmx{max_heap}")
    if "TieredStopAtLevel" not in cur:
        extras.append("-XX:TieredStopAtLevel=1")
    if "UseSerialGC" not in cur and "UseG1GC" not in cur:
        extras.append("-XX:+UseSerialGC")
    if extras:
        env["JAVA_TOOL_OPTIONS"] = (cur + " " + " ".join(extras)).strip()
    return env


def locate_verapdf(explicit_bin: str = "") -> tuple[str | None, dict[str, str]]:
    """Locate Official veraPDF CLI binary and configure portable JRE if present."""
    env = _with_fast_jvm_opts(dict(os.environ))

    candidates: list[str] = []
    if explicit_bin.strip():
        candidates.append(explicit_bin.strip())
    env_bin = (os.environ.get("VERAPDF_BIN") or "").strip()
    if env_bin:
        candidates.append(env_bin)

    for cand in candidates:
        p = Path(cand)
        if p.is_file():
            return str(p), env

    tools_dir = (os.environ.get("VERAPDF_TOOLS_DIR") or "").strip()
    if tools_dir:
        tdir = Path(tools_dir)
        bat = tdir / "verapdf" / "verapdf.bat"
        sh = tdir / "verapdf" / "verapdf"
        cli = bat if bat.is_file() else (sh if sh.is_file() else None)
        jre_matches = list((tdir / "jre").glob("**/bin/java.exe")) + list(
            (tdir / "jre").glob("**/bin/java")
        )
        if cli is not None:
            if jre_matches:
                java_home = str(jre_matches[0].parent.parent)
                env["JAVA_HOME"] = java_home
                env["PATH"] = str(jre_matches[0].parent) + os.pathsep + env.get("PATH", "")
            return str(cli), env

    local_default = Path.home() / ".local" / "verapdf" / "verapdf"
    if local_default.is_file():
        return str(local_default), env

    found = shutil.which("verapdf")
    if found:
        return found, env
    return None, env


def _discover_pdfs(target: Path) -> list[Path]:
    if target.is_file():
        return [target]
    if target.is_dir():
        return sorted(p for p in target.rglob("*") if p.is_file() and p.suffix.lower() == ".pdf")
    return []


def _extract_top_clauses(details: dict[str, Any], limit: int = 3) -> list[dict[str, Any]]:
    summaries = details.get("ruleSummaries") or []
    failed: list[dict[str, Any]] = []
    for rule in summaries:
        fc = int(rule.get("failedChecks") or 0)
        if fc <= 0:
            continue
        clause = str(rule.get("clause") or "")
        test_num = rule.get("testNumber")
        ref = f"{clause}-{test_num}" if clause and test_num is not None else (clause or "unknown")
        failed.append(
            {
                "clause": ref,
                "failed_checks": fc,
                "description": str(rule.get("description") or "")[:180],
            }
        )
    failed.sort(key=lambda x: (-x["failed_checks"], x["clause"]))
    return failed[:limit]


def _run_offline_batch(
    pdf_paths: list[Path],
    standard: str,
    verapdf_bin: str,
    env: dict[str, str],
    timeout: int = 300,
) -> dict[str, Any]:
    flavours = FLAVOUR_MAP.get(standard, ["ua1"])
    per_file: dict[str, dict[str, Any]] = {
        str(p): {
            "file": str(p),
            "filename": p.name,
            "mode": "offline_check",
            "standard": standard,
            "profiles": {},
            "compliant": True,
            "failed_checks": 0,
            "passed_checks": 0,
            "top_failures": [],
            "ci_exit_code": 0,
        }
        for p in pdf_paths
    }
    verapdf_version = ""

    for flav in flavours:
        cmd = [verapdf_bin, "--flavour", flav, "--format", "json", *[str(p) for p in pdf_paths]]
        proc = subprocess.run(
            cmd,
            env=env,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        raw = (proc.stdout or "").strip()
        start = raw.find("{")
        if start < 0:
            err_msg = (proc.stderr or proc.stdout or "veraPDF produced no JSON output").strip()[:400]
            for entry in per_file.values():
                entry["compliant"] = False
                entry["ci_exit_code"] = 1
                entry["error"] = f"veraPDF ({flav}) error: {err_msg}"
            continue

        data = json.loads(raw[start:])
        release_details = (
            data.get("report", {}).get("buildInformation", {}).get("releaseDetails") or [{}]
        )
        if not verapdf_version and release_details:
            verapdf_version = str(release_details[0].get("version") or "")

        jobs = data.get("report", {}).get("jobs") or []
        for idx, p in enumerate(pdf_paths):
            entry = per_file[str(p)]
            if idx >= len(jobs) or not jobs[idx].get("validationResult"):
                entry["compliant"] = False
                entry["ci_exit_code"] = 1
                entry["profiles"][flav] = {"compliant": False, "error": "missing validationResult"}
                continue

            val = jobs[idx]["validationResult"][0]
            det = val.get("details") or {}
            comp = bool(val.get("compliant", False))
            fc = int(det.get("failedChecks") or 0)
            pc = int(det.get("passedChecks") or 0)
            fr = int(det.get("failedRules") or 0)
            pr = int(det.get("passedRules") or 0)
            top = _extract_top_clauses(det, limit=3)

            entry["profiles"][flav] = {
                "compliant": comp,
                "failed_checks": fc,
                "passed_checks": pc,
                "failed_rules": fr,
                "passed_rules": pr,
                "top_failures": top,
            }
            entry["failed_checks"] += fc
            entry["passed_checks"] += pc
            if not comp or fc > 0:
                entry["compliant"] = False
                entry["ci_exit_code"] = 1
                for t in top:
                    entry["top_failures"].append({"profile": flav, **t})

    results = list(per_file.values())
    total_failed = sum(int(r.get("failed_checks") or 0) for r in results)
    total_passed = sum(int(r.get("passed_checks") or 0) for r in results)
    worst_code = 1 if any(r["ci_exit_code"] != 0 for r in results) else 0
    overall_status = "COMPLIANT" if worst_code == 0 else "NON_COMPLIANT"

    return {
        "engine": f"Official veraPDF {verapdf_version or 'CLI'} (offline)",
        "mode": "check",
        "standard": standard,
        "certification_status": overall_status,
        "ci_exit_code": worst_code,
        "total_files": len(results),
        "failed_checks": total_failed,
        "passed_checks": total_passed,
        "results": results,
    }


def _encode_multipart(
    fields: dict[str, str], file_field: str, file_path: Path
) -> tuple[bytes, str]:
    boundary = f"----TagProofBoundary{uuid.uuid4().hex}"
    chunks: list[bytes] = []
    for name, value in fields.items():
        chunks.append(f"--{boundary}\r\n".encode("utf-8"))
        chunks.append(
            f'Content-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'.encode("utf-8")
        )
    ctype = mimetypes.guess_type(file_path.name)[0] or "application/pdf"
    safe_name = file_path.name.replace('"', "_")
    chunks.append(f"--{boundary}\r\n".encode("utf-8"))
    chunks.append(
        f'Content-Disposition: form-data; name="{file_field}"; filename="{safe_name}"\r\n'
        f"Content-Type: {ctype}\r\n\r\n".encode("utf-8")
    )
    chunks.append(file_path.read_bytes())
    chunks.append(f"\r\n--{boundary}--\r\n".encode("utf-8"))
    return b"".join(chunks), f"multipart/form-data; boundary={boundary}"


def _combine_exit_codes(codes: list[int]) -> int:
    if any(c == 1 for c in codes):
        return 1
    if any(c == 2 for c in codes):
        return 2
    return 0


def _download_artifact(url: str, headers: dict[str, str], dest: Path, timeout: int = 120) -> bool:
    req = urllib.request.Request(url, headers=headers, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            if resp.status == 200:
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(resp.read())
                return True
    except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError):
        return False
    return False


def _run_remote_api(
    pdf_paths: list[Path],
    *,
    mode: str,
    standard: str,
    lang: str,
    fail_on_cant_tell: bool,
    api_url: str,
    api_key: str,
    output_pdf: str,
    earl_path: str,
    timeout: int = 300,
) -> dict[str, Any]:
    base = api_url.rstrip("/")
    api_mode = "audit" if mode == "check" else "remediate"
    api_std = standard if standard in ("ua1", "ua2", "both") else "ua1"
    auth_headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}

    results: list[dict[str, Any]] = []
    exit_codes: list[int] = []
    total_failed = 0
    total_passed = 0
    single_file = len(pdf_paths) == 1

    for p in pdf_paths:
        fields = {
            "mode": api_mode,
            "standard": api_std,
            "lang": lang or "en-US",
            "fail_on_cant_tell": "1" if fail_on_cant_tell else "0",
        }
        body, content_type = _encode_multipart(fields, "file", p)
        headers = {**auth_headers, "Content-Type": content_type, "Accept": "application/json"}
        req = urllib.request.Request(f"{base}/v1/jobs", data=body, headers=headers, method="POST")

        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw_text = resp.read().decode("utf-8", errors="replace")
                status_code = resp.status
                data = json.loads(raw_text)
        except urllib.error.HTTPError as he:
            raw_text = he.read().decode("utf-8", errors="replace")
            status_code = he.code
            try:
                data = json.loads(raw_text)
            except Exception:
                data = {"error": raw_text[:300], "ci_exit_code": 1}
        except (urllib.error.URLError, TimeoutError) as ue:
            status_code = 0
            data = {"error": str(ue)[:300], "ci_exit_code": 1}

        if status_code < 200 or status_code >= 300:
            code = int(data.get("ci_exit_code", 1))
            if code == 0:
                code = 1
            exit_codes.append(code)
            results.append(
                {
                    "file": str(p),
                    "filename": p.name,
                    "http_status": status_code,
                    "certification_status": data.get("certification_status", "ERROR"),
                    "error": data.get("error", f"HTTP {status_code}"),
                    "ci_exit_code": code,
                    "failed_checks": int(data.get("fail_count") or 0),
                    "passed_checks": int(data.get("pass_count") or 0),
                }
            )
            continue

        code = int(data.get("ci_exit_code", 1))
        exit_codes.append(code)
        fc = int(data.get("after_fail_count", data.get("fail_count", 0)) or 0)
        pc = int(data.get("after_pass_count", data.get("pass_count", 0)) or 0)
        total_failed += fc
        total_passed += pc

        jid = data.get("job_id")
        downloaded_pdf = ""
        downloaded_earl = ""
        if api_mode == "remediate" and jid:
            if output_pdf and single_file:
                dest_pdf = Path(output_pdf)
            elif output_pdf:
                dest_pdf = Path(output_pdf) / f"{p.stem}_accessible.pdf"
            else:
                dest_pdf = p.with_name(f"{p.stem}_accessible.pdf")
            if _download_artifact(f"{base}/v1/jobs/{jid}/artifacts/pdf", auth_headers, dest_pdf):
                downloaded_pdf = str(dest_pdf)

            if earl_path:
                dest_earl = (
                    Path(earl_path)
                    if single_file
                    else Path(earl_path).with_name(f"{p.stem}.earl.jsonld")
                )
                if _download_artifact(
                    f"{base}/v1/jobs/{jid}/artifacts/earl", auth_headers, dest_earl
                ):
                    downloaded_earl = str(dest_earl)

        results.append(
            {
                "file": str(p),
                "filename": p.name,
                "job_id": jid,
                "certification_status": data.get("certification_status", "UNKNOWN"),
                "ci_exit_code": code,
                "failed_checks": fc,
                "passed_checks": pc,
                "visual_ssim_min": data.get("visual_ssim_min"),
                "output_pdf": downloaded_pdf,
                "earl_path": downloaded_earl,
            }
        )

    final_code = _combine_exit_codes(exit_codes)
    if final_code == 0:
        overall_status = "COMPLIANT"
    elif final_code == 2:
        overall_status = "DRC_CLEAN_NEEDS_SIGNOFF"
    else:
        overall_status = "PARTIAL_FAILED"

    return {
        "engine": f"TagProof API ({base})",
        "mode": mode,
        "standard": api_std,
        "certification_status": overall_status,
        "ci_exit_code": final_code,
        "total_files": len(results),
        "failed_checks": total_failed,
        "passed_checks": total_passed,
        "results": results,
    }


def _render_step_summary(payload: dict[str, Any]) -> str:
    lines = [
        "### TagProof PDF/UA Accessibility Gate",
        "",
        f"- **Engine**: `{payload.get('engine', '')}`",
        f"- **Mode / Standard**: `{payload.get('mode')}` / `{payload.get('standard')}`",
        f"- **Status**: `{payload.get('certification_status')}` (exit code `{payload.get('ci_exit_code')}`)",
        f"- **Total Checks**: `{payload.get('failed_checks', 0)}` failed / `{payload.get('passed_checks', 0)}` passed across `{payload.get('total_files', 0)}` PDF(s)",
        "",
        "| File | Status | Failed Checks | Passed Checks | Notes |",
        "| :--- | :--- | :---: | :---: | :--- |",
    ]
    for r in payload.get("results", []):
        st = r.get("certification_status") or ("COMPLIANT" if r.get("compliant") else "FAIL")
        fc = r.get("failed_checks", 0)
        pc = r.get("passed_checks", 0)
        note_parts: list[str] = []
        if r.get("error"):
            note_parts.append(str(r["error"])[:100])
        elif r.get("top_failures"):
            clauses = ", ".join(
                f"{t['clause']} ({t['failed_checks']})" for t in r["top_failures"][:3]
            )
            note_parts.append(clauses)
        elif r.get("visual_ssim_min") is not None:
            note_parts.append(f"SSIM={r['visual_ssim_min']}")
        lines.append(f"| `{r.get('filename', r.get('file'))}` | `{st}` | {fc} | {pc} | {' ; '.join(note_parts) or '-'} |")
    lines.append("")
    return "\n".join(lines)


def _write_github_outputs(
    payload: dict[str, Any], report_path: Path, earl_path: str
) -> None:
    gh_out = os.environ.get("GITHUB_OUTPUT", "").strip()
    if gh_out:
        with open(gh_out, "a", encoding="utf-8") as fh:
            fh.write(f"status={payload.get('certification_status', 'UNKNOWN')}\n")
            fh.write(f"exit_code={payload.get('ci_exit_code', 1)}\n")
            fh.write(f"failed_checks={payload.get('failed_checks', 0)}\n")
            fh.write(f"passed_checks={payload.get('passed_checks', 0)}\n")
            fh.write(f"report_path={report_path}\n")
            fh.write(f"earl_path={earl_path}\n")

    gh_summary = os.environ.get("GITHUB_STEP_SUMMARY", "").strip()
    if gh_summary:
        with open(gh_summary, "a", encoding="utf-8") as fh:
            fh.write(_render_step_summary(payload))


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="run_gate.py",
        description="TagProof PDF/UA Accessibility Gate (stdlib-only CI runner)",
    )
    p.add_argument("--path", required=True, help="PDF file or directory to check/remediate")
    p.add_argument("--mode", choices=["check", "remediate"], default="check")
    p.add_argument("--standard", choices=list(SUPPORTED_STANDARDS), default="ua1")
    p.add_argument("--lang", default="en-US")
    p.add_argument("--fail-on-cant-tell", action="store_true")
    p.add_argument("--verapdf-bin", default="", help="Optional explicit path to veraPDF binary")
    p.add_argument("--api-url", default="", help="Optional TagProof Headless API base URL")
    p.add_argument("--api-key", default="", help="Optional TagProof Bearer API key")
    p.add_argument("--output-pdf", default="", help="Output PDF path (remediate mode)")
    p.add_argument("--earl-path", default="", help="Output W3C EARL 1.0 JSON-LD path")
    p.add_argument("--report-out", default="tagproof-ci-report.json", help="JSON report output path")
    p.add_argument("--json", action="store_true", help="Print full JSON report to stdout")
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    target = Path(args.path)
    pdfs = _discover_pdfs(target)
    if not pdfs:
        sys.stderr.write(f"Error: no PDF files found at {target}\n")
        return 1

    if args.mode == "remediate" and not args.api_url.strip():
        sys.stderr.write(
            "Error: mode='remediate' requires --api-url (e.g. https://tagproof.berylapps.com) and --api-key.\n"
        )
        return 1

    if args.api_url.strip():
        payload = _run_remote_api(
            pdfs,
            mode=args.mode,
            standard=args.standard,
            lang=args.lang,
            fail_on_cant_tell=args.fail_on_cant_tell,
            api_url=args.api_url.strip(),
            api_key=args.api_key.strip(),
            output_pdf=args.output_pdf.strip(),
            earl_path=args.earl_path.strip(),
        )
    else:
        cli, env = locate_verapdf(args.verapdf_bin)
        if not cli:
            sys.stderr.write(
                "Error: veraPDF CLI not found. Install veraPDF or set VERAPDF_BIN / VERAPDF_TOOLS_DIR.\n"
            )
            return 1
        payload = _run_offline_batch(pdfs, args.standard, cli, env)

    report_path = Path(args.report_out)
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    _write_github_outputs(payload, report_path, args.earl_path.strip())

    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        print(
            f"[{payload['certification_status']}] files={payload['total_files']} "
            f"failed_checks={payload['failed_checks']} passed_checks={payload['passed_checks']} "
            f"exit={payload['ci_exit_code']}"
        )
    return int(payload["ci_exit_code"])


if __name__ == "__main__":
    raise SystemExit(main())
