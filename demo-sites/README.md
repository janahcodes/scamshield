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

Locally they're served by the `demo-sites` container; in AWS by an S3
static-website bucket (infra/live/demo_sites.tf).
