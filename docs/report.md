# ScamShield: technical report (outline and draft)

AI 255 Cloud Computing Concepts, Project 4. Sections marked **[measure]** need
numbers from the deployed system (dashboard screenshots, load-test output in
`evidence/`).

## 1. Problem

- Text and email scams ("smishing") are the most common way older adults lose money: fake toll bills, parcel redelivery fees, bank and account-lock alerts.
- The usual advice, "don't click links", gives people no way to check. Opening the link to look is exactly the risk.
- Existing tools: urlscan.io (built for security analysts, technical output), consumer checkers from antivirus vendors (closed, no evidence shown). Gap: a plain-language answer **with the evidence**, from actually visiting the page safely.

## 2. What the system does

Paste a message, get one verdict per link (up to 3) in about 10–20 seconds:
level, one-line headline, two or three sentences of evidence, one sentence of advice, the facts found, and a screenshot.

## 3. Architecture

Diagram (README). Walk through one check:

1. **API** (FastAPI on Fargate behind an ALB): extracts links (including bare ones like `usps-help.top/x`), removes phone numbers, emails and long numbers before storing, checks the 24-hour cache, writes a `queued` item to DynamoDB, sends one SQS message per link. Returns `202 Accepted` immediately.
2. **Sandbox** (Playwright + headless Chromium on Fargate Spot): a fresh browser context per link, imitating an iPhone (many scam kits only show their page to phones). Follows redirects including JavaScript ones, records redirect chain, final address, TLS, whether the page asks for a password or card number, page text, and a screenshot (to S3). Never types, submits or downloads anything.
3. **Verdict worker**: adds facts the page can't fake (registered domain, domain age from RDAP, OpenPhish feed), scores fixed rules, asks an AI model (via Amazon Bedrock) for the plain-language wording, writes the result, sets the cache.
4. The browser polls `GET /api/checks/{id}` every 1.5 s.

Why asynchronous: opening a page takes 3–15 s and is the expensive, risky part. A queue decouples the web tier from it, absorbs bursts (e.g. a whole class scanning the QR code at once), and lets the browser fleet scale on its own signal.

Design decisions to defend:

| Decision | Alternative | Why |
|---|---|---|
| ECS Fargate | EKS (Project 3) | No $73/month control plane, no nodes to manage; each task is its own micro-VM, which is the isolation boundary the sandbox needs |
| Fargate Spot for browsers | On-demand | ~70% cheaper; workers are stateless and SQS redelivers a job if Spot reclaims a task. First task stays on-demand so there's always one browser |
| SQS + DLQ | Calling the sandbox over HTTP | Backpressure, retries, at-least-once delivery, a scaling signal |
| DynamoDB on-demand | RDS | Key-value access only, no idle cost, TTL deletes old checks for free |
| Public subnets, no NAT | Private subnets + NAT gateway | NAT ≈ $33/month + data. Security groups admit no inbound traffic to workers |
| Rules decide the minimum level; AI writes the words and may only raise it | AI decides | Safe if the AI is down, wrong, or manipulated by text on the scam page |

## 4. Asynchronous messaging and reliability

- **At-least-once delivery**: a message is deleted only after its result is on the next queue / in the table. The verdict write is conditional (`status <> done`), so a duplicate delivery is harmless (`test_duplicate_delivery_is_harmless`).
- **Retries and DLQ**: `maxReceiveCount = 3`, then the message goes to a dead-letter queue and an alarm fires.
- **Visibility timeouts** (90 s detonate, 120 s verdict) are longer than the slowest normal job.
- **Bug found in testing**: the AWS SDK's read timeout (10 s) was shorter than SQS long polling (20 s). The client gave up on calls whose message SQS had already handed out, and those messages reappeared only after the visibility timeout (checks took 94 s instead of 3 s). Fixed with a 30 s read timeout for SQS. Good example for the defense: the queue's redelivery is what recovered the stuck checks.
- **Graceful shutdown**: SIGTERM finishes the current link; `stopTimeout` 60 s for the sandbox.
- **Deployments**: ECS circuit breaker rolls back a deploy whose tasks fail health checks.
- **Multi-AZ**: two API tasks in two availability zones behind the ALB.
- **Failure modes table [measure some]**: sandbox task killed mid-check, Spot interruption, verdict worker down (queue grows, nothing lost), Bedrock throttled or refusing (rules-only wording), RDAP/feed down (fewer facts, still a verdict), DynamoDB throttle (SDK retries).

