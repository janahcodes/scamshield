# Demo test pages

Static pages used in the live demo and the load test, so the demo never
depends on real scam sites (they go offline within hours) and never imitates
a real company. "ParcelPoint" is a made-up brand.

None of these pages can collect anything: the forms have no destination and
their submit buttons are disabled by script.

| Page | What it imitates | Expected verdict |
|---|---|---|
| `track.html` | A redelivery-fee page asking for a card number | Dangerous |
| `go.html` | A link that bounces through a JavaScript redirect to `track.html` | Dangerous |
| `signin.html` | A sign-in page asking for a password over plain http | Dangerous |
| `recipes.html` | An ordinary page with no forms | Looks safe / suspicious (new demo domain) |
| `chat.html` | A group chat, for the browser extension demo | Scam links stamped Dangerous |
| `inbox.html` | A web mail inbox, for the extension on email | A scam, a disguised link ("Disguised") and a safe email |

Locally they're served by the `demo-sites` container; in AWS by an S3
static-website bucket (infra/live/demo_sites.tf).
