# ScamShield: concept

## The problem

Scam texts and emails ("your package is on hold", "unpaid toll", "your account
is locked") are the most common way older adults lose money online. The usual
advice is "don't click links", but that gives people no way to check a message
they're unsure about. Opening the link to look is exactly the risk.

## The idea

A website where you paste the suspicious message. ScamShield opens every link
for you in a disposable browser running in the cloud, collects evidence the
scam page can't fake, and answers in plain words:

- **Dangerous**, **Suspicious**, **Looks safe** or **Couldn't check**
- the reasons ("it says it's USPS but the website is usps-help.top, created 3 days ago")
- what to do next
- a screenshot of the page, so you can see it without visiting it

## Evidence it uses

| Evidence | Why scammers can't fake it |
|---|---|
| Where the link really ends up after redirects | Visible only by following it |
| How old the website is (public registration records) | Scam sites are days or weeks old |
| Whether the page asks for a card number or password | Read from the live page |
| Brand named on the page vs. the real website address | A fake USPS page can't be on usps.com |
| Public lists of known scam sites | Maintained by others |

Fixed rules score this evidence. An AI model then writes the explanation in
plain language, and may raise the risk level but never lower it.

## Why it's a cloud-native problem

- **Bursty, slow work**: opening a page takes 3–15 seconds. A queue absorbs
  bursts and lets the browser fleet scale on its own.
- **Isolation**: we are deliberately running hostile web pages, so the browsers
  run in their own micro-VMs, in a locked-down network, with almost no permissions.
- **Observability and cost**: every check is traced across services and its
  cost is measured, so the system reports its own cost per 1,000 checks.

## Course requirements

| Requirement | How |
|---|---|
| Asynchronous messaging | SQS queues between the API, the browsers and the verdict worker, with dead-letter queues |
| Autoscaling | Browser tasks scale on queue backlog per task; API on CPU |
| Full instrumentation | Structured logs, CloudWatch metrics and dashboard, X-Ray traces, alarms |
| Cost and reliability report | Measured cost per check, fixed vs. variable cost, failure-mode testing |

## Later

A browser extension that runs in the background on WhatsApp Web, Instagram
and webmail, and checks links in your messages automatically, with no copy and paste.
