# ZigZig — Product Context

**Purpose:** High-level product and domain context for developers and LLMs working on the ZigZig repository.

## 1. Product Overview

ZigZig is a request-driven marketplace connecting **Clients** who need services with **Providers** who can perform them.

Unlike traditional service marketplaces, where providers publish catalog offerings, ZigZig allows Clients to publish service requests. Providers discover relevant requests based on their specialties and service areas, then submit bids.

The platform initially focuses on domestic and home services, such as cleaning, repairs, gardening and installations.

ZigZig acts as an intermediary between Clients and Providers, facilitating discovery, negotiation, booking, payments and post-service assurance.

## 2. Core Concepts

- **User:** An authenticated account with a unique public username. Email is used for authentication.
- **Client:** A User who publishes service requests and hires Providers.
- **Provider:** An individual professional or company offering services through ZigZig.
- **Provider Admin:** A User authorized to manage a Provider account and submit bids on its behalf. The user who registers a Provider becomes its first admin.
- **Service:** A platform-defined category used to classify requests.
- **Specialty:** A Service that a Provider declares it can perform.
- **Service Area:** A city and state where a Provider accepts jobs.
- **Service Request:** A Client's description of a service they need.
- **Match:** A relationship between a Service Request and a Provider whose profile meets the matching criteria.
- **Bid:** A Provider's proposal for performing a Service Request.
- **Quote:** A final price proposal, generally submitted after a technical visit for Budget bids.
- **Booking:** The agreement created after a bid or quote is accepted.
- **Payment:** The financial transaction associated with a Booking.
- **Warranty Claim:** A post-service claim concerning the warranty agreed upon during hiring.

## 3. Marketplace Workflow

The primary workflow is:

1. The Client publishes a Service Request, specifying the service, description, location, preferred schedule and optional budget.
2. ZigZig identifies Providers whose specialties and service areas match the request.
3. Matching Providers receive notifications and can browse the request.
4. Providers submit bids containing pricing, proposed schedules, conditions and warranty terms.
5. The Client compares bids, communicates with Providers and accepts one.
6. Acceptance atomically creates a Booking and rejects competing bids.
7. The Client pays through ZigZig before the service begins.
8. The Provider performs the service and marks it complete.
9. The Client confirms completion or reports a problem.
10. Once completion is confirmed and no unresolved issue exists, ZigZig releases the Provider's payment.
11. The Client can review the Provider and register warranty claims when applicable.

## 4. Provider Responsibilities

Providers can be individuals or companies.

A Provider Admin manages the Provider's profile, administrators, specialties, service areas and notification preferences.

Providers are responsible for managing their own professionals, teams, schedules and operational capacity outside ZigZig.

**ZigZig does not manage provider availability or reserve professional calendars.** Proposed schedules are commitments communicated through bids and bookings, not verified availability.

## 5. Pricing Models

ZigZig supports two pricing models, selected independently for each bid.

### Fixed Price

The Provider proposes a total price for the requested service, together with the expected execution schedule and conditions.

### Budget

The Provider proposes a technical visit, optionally charging a visit fee.

After the visit, the Provider submits a Quote containing the final price, scope and duration. The Client must approve the Quote before execution is scheduled.

Hourly pricing is not supported.

## 6. Matching and Notifications

Matching is based on:

- Service specialties.
- Provider service areas (city and state).
- Optional minimum-budget filters.
- Optional keywords in the request title or description.

Matching must be idempotent: each Service Request and Provider pair can have only one Match.

Providers can receive instant notifications, daily digests or weekly digests through enabled channels.

Disabling notifications does not disable matching or remove requests from the Recommended list.

Providers can also browse all open requests independently of matching.

## 7. Payments and Service Assurance

ZigZig mediates payments between Clients and Providers.

The Client pays before the corresponding service begins. The payment remains held through the platform's payment flow while the service is performed.

The Provider does not receive the payout immediately after the Client pays.

Payout is released only after the Provider marks the service complete, the Client confirms completion, and no unresolved issue exists.

If the Client reports a problem, payout remains on hold until the issue is resolved.

Accepted warranty terms are recorded as part of the Booking. Clients can register warranty claims, provide evidence and track their resolution through ZigZig.

## 8. Domain Rules and Invariants

The following rules are fundamental to the product:

1. **One accepted bid per request:** A Service Request can result in only one awarded bid. Acceptance must be atomic.
2. **Booking creation:** Bookings are created only through bid acceptance or quote acceptance.
3. **No calendar management:** ZigZig does not validate provider availability or reserve calendars.
4. **One active bid per provider per request:** Revising a bid creates a new version and supersedes the previous one.
5. **Request ownership:** Only the Client who published a request can accept or reject its bids.
6. **Provider authorization:** Only a Provider Admin can submit, revise or withdraw bids on behalf of a Provider.
7. **Address privacy:** The exact service address remains hidden until a bid is accepted, and is then accessible only to the awarded Provider.
8. **Request expiration:** Cancelled, expired or awarded requests cannot receive additional bids.
9. **Request locking:** Material request details become immutable after the first bid. The Client can clarify through messages or cancel and republish.
10. **Payment protection:** Provider payouts cannot be released before service completion is confirmed and unresolved issues are cleared.
11. **Price changes:** Changes to an approved price require explicit Client approval through a new Quote.
12. **Warranty preservation:** Accepted warranty terms must remain associated with the Booking and its service history.
13. **Explicit state transitions:** Important operations such as acceptance, rejection, cancellation and completion must validate permissions and update the corresponding history.
14. **Time handling:** Timestamps are stored in UTC and presented in the user's local time zone.

## 9. Architectural Boundaries

ZigZig manages the marketplace relationship, not the Provider's internal business operations.

The platform is responsible for:

- User accounts and authorization.
- Provider profiles and matching preferences.
- Service requests and discovery.
- Bids, negotiation and quotes.
- Bookings and agreement history.
- Payment tracking and payout coordination.
- Notifications and messaging.
- Reviews and warranty claims.

The platform does not manage:

- Professional employment relationships.
- Teams or executor units.
- Working schedules or availability calendars.
- Provider capacity planning.
- Internal workforce allocation.

Pricing is defined through bids and quotes rather than Provider service catalogs.

## 10. Open Product Decisions

The following decisions remain subject to product development:

- Payment processor, platform commission and payout schedule.
- Refund and dispute resolution policies.
- Handling Clients who do not confirm completion or report a problem.
- Warranty remedies and claims submitted after payout.
- Geographic matching through service areas versus distance radius.
- Whether Providers can save requests or pay credits to submit bids.