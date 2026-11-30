# AWS Multi-Agent Customer Support System

A multi-agent customer support application built with Amazon Bedrock AgentCore, Strands Agents, and AWS services.

## Overview

This repository contains **NovaMart**, a multi-agent customer support application implemented in Python. Instead of relying on a single prompt to handle every type of inquiry, the system routes incoming customer requests through a dedicated orchestrator to specialised worker agents.

The application handles order lookups, customer tier checks, return eligibility decisions, refund initiation, policy questions across returns/shipping/warranty documents, and basic order-cost calculations. Specialist agents share intermediate results through an Amazon DynamoDB workflow-state table with optimistic locking, retrieve policy text concurrently from three Amazon Bedrock Knowledge Bases backed by Amazon S3 Vectors, enforce input/output safety rules with Amazon Bedrock Guardrails, and emit distributed traces to AWS X-Ray and logs to Amazon CloudWatch.

## What the System Does

Implemented capabilities:

- **Order and account lookups:** Queries customer order records (composite key `customer_id` + `order_id`), customer profiles/tiers (`Standard` or `Premium`), and full customer order histories in DynamoDB.
- **Return eligibility evaluation and refund initiation:** Applies tier-based return windows (30 days for `Standard`, 60 days for `Premium`) against delivered orders and updates eligible order records in DynamoDB with a generated return reference (`RET-*`), reason, and UTC timestamp.
- **Parallel policy retrieval:** Queries three separate Bedrock Knowledge Bases (Returns, Shipping, Warranty) concurrently and synthesises grounded answers.
- **Order-cost calculations:** Handles arithmetic requests directly in the orchestrator without invoking database or policy workers, then delegates phrasing to the communication agent.
- **Customer response composition:** Delegates all final customer-facing responses to a dedicated `CommunicationAgent`.
- **Guardrail enforcement:** Applies a versioned Bedrock Guardrail (`STANDARD` tier, cross-Region profile `us.guardrail.v1:0`) to each agent's Bedrock model.
- **Shared workflow state:** Persists per-session agent outputs in DynamoDB with version-based optimistic locking and 24-hour TTL.
- **Observability:** Publishes structured `INFO` logs to CloudWatch Logs and X-Ray traces covering the orchestrator, specialist agents, and Knowledge Base retrievals.

