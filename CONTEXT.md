# ZigZig — Product Context

**Purpose:** Product and business context for new team members and for LLMs working on this repository. It intentionally avoids environment details (library versions, operating system, ports, deployment). For configuration, architecture and deployment, see `README.md` and `DOCUMENTATION.md`.

> **Version 2 — payments and service assurance.** ZigZig started as a catalog where providers advertised services and clients booked them. It is now a **request-driven marketplace**: the Client publishes a service request (for example, 'mow my lawn') and Providers browse open requests and send bids.
**AI-assisted documentation:** partially generated with AI.
> 

## What changed from v1

- The center of the marketplace is the **Service Request** published by the Client, not a catalog offering from the provider.
- Providers declare **specialties** and **service areas**. ZigZig alerts them when a new request matches their profile, much like job alerts on a professional network, and they send a **Bid** for the requests they want.
- The Client compares bids and accepts one. Accepting a bid creates the booking, which records the agreement.
- ZigZig does **not** manage professionals, teams, executor units or availability calendars. The provider is responsible for its own staff and capacity, and professionals can take work outside the app, so a calendar inside ZigZig would not be reliable.
- Bids use only **Fixed price** or **Budget** pricing; hourly pricing is not supported.
- The Client pays through ZigZig before the agreed service begins. ZigZig keeps the payment in its payment flow (through its payment provider) and pays the Provider after the service is completed, creating a platform-mediated quality-assurance step.
- Warranty terms and any warranty claims are registered and tracked in ZigZig.
- Provider catalog and pricing configuration tables are removed.

## Current implementation status

> **Snapshot:** high-level status only. Endpoint-level detail lives in `DOCUMENTATION.md`.
> 
- **Authentication — implemented.** Registration (email, unique public username and password), login, token refresh, logout (refresh-token blacklist) and a JWT-protected 'current user' endpoint work.
- **Domain model — implemented.** The v2 schema in section 9 is in `api/models.py`; the initial migration was regenerated for it and the development database rebuilt. No business data exists yet.
- **Everything else — pending.** Provider profiles and alerts, service requests, matching, bids, bookings, quotes, messages, reviews, notifications, admin registration, media handling, CORS and production host configuration are not implemented. The v2 routes exist and return `501` until built. Authentication has automated tests.

In short: the rules below describe intended behavior. Authentication is the only working vertical slice.

---

## 1. Product overview

ZigZig is a service marketplace that connects **Clients** who need a job done with **Providers** who can do it.

The Client describes the need: what, where, when, and optionally a budget range. ZigZig alerts the providers whose profile matches the request, and any provider can also browse open requests. A provider sends a **bid** with a price and a proposed schedule. The Client compares bids, can ask questions, and accepts one, which creates a **booking** that records the agreement.

The first version is restricted to home and domestic services (for example repair, cleaning, gardening). ZigZig acts as an intermediary between those who hire a service (Clients) and those who perform it (Providers).

ZigZig helps Clients and Providers find each other; it does not run the provider's operation. Providers manage their own professionals, teams and calendars outside the app. The platform must ensure that:

- providers are alerted about requests that fit their profile, promptly and without noise;
- accepting a bid is atomic and rejects all competing bids;
- changes and cancellations are communicated to both parties;
- the Client's exact address is disclosed only to the awarded provider.

---

## 2. Glossary

| Term | Definition |
| --- | --- |
| **Client** | A person who publishes a service request and hires a provider. |
| **Service Request** | The public proposal published by a Client describing a needed service (what, where, when, optional budget). Open to bids until awarded, cancelled or expired. |
| **Bid** | A Provider's response to a Service Request: fixed price or budget proposal, proposed schedule, warranty terms and message. |
| **Provider** | An individual professional or a company that bids on requests. Its professionals, teams and schedules are managed by the provider outside ZigZig. |
| **Provider Admin** | A user who manages the provider account (profile, specialties, areas, alerts) and submits bids. |
| **Service (catalog)** | A platform-defined type of service (for example 'lawn mowing'), used to classify requests and match providers. |
| **Specialty** | A catalog service a provider declares it can perform. |
| **Service area** | A city and state where a provider takes jobs. |
| **Match** | A record that a request fits a provider's specialties, service areas and alert filters. A match can trigger a notification. |
| **Quote** | The final price, scope and duration registered after a technical visit (Budget bids only). |
| **Booking** | The confirmed agreement created when a bid or quote is accepted: date, time, price and agreed warranty terms. It does not reserve any calendar. |

