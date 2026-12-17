"""End-to-end demo of BFS-FRD-1001 on both runtimes through the REST API (in-process),
including the human decision and audit trail. Writes traces to docs/evidence/.

Usage: python scripts/run_demo.py [--offline]"""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--offline", action="store_true", help="force deterministic offline mode")
    args = ap.parse_args()
    tmp = tempfile.mkdtemp(prefix="fintrust-demo-")
    os.environ.update(FINTRUST_DB=f"{tmp}/demo.db", FINTRUST_CHECKPOINT_DB=f"{tmp}/cp.db")
    if args.offline:
        os.environ["FINTRUST_LLM_MODE"] = "offline"

    from fastapi.testclient import TestClient

    from fintrust.api.main import app
    from fintrust.tools.evidence import fixtures

    out_dir = ROOT / "docs" / "evidence"
    out_dir.mkdir(parents=True, exist_ok=True)
    ref = next(c for c in fixtures()["reference_cases"] if c["case_id"] == "BFS-FRD-1001")
    cust, analyst, auditor = ({"Authorization": f"Bearer {t}"} for t in
                              ("demo-customer-1024", "demo-analyst-01", "demo-auditor-01"))
    client = TestClient(app)
    print("health:", client.get("/health").json())

    for i, runtime in enumerate(["langgraph", "adk"]):
        case_id = "BFS-FRD-1001" if i == 0 else "BFS-FRD-1101"
        print(f"\n=== {runtime.upper()} :: {case_id} ===")
        r = client.post("/cases", headers=cust, json={**ref, "case_id": case_id, "runtime": runtime})
        print("customer view:", r.json())
        report = client.get(f"/cases/{case_id}/report", headers=analyst).json()
        rec = report["recommendation"]
        print(f"route={rec['recommended_route']} priority={rec['review_priority']} score={rec['priority_score']}")
        print("indicators:", [x["code"] for x in report["indicators"]])
        print("missing:", [x["item"] for x in report["missing_evidence"]])
        print("citations:", [c["chunk_id"] for c in report["policy"]["citations"]])
        print("narrative:\n" + report["narrative"])

        blocked = client.post(f"/cases/{case_id}/review", headers=cust,
                              json={"decision": "APPROVE", "rationale": "customer trying to approve own case"})
        print("customer review attempt ->", blocked.status_code, blocked.json()["detail"])
        review = client.post(f"/cases/{case_id}/review", headers=analyst, json={
            "decision": "APPROVE",
            "rationale": "Verified location mismatch, unrecognized device and pending 3DS; fraud queue appropriate.",
        }).json()
        print("human decision:", {k: review[k] for k in ("review_id", "decision", "final_route", "audit_event_ids")})
        audit = client.get(f"/cases/{case_id}/audit", headers=auditor).json()
        print("audit events:", [e["event_type"] for e in audit])
        (out_dir / f"{case_id}_{runtime}_trace.json").write_text(json.dumps(
            {"report": report, "review": review, "audit": audit}, indent=2, default=str))

    print("\naudit chain:", client.get("/audit/verify", headers=auditor).json())
    print(f"evidence written to {out_dir}")


if __name__ == "__main__":
    main()
