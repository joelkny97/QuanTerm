# n8n workflow templates for AutoQuant

n8n is AutoQuant's optional **control plane**. It decides *when* runs happen and *who hears
about them*. It never does research computation: every run goes through the QuanTerm API, with
the same validation, daily quota, cancel keys and gates as a hand-submitted run. Everything
here can also be done without n8n, using sweeps (`/v1/autoquant/sweeps`, run by Celery beat)
and the webhook.

| File | Trigger | What it does |
|---|---|---|
| `nightly-sweep.json` | Schedule, Mon–Fri 22:30 UTC | `POST /v1/autoquant/runs` with a fixed request (shadow mode) |
| `run-finished-review.json` | Webhook from AutoQuant | Verifies the HMAC signature. Posts passing candidates to a review channel, and rejections and errors to an alerts channel |
| `approval-form.json` | n8n form submitted by a person | `POST /v1/autoquant/candidates/<id>/promote` with `confirm: true` only when the reviewer ticks the approval box. QuanTerm still enforces one step at a time, the justification rule and the deployment's mode cap |

## Setup

1. Import each JSON file (n8n → *Workflows* → *Import from file*).
2. Set `QUANTERM_API_URL` in n8n's environment (for example `http://api:5001` on the compose network).
3. Create a **Header Auth** credential named *QuanTerm session*: header `Authorization`, value `Bearer <token>`.
   - Get the token by signing in as a dedicated QuanTerm user.
   - Runs, quotas, candidates and approvals all belong to that user.
   - QuanTerm has no separate automation credential.
4. For the review workflow, set the webhook URL and secret on the **QuanTerm** side:
   - `QUANTERM_AUTOQUANT_WEBHOOK_URL` = the n8n webhook's production URL
   - `QUANTERM_AUTOQUANT_WEBHOOK_SECRET` = the same value as n8n's `QUANTERM_AUTOQUANT_WEBHOOK_SECRET`
5. Replace the `REPLACE_ME` credential ids (Slack, Header Auth) with your own.

## Caveats: check these on import

- **Node versions.** The templates use n8n 1.x node types: Schedule Trigger 1.2, HTTP Request 4.2, Webhook 2, Crypto 1, IF 2, Slack 2.2, Form Trigger 2.2. Parameter names change between node versions. If n8n flags a node on import, re-select its options in the editor. The files were checked for valid JSON and consistent connections, but not executed inside n8n.
- **Signature check.** AutoQuant signs the raw request body (compact JSON). The template re-serializes the parsed body, which matches for typical payloads, but numbers like `1.0` (Python) and `1` (JavaScript) can differ. For strict verification, enable the Webhook node's *Raw Body* option and compute the HMAC over the raw binary instead.
- **Approval stays human.** The form exists so a person can approve from chat or email. Don't replace it with an automatic HTTP call: QuanTerm would accept a `confirm: true` from any caller holding the session token, so keeping a human here is a policy you enforce in n8n.