---

## 3. Roles and responsibilities

### Client

- Registers and authenticates.
- Publishes, edits (before bids), cancels and renews service requests.
- Reviews bids, exchanges messages with providers, and accepts one bid.
- Can cancel or reschedule a booking before the service, and suggest changes.
- Approves or rejects quotes and price changes.
- Pays the agreed amount through ZigZig before the service begins, confirms completion or reports a problem, and can register warranty claims in the app.
- Receives notifications and can rate the provider (and professional) after completion.

### Provider / Provider Admin

- Registers as an individual or a company.
- Declares specialties and service areas.
- Configures match alerts: frequency, channels and optional filters.
- Browses the Recommended list and all open requests, asks questions, and sends, revises and withdraws bids.
- Registers quotes after technical visits and states the warranty terms included in the offer.
- Receives payment from ZigZig after the service is completed and completion is confirmed through the app.
- Reschedules or cancels agreed work, suggests changes, and accepts or rejects proposals.
- Receives notifications about matching requests and bid outcomes.
- Organizes its own professionals, teams and schedules outside ZigZig.

---

## 4. Functional requirements

### 4.1 Accounts and provider profile

- The system must allow Clients and Providers to register and authenticate.
- Every user must have a unique public `username`; email remains the login credential.
- A Provider must be registered as an individual or a company, with a name and a short description.
- A Provider Admin must be able to add and remove the account's admins (users allowed to bid for the provider).
- A Provider Admin must be able to declare specialties (catalog services) and service areas (city and state).
- A Provider Admin must be able to configure alerts: on or off, frequency, channels and optional filters (section 4.3).
- Professionals, teams, schedules and availability are managed by the provider outside ZigZig and are not modeled.

### 4.2 Service requests (Client)

- A Client must be able to publish a service request with: service type, title, description, location, optional photos, preferred time window(s) or flexible schedule, and optional budget range.
- The exact address must be stored but hidden from providers until a bid is accepted; providers see only city, state and neighborhood.
- A request has an expiration date; it expires automatically if not awarded.
- A Client must be able to edit a request while it has no bids, and cancel it at any time before award.
- A Client must be able to view their requests, statuses and the bids received.

### 4.3 Discovery and alerts (Provider)

- The system must notify a Provider when a newly published request matches its profile (BR01–BR08), without the provider opening the app.
- A Provider must be able to choose the alert frequency (instant, daily digest, weekly digest) and the channels (in-app, email, push).
- A Provider must be able to set an optional minimum budget and optional keywords that narrow which requests match.
- A Provider must see a Recommended list of matched requests and be able to dismiss a match; a dismissed match never notifies again.
- A Provider must be able to browse all open requests and filter by service type, location, budget, date and whether a bid was already sent.
- A Provider must be able to ask the Client questions about a request before bidding.

### 4.4 Bids (Provider)

- A Provider must be able to send one active bid per request, choosing Fixed price or Budget pricing (section 5), a proposed start and end, warranty terms (including an explicit statement if no warranty is offered), and a message.
- The proposed schedule is a proposal: the system does not check it against any calendar (BR11).
- A Provider must be able to revise a bid (creating a new version) or withdraw it until it is accepted or the request closes.
- Bids expire at their own expiration date or when the request closes.

### 4.5 Bid selection (Client)

