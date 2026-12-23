# Public Deployment Checklist (SaaS-only — NOT done for this local tool)

Viral Clip Studio is a **single-user, single-machine tool**. It binds to
`127.0.0.1`, authenticates one local admin, and uploads to a personal YouTube
channel. The items below are what would be required to turn it into a
multi-tenant public SaaS. **None of them are implemented here, on purpose.**
Each is listed so a future public build knows exactly what's missing.

## Not done (and why it's fine locally)

| # | Item | What a public build would need |
|---|------|--------------------------------|
| 1 | **Custom domain + HTTPS + CDN** | Serve the Next.js + API behind a load balancer / reverse proxy with a TLS-terminating CDN (CloudFront/Cloudflare/Fastly) on a verified domain. Locally we serve on `127.0.0.1:8000`/`3000` over plain HTTP — no TLS, no domain. |
| 2 | **Redis (shared state / queue / cache / rate-limit store)** | Move the pending-queue, render cache, `slowapi` rate-limit counters, and session store from local disk + in-process memory into a shared Redis so multiple instances/writers agree. Local uses `backend/data/queue/` on disk and per-process state. |
| 3 | **OpenTelemetry / structured observability** | Emit traces, metrics and structured logs (OTLP exporter) into a collector + dashboard/alerting. Local has plain `logging` and console progress prints only. |
| 4 | **Public legal + cookie consent** | A real privacy policy, terms of service, and a cookie-consent banner / CMP. The local panel has none (single user owns the data). |
| 5 | **Processor (sub-processor) list** | A published sub-processor disclosure (YouTube Data API, Cloud LLM, whisper, etc.) with flow-down DPA terms. Not needed for a single-user personal tool. |
| 6 | **DMCA / takedown workflow** | A rights-holder notice endpoint, escalation path, and takedown queue. Not needed when only the owner's own channel is used. |
| 7 | **Refund policy + billing** | Payments, proration, and a written refund policy. There is no billing at all locally. |
| 8 | **Marketing-email unsubscribe** | A `List-Unsubscribe` mechanism / compliant email preferences for transactional or marketing mail. No email is sent in the local tool. |

### What to do if you actually go public
Sequence: (1) domain/HTTPS/CDN → (2) Redis for shared state → (3) observability →
(4–8) the legal/ops surface (legal pages, processors, DMCA, refunds, email) —
most of which are a lawyer/marketing job, not a code job. Revisit this file and
mark items done as they land.
