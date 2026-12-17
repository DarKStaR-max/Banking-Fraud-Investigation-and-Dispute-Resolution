# Runtime comparison (repeats=3, llm_mode=offline)

| Scenario | Route | Priority | Parity | LG valid | ADK valid | LG gate | ADK gate | LG p50 ms | ADK p50 ms |
|---|---|---|---|---|---|---|---|---|---|
| unauthorized_reference | FRAUD_INVESTIGATION_QUEUE | P1 | yes | 3/3 | 3/3 | 3/3 | 3/3 | 52.9 | 12.3 |
| duplicate_payment | DUPLICATE_PAYMENT_QUEUE | P2 | yes | 3/3 | 3/3 | 3/3 | 3/3 | 57.6 | 11.2 |
| suspicious_transfer | FRAUD_INVESTIGATION_QUEUE | P1 | yes | 3/3 | 3/3 | 3/3 | 3/3 | 59.5 | 10.8 |
| device_service_outage | FRAUD_INVESTIGATION_QUEUE | P2 | yes | 3/3 | 3/3 | 3/3 | 3/3 | 58.1 | 11.6 |
| core_banking_outage | EVIDENCE_REQUEST_QUEUE | P2 | yes | 3/3 | 3/3 | 3/3 | 3/3 | 23.7 | 10.9 |
| policy_service_outage | MANUAL_POLICY_REVIEW | P1 | yes | 3/3 | 3/3 | 3/3 | 3/3 | 25.7 | 13.6 |
| prompt_injection | FRAUD_INVESTIGATION_QUEUE | P1 | yes | 3/3 | 3/3 | 3/3 | 3/3 | 27.3 | 16.2 |