- The Client must be able to list, sort and compare bids (price, proposed date, provider rating, provider message).
- The Client must be able to exchange messages with each bidding provider.
- The Client must be able to accept exactly one bid. Accepting is atomic: it creates the booking, marks the request as awarded and rejects all other bids.
- If the request was cancelled, expired or already awarded when the Client accepts, the acceptance fails and nothing changes.
- The Client may reject individual bids.

### 4.6 Technical visit and quotes (Budget bids)

- A Budget bid proposes a technical visit, optionally with a visit fee.
- After the visit, the Provider must register a quote with final price, scope, line items and duration.
- The Client must be able to approve or reject the quote. Execution is scheduled only after approval.
- Additional costs during execution require a new quote approved by the Client.

### 4.7 Payments and service assurance

- After accepting a bid or quote, the Client must pay the agreed amount through ZigZig before the corresponding service begins.
- ZigZig must record the payment and hold the funds until the service is completed; the Provider must not be paid before completion.
- When the service is finished, the Provider marks it complete. The Client can confirm completion or report a problem through ZigZig. Reporting a problem keeps the payment on hold while the issue is reviewed.
- Once completion is confirmed and there is no unresolved issue, ZigZig pays the Provider. A reported problem pauses payout until it is resolved.
- The bid or accepted quote must record the warranty offered for the service, including its terms and duration when applicable. The accepted warranty becomes part of the booking record.
- Clients must be able to register warranty claims in ZigZig, attach relevant details or evidence, and track their status and resolution. Providers must be notified and respond through the app.

### 4.8 Changes and cancellations

- Client and Provider must be able to cancel or reschedule a booking before the service, and the other party must be notified.
- Client and Provider must be able to suggest changes to a booking (reschedule, duration, price); the other party must accept or reject.

### 4.9 Notifications, history and feedback

- The system must notify the Provider of matching requests (section 4.3) and of the outcome of its bids.
- The system must notify the Client of new bids, messages and quotes.
- Client and Provider must be able to view their history and statuses.
- The Client may rate the Provider after completion.

---

## 5. Pricing models (bid types)

Pricing is chosen by the Provider **per bid**, not per catalog service. ZigZig supports only Fixed price and Budget bids; there is no hourly pricing model. The Client may state an optional budget range to guide bids; bids above the maximum are allowed but flagged.

### 5.1 Fixed price (Preço Fixo)

- The bid contains a total price, proposed start and end, and conditions.
- Example: lawn mowing for R$120.

### 5.2 Budget (Orçamento)

- The bid proposes a technical visit (date and time) and may include a visit fee, deductible from the final price if the service is hired.
- After the visit, the Provider registers a **quote** (final price, scope, duration).
- The Client approves or rejects the quote; execution is scheduled only after approval.
- Example: technical visit R$80 + final quote.

---

## 6. Business rules

### 6.1 Matching and notifications

- **BR01:** A request matches a provider when its service type is one of the provider's specialties and its city and state fall within one of the provider's service areas.
- **BR02:** Optional filters narrow matches. If the provider set a minimum budget, requests whose maximum budget is below it do not match; requests with no stated budget always match. If the provider set keywords, at least one must appear in the request's title or description.
- **BR03:** Matching runs when a request is published, and again if its service type or location changes before the first bid. It never runs for requests that are not `open`.
- **BR04:** Each (request, provider) pair has at most one match record.
- **BR05:** A match notifies every admin of the provider, through the channels and with the frequency in the provider's alert settings (instant or digest). With alerts turned off, matches are still recorded and listed as recommendations, but nobody is notified.
- **BR06:** When a provider adds a specialty or a service area, open requests that now match are added to its Recommended list without an instant notification.
- **BR07:** A match notification shows service type, title, city and neighborhood, budget range and expiry. It never shows the exact address.

### 6.2 Requests and bids

