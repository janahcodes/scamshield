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

- **Browser extension** (`extension/`). A content script finds links in
  WhatsApp Web, Instagram and Gmail with a `MutationObserver`, unwraps
  social-media redirect wrappers and skips well-known sites. It flags
  *disguised* links by comparing the address shown in a link's text with the
  domain the sandbox finally reached (returned as `final_domain`), in the
  browser, so the text is never sent. Each site has its own switch in the popup. The service worker sends up to 20 links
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
  (`GET /api/insights`). A Lambda function on an EventBridge schedule
  aggregates the last week from the `recent` index every 5 minutes and writes
  one `summary#insights` item, so a page view is one key lookup. If no summary
  is fresher than 15 minutes (local development), the API computes it itself.

## Scheduled jobs (serverless)

One Lambda function (`services/scheduler/`), invoked by two EventBridge
Scheduler schedules that pass the job name:

| Schedule | Job | Why it's a function |
|---|---|---|
| every 5 min | trends summary → DynamoDB item | Runs ~1 s, ~8,600 times a month; nothing to keep running between runs. |
| every hour | download the OpenPhish feed once → `s3://…/feeds/openphish.txt` | One download instead of one per verdict task; the workers read the S3 copy. An empty download keeps the previous copy. |

Its role can only query the `recent` index, write the one summary item
(an IAM `dynamodb:LeadingKeys` condition), and write under `feeds/`. It runs
outside the VPC because it only calls AWS APIs and the public feed. An alarm
fires if it keeps failing for 15 minutes.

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
| Lambda for periodic jobs | A cron container on ECS | A container would run all month for a few seconds of work. The function costs nothing between runs. |
| Rate limit counters in DynamoDB | In-memory per task; AWS WAF | Shared by all API tasks and survives deploys; one atomic `ADD` per request (~$1.25 per million). WAF would add ~$6/month before traffic, worth it at public scale. |
| Sandbox minimum of 1 task (0 optional) | Always scale to zero | Zero saves ~$36/month but the first link after 15 idle minutes waits about a minute for a cold start. See the cost section. |

## Reliability

- **At-least-once delivery.** A message is deleted only after its output is on
  the next queue or in the table. The final write is conditional on the check
  not being finished, so a duplicate delivery changes nothing.
- **Retries and dead-letter queues.** After three failed receives a message
  moves to a DLQ and an alarm fires.
- **Visibility timeouts** (90 s for browsing, 120 s for verdicts) exceed the
  slowest normal job.
- **Transient errors don't kill workers.** A failed queue receive (network
  blip, throttling) is logged and retried after a pause instead of crashing
  the worker.
- **Pages that redirect mid-read.** If a page navigates while the sandbox
  reads its forms, the sandbox waits for the new page and reads again, so a
  late JavaScript redirect can't hide a card form.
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
| Alarms | Dead-letter queue not empty, oldest waiting link over 2 minutes, API 5xx errors, model errors, median time to verdict over 60 s, scheduled function failing. |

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
| API (2 × 0.5 vCPU / 1 GB, for image decoding) | 36 |
| Sandbox baseline (1 × 1 vCPU / 2 GB, on-demand) | 36 |
| Verdict worker | 9 |
| Public IPv4 addresses | 22 |
| Logs, metrics, dashboard, alarms, secret | ~5 |
| Scheduled function (~9,400 runs × 1 s × 256 MB) | < 0.10 |
| **Total** | **~$125 (about $4 a day)** |

### Scale to zero

Setting `sandbox_min_tasks = 0` removes the always-on browser:

| | Always warm (default) | Scale to zero |
|---|---|---|
| Idle cost | ~$125/month | ~$89/month (−29%) |
| First link after 15 idle minutes | starts within ~1 s | waits for a cold start: about a minute while Fargate pulls the browser image and starts it |
| Links while busy | unchanged | unchanged |

Target tracking multiplies the current task count, so on its own it can never
leave zero. The API therefore starts the first task itself
(`ecs:UpdateService` to 1) when it queues a link and sees none running, and a
CloudWatch alarm ("links waiting, no task running") does the same as a backup.
Target tracking scales back in to zero after about 15 minutes with nothing
waiting.

The trade-off depends on traffic shape. For a demo or a quiet service, most
hours are idle and zero wins. A public service that gets a link every few
minutes never reaches zero and keeps the faster default. A middle ground is a
scheduled action: one warm browser during the day, zero overnight.

