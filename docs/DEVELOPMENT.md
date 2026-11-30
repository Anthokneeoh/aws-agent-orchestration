# Development, Deployment & Operations Guide

Technical setup, deployment, testing, and cleanup instructions for the **NovaMart Multi-Agent Customer Support System**.

---

## Prerequisites

- **Python 3.12** (matches `PYTHON_3_12` in `agentcore/agentcore.json`)
- **AWS Account** (`us-east-1`) with Bedrock model access enabled for:
  - `us.anthropic.claude-haiku-4-5-20251001-v1:0`
  - `us.anthropic.claude-sonnet-4-5-20250929-v1:0`
  - `amazon.titan-embed-text-v2:0`
  - Guardrail cross-Region profile `us.guardrail.v1:0`
- **IAM Permissions:** Bedrock, Bedrock AgentCore, DynamoDB, S3, S3 Vectors, CloudFormation, CloudWatch Logs, X-Ray, `iam:PassRole`, and AWS CDK bootstrap permissions.
- **Node.js 20+**, **`uv`**, and **AgentCore CLI (`@aws/agentcore@0.30.0`)**:

```bash
npm install -g @aws/agentcore@0.30.0
agentcore --version
```

> If the older Python `bedrock-agentcore-starter-toolkit` is installed, remove it (`pip uninstall bedrock-agentcore-starter-toolkit`) so the npm `agentcore` binary is used.

---

## 1. Local Environment Setup

```bash
# Create Python 3.12 virtual environment
uv venv --python python3.12 .venv
uv pip install --python .venv/bin/python -r requirements.txt

# Copy environment template
cp .env.example .env
```

Never place AWS access keys or session tokens inside `.env`. Authenticate using your AWS CLI profile (e.g., `AWS_PROFILE=<your-profile> AWS_REGION=us-east-1`).

---

## 2. Foundation Infrastructure & Data Seeding

Deploy the CloudFormation foundation stack (`infrastructure/starter_stack.yaml`) once in `us-east-1`:

```bash
aws cloudformation create-stack \
  --stack-name udacity-agentcore \
  --template-body file://infrastructure/starter_stack.yaml \
  --capabilities CAPABILITY_NAMED_IAM \
  --region us-east-1

aws cloudformation wait stack-create-complete \
  --stack-name udacity-agentcore \
  --region us-east-1
```

Seed the deterministic mock customers (`CUST-001`–`CUST-004`), 11 orders, and 6 policy documents:

```bash
.venv/bin/python infrastructure/seed_data.py
.venv/bin/python config.py
```

---

## 3. Bedrock Knowledge Bases (S3 Vectors)

Create three self-managed Bedrock Knowledge Bases in `us-east-1` using the existing S3 bucket and S3 Vectors bucket/indexes printed by `python config.py`:

| Setting | Returns KB | Shipping KB | Warranty KB |
|---|---|---|---|
| S3 Data Bucket | *Policy Bucket* from `config.py` | same | same |
| S3 Prefix | `policies/returns/` | `policies/shipping/` | `policies/warranty/` |
| Embedding Model | `amazon.titan-embed-text-v2:0` (`1024`, `FLOAT32`) | same | same |
| Vector Store | S3 Vectors (*existing vector bucket*) | same | same |
| Vector Bucket | *Vector Bucket* from `config.py` | same | same |
| Vector Index | `returns-policy-index` | `shipping-policy-index` | `warranty-policy-index` |

Sync all three data sources until `COMPLETE`, then record `RETURNS_KB_ID`, `SHIPPING_KB_ID`, and `WARRANTY_KB_ID` in `.env`.

---

## 4. Full Deployment Pipeline

After `.env` contains all three KB IDs, run:

```bash
.venv/bin/python src/agent_orchestrator.py deploy
```

The 6-step deployment pipeline executes:
1. Local 5-agent graph build verification.
2. Bedrock Guardrail creation (`STANDARD` tier, `us.guardrail.v1:0`) and numbered version publication.
3. Runtime code staging (`build/runtime/`), `agentcore/agentcore.json` update, and `agentcore deploy -y` (bootstraps `CDKToolkit` on first run and creates/updates `AgentCore-udacity-default`).
4. AgentCore Memory creation (`SessionSummary`, 7-day retention) and `ACTIVE` wait.
5. Observability configuration (CloudWatch Logs `INFO`, X-Ray 100% sampling, CloudWatch Transaction Search, and second `agentcore deploy -y` to apply runtime environment variables).
6. Optional AgentCore Gateway (skipped unless `ORDERS_FUNCTION`, `POLICY_FUNCTION`, or `CUSTOMERS_FUNCTION` are configured).

Copy the printed `AGENTCORE_RUNTIME_ARN`, `GUARDRAIL_ID`, and `GUARDRAIL_VERSION` into `.env`.

---

## 5. Running & Testing

```bash
# Automated verification suite
.venv/bin/python tests/test_agent.py task2
.venv/bin/python tests/test_agent.py task3
.venv/bin/python tests/test_agent.py task4
.venv/bin/python tests/test_agent.py task5
.venv/bin/python tests/test_agent.py task6
.venv/bin/python tests/test_agent.py all

# Local end-to-end scenarios (traced to X-Ray + logged to CloudWatch)
.venv/bin/python src/agent_orchestrator.py test

# Interactive terminal chat with colour-coded agent trace
.venv/bin/python src/agent_orchestrator.py chat

# Invoke the deployed AgentCore Runtime
.venv/bin/python src/agent_orchestrator.py invoke "What is the return policy for premium customers?" CUST-002
agentcore status
agentcore logs
```

---

## 6. Teardown / Cleanup

Preview deletions with a dry run before removing AWS resources:

```bash
.venv/bin/python infrastructure/cleanup.py
.venv/bin/python infrastructure/cleanup.py --yes
# Optionally disable CloudWatch Transaction Search in dedicated accounts:
.venv/bin/python infrastructure/cleanup.py --yes --disable-transaction-search
```

Re-run the dry run after deletion to confirm asynchronous Knowledge Base and AgentCore removals completed.
