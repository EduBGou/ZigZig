# ZigZig — Product Context

**Purpose:** High-level product and domain context for developers and LLMs working on the ZigZig repository.

## 1. Product Overview

ZigZig is a request-driven marketplace connecting **Clients** who need services with **Providers** who can perform them.

Clients publish a **PublicService** describing a service they need. Providers discover relevant PublicServices based on their specialties and service areas, negotiate a **Bid**, and may alternatively propose a private **Visit** to inspect the job before confirming the service value.

The platform focuses on domestic and home services, such as cleaning, repairs, gardening and installations.

ZigZig acts as an intermediary between Clients and Providers for discovery, negotiation, Visits, scheduling, held payments, confirmation and post-service assurance.

## 2. Core Concepts

- **User:** An authenticated account with a unique public username. Email is used for authentication.
- **Client:** A User who publishes PublicServices and hires Providers.
- **Provider:** An individual professional or company offering services through ZigZig.
- **Provider Admin:** A User authorized to manage a Provider account and act on its behalf.
- **Service:** A platform-defined category used to classify requests.
- **Specialty:** A Service that a Provider declares it can perform.
- **Service Area:** A city and state where a Provider accepts jobs.
- **ServiceRequest:** The underlying general request model. `PublicService` and `Visit` are proxy models distinguished by `kind`.
- **PublicService:** The Client's published request (`kind=public_service`). It appears in the marketplace, search and matching.
- **Visit:** A private proposal originated by one Provider from a PublicService (`kind=visit`). It belongs to the PublicService's Client and that Provider, has `origin_request` and `provider`, and never appears in the marketplace, search or matching. A Visit cannot originate another Visit.
- **Match:** A relationship between a PublicService and a Provider whose profile meets the matching criteria.
- **Bid:** A proposal in a negotiation thread. Bids are versioned and immutable once superseded.
- **Request Version:** A counter incremented whenever a published PublicService is edited. Each Bid records the request version it was written against.
- **Bid Review:** The Provider's confirmation of an active Bid after the PublicService changes.
- **Booking:** The agreement created atomically when a Bid is accepted. It has kind `visit` or `execution` and moves through payment, scheduling, confirmation and completion/refund/cancellation.
- **ScheduleProposal:** A proposed start date/time for a Booking, sent by either party and effective only when the opposite party accepts it.
- **Payment:** The Client's payment for a Booking, held by ZigZig and later released, refunded or partially refunded.
- **Warranty Claim:** A post-service claim concerning warranty terms recorded on the Booking.

## 3. Core Workflow

### 3.1 PublicService, negotiation and service execution

1. The Client publishes a PublicService specifying the service, description, location, optional budget range and expiry. No time windows or proposed execution dates are stored on the request or its Bids.
2. ZigZig may match Providers whose specialties and service areas fit the PublicService. Providers can also browse open PublicServices in the marketplace.
3. Providers submit service Bids containing price, conditions, warranty terms and estimated duration.
4. Either side may negotiate a Bid: accept, reject, or counterpropose with price, conditions, warranty and estimated duration. Each counterproposal creates a new immutable Bid version with its author and side (`client` or `provider`). The previous version is superseded, and only the opposite party may respond to the latest active version.
5. When the Client accepts a service Bid (or the Provider accepts a Client counterproposal), the transition is atomic: the Bid becomes `accepted`, the PublicService becomes `awarded`, remaining active service Bids are rejected, a Booking (`execution`) and a pending Payment are created, and unfinished Visits from other Providers are cancelled as described below.
6. The Client pays for the Booking. ZigZig holds the funds and the Booking moves to `awaiting_schedule`.
7. The parties agree on a start date/time through ScheduleProposals. A proposal contains only the start; the Booking end is derived from the accepted Bid's `estimated_duration`. The schedule changes only when the opposite party accepts. Before acceptance of a new proposal, the previous agreed schedule remains valid.
8. Visit confirmation windows open at the agreed start and last 48 hours by default. Service confirmation windows open at `agreed start + estimated_duration` and last 48 hours by default. Both durations are configurable.
9. Inside the confirmation window the Client confirms attendance/performance: the Payment is released to the Provider and the Booking completes, starting any warranty period. If the Client reports denial/non-attendance inside the window, the Booking is refunded. If the window times out, the Booking is refunded automatically.
10. The Client may review the Provider only after a `completed` or `refunded` Booking. Reviews are not allowed after a `cancelled` or `expired` request.
11. Accepted warranty terms remain attached to the Booking; warranty claims are available for completed execution Bookings.

### 3.2 Visits

