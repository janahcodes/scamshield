# Architecture and design decisions

## Life of a check

1. **API** receives the pasted text, extracts up to three links (including bare
   ones such as `usps-help.top/x`), removes phone numbers, email addresses and
   long numbers before storing anything, and checks the 24-hour cache. For each
   new link it writes a `queued` item to DynamoDB and sends one SQS message,
   then returns `202 Accepted` immediately.
2. **Sandbox worker** takes one message at a time. It creates a fresh browser
   context (no shared cookies, storage or history) with a phone profile, loads
   the page, waits for JavaScript redirects, and records the redirect chain,
   final address, TLS details, form fields, visible text and a screenshot.
   It never types, submits a form or keeps a download.
3. **Verdict worker** adds facts the page can't fake (registered domain,
   registration age from RDAP, the OpenPhish feed), scores fixed rules, asks a
   language model to word the answer, and writes the result with a
   conditional update.
4. The browser polls the check until it is done.

## Other ways in

The same pipeline serves three entry points besides the paste box:

- **Browser extension** (`extension/`). A content script finds links in chat
  and mail web apps with a `MutationObserver`, unwraps social-media redirect
  wrappers and skips well-known sites. The service worker sends up to 20 links
  per call to `POST /api/links` and polls checks still running. The API answers
  from the 24-hour cache, or from an `inflight#<hash>` pointer when the same
  link is already being checked. Many users seeing one forwarded scam create
  one sandbox run, not one per person. Only URLs are sent, so the extension can
  run on private conversations without sending their content anywhere.
- **Image upload** (`POST /api/images`). QR codes are decoded with zxing-cpp
  and text is read with Tesseract (local) or Amazon Textract (AWS, selected by
  `OCR_PROVIDER`). The image is processed in memory and never stored; the text
  found then goes through the normal submission path.
- **Shareable reports** (`/c/<id>`) and the **trends bulletin**
  (`GET /api/insights`), which aggregates the last week from the `recent`
  index with a 30-second in-process cache. At higher volume this would become a
  scheduled job writing one summary item.

## Design decisions

| Decision | Alternative considered | Reasoning |
|---|---|---|
| ECS on Fargate | Kubernetes (EKS) | No control-plane fee or nodes to patch; each task runs in its own Firecracker micro-VM, which is the isolation boundary the browsers need. |
| Fargate Spot for browsers | On-demand | Roughly 70% cheaper. Workers are stateless and SQS redelivers a message if Spot reclaims a task. The first task stays on-demand so one browser is always available. |
| SQS between stages | Synchronous HTTP calls | Absorbs bursts, provides retries and dead-lettering, and gives autoscaling a direct signal. |
| DynamoDB on-demand | Relational database | Access is by key only; no idle cost; TTL removes old checks automatically. |
| Public subnets, no NAT gateway | Private subnets with NAT | A NAT gateway costs about $33/month before data charges. Security groups admit no inbound traffic to the workers. |
| Rules set the floor, the model writes the words | Model decides | The system stays correct if the model is unavailable, wrong, or manipulated by text on the scam page. |
| Scale on backlog per task | Scale on CPU | A browser waiting on a slow site uses little CPU but still can't take another link. |

## Reliability

- **At-least-once delivery.** A message is deleted only after its output is on
  the next queue or in the table. The final write is conditional on the check
  not being finished, so a duplicate delivery changes nothing.
- **Retries and dead-letter queues.** After three failed receives a message
  moves to a DLQ and an alarm fires.
- **Visibility timeouts** (90 s for browsing, 120 s for verdicts) exceed the
  slowest normal job.
- **Graceful shutdown.** On SIGTERM a worker finishes its current link; the
  sandbox gets 60 seconds.
- **Safe deployments.** The ECS deployment circuit breaker rolls back a release
  whose tasks fail health checks. The API runs in two availability zones.
- **Degraded modes.** If the model is unavailable or refuses, the rules' own
  wording is used. If RDAP or the phishing feed is unreachable, the verdict is
  made with fewer facts.

## Security

Running hostile web pages inside a cloud account is the central risk, so the
browser is contained by three independent layers:

1. **Network guard** in the worker: every request the page makes is checked
   before it leaves Chromium. Only http(s) on ports 80/443 to public addresses
   is allowed; metadata and credential endpoints, private ranges, loopback and
   IPv4-mapped IPv6 tricks are refused.
2. **Network ACL** on the sandbox subnets denies all traffic to and from the
   VPC's own range, so internal services stay unreachable even if layer 1 is bypassed.
3. **Security group** with no inbound rules and outbound TCP 80/443 only.

In addition: a read-only root filesystem, a non-root user, a fresh browser
context per link, a browser restart every 50 links, cancelled downloads,
closed pop-ups and blocked service workers. Each service has its own IAM role;
the sandbox can only receive from one queue, send to another, and *write*
screenshots. An isolation self-test runs inside a real sandbox task and
confirms the denials.

Page and message text reach the language model only as fenced, untrusted
data, and the model's answer can only raise the risk level.

Privacy: phone numbers, emails and long numbers are removed before storage,
and checks and screenshots expire after 7 days.

## Observability

| Signal | Contents |
|---|---|
| Logs | One JSON object per line with service, event, check id and trace id; queryable in CloudWatch Logs Insights. |
| Metrics | Time to verdict, queue wait, browser time, verdicts by level, sandbox outcomes, blocked requests, model calls by outcome, estimated cost, cache hits, rate-limited requests; plus SQS, ECS and ALB metrics. |
| Traces | X-Ray segments for API, sandbox and verdict, joined through a trace header carried in SQS message attributes. |
| Alarms | Dead-letter queue not empty, oldest waiting link over 2 minutes, API 5xx errors, model errors, median time to verdict over 60 s. |

## Cost model

Each verdict emits `EstimatedCostUSD`: browser seconds × Fargate Spot rate,
plus worker seconds, plus model tokens × token price, plus request charges.
Estimates for us-east-2:

| Per 1,000 checks | Estimate |
|---|---|
| Browser time (~6 s on 1 vCPU / 2 GB Spot) | ~$0.03 |
| Verdict worker time | < $0.01 |
| SQS, DynamoDB and S3 requests | ~$0.01 |
| Language-model explanation (large model) | ~$22 |
| Language-model explanation (small model) | ~$0.55 |

The variable cost is dominated by the model call, which makes the 24-hour
cache valuable: a scam campaign sends the same link to thousands of people,
and every repeat check is free.

| Always-on component | ~USD / month |
|---|---|
| Application Load Balancer | 17 |
| API (2 × 0.25 vCPU) | 18 |
| Sandbox baseline (1 × 1 vCPU, on-demand) | 36 |
| Verdict worker | 9 |
| Public IPv4 addresses | 22 |
| Logs, metrics, dashboard, alarms, secret | ~5 |
| **Total** | **~$107** |

Options at larger scale: scale the sandbox to zero when idle (accepting a
cold start), IPv6-only tasks to remove IPv4 charges, and a smaller model for
clear-cut cases.

## Testing

- Unit and integration tests run against emulated AWS (moto).
- CI starts the full stack with Docker Compose and requires a fictional scam
  page to come back **Dangerous** before anything is deployed.
- After deployment, a smoke test repeats that check against the live system.
- `scripts/loadtest.py` drives sustained traffic with unique URLs (bypassing the
  cache) and records time-to-verdict percentiles.