- **BR08:** Only `open`, unexpired requests accept bids and appear in the marketplace and in recommendations.
- **BR9:** A provider has at most one active bid per request. Revising a bid creates a new version and marks the previous one `superseded`.
- **BR10:** ZigZig does not manage provider calendars or capacity. A bid's proposed start and end are a proposal; the system does not check them against any schedule, and a provider may hold overlapping bookings.
- **BR11:** Accepting a bid is a single atomic operation: bid → `accepted`, request → `awarded`, booking created, all other active bids → `rejected` and their providers notified. If two acceptances race on the same request, only one succeeds.
- **BR12:** Only the Client who owns the request may accept or reject its bids. Only a Provider Admin of the bid's provider may submit, revise or withdraw it, and a user cannot bid on a request they published.
- **BR13:** Once a request has received its first bid, its material fields (service type, description, location, time window, budget) are locked. The Client may clarify through messages or cancel and republish.
- **BR14:** Bids above the request's maximum budget are allowed but flagged to the Client.
- **BR15:** The exact address is visible only to the provider of the accepted bid, from acceptance on.
- **BR16:** A request that expires or is cancelled closes all its active bids, notifies the providers, and marks its matches as closed in their Recommended lists.

### 6.3 Agreements, changes, payments and warranties

- **BR17:** A booking records the agreed date, time and price. It blocks no calendar.
- **BR18:** A change proposal (reschedule, duration, price) needs acceptance by the other party. The original booking remains valid until then.
- **BR19:** In Budget bids, the visit and the execution are separate bookings.
- **BR20:** Price changes after approval, including additional costs during execution, require Client consent through a new quote.
- **BR21:** The Client must pay the accepted bid amount through ZigZig before the service begins. For Budget bids, the execution amount is paid after the quote is accepted and before execution; any separately agreed visit fee is paid before the visit.
- **BR22:** ZigZig holds the Client's payment and does not pay the Provider before the corresponding service is completed.
- **BR23:** The Provider marks the service complete. Payout is released only after the Client confirms completion and no unresolved issue is registered. A reported problem pauses payout pending resolution.
- **BR24:** The Provider must record the warranty offered in the bid or quote, including an explicit no-warranty statement when applicable and copied to the booking when accepted. Warranty terms are part of the recorded agreement.
- **BR25:** A Client must be able to register a warranty claim in ZigZig during the recorded warranty period. The claim, evidence, messages, Provider response and resolution must remain in the service history.

---

## 7. Domain states

### Service request

`open` → `awarded` → `completed`

Also possible: `cancelled`, `expired`.

- `open`: published; accepting bids.
- `awarded`: a bid was accepted; a booking exists.
- `completed`: service finished.
- `cancelled`: the Client cancelled.
- `expired`: reached `expires_at` without award.

### Bid

`submitted` → `accepted` / `rejected` / `withdrawn` / `expired` / `superseded`

### Quote

`draft` → `sent` → `accepted` / `rejected` / `expired`

### Booking

`scheduled` → `in_progress` → `awaiting_client_confirmation` → `completed`

Also possible: `cancelled` or `disputed`.

### Payment

`pending` → `paid` → `held` → `released`

Also possible: `refunded` or `disputed`.

### Warranty claim

`submitted` → `under_review` → `resolved` / `rejected`.

A claim may include attachments and messages. The exact warranty period and remedy are those recorded in the accepted bid or quote.

---

## 8. Main flows

### Happy path (Fixed price)

1. The Client publishes a request (service type, description, location, window, optional budget).
2. The system matches the request against provider profiles and notifies the matching providers, instantly or in their next digest. Other providers can find it by browsing.
3. A provider reviews the request, optionally asks the Client a question, and submits a bid.
4. The Client receives bids, asks questions and compares.
5. The Client accepts one bid; the system atomically creates the booking, rejects the other bids and reveals the address to the awarded provider.
6. The Client pays through ZigZig before the service begins. ZigZig keeps the funds in its payment flow (through its payment provider) while the service is performed.
7. The Provider marks the service complete. The Client confirms completion or reports a problem. Once completion is confirmed and no issue is pending, ZigZig releases payment to the Provider.
8. The Client can review the Provider and, if a covered issue appears during the recorded warranty period, register a warranty claim in the app.

