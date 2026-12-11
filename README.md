# ScamShield

Paste a suspicious text or email. ScamShield opens every link in an isolated,
throwaway cloud browser (so you never have to), gathers evidence the page
can't fake, and answers in plain English: **Dangerous**, **Suspicious**,
**Looks safe** or **Couldn't check**, with the reasons and a screenshot.

AI 255 Cloud Computing Concepts: capstone project (Project 4).

```
 phone / browser
      |  HTTPS
      v
 Application Load Balancer
      |
  API (Fargate, 2-4 tasks) ----------> DynamoDB (checks, 24 h cache)
      | one message per link                 ^
      v                                      |
  SQS "detonate" --(3 failures)--> DLQ      |
      |                                      |
  Sandbox browsers (Fargate Spot, 1-10 tasks, isolated subnet)
      |  Playwright + Chromium, fresh context per link, screenshot -> S3
      v
  SQS "verdict" --(3 failures)--> DLQ       |
      |                                      |
  Verdict worker: domain age, phishing feed, rules, AI wording --+
  Everything: JSON logs + EMF metrics -> CloudWatch, traces -> X-Ray
```

| Course requirement | Where |
|---|---|
| Asynchronous messaging | Two SQS queues with dead-letter queues; idempotent consumers (`services/verdict/verdict/main.py`) |
| Autoscaling | Sandbox scales on SQS backlog per task (`infra/live/autoscaling.tf`); API on CPU; verdict on queue depth |
| Full instrumentation | Structured logs, CloudWatch metrics (EMF), X-Ray traces across all three services, dashboard and alarms (`infra/live/observability.tf`) |
| Cost | Per-check cost metric, cost per 1,000 checks on the dashboard, Fargate Spot, no NAT, caching, budget alarm (`docs/report.md` section 6) |
| Reliability | Retries + DLQs, Spot interruption recovery, multi-AZ API, deploy circuit breaker with rollback, health checks |
| Security | Three isolation layers for the browser, one least-privilege role per service, no stored AWS keys (OIDC) |

## Repository

```
services/
  shared/    logging, metrics, tracing, URL and AWS helpers (installed into every image)
  api/       FastAPI: submit page, result API, presentation wall
  sandbox/   Playwright worker that opens links; network guard; isolation self-test
  verdict/   rules, domain enrichment, AI explanation, result writer
demo-sites/  fictional "ParcelPoint" scam pages used in the demo and load test
infra/
  bootstrap/ state bucket + GitHub OIDC deploy role (run once)
  live/      everything else
scripts/     build-push, smoke test, load test, isolation test
docs/        report
```

## Run it locally (no AWS account needed)

Needs Docker. AWS is emulated with [moto](https://github.com/getmoto/moto).

```bash
docker compose up -d --build
```

- http://localhost:8090: the check page. Try pasting
  `ParcelPoint: your package is on hold. Pay the fee: http://demo-sites/go.html`
- http://localhost:8090/wall: the presentation wall
- http://localhost:8081: the fictional test pages

The AI step is off locally (`AI_PROVIDER=none`); verdicts use the rules'
wording. To try the AI step locally, set `AI_PROVIDER` and the provider's API key
(see `services/verdict/verdict/ai.py`).

Tests:

```bash
make venv
```

```bash
make test
```

## Deploy to AWS

1. Sign in with admin credentials (`aws login` or `aws configure sso`), region us-east-2.
2. In the Bedrock console, enable access to the model in `ai_model` (or set `ai_provider = "none"`).
3. One-time bootstrap (creates `infra/live/backend.hcl`):
   ```bash
   cd infra/bootstrap && terraform init && terraform apply -var github_repo=OWNER/REPO
   ```
4. Create `infra/live/terraform.tfvars` from `terraform.tfvars.example`.
5. First deploy: ECR has to exist before images can be pushed.
   ```bash
   cd infra/live && terraform init -backend-config=backend.hcl && terraform apply -target=aws_ecr_repository.svc
   ```
   ```bash
   scripts/build-push.sh latest
   ```
   ```bash
   cd infra/live && terraform apply
   ```
6. Confirm the subscription email from AWS SNS so alarms reach you.
7. After that, pushes to `main` deploy through GitHub Actions. Set the repository secrets
   `AWS_DEPLOY_ROLE_ARN`, `TF_STATE_BUCKET` and `ALERT_EMAIL`, and the repository
   variable `DEPLOY_ENABLED=true`.

Checks after deploying:

```bash
scripts/smoke-test.sh "$(terraform -chdir=infra/live output -raw app_url)" "$(terraform -chdir=infra/live output -raw demo_site_url)"
```

```bash
scripts/isolation-test.sh
```

## Tear down (do this after grading)

```bash
cd infra/live && terraform destroy
```

Then empty and delete the state bucket from `infra/bootstrap` if you're done for good.
The budget alarm emails at 50% and 80% of the monthly limit in case something is left running.