Current limitations are documented in [Project Limitations](#project-limitations).

## Agent Architecture

The application uses five primary Strands Agents and three internal policy-retriever sub-agents:

| Agent | Model | Temperature | Responsibility | Tools |
|---|---|---:|---|---|
| **OrchestratorAgent** | Claude Haiku 4.5 (`us.anthropic.claude-haiku-4-5-20251001-v1:0`) | `0.0` | Initialises session state and routes requests using six explicit routing rules | `initialize_session`, `route_to_inventory_agent`, `route_to_policy_agent`, `route_to_refund_agent`, `route_to_communication_agent` |
| **InventoryAgent** | Claude Sonnet 4.5 (`us.anthropic.claude-sonnet-4-5-20250929-v1:0`) | `0.1` | Reads order and customer account facts from DynamoDB (makes no decisions) | `check_order_status`, `get_customer_tier`, `list_customer_orders` |
| **RefundAgent** | Claude Sonnet 4.5 (`us.anthropic.claude-sonnet-4-5-20250929-v1:0`) | `0.1` | Evaluates return eligibility (30-day Standard / 60-day Premium, `delivered` orders only) and updates DynamoDB on approval | `get_inventory_context`, `initiate_refund` |
| **PolicyAgent** | Claude Sonnet 4.5 (`us.anthropic.claude-sonnet-4-5-20250929-v1:0`) | `0.2` | Coordinates parallel RAG retrieval across three policy domains and synthesises grounded answers | `search_all_policies` |
| **CommunicationAgent** | Claude Sonnet 4.5 (`us.anthropic.claude-sonnet-4-5-20250929-v1:0`) | `0.3` | Reads accumulated workflow state and drafts the final customer-facing response | `get_full_workflow_context` |

Inside `PolicyAgent`, `search_all_policies` fans out concurrently to three internal retriever sub-agents (each running Claude Sonnet 4.5 at temperature `0.0` with one retrieval tool):

- **ReturnsPolicyRetrieverAgent** (`retrieve_returns_policy` → Returns Knowledge Base)
- **ShippingPolicyRetrieverAgent** (`retrieve_shipping_policy` → Shipping Knowledge Base)
- **WarrantyPolicyRetrieverAgent** (`retrieve_warranty_policy` → Warranty Knowledge Base)

The orchestrator never writes the final reply directly. Every request starts with `initialize_session` and ends with `route_to_communication_agent`, separating routing logic from customer-facing tone and presentation.

## Architecture Diagram

```mermaid
flowchart TD
    User["Customer Request"] --> Orch["OrchestratorAgent<br/>(Claude Haiku 4.5, temp 0.0)"]
    Orch --> Inv["InventoryAgent<br/>(DynamoDB Orders & Customers)"]
    Orch --> Ref["RefundAgent<br/>(Eligibility & Refund Update)"]
    Orch --> Pol["PolicyAgent<br/>(Parallel Multi-Agent RAG)"]
    Orch --> Com["CommunicationAgent<br/>(Final Customer Response)"]

    Pol --> RetKB["ReturnsPolicyRetrieverAgent<br/>(Returns KB / S3 Vectors)"]
    Pol --> ShipKB["ShippingPolicyRetrieverAgent<br/>(Shipping KB / S3 Vectors)"]
    Pol --> WarKB["WarrantyPolicyRetrieverAgent<br/>(Warranty KB / S3 Vectors)"]

    Orch -. "Optimistic Locking (version)" .-> State[("DynamoDB WorkflowStateTable")]
    Ref -. "Read inventory_agent" .-> State
    Com -. "Read full context" .-> State
```

Reference breakdown of agents, tools, and workflow-state schema:

![Agents and tools reference](diagrams/agents-and-tools-reference.png)

*(Note: the static reference diagram above labels the Claude 3 model family; the current implementation in [`config.py`](config.py) uses Claude Haiku 4.5 and Claude Sonnet 4.5.)*

## Technology Stack

- **Language & Runtime:** Python 3.12 (`PYTHON_3_12`, arm64 `CodeZip` package)
- **Agent Framework:** Strands Agents SDK (`strands-agents>=1.0.0`)
- **Foundation Models:** Amazon Bedrock — Claude Haiku 4.5 (`us.anthropic.claude-haiku-4-5-20251001-v1:0`) and Claude Sonnet 4.5 (`us.anthropic.claude-sonnet-4-5-20250929-v1:0`)
- **Managed Runtime & Memory:** Amazon Bedrock AgentCore Runtime (`HTTP`, `PUBLIC`) and Amazon Bedrock AgentCore Memory
- **Safety:** Amazon Bedrock Guardrails (`STANDARD` tier, cross-Region profile `us.guardrail.v1:0`)
- **Retrieval & Embeddings:** Amazon Bedrock Knowledge Bases, Amazon Titan Text Embeddings V2 (`amazon.titan-embed-text-v2:0`, 1024 dimensions, `FLOAT32`), Amazon S3, and Amazon S3 Vectors
- **Persistence:** Amazon DynamoDB (`PAY_PER_REQUEST`, composite keys, conditional writes, TTL)
- **Observability:** Amazon CloudWatch Logs, AWS X-Ray, and CloudWatch Transaction Search
- **Deployment Tooling:** AWS CloudFormation, AWS CDK, Node.js 20+, `uv`, and AgentCore CLI (`@aws/agentcore@0.30.0`)

## Shared State and Data Flow

Each customer session is tracked by a `session_id` partition key in DynamoDB `WorkflowStateTable` (with 24-hour TTL):

1. `initialize_session` checks `_read_workflow_state(session_id)` and either creates a new record (`version: 0`) with `attribute_not_exists(session_id)` or reuses an existing record for the same `customer_id` across multi-turn chat.
2. Each `route_to_*` tool invokes its specialist agent, reads the current item version, and writes only its own disjoint attribute (`inventory_agent`, `policy_agent`, `refund_agent`, or `communication_agent`) using `_update_workflow_state()` with `ConditionExpression='version = :expected_version'`.
3. On a `ConditionalCheckFailedException`, `_update_workflow_state()` re-reads the current version and retries up to three times.
4. Downstream specialists read earlier findings from DynamoDB (`RefundAgent` via `get_inventory_context`; `CommunicationAgent` via `get_full_workflow_context`).

**AgentCore Memory status:** An AgentCore Memory resource is provisioned and active with a `summaryMemoryStrategy` (`SessionSummary`, namespace `/summaries/{actorId}/{sessionId}`, 7-day event expiry). However, the current orchestration loop does not invoke AgentCore Memory `CreateEvent` or `RetrieveMemoryRecords` at runtime; turn-level persistence is currently handled by DynamoDB `WorkflowStateTable`.

## Knowledge Base Retrieval

Policy text is stored in an Amazon S3 bucket under three prefixes and indexed into three separate Amazon S3 Vectors indexes (`float32`, 1024 dimensions, cosine distance):

| Domain | S3 Prefix | S3 Vectors Index |
|---|---|---|
| Returns | `policies/returns/` | `returns-policy-index` |
| Shipping | `policies/shipping/` | `shipping-policy-index` |
| Warranty | `policies/warranty/` | `warranty-policy-index` |

`search_all_policies()` in [`src/agent_orchestrator.py`](src/agent_orchestrator.py) runs all three retriever sub-agents concurrently using `ThreadPoolExecutor(max_workers=3)` and collects results with `as_completed()`. Individual retriever failures are caught per domain so partial results are preserved, and `trace.kb_done()` is called in a `finally` block.

## Guardrails and Safety

`create_guardrail()` creates and versions a Bedrock Guardrail configured with:

- **Content filtering (`STANDARD` tier):** `SEXUAL`, `VIOLENCE`, and `HATE` at `HIGH` strength; `INSULTS` and `MISCONDUCT` at `MEDIUM` strength (input and output).
- **Denied topics (`STANDARD` tier, cross-Region profile `us.guardrail.v1:0`):**
  - `Competitor Products` — blocks comparisons or recommendations for rival retailers/brands.
  - `Pricing Negotiations` — blocks haggling or demanding custom discounts to lower advertised prices, while explicitly excluding straightforward arithmetic using an already-specified price and discount.
  - `Legal Threats` — blocks threats of lawsuits, attorneys, or regulatory/legal demands.
- **PII protection:** Blocks `CREDIT_DEBIT_CARD_NUMBER` and `US_SOCIAL_SECURITY_NUMBER`; anonymises `EMAIL` and `PHONE`.
- **Word filtering:** Enables the managed `PROFANITY` word list.

During live `apply_guardrail` verification against published version `1`, arithmetic inputs and outputs (`5 items at $29.99 with a 10% discount` → `$134.96`) were allowed, while competitor comparisons, pricing negotiations, legal threats, card numbers, SSNs, and profanity were blocked, and output email/phone values were anonymised to `{EMAIL}` and `{PHONE}`.

## Observability

- **CloudWatch Logs:** Application `INFO` logs (tool calls, timings, trace IDs) are shipped to `/aws/bedrock/agentcore/udacity-agentcore`, and deployed runtime logs are captured in the AgentCore Runtime log group.
- **AWS X-Ray & Transaction Search:** [`src/agent_observability.py`](src/agent_observability.py) wraps `@tool` invocations and Knowledge Base retrievals as X-Ray subsegments, emitting a service graph rooted at `NovaMart-Orchestrator` with remote nodes for `InventoryAgent`, `RefundAgent`, `PolicyAgent`, `CommunicationAgent`, `KnowledgeBase:returns`, `KnowledgeBase:shipping`, and `KnowledgeBase:warranty` (100% sampling, Transaction Search destination `CloudWatchLogs`).

![AWS X-Ray Service Map](submission-evidence/xray-service-map.png)

## Verification Results

### Automated Test Suite: 120 / 120 points (100%)

Executed against live AWS resources (`tests/test_agent.py all`):

| Test Group | Score | Verified Scope |
|---|---:|---|
| Multi-Agent Graph (`task2`) | `40 / 40` | 5 agent builders, exact tool counts, Haiku 4.5 / Sonnet 4.5 assignments, `ThreadPoolExecutor` static check |
| Guardrail & Runtime (`task3`) | `20 / 20` | Guardrail policies, published version `READY`, AgentCore Runtime `READY` (`PUBLIC` / `HTTP`) + required env vars |
| AgentCore Memory (`task4`) | `15 / 15` | Memory `ACTIVE`, `SUMMARIZATION` strategy, 7-day expiry |
| Knowledge Bases (`task5`) | `25 / 25` | 3 KBs `ACTIVE`, Titan Embed v2, synced data sources, parallel `search_all_policies()` retrieval (`7.4s`) |
| Observability (`task6`) | `20 / 20` | CloudWatch `INFO` logging, X-Ray `1.0` sampling, Transaction Search `CloudWatchLogs` (`ACTIVE`), `100%` indexing |
| **Total** | **`120 / 120`** | Full output in [`submission-evidence/course4-automated-tests-output.txt`](submission-evidence/course4-automated-tests-output.txt) |

### Live End-to-End Scenarios

1. **Order Return & Refund (`ORD-27176`, `CUST-001`):** Routed `Orchestrator → InventoryAgent → RefundAgent → CommunicationAgent`. Verified `ORD-27176` (delivered, 13 days old, Premium 60-day window) updated in DynamoDB to `status = "return_initiated"` with return reference `RET-8609AC5D` and `WorkflowState` version `3`.
2. **Premium Return Policy (`CUST-002`):** Routed `Orchestrator → PolicyAgent (3 parallel KB retrievers in 10.4s) → CommunicationAgent`. Verified both locally (`agent_orchestrator.py test`) and against the deployed HTTP AgentCore Runtime (`agent_orchestrator.py invoke`).
3. **Arithmetic & Guardrail Compatibility (`CUST-003`):** Prompt `"How much would 5 items at $29.99 be with a 10% discount?"` skipped Inventory/Policy/Refund, passed the `STANDARD`-tier Guardrail, computed `$134.96`, and delegated final phrasing to `CommunicationAgent`.

## Repository Structure

```text
.
├── README.md                            # Project overview (this file)
├── LICENSE.md                           # Repository licence terms
├── .gitignore                           # Git exclusions (.env, .venv, build, caches)
├── .env.example                         # Environment variable template (placeholders only)
├── requirements.txt                     # Python dependencies
├── config.py                            # Lazy CloudFormation + .env configuration loader
├── docs/
│   └── DEVELOPMENT.md                   # Detailed setup, deployment, and operations guide
├── agentcore/                           # AgentCore CLI & CDK runtime definition
├── diagrams/                            # Architecture and reference diagrams
├── infrastructure/
│   ├── starter_stack.yaml               # CloudFormation foundation stack
│   ├── seed_data.py                     # Deterministic DynamoDB + S3 seed script
│   └── cleanup.py                       # Ordered AWS resource teardown script
├── src/
│   ├── agent_orchestrator.py            # 5-agent graph, Guardrail, Runtime, Memory, Observability
│   ├── agent_observability.py           # X-Ray tracer, traced @tool decorator, CloudWatch Logs
│   ├── agent_utils.py                   # Terminal trace UI helpers
│   ├── agentcore_cli.py                 # AgentCore CLI wrapper
│   ├── bedrock_kb_retrieval.py          # Bedrock KB retrieve() wrapper
│   └── demo.py                          # Single-request local demo script
├── submission-evidence/                 # Captured test output, X-Ray maps, and verification reports
└── tests/
    └── test_agent.py                    # Automated 120-point verification suite
```

## Configuration and Setup

Running this application requires an AWS account (`us-east-1`) with Amazon Bedrock model access, IAM permissions for CloudFormation, DynamoDB, S3, S3 Vectors, Bedrock, Bedrock AgentCore, CloudWatch, X-Ray, and AWS CDK, plus local **Python 3.12**, **Node.js 20+**, **`uv`**, and **`@aws/agentcore@0.30.0`**.

Infrastructure is provisioned in stages rather than automatically by running the Python app:

1. **Create a Python 3.12 environment and install dependencies** from [`requirements.txt`](requirements.txt), and install `@aws/agentcore@0.30.0` via npm.
2. **Copy [`.env.example`](.env.example) to `.env`** (never commit `.env` or place AWS access keys in it; authenticate via your AWS CLI profile).
3. **Deploy the foundation stack** ([`infrastructure/starter_stack.yaml`](infrastructure/starter_stack.yaml)) via CloudFormation with `CAPABILITY_NAMED_IAM`, then seed DynamoDB and S3 policy documents with `python infrastructure/seed_data.py`.
4. **Create and sync the three Bedrock Knowledge Bases** against the stack's S3 prefixes and existing S3 Vectors indexes (`amazon.titan-embed-text-v2:0`), then record `RETURNS_KB_ID`, `SHIPPING_KB_ID`, and `WARRANTY_KB_ID` in `.env`.
5. **Deploy the Guardrail, AgentCore Runtime, Memory, and Observability** via `python src/agent_orchestrator.py deploy` (which bootstraps CDK on first run if needed), then record `AGENTCORE_RUNTIME_ARN`, `GUARDRAIL_ID`, and `GUARDRAIL_VERSION` in `.env`.

Expected `.env` keys (defined in [`.env.example`](.env.example)):
`AWS_REGION`, `PROJECT_NAME`, `RETURNS_KB_ID`, `SHIPPING_KB_ID`, `WARRANTY_KB_ID`, `AGENTCORE_RUNTIME_ARN`, `GUARDRAIL_ID`, `GUARDRAIL_VERSION`.

Detailed setup, invocation, troubleshooting, and cleanup instructions are documented in [`docs/DEVELOPMENT.md`](docs/DEVELOPMENT.md).

## Project Limitations

- **AgentCore Memory runtime integration:** The AgentCore Memory resource is provisioned and active, but the orchestration loop does not currently call `CreateEvent` or `RetrieveMemoryRecords`; turn-level persistence uses DynamoDB `WorkflowStateTable`.
- **Interface scope:** The application is exposed as a CLI (`test`, `chat`, `invoke`, `deploy`) and an AgentCore Runtime HTTP endpoint (`serve`), without a web frontend or Cognito authentication layer.
- **Retriever sub-agent guardrails:** `_apply_guardrail()` attaches the Bedrock Guardrail to the five top-level agents in `build_agent_graph()`, not the three internal KB retriever sub-agents.

## License

See [LICENSE.md](LICENSE.md) for the licence terms governing this repository.