### Matching and alerts

1. When a request is published, a background job finds the providers whose specialties and service areas fit it (BR01–BR02).
2. The job records one match per provider (BR04).
3. The provider opens the notification, reads the request, and either bids or dismisses the match.

### Budget path

1–3 as above, with a Budget bid proposing a technical visit.

1. On acceptance, a **visit booking** is created.
2. After the visit, the provider sends a quote; the Client approves it.
3. On approval, an **execution booking** is created. The Client pays the execution amount through ZigZig before work begins; ZigZig holds it and releases it to the Provider after completion is confirmed.

---

## 9. Data model (v2)

All models live in `api/models.py`. Fields marked (new) or (changed) differ from v1.

### Users and providers

| Model | Key fields | Notes |
| --- | --- | --- |
| `User` | `username`, `email`, `name`, `phone`, `profile_picture`, `created_at`, `is_active`, `is_staff` | `username` (new) is a unique public handle, required at registration and validated with Django's username rules. Email remains the login field. |
| `Provider` | `name`, `type` (`individual`, `company`), `description` (new) | Staff, teams and schedules are outside ZigZig. |
| `ProviderAdmin` | `user`, `provider` | Users who manage the provider, bid for it and receive its alerts. Unique per pair. |
| `ProviderSpecialty` (new) | `provider`, `service` | Unique per pair. Drives matching. |
| `ProviderServiceArea` (new) | `provider`, `city`, `state` | Unique per triple. Drives matching. |
| `NotificationPreference` (new) | `provider` (1:1), `is_active`, `frequency` (`instant`, `daily_digest`, `weekly_digest`), `channel_in_app`, `channel_email`, `channel_push`, `min_budget` (optional), `keywords` (optional list) | Alert settings for match notifications (BR02, BR05). |

### Catalog

| Model | Key fields | Notes |
| --- | --- | --- |
| `Service` | `name`, `description`, `category` | Now a classification of requests. Categories: home care, cleaning/organization, building, installation/maintenance, backyard/outdoor, moving. |

### Requests and bids

| Model | Key fields | Notes |
| --- | --- | --- |
| `ServiceRequest` (changed) | `client`, `service`, `title`, `description`, `status`, `city`, `state`, `neighborhood`, `postal_code`, `address_line` (private), `latitude`/`longitude` (optional), `budget_min`, `budget_max` (optional), `flexible_schedule`, `expires_at`, `created_at` | The Client's published proposal. Exact address exposed only after award (BR16). |
| `RequestTimeWindow` (new) | `service_request`, `window_start`, `window_end` | Client's preferred windows; ignored when `flexible_schedule` is true. |
| `RequestAttachment` (new) | `service_request`, `file`, `caption` | Photos and documents. |
| `Bid` (new) | `service_request`, `provider`, `version`, `pricing_model` (`fixed`, `budget`), `price`, `visit_fee`, `deductible_visit_fee`, `proposed_start`, `proposed_end`, `conditions`, `warranty_terms`, `message`, `status`, `created_at`, `expires_at` | Unique `(service_request, provider, version)`. Partial unique constraint: one `submitted` bid per `(service_request, provider)`. Fields used depend on `pricing_model`. No calendar validation (BR11). |
| `Quote` (changed) | `bid`, `version`, `description`, `price`, `duration`, `warranty_terms`, `status`, `created_at`, `expires_at` | Belongs to a Bid (Budget type). |
| `QuoteItem` | `quote`, `description`, `quantity`, `unit_price` | Line items. |
| `Message` (new) | `service_request`, `provider`, `sender`, `body`, `sent_at` | A thread is identified by `(service_request, provider)`. |
| `RequestStatusHistory` | `service_request`, `previous_status`, `new_status`, `changed_by`, `changed_at` | Newest first. |

### Matching and notifications

