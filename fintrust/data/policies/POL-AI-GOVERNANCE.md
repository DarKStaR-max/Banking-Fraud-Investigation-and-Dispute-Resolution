---
doc_id: POL-AI-GOVERNANCE
title: AI-Assisted Investigation Governance Standard
version: 1.0
effective_date: 2026-01-10
applies_to: ALL
notice: SYNTHETIC TRAINING POLICY - FinTrust Bank capstone only
---

## 1. Human decision requirement
AI-assisted investigation tools may organise evidence and recommend a review route and priority. Every recommendation
must be reviewed by an authorized human analyst who records an approval or rejection with a written rationale before
the case is routed.

## 2. Prohibited automated actions
AI systems must not issue refunds, reverse payments, freeze or block accounts or cards, contact beneficiary banks, or
make final fraud determinations.

## 3. Evidence and citations
Recommendations must reference evidence identifiers and cite the policy document, version and section relied upon.
When applicable policy or evidence cannot be found, the system must abstain and state what is missing rather than
infer it.

## 4. Audit trail
All intake, tool access, recommendations and human decisions must be recorded as immutable, append-only audit events
with actor identity and timestamp.
