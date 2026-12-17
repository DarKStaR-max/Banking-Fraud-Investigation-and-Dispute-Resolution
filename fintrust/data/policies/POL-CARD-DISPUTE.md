---
doc_id: POL-CARD-DISPUTE
title: Card Payment Dispute and Unauthorized Transaction Policy
version: 3.2
effective_date: 2026-04-01
applies_to: UNAUTHORIZED, SUSPICIOUS
notice: SYNTHETIC TRAINING POLICY - FinTrust Bank capstone only
---

## 1. Scope
This policy governs disputes raised by retail customers on debit and credit card payments, including card-present
and card-not-present (online) transactions. It applies to allegations that a card payment was unauthorized,
not recognised, or otherwise disputed by the cardholder.

## 2. Unauthorized card-not-present transactions
A card-not-present (online) payment that the customer reports as unauthorized must be routed to the fraud
investigation queue when one or more risk indicators are present, including: a mismatch between the customer's
reported location and the transaction or IP location, use of an unrecognized or newly registered device, or a login
from a new device shortly before the payment. Investigators must record each indicator with its evidence source.

## 3. Authentication evidence
Where 3-D Secure, OTP or other strong customer authentication evidence is pending, unavailable or not confirmed by
the issuer authentication service, the investigator must request the authentication logs before any disposition.
A confirmed authentication on a recognized device is a contradiction to an unauthorized claim and must be noted but
does not by itself close the dispute.

## 4. High-value thresholds
Disputed card payments of INR 25,000 or more are high-value and receive priority review. Disputed payments of
INR 100,000 or more require review by a fraud supervisor. Review priority must be justified by documented evidence.

## 5. Customer protections and provisional credit
Provisional credit, chargeback initiation, card blocking or account restrictions may only be decided by an
authorized analyst after human review. Automated systems must not issue refunds, freeze accounts or make final fraud
determinations.

## 6. Customer communication
Customers must receive an acknowledgement with a case reference. Communications must not disclose internal risk
indicators, device fingerprints or investigation rationale.