- From a PublicService, a Provider may propose a **Visit**. This atomically creates the private Visit (on behalf of the PublicService's Client) and a visit Bid carrying the informed value. The Provider may optionally include an informational estimated service value and note.
- A Provider that has an active service Bid on the PublicService must withdraw it before proposing a Visit. While a Provider has a pending Visit (`open` or `awarded`) for a PublicService, that Provider cannot submit a service Bid for the same PublicService.
- Accepting a Visit Bid awards the Visit, creates a Visit Booking and pending Payment, unlocks the exact address for that Provider, and does **not** change the PublicService status or reject other service Bids on the PublicService.
- Visits never enter marketplace listings, search or matching.
- Visit and service are charged separately. Each accepted Bid has its own Booking and Payment; there is no Visit fee deduction from the service price. The Client's total cost is the sum of the separate charges.

### 3.3 Request changes and Bid review

- The Client can edit or cancel an open, unexpired PublicService while no Bid has been accepted.
- Editing increments the PublicService `version` and marks active Bids as requiring Provider review; Bid contents are never rewritten.
- A Bid requiring review, or whose `request_version` is stale, cannot be accepted. The Client may still reject it.
- The Provider may confirm/review the existing Bid against the current request version, counterpropose a new version, or withdraw.
- Expiring or cancelling a PublicService also cancels its unfinished Visits.

## 4. Cancellation, Refunds and Payment Rules

- A Booking is created with status `awaiting_payment` and a `pending` Payment.
- If the Booking is not paid within the configured payment timeout (24 hours by default), it is cancelled by the system, its Payment becomes `cancelled`, and the PublicService returns to `open` if not expired (otherwise `expired`).
- After payment, the Payment is `held`. The Client pays before execution; the Provider is not paid immediately.
- Either party may cancel before the current agreed start and before the confirmation window opens:
  - Client cancellation at least the configured late-cancellation window (24 hours by default) before the agreed start: 100% refund.
  - Client cancellation inside that late window: 90% refund to the Client and 10% retained for the Provider by default. The late window and retention percentage are configurable.
  - Cancellation with no agreed schedule: 100% refund.
  - Provider cancellation: 100% refund.
- Client cancellation sets the Booking to `cancelled` (by `client`); Provider cancellation sets it cancelled by `provider`. Provider cancellation (or a non-attendance refund) returns the PublicService to `open` when not expired, or `expired` when its expiry has passed. Already-rejected Bids remain rejected.
- Cancellation is not allowed after execution starts or after the confirmation window opens. Bookings in `completed`, `refunded` or `cancelled` are terminal and cannot be cancelled.
- Accepting a service Bid, or cancelling/expiring a PublicService, cancels other Providers' unfinished Visits:
  - An unpaid Visit Booking is cancelled with its Payment cancelled.
  - An already-paid Visit is refunded using the same late-cancellation rule (default 10% retention goes to that Visit's Provider when the agreed start is within 24 hours; otherwise full refund).
  - Exception: if the Visit's confirmation window has already opened, normal confirmation/refund flow is preserved.
- The Provider loses access to the exact address when the Booking is cancelled or refunded.

## 5. Confirmation, Denial, Timeout and Reviews

- **Visit Booking:** confirmation window opens at the agreed start and lasts 48 hours by default.
- **Service Booking (`execution`):** confirmation window opens at `agreed start + estimated_duration` and lasts 48 hours by default.
- The windows are configurable through `VISIT_CONFIRMATION_WINDOW_HOURS`, `SERVICE_CONFIRMATION_WINDOW_HOURS` and the fallback `CONFIRMATION_WINDOW_HOURS`.
- Only the Client may confirm completion or report denial/non-attendance, and only while the window is open.
- Confirming releases the held Payment to the Provider and completes the Booking (and Visit, when applicable), setting the warranty start when warranty days were agreed.
- Reporting denial/non-attendance refunds the Client in full and marks the Booking `refunded`; Visits are cancelled and PublicServices reopen when not expired.
- If the Client neither confirms nor denies before the window closes, the Booking is refunded on timeout and follows the same reopening/cancellation rules.
- Reviews require a completed or refunded Booking. Reviews are forbidden for cancelled or expired requests and Visits.
- Warranty claims are available only on completed execution Bookings with active warranty terms.

## 6. Matching and Notifications

Matching applies only to PublicServices (`kind=public_service`). Visits never match.

Matching is based on:

- Service specialties.
- Provider service areas (city and state).
- Optional minimum-budget filters.
- Optional keywords in the request title or description.

Matching must be idempotent: each PublicService and Provider pair has at most one Match.

Providers can receive instant notifications, daily digests or weekly digests. Disabling notifications does not disable matching or remove open PublicServices from discovery. In-app notifications are created transactionally and external push deliveries are queued; HTTP requests never call FCM directly.

## 7. Scheduling Rules

- Scheduling is available only after payment (`awaiting_schedule` or `scheduled`).
- A ScheduleProposal carries only `proposed_start`; its `proposed_end` derives from the accepted Bid's `estimated_duration`.
- Either side may propose. Only the opposite party may accept or reject.
- A new proposal never changes the current Booking schedule until accepted. The previous valid schedule stays in effect until then.
- Proposals require a future start, and when a schedule already exists, a start earlier than the current agreed start.
- New proposals supersede older pending proposals. Pending proposals expire when their proposed time arrives.
- Schedule proposals and changes are not allowed once the current agreed start has passed.
- The current agreed schedule is used for cancellation eligibility, confirmation windows and timeout calculations.

## 8. Domain Rules and Invariants

1. **Proxies over one request model:** `PublicService` and `Visit` are proxies of `ServiceRequest` distinguished by `kind`; Visit has `origin_request` and `provider`.
2. **No time windows:** Requests, time-window models and Bids carry no availability/time-window fields. Time exists only in scheduling after Bid acceptance; Booking start/end stay null until both parties agree.
3. **Visit privacy:** Visits never appear in marketplace, search or matching, and only the Visit Client, its Provider and authorized admins can access them.
4. **No Visit nesting:** A Visit cannot originate another Visit.
5. **Visit/Bid atomicity:** Proposing a Visit atomically creates the Visit and its visit Bid with the informed value.
6. **Provider choice exclusivity:** A Provider cannot hold an active service Bid and propose a Visit on the same PublicService, nor submit a service Bid while its Visit is pending.
7. **Bid immutability and versioning:** Every counterproposal or revision creates a new immutable Bid version with `author` and `side`; only the latest version is active and only the opposite party may accept, reject or counter it (except Provider revision prompted by request edits).
8. **Atomic acceptance:** Accepting a Bid creates the Booking and pending Payment atomically, awards the request or Visit, and unlocks the exact address.
9. **Visit acceptance independence:** Accepting a Visit does not change the source PublicService status or reject its other Bids.
10. **Separate charges:** Visit and service have separate Bookings and Payments; no Visit fee is deducted from the service price.
11. **One active Bid per provider per request:** Submitted and review-required Bids are active; a new version supersedes the previous one.
12. **Request ownership/versioning:** Only the owning Client edits/cancels a PublicService or accepts/rejects Bids on it; edits require Provider review before acceptance of existing Bids.
13. **Address privacy:** Exact address is hidden until acceptance, then visible only to the awarded Provider; access is revoked on cancellation/refund.
14. **Scheduling is bilateral:** Schedule changes take effect only on opposite-party acceptance; only the current agreed schedule governs cancellation/confirmation.
15. **Payment protection:** Provider payouts are released only by Client confirmation in the confirmation window; denials and timeouts refund the Client.
16. **Unpaid timeout:** Unpaid Bookings expire after the configured timeout and reopen the PublicService.
17. **Visit cascade rules:** Accepting a service Bid or cancelling/expiring a PublicService cancels other unfinished Visits with the applicable refund/retention rule, except when a Visit's confirmation window is already open.
18. **Terminal states and reviews:** `completed`, `refunded` and `cancelled` Bookings are terminal. Reviews only after `completed`/`refunded`, never after `cancelled`/`expired`.
19. **Explicit transitions with locks:** State changes use atomic transactions and row locks; invalid transitions return HTTP 409.
20. **Time handling:** Timestamps are stored in UTC. Timed deadlines are evaluated lazily on access and by the periodic deadline command.

## 9. Removed Concepts

The realigned flow intentionally removed:

- Request time windows (`RequestTimeWindow`, `flexible_schedule` and all time-window aliases/fields).
- The Budget pricing model and `Bid.pricing_model`.
- `visit_fee` and `deductible_visit_fee`.
- Quote and QuoteItem models and quote endpoints.
- Proposed start/end dates on Bids.

## 10. Architectural Boundaries

ZigZig manages the marketplace relationship, not the Provider's internal operations.

The platform is responsible for:

- User accounts and authorization.
- Provider profiles, specialties, service areas and matching.
- PublicServices and private Visits.
- Versioned two-sided Bid negotiation and review.
- Bookings, held payments, scheduling, confirmation, cancellation and refunds.
- Notifications, reviews and warranty claims.

The platform does not manage:

- Professional employment relationships, teams or executor units.
- Working schedules, availability calendars or capacity planning.

## 11. Open Product Decisions / Out of Scope

- Payment processor integration beyond the simulated gateway.
- Platform commission and payout scheduling details.
- Dispute resolution and undecided refund policies beyond the explicit rules above (disputes are out of scope).
- Warranty remedies after payout.
- Geographic matching via radius versus service areas.
- Whether Providers can save requests or buy bid credits.
