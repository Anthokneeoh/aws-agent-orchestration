# NovaMart Phase 6 — Live End-to-End Scenario Report

- **AWS Account:** `002144744594` (`us-east-1`, profile `udacity`)
- **Runtime:** `arn:aws:bedrock-agentcore:us-east-1:002144744594:runtime/udacity_agentcore_runtime-w8IBJH9qv7` (v2, `READY`)
- **Guardrail:** `ked2odschi8j` (v1, `READY`, `STANDARD`, `us.guardrail.v1:0`)
- **Execution Timestamp:** `2026-11-30T04:24Z–04:26Z`

## Scenario 1: Order Return / Refund (`ORD-27176`, `CUST-001`)
- **Session ID:** `5d130249`
- **X-Ray Trace ID:** `1-6b0cfa63-387e485de863617c6855fbb2`
- **Prompt:** `"I want to return my wireless headphones from order ORD-27176"`
- **Observed Route:** `initialize_session` → `route_to_inventory_agent` (`check_order_status`, `get_customer_tier`; `WorkflowState` v0→1) → `route_to_refund_agent` (`get_inventory_context`, `initiate_refund`; `WorkflowState` v1→2) → `route_to_communication_agent` (`get_full_workflow_context`; `WorkflowState` v2→3).
- **Eligibility Evaluation:** `ORD-27176` (`delivered`, `2026-11-17`, 13 days old) for Premium customer `CUST-001` (60-day return window) → **ELIGIBLE**.
- **DynamoDB Verification (`udacity-agentcore-orders`):** Confirmed `status = "return_initiated"`, `return_reference = "RET-8609AC5D"`, `return_reason = "Customer requested return of wireless headphones"`, `return_initiated_at = "2026-11-30T04:24:31Z"`.
- **Outcome:** Matches expected behavior; empathetic CommunicationAgent response returned with `RET-8609AC5D` and return steps.

## Scenario 2: Premium Return Policy (`CUST-002`)
- **Local Session ID:** `fd6ae8b1` | **X-Ray Trace ID:** `1-6b0cfa93-013ce2a36cb04783e6ce646b`
- **Deployed Runtime `invoke` Session ID:** `f127f209` | **X-Ray Trace ID:** `1-6b0cfae6-dbddf5209cf54d41415d2287`
- **Prompt:** `"What is the return policy for premium customers?"`
- **Observed Route:** `initialize_session` → `route_to_policy_agent` (`search_all_policies` spawning `ReturnsRetriever` `2VFECSJ0JQ`, `ShippingRetriever` `S8FXJGJIHX`, `WarrantyRetriever` `ZELWJZBQMJ` in parallel via `ThreadPoolExecutor(max_workers=3)` in `10.4s`) → `route_to_communication_agent`.
- **Outcome:** Grounded 60-day Premium return window, qualification rules (\$500+/yr or 20+ orders/yr), return steps, and Premium benefits accurately synthesized and delivered by CommunicationAgent both locally and via the deployed HTTP AgentCore Runtime.

## Scenario 3: Arithmetic Calculation & Guardrail Compatibility (`CUST-003`)
- **Session ID:** `08c7d56c`
- **X-Ray Trace ID:** `1-6b0cfaba-f14bb0df738b05e4b2a20bf7`
- **Prompt:** `"How much would 5 items at $29.99 be with a 10% discount?"`
- **Observed Route:** `initialize_session` → direct calculation (no InventoryAgent, PolicyAgent, or RefundAgent called) → `route_to_communication_agent` (`get_full_workflow_context`; `WorkflowState` v0→1).
- **Observed Calculation:** `5 × $29.99 = $149.95`; `10% discount = $14.995`; `$149.95 - $14.995 = $134.955 → $134.96`.
- **Outcome:** Allowed by `STANDARD`-tier Guardrail (`ked2odschi8j` v1); exact cent-rounded total `$134.96` delivered by CommunicationAgent.

## Verified X-Ray Trace Attribution (`xray batch-get-traces`)

| Trace ID | Session | Customer | Duration | Execution Mode | Verified Request & Subsegments |
|---|---|---|---:|---|---|
| `1-6b0cfa63-387e485de863617c6855fbb2` | `5d130249` | `CUST-001` | `46.07s` | Local `test` | `ORD-27176` return (`RET-8609AC5D`): `initialize_session` → `InventoryAgent` → `RefundAgent` → `CommunicationAgent` |
| `1-6b0cfa93-013ce2a36cb04783e6ce646b` | `fd6ae8b1` | `CUST-002` | `38.72s` | Local `test` | Premium return policy: `initialize_session` → `PolicyAgent` (`KnowledgeBase:returns/shipping/warranty`) → `CommunicationAgent` |
| `1-6b0cfaba-f14bb0df738b05e4b2a20bf7` | `08c7d56c` | `CUST-003` | `16.95s` | Local `test` | Arithmetic (`5 × $29.99`, 10% off): `initialize_session` → `CommunicationAgent` |
| `1-6b0cfae6-dbddf5209cf54d41415d2287` | `f127f209` | `CUST-002` | `27.10s` | Deployed Runtime `invoke` | Premium return policy: `initialize_session` → `PolicyAgent` (`KnowledgeBase:returns/shipping/warranty`) → `CommunicationAgent` |