Other options at larger scale: IPv6-only tasks to remove IPv4 charges (the
largest line after compute), and a smaller model for clear-cut cases, since
the model call dominates the per-check cost.

## Running on Azure

The deployed system runs on Azure (`infra/azure`). The services use a small
interface (`scamshield_common/cloud.py`) with an AWS and an Azure backend, so
the application code is the same on both clouds. Everything above about the
pipeline, rules, guard and observability applies; the cloud pieces map like this:

| Piece | Azure | Notes |
|---|---|---|
| Web tier | Container App `scamshield-api`, public HTTPS ingress, 1–5 replicas on concurrent requests | TLS is provided by Container Apps, so there is no load balancer to pay for |
| Queues | Storage Queues `detonate`, `verdict` | No long polling: an idle worker asks once a second (~$0.03/month per worker) |
| Dead letters | `detonate-poison`, `verdict-poison` | The receive helper moves a message after 3 failed deliveries (Azure's convention for Storage Queues) and records a `DeadLettered` metric, which an alert rule watches |
| Database | Table Storage `checks` | Conditional writes use ETags: read, check `status != done`, write only if unchanged, retry otherwise. The rate-limit counter uses the same pattern |
| Files | Blob Storage `screenshots` (deleted after 7 days by a lifecycle rule), `feeds` | |
| Browsers | Container App `scamshield-sandbox`, no ingress, 0–10 replicas | KEDA's `azure-queue` scaler targets 3 waiting links per replica, the same "backlog per task" policy as on AWS, and scales from zero by itself |
| Verdict worker | Container App, 1–5 replicas on the verdict queue | |
| Scheduled jobs | Container Apps jobs (cron): trends summary every 5 min (also deletes checks older than 7 days, since Table Storage has no TTL), phishing feed hourly | |
| Identity | One user-assigned managed identity per app; roles scoped to single queues, the table or one container | The sandbox gets a custom write-only blob role: it can upload a screenshot but not read or list any |
| Telemetry | OpenTelemetry → Application Insights; stdout → Log Analytics | The W3C `traceparent` travels inside each queue message, so one check is one end-to-end transaction across api, sandbox and verdict |
| Dashboard / alerts | Azure Monitor workbook; scheduled-query alert rules to an email action group; a resource-group budget | |

**Isolation on Azure.** The AWS design adds a network ACL and a security
group around the sandbox subnet. On Container Apps the equivalent boundary is
the environment. `sandbox_own_environment = true` puts the sandbox alone in
its own environment (and resource group), with no internal network shared
with the API or the verdict worker. The deployed free-trial subscription
allows only one Container Apps environment, so there the sandbox shares it;
it has no ingress, the verdict worker has no ingress either (nothing to reach
on the internal network), and the API is public anyway. The in-browser network guard still refuses private, loopback and
metadata addresses, including the Container Apps identity endpoint on
localhost. The self-test job (`scripts/azure/isolation-test.sh`) runs with
the sandbox's identity and checks that reading the table, listing containers
and reading screenshots are all denied.

**AI.** Student credits don't cover Marketplace models, so the Azure
deployment uses the rules' own wording (`ai_provider = "none"`). Setting
`ai_provider = "anthropic"` with an API key turns the explanation step on;
the rules still set the minimum level.

**Cost (estimate, Container Apps consumption pricing).** Idle, the system is
one API replica and one verdict worker; the browsers are at zero. The
monthly free grant (180,000 vCPU-seconds, 360,000 GiB-seconds) covers part of
that. Roughly $1–2 a day in total, mostly the API replica and the container
registry (~$5/month); storage, queues and telemetry are cents at demo volume.
The $100 student credit covers the course demo with room to spare.

## Testing

- Unit and integration tests run against emulated AWS (moto).
- CI starts the full stack with Docker Compose and requires a fictional scam
  page to come back **Dangerous** before anything is deployed.
- After deployment, a smoke test repeats that check against the live system.
- `scripts/loadtest.py` drives sustained traffic with unique URLs (bypassing the
  cache) and records time-to-verdict percentiles.
- `scripts/evaluate.py` measures accuracy against labelled links: recent
  OpenPhish links and a built-in list of legitimate sites that includes real
  sign-in pages. It reports precision, recall, the false-positive rate and the
  misses, leaves out links whose pages no longer load, and separately reports
  recall without the phishing feed (links the feed already knew are partly
  caught by the feed itself).