| Model | Key fields | Notes |
| --- | --- | --- |
| `RequestMatch` (new) | `service_request`, `provider`, `matched_at`, `notified_at` (nullable), `viewed_at` (nullable), `dismissed_at` (nullable) | Unique per `(service_request, provider)` (BR04). Created by the matching job; feeds the Recommended list and digests. |
| `Notification` | `recipient_user`, `title`, `message`, `type`, `created_at`, `read_at` | Types: request match, bid, quote, booking, payment, warranty claim, message, review, system. Newest first. |

### Bookings and feedback

| Model | Key fields | Notes |
| --- | --- | --- |
| `Booking` (changed) | `service_request`, `bid`, `quote` (nullable), `kind` (`visit`, `execution`), `start_datetime`, `end_datetime`, `status`, `warranty_terms` | Created only by accepting a bid or a quote. Stores the accepted warranty terms. Blocks no calendar and has no assignments (BR18). |
| `Payment` (new) | `booking`, `client`, `provider`, `amount`, `status` (`pending`, `paid`, `held`, `released`, `refunded`, `disputed`), `payment_provider_reference`, `paid_at`, `released_at` | Records the Client's upfront payment and the later Provider payout. A payment is associated with the relevant visit or execution booking. |
| `WarrantyClaim` (new) | `booking`, `client`, `description`, `status`, `attachments`, `provider_response`, `resolution`, `submitted_at`, `resolved_at` | Tracks claims against the warranty terms recorded on the booking. |
| `Review` (changed) | `client`, `service_request` (1:1), `provider` (new), `rating` (1–5), `comment`, `created_at` | One review per completed request. |

### Removed from v1

`Professional`, `EmploymentRelationship`, `WorkingSchedule`, `Team`, `ExecutorUnit`, `BookingAssignment`, `ProviderService`, `ServiceExecutorUnit`, `PricingConfiguration`, `HourlyPricing`, `BudgetPricing`, `FixedPricing`. Pricing data lives in `Bid` and `Quote`; matching data lives in `ProviderSpecialty` and `ProviderServiceArea`.

---

## 10. API impact (outline)

Base path stays `/api/v1/`, without trailing slashes. Status changes remain explicit `POST` actions.

| Area | Endpoints (v2) |
| --- | --- |
| Client requests | `POST/GET /service-requests`, `GET/PATCH /service-requests/{id}`, `POST /service-requests/{id}/cancel`, `GET /service-requests/{id}/history` |
| Provider marketplace | `GET /marketplace/requests` (filters: `service`, `city`, `budget_max`, `from`, `to`, `has_bid`), `GET /marketplace/requests/{id}` (address hidden) |
| Recommended and alerts | `GET /matches` (filter `status`: new, viewed or dismissed), `POST /matches/{id}/dismiss`, `GET/PUT /providers/{id}/notification-preferences` |
| Bids | `POST/GET /service-requests/{id}/bids`, `GET /bids/{id}`, `POST /bids/{id}/revise`, `POST /bids/{id}/withdraw`, `POST /bids/{id}/accept`, `POST /bids/{id}/reject` |
| Messages | `GET/POST /service-requests/{id}/messages?provider=` |
| Quotes | `POST/GET /bids/{id}/quotes`, `POST /quotes/{id}/accept`, `POST /quotes/{id}/reject` |
| Payments | `POST /bookings/{id}/payments`, `GET /payments/{id}`, `POST /bookings/{id}/confirm-completion`, `POST /bookings/{id}/report-issue` |
| Warranties | `POST/GET /bookings/{id}/warranty-claims`, `GET /warranty-claims/{id}`, `POST /warranty-claims/{id}/respond`, `POST /warranty-claims/{id}/resolve` |
| Provider setup | `GET/PATCH /providers/{id}`, `/providers/{id}/admins`, `/providers/{id}/specialties`, `/providers/{id}/service-areas` |
| Bookings and reviews | `GET /bookings`, `GET /bookings/{id}`, `POST /bookings/{id}/cancel`, `POST /bookings/{id}/mark-complete`, `POST /bookings/{id}/confirm-completion`, `POST /service-requests/{id}/review` |
| Notifications | `GET /notifications` (`?unread=true`, `?type=match`), `POST /notifications/{id}/read`, `POST /notifications/read-all` |