## 5. Autoscaling

- Sandbox: target tracking on **links waiting per running task** = SQS `ApproximateNumberOfMessagesVisible` ÷ ECS `RunningTaskCount` (metric math), target 3, 1–10 tasks, scale-out cooldown 30 s, scale-in 120 s. Why not CPU: a browser waiting on a slow site uses little CPU but still can't take another link.
- Verdict: target tracking on queue depth, 1–3 tasks. API: CPU 50%, 2–4 tasks.
- Local baseline with one browser: 20 links at 5/s gave median 31 s and p90 52 s to verdict (all 20 correctly "dangerous"), because links had to wait their turn.
- **[measure]** Load test in AWS (`scripts/loadtest.py --count 500 --rate 20`): graph of queue depth vs running tasks vs time-to-verdict (dashboard screenshot), p50/p90/p99, how long scale-out took, when it scaled back in.

## 6. Cost

Prices: us-east-2, December 2026. **Check against the AWS and Bedrock pricing pages before submitting.**

### 6.1 Cost per check (measured by the system itself)

Every verdict emits an `EstimatedCostUSD` metric:
`browser seconds × Fargate Spot rate + verdict seconds × Fargate rate + AI tokens × token price + ~$0.000006 of SQS/DynamoDB/S3 requests`.
The dashboard divides it by the number of verdicts: **cost per 1,000 checks**.

| Part | Estimate per 1,000 checks |
|---|---|
| Sandbox browser time (~6 s × 1 vCPU/2 GB Spot) | ~$0.03 |
| Verdict worker time | <$0.01 |
| SQS, DynamoDB, S3 requests | ~$0.01 |
| AI explanation (large model (~2,500 tokens in, ~600 out, at $4/$20 per million tokens)) | ~$22 |
| **Total with AI / rules-only** | **~$22 / ~$0.05** |

Finding: the AI explanation is almost all of the variable cost. Levers: the 24-hour cache (a scam text goes to thousands of people with the same link, so repeat checks are free), a smaller model (roughly 40× cheaper per token), or rules-only wording for clear-cut cases. **[measure]** the real per-check cost from the dashboard and compare.

### 6.2 Fixed cost (always on, whether anyone uses it)

| Item | ~USD/month |
|---|---|
| Application Load Balancer | 17 |
| API: 2 tasks × 0.25 vCPU/0.5 GB | 18 |
| Sandbox: 1 on-demand task × 1 vCPU/2 GB | 36 |
| Verdict: 1 task | 9 |
| Public IPv4 addresses (~6 × $3.65) | 22 |
| Container Insights, logs, dashboard, alarms, secret | ~5 |
| **Total** | **~$107/month ≈ $3.50/day** |

Not used, and why: NAT gateway (+$33), EKS control plane (+$73), RDS (+$15 minimum).

### 6.3 Three traffic levels

| Scenario | Checks/month | Fixed | Variable (with AI) | Total |
|---|---|---|---|---|
| Class demo | 1,000 | ~$107 | ~$22 | ~$129 |
| Small community service | 50,000 (30% cache hits) | ~$140 (more tasks at peaks) | ~$770 | ~$910 |
| Rules-only, 50,000 checks | 50,000 | ~$140 | ~$3 | ~$143 |

### 6.4 Cost controls in place

- $10 monthly AWS Budget with emails at 50%, 80% and forecast >100% (`aws_budgets_budget`). Note: at ~$3.50/day the fixed cost alone passes $10 in about 3 days. Keep the stack up only for testing and the presentation, and destroy it right after.
- Screenshots expire after 7 days, checks after 7 days (TTL), logs after 14 days, ECR keeps 10 images.
- Lesson from Project 3: the EKS stack was left running after grading and cost ~$8–9/day. This time: teardown in the README, budget alarm, `force_destroy` on buckets so `terraform destroy` finishes cleanly.
- Cheaper options if this were real: scale the sandbox to 0 when the queue is empty (first check pays a ~30 s cold start), one API task, IPv6-only tasks to avoid IPv4 charges.

