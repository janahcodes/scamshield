# ScamShield

**A cloud service that opens suspicious links so people don't have to.**

Paste a text message or email you're unsure about. ScamShield visits every
link inside a sealed, throwaway browser in the cloud, collects evidence the
scam page can't fake, and returns a plain-language verdict with the reasons
and a screenshot of what the page would have shown.

![CI](https://github.com/janahcodes/scamshield/actions/workflows/pipeline.yml/badge.svg)

> Capstone project, Cloud Computing Concepts (LIU, Fall 2026)

![ScamShield home page](docs/images/home.jpg)

---

## The problem

Text and email scams are the most common way older adults lose money online:
fake parcel fees, unpaid tolls, "your account is locked". The usual advice,
*don't click links*, leaves people with no way to check. Opening the link to
find out is exactly the risk. ScamShield takes that risk on their behalf, in
an isolated environment built to absorb it.

## What it does

- **Opens the link safely.** A disposable headless Chromium, posing as a phone,
  follows every redirect (including JavaScript ones) inside an isolated
  Fargate micro-VM.
- **Collects evidence a scammer can't fake.** Where the link really lands, how
  old the website is (RDAP registration data), whether the page asks for a
  card number or password, whether a brand on the page matches the real
  domain, and whether the site is on a public phishing list.
- **Explains it in plain words.** Fixed rules set the minimum risk level; a
  language model writes the explanation and may raise the level but never
  lower it, so text on a scam page can't talk its way to "safe".
- **Works where scams arrive.** A Chrome extension watches WhatsApp Web,
  Instagram and Gmail, checks each link in the background and stamps it in
  place; clicking a dangerous link opens a warning instead of the page. It also
  catches **disguised links**, where the text shows one site and the link goes
  to another. Each site can be switched off, and only link addresses are sent,
  never messages.
- **Reads screenshots and QR codes.** Upload a screenshot of a text, or a photo
  of a QR sticker on a parking meter or letter. QR codes and text are read in
  memory (Tesseract locally, Amazon Textract in AWS) and the image is discarded.
- **Shows the page without visiting it.** A screenshot from the sandbox comes
  back with the verdict.
- **Shareable reports.** Every verdict has its own page (`/c/<id>`) that can
  be sent to a relative who received the same message.
- **Scam trends.** A weekly bulletin of which brands are being faked, where
  the bad links lead and how many links were checked each day.
- **Live presentation wall.** A QR code to submit from any phone, the live
  queue → browsers → verdict pipeline, and verdicts as they arrive.

## Screens

| Inspection report | Live inspection desk (presentation wall) |
|---|---|
| ![Report for a fake parcel-fee page](docs/images/report.jpg) | ![Live wall with QR code, processing line and verdicts](docs/images/wall.jpg) |

The report shows the stamped verdict, what to do, each piece of evidence, the
route the link took through redirects, and the screenshot taken by the sandbox.
The wall shows the live queue, the sandbox browsers in use and every verdict as
it lands.

### Browser extension

| Links stamped in place in a group chat | Clicking a dangerous link |
|---|---|
| ![Chat with links stamped Looks safe and Dangerous](docs/images/extension-chat.jpg) | ![Warning shown instead of the scam page](docs/images/extension-warning.jpg) |

| A disguised link in an email |
|---|
| ![Warning: the link text shows one site but goes to another](docs/images/extension-disguised.jpg) |

The extension's service worker sends links in batches to `POST /api/links`.
Links already checked in the last day are answered from the cache, and a link
that is being checked right now joins that check, so a scam forwarded to a
hundred people costs one sandbox run. Redirect wrappers such as
`l.instagram.com` are unwrapped first, and well-known sites are skipped.

A link is **disguised** when its text is an address (`www.parcelpoint.com/account`)
but the place it really ends up, after every redirect the sandbox followed, is
a different site. The comparison happens in the browser, so the email's text
never leaves it, and an email's click-tracking redirect back to the same site
is not flagged. The demo chat and inbox above are made-up apps in
`demo-sites/chat.html` and `demo-sites/inbox.html`.

## Architecture

ScamShield runs on **Microsoft Azure** (the deployed system) and on **AWS**
(the original design, still fully supported). The services talk to a small
storage/queue/file interface (`services/shared/scamshield_common/cloud.py`),
so the same code runs on either cloud; `CLOUD=azure` or `CLOUD=aws` picks one.

### On Azure (deployed)

```mermaid
flowchart LR
    U([Phone or browser]) -->|HTTPS| API[API<br/>FastAPI · Container App<br/>scales on requests]
    API -->|check state, 24h cache| TS[(Table Storage)]
    API -->|one message per link| Q1[[Queue: detonate]]
    Q1 -. 3 failures .-> D1[[detonate-poison]]
    Q1 --> SB[Sandbox browsers<br/>Playwright · Container App<br/>no ingress · KEDA 0→10]
    SB -->|screenshot, write-only| BL[(Blob Storage)]
    SB -->|evidence| Q2[[Queue: verdict]]
    Q2 -. 3 failures .-> D2[[verdict-poison]]
    Q2 --> V[Verdict worker<br/>rules · RDAP · phishing feed]
    V --> TS
    J([Container Apps jobs<br/>cron]) -->|every 5 min / hour| JOB[trends summary · feed copy]
    JOB --> TS
    JOB -->|phishing feed| BL
    API & SB & V & JOB -.->|logs, metrics, traces| AI[Application Insights<br/>Log Analytics]
```

| Concern | Azure | AWS |
|---|---|---|
| Asynchronous messaging | Storage Queues; after 3 failed receives a message moves to `<queue>-poison` and raises an alert | SQS with redrive to a DLQ |
| Autoscaling | KEDA on Container Apps: sandbox 0→10 on *links waiting per replica*, verdict on its queue, API on concurrent requests | ECS target tracking on SQS backlog per task, CPU |
| Serverless jobs | Container Apps jobs on cron schedules | Lambda + EventBridge Scheduler |
| Database / files | Table Storage (ETag-checked writes) / Blob Storage | DynamoDB (conditional writes) / S3 |
| Least privilege | One managed identity per app, roles scoped to single queues, the table or a container; the sandbox can only *write* screenshots (custom role) | One IAM role per task |
| Isolation | Network guard in Chromium; no ingress; an identity that can only write screenshots. Optionally its own Container Apps environment (`sandbox_own_environment`; free subscriptions allow only one) | Network guard; NACL and security group on an isolated subnet |
| Observability | OpenTelemetry → Application Insights (end-to-end traces through the queues, custom metrics), Log Analytics, workbook dashboard, alert rules | CloudWatch EMF metrics, X-Ray, dashboard, alarms |
| AI explanation | Off (rules-only wording); `ai_provider = "anthropic"` with an API key turns it on | Amazon Bedrock |

### On AWS

```mermaid
flowchart LR
    U([Phone or browser]) -->|HTTPS| ALB[Application<br/>Load Balancer]
    ALB --> API[API service<br/>FastAPI · Fargate]
    API -->|check state, 24h cache| DDB[(DynamoDB)]
    API -->|one message per link| Q1[[SQS: detonate]]
    Q1 -. 3 failures .-> D1[[DLQ]]
    Q1 --> SB[Sandbox browsers<br/>Playwright · Fargate Spot<br/>isolated subnet]
    SB -->|screenshot| S3[(S3)]
    SB -->|evidence| Q2[[SQS: verdict]]
    Q2 -. 3 failures .-> D2[[DLQ]]
    Q2 --> V[Verdict worker<br/>rules · RDAP · phishing feed · LLM]
    V --> DDB
    V -->|LLM call| BR[Amazon Bedrock]
    EB([EventBridge<br/>Scheduler]) -->|every 5 min / hour| L[Lambda<br/>trends summary · feed copy]
    L --> DDB
    L -->|phishing feed| S3
    API & SB & V & L -.->|logs, metrics, traces| CW[CloudWatch · X-Ray]
```

| Concern | Approach |
|---|---|
| **Asynchronous messaging** | Two SQS queues decouple the web tier from slow, risky page loads. Dead-letter queues after 3 attempts; consumers are idempotent (conditional writes), so at-least-once delivery is safe. |
| **Autoscaling** | Sandbox tasks scale 1→10 on *links waiting per running browser* (SQS backlog ÷ ECS task count, via CloudWatch metric math), or 0→10 with scale to zero switched on. API scales on CPU, verdict workers on queue depth. |
| **Serverless** | Periodic jobs run as one Lambda function on EventBridge schedules: the trends summary every 5 minutes and a single hourly copy of the phishing feed for all verdict workers. No container idles between runs. |
| **Isolation** | Three independent layers around the browser: a per-request network guard in Chromium, a network ACL blocking the VPC's own address range, and a security group allowing only outbound web ports. The sandbox's IAM role can't read the database, any screenshot, or call any other service. |
| **Observability** | Structured JSON logs, CloudWatch metrics via Embedded Metric Format, X-Ray traces that follow one check across all three services through SQS, a dashboard and email alarms. |
| **Cost** | Every check records its own estimated cost; the dashboard shows cost per 1,000 checks. Fargate Spot for browsers, no NAT gateway, a 24-hour result cache, a monthly budget alert, and an optional scale-to-zero mode for the browsers. |
| **Delivery** | Terraform for all infrastructure; one command deploys it (`scripts/azure/deploy.sh`) and one removes it (`scripts/azure/teardown.sh`). GitHub Actions runs the tests and an end-to-end run of the full stack in Docker on every push. |

More detail, including design trade-offs, failure handling and the cost model:
[docs/architecture.md](docs/architecture.md).

## Results

### On the Azure deployment

Raw output in [`evidence/`](evidence/).

- **Autoscaling**: 200 links at 5 per second. The sandbox went from 1 to
  **10 browsers in about 30 s**, the backlog (peak 183 waiting) cleared in about
  80 s, all 200 finished in 104 s and all were correctly **Dangerous**. Five
  minutes after the queue emptied it **scaled back to zero**.
- **Where the time goes**: opening a page took 2.7 s on average and the verdict
  0.04 s; at the median of 56 s to verdict, almost all of it was waiting in the
  queue for one of the 10 browsers. From zero replicas, the first browser takes
  about a minute to start (cold start).
- **Reliability**: 230 checks over two load tests, 0 submit errors, 0 lost,
  0 dead-lettered.
- **Cost**: measured by the system itself at **$0.000088 per check**, about
  **$0.09 per 1,000 checks** without AI wording. Only the API stays on; the
  browsers and the verdict worker scale to zero, so the monthly bill is about
  $20 (estimate: API memory and CPU at the idle rate, registry, logs).
- **Isolation**: the self-test run inside the deployed sandbox passed every
  check. It could not read the database, list storage or read other
  screenshots, could not reach private or metadata addresses, and could still
  open normal web pages.

### In the local environment

From the local end-to-end environment (all services in Docker, AWS emulated):

- All test pages classified correctly: a fake parcel-fee page behind a JavaScript
  redirect, a fake sign-in page over plain HTTP, and a link to the cloud
  metadata address were all **Dangerous**; an ordinary page **Looks safe**.
- A single sandbox browser takes about 3 seconds per link. A burst of 20 links
  produced a median time-to-verdict of 31 s, because links had to queue for one
  browser. This is the bottleneck the backlog-based autoscaling is designed to remove.
- A bug surfaced in testing: the SDK read timeout (10 s) was shorter than SQS
  long polling (20 s), so some messages were received but lost to the client.
  SQS redelivered them after the visibility timeout, and the fix (a 30 s read
  timeout for SQS) is in the shared client config.
- A second bug surfaced in the extension test: when a page redirected while the
  sandbox was reading it, the read failed silently and a card-stealing page
  came back "Looks safe". The sandbox now waits for the new page and reads it
  again, and the test passes repeatedly.
- The extension, loaded into Chromium against the full stack, stamped three
  new chat links from live sandbox runs within 5–7 s, blocked the click on the
  scam link, flagged the disguised link in the demo inbox, and stayed off when
  its Gmail switch was off.
- 64 automated tests: link extraction, the network guard, scoring rules,
  idempotent processing, "the AI cannot lower a verdict", the API, the shared
  rate limit, batch link deduplication, QR and text reading from images, the
  scheduled jobs, and scale-to-zero start-up. CI also runs the whole stack in
  Docker and the extension end to end.

## Tech stack

**Azure:** Container Apps (KEDA autoscaling, jobs) · Storage Queues · Table Storage · Blob Storage (incl. static website) ·
Container Registry · Managed identities · Application Insights / OpenTelemetry · Log Analytics · Azure Monitor alerts · Azurite

**AWS / common:** Python 3.12 · FastAPI · Playwright/Chromium · Chrome extension (Manifest V3) · Tesseract / Amazon Textract · zxing-cpp · AWS ECS Fargate (incl. Spot) ·
SQS · DynamoDB · S3 · Application Load Balancer · AWS Lambda · EventBridge Scheduler · Amazon Bedrock · CloudWatch ·
X-Ray · Terraform · GitHub Actions · Docker Compose · moto

## Repository layout

```
services/
  api/        web pages and REST API
  sandbox/    isolated browser worker, network guard, isolation self-test
  verdict/    enrichment, scoring rules, language-model explanation
  scheduler/  scheduled jobs: trends summary and phishing-feed copy
  shared/     cloud interface (AWS/Azure), logging, metrics, tracing, URL and trends helpers
extension/    Chrome extension: content script, service worker, popup
infra/        Terraform: azure/ (the deployed system), bootstrap/ + live/ (AWS)
demo-sites/   fictional "ParcelPoint" scam pages used for demos and load tests
scripts/      azure/ (deploy, teardown, isolation test, load test), accuracy evaluation, extension packaging, load test, smoke test, isolation test, extension test, image build
docs/         concept and architecture
```

## Running locally

Requires Docker. Cloud services are emulated (moto for AWS, Azurite for Azure),
so no cloud account is needed.

```bash
docker compose up -d --build                              # AWS code path
docker compose -f docker-compose.azure.yml up -d --build  # Azure code path
```

Then open http://localhost:8090 (check page), http://localhost:8090/insights
(trends) or http://localhost:8090/wall (live wall).

To try the extension, load the `extension/` folder in Chrome
(chrome://extensions, Developer mode, Load unpacked) and open
http://localhost:8081/chat.html or http://localhost:8081/inbox.html.
The demo pages use a fictional brand, so nothing imitates a real company.

For a deployed system, `scripts/package-extension.sh` builds a copy of the
extension that talks to the deployed server (from `terraform output app_url`)
in `dist/scamshield-extension/`.

## Deploying to Azure

Requires the Azure CLI (`az login`), Terraform and Docker. Works with an
Azure for Students subscription.

```bash
scripts/azure/deploy.sh you@example.com   # registry, images, everything else, smoke test
scripts/azure/isolation-test.sh           # evidence: what the sandbox cannot do
scripts/azure/loadtest.sh 200 5           # evidence: autoscaling under load
scripts/azure/teardown.sh                 # delete everything afterwards
```

## Deploying to AWS

Requires the AWS CLI signed in to an account (`aws login`), Terraform and Docker.

```bash
scripts/deploy.sh you@example.com   # bootstrap, build and push images, apply, smoke test
scripts/teardown.sh                 # delete everything afterwards
```