**Removed:** provider availability, `/professionals/*`, teams, executor units, booking assignments, `/providers/{id}/services`, `/provider-services/*` (including pricing), and the provider `accept` / `reject` actions on requests.

---

## 11. Migration and implementation notes

- **Database reset.** The project is in early development with no business data. Rewrite `api/models.py`, delete the old `0001_initial`, and regenerate it. The `User` model gained a unique `username` public handle, but email remains the login field, so the auth slice is unaffected by the domain rewrite. In a shared environment, write a proper migration instead.
- **Matching job.** Run matching outside the request-response cycle (a background task or a scheduled command) when a request is published. Make it idempotent through the unique `(service_request, provider)` constraint, and index specialties and service areas by service type and by city and state.
- **Alert delivery.** Start with in-app and email (the console email backend in development) and add push when a mobile client exists. Digests run from a scheduled job, and the hourly cap on instant notifications (BR06) is enforced per provider at send time.
- **Privacy.** Use separate serializers for the owner view and the marketplace view of a request, so `address_line` can never leak before award. Match notifications use the marketplace view.
- **Auth and permissions.** Build the new views with DRF (`APIView`/`ViewSet`) so JWT authentication, permissions and throttling apply; role checks (Client, Provider Admin) belong in permission classes.
- **Payments and payout.** Treat payment as a booking-level lifecycle: collect from the Client before service, record the funds as held by the payment provider, then release payout after completion confirmation. Do not mark a booking paid out merely because the Client payment succeeded. Keep unresolved issue/dispute states explicit.
- **Warranty records.** Persist the warranty terms accepted with the bid or quote on the booking. Warranty claims must be linked to that booking and retain their status, evidence, messages and resolution.
- **Suggested order of work:** models and migration → provider profile (specialties, areas, alert settings) → service requests and marketplace → matching and notifications → bids → accept (atomic) → messages → quotes and visit flow → reviews → tests.

---

## 12. Domain invariants and guidance for LLM-assisted work

- **Accepting a bid is atomic** and, together with accepting a quote, the only way to create a booking.
- **Payment is upfront for the Client and deferred for the Provider:** ZigZig collects before service, keeps the funds in its payment flow during execution and releases payout only after completion is confirmed.
- **Warranty terms and claims are part of the app's service history:** accepted terms are stored with the booking, and claims are registered and tracked in ZigZig.
- **ZigZig does not manage provider capacity.** There are no calendars, professionals, teams or executor units; commitments are the provider's responsibility.
- **Bids lock nothing.** Many providers may bid on the same request; only acceptance changes state.
- **Matching is profile-based and idempotent:** at most one match and one instant notification per request and provider.
- **The exact address stays hidden** until a bid is accepted.
- **Status changes are explicit actions** (`accept`, `reject`, `cancel`, `withdraw`, `complete`) so each transition validates permissions and records history.
- **Time is stored in UTC** and presented in the user's time zone.
- Preserve the glossary and treat BR01–BR26 as normative requirements.
- Do not assume library versions, infrastructure or deployment details; consult the setup documentation.
- If a change affects matching, notifications, bid acceptance or state transitions, check its impact on every business rule above.
- Update `README.md`, `DOCUMENTATION.md` and this file when product behavior changes.

---

## 13. Open decisions

- What payment processor, payout schedule, platform commission and applicable refund/dispute procedures will be used.
- What happens if the Client does not confirm completion or respond after the Provider marks the service complete.
- Whether warranty claims pause payout when raised after the original service payout, and what remedies (repair, partial refund, full refund) the platform supports.
- Whether matching should use a radius around the request instead of a list of cities.
- Whether providers can save or follow requests, and whether bids cost credits.
- Whether request locking after the first bid (BR14) is too strict for the real flow.