## 7. Observability

- **Logs**: one JSON object per line (`service`, `event`, `check_id`, `trace_id`), queryable in CloudWatch Logs Insights. Example query for the report: slowest checks today.
- **Metrics** (Embedded Metric Format, no extra API calls): TimeToVerdictSeconds, QueueWaitSeconds, DetonationSeconds, Verdicts by level, Detonations by outcome, BlockedRequests, AICalls by outcome, EstimatedCostUSD, CacheHits, RateLimited. Plus AWS metrics: SQS depth and age, ECS task counts, ALB requests/5xx/latency.
- **Traces**: X-Ray across API → SQS → sandbox → SQS → verdict. The trace header is carried in an SQS message attribute, so one check is one trace. **[measure]** screenshot of one trace showing where the time goes (browser vs AI).
- **Alarms → email**: DLQ not empty, oldest waiting link > 2 min, API 5xx, AI errors, median time-to-verdict > 60 s.
- **[measure]** Confirm EMF metrics appear under the ScamShield namespace after the first deploy.

## 8. Security

Threat: we deliberately run hostile web pages inside our cloud account.

Isolation of the browser, three independent layers:
1. **Browser guard** (`sandbox/guard.py`): every request the page makes is checked before it leaves Chromium. Only http(s), ports 80/443, public internet addresses. Blocks the instance metadata (169.254.169.254) and task credentials (169.254.170.2) endpoints, private ranges, localhost, IPv4-mapped IPv6 tricks. 19 unit tests.
2. **Network ACL** on the sandbox subnets: denies all traffic to and from the VPC's own range, so even a bypass of layer 1 can't reach the API, load balancer or anything internal.
3. **Security group**: no inbound at all; outbound TCP 80/443 only.

Plus:
- Each Fargate task is its own Firecracker micro-VM. Fresh browser context per link, browser restarted every 50 links, read-only root filesystem, non-root user, downloads cancelled, popups closed, dialogs dismissed, service workers blocked.
- **Least privilege**: the sandbox role can only receive/delete from one queue, send to one queue, and *write* (not read) screenshots. No database, no AI, no listing. The isolation self-test (`scripts/isolation-test.sh`) proves this from inside a real sandbox task. **[measure]** include `evidence/isolation-selftest.txt`.
- **Prompt injection**: page and message text go to the AI fenced as untrusted data; the AI can never lower the rules' level (`test_ai_cannot_lower_the_level`).
- No AWS keys stored anywhere: ECS task roles at run time, GitHub OIDC in CI (only `main` of one repository can deploy).
- Privacy: phone numbers, emails and long numbers removed before storing; everything deleted after 7 days.
- Limits: per-IP rate limit (20/min) in the app. Production would add AWS WAF rate rules.
- Known limitations: Chromium runs with `--no-sandbox` inside the container (normal for Playwright in containers; the micro-VM is the boundary). The CI deploy role has AdministratorAccess (scoped to one branch; would be narrowed in production). The Bedrock IAM permission uses `Resource: *` until the model ARN is confirmed.

## 9. Testing and evaluation

- 48 unit/integration tests (moto for AWS): link extraction, network guard, rules, worker idempotency, AI-can't-downgrade, API submit/cache/rate limit.
- End-to-end in CI: the whole stack in Docker Compose plus a smoke test that a fake scam page comes back "dangerous".
- Accuracy **[measure]**: run ~20 current entries from the OpenPhish feed and ~20 well-known legitimate sites; report how many were classed correctly and discuss the misses (dead links → "couldn't check", legitimate new sites → "suspicious").

## 10. Limitations and future work

Cloaking (scam kits that show a harmless page to datacenter IPs), CAPTCHAs, QR codes in images, other languages, WAF, scale-to-zero, a browser extension or SMS forwarding number.
