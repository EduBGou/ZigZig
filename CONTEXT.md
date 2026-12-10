# ZigZig — Product Context

**Purpose:** Product and business context for new team members, as well as LLMs who may eventually work on this repository. This file intentionally avoids specific environment details (library versions, operating system, ports, deployment configuration). For information on configuration, architecture, and current deployment status, please refer to `README.md` and `DOCUMENTATION.md`.

> **AI-generated documentation:** This document was partially generated with AI assistance. It reflects the repository state at the time of writing and should be reviewed and maintained as the project evolves.
---

## Current implementation status

> **Snapshot:** High-level status only. Endpoint-level detail lives in `DOCUMENTATION.md`.

- **Domain model — defined.** Users, providers, professionals, schedules, teams, executor
  units, catalog, pricing, requests, quotes, bookings, assignments, history, reviews, and
  notifications are modeled and covered by the initial migration.
- **Authentication — implemented.** Registration, login, token refresh, logout
  (refresh-token blacklist), and a JWT-protected "current user" endpoint are functional.
- **Catalog and provider management — pending.** Routes exist, but endpoints still return
  placeholders; providers cannot yet manage professionals, teams, services, or pricing
  through the API.
- **Availability — pending.** Availability is not computed yet; the business rules in
  section 6 are not enforced by the API.
- **Requests, quotes, bookings, reviews, notifications — pending.** Routes exist as
  placeholders or stubs; the workflows described in sections 4–7 are not implemented.
- **Cross-cutting concerns — pending.** Automated tests, Django admin registration, media
  handling, CORS origins, and production host configuration are not in place.

In short: the product rules below describe the intended behavior. Authentication is the
first working vertical slice; the scheduling and booking core is still to be built.

---

## 1. Product overview

ZigZig is a service scheduling platform that connects **Clients** who need a service with **Providers** who offer it.

Providers publish services from a platform catalog, define pricing and availability, and receive service requests. Clients choose an available schedule and request the service.

Depending on the pricing model, a request may be confirmed immediately or require a provider decision or a quote.

The platform must coordinate people, teams, calendars, and bookings so that:

- availability is accurate and aggregated;
- the same professional is never double-booked;
- confirmations are atomic;
- changes and cancellations are communicated to both parties;
- confirmed work is not silently invalidated by structural changes.

---

## 2. Glossary

| Term | Definition |
| --- | --- |
| **Client** | A person who requests a service. |
| **Provider** | An individual professional or a company offering services. An individual provider is treated as a company with one professional. |
| **Provider Admin** | Manages the provider account, professionals, teams, services, and availability. |
| **Professional** | A person who executes services and has their own calendar. |
| **Team** | A fixed set of professionals that execute a service together. |
| **Executor unit** | A professional or a team. |

---

## 3. Roles and responsibilities

### Client

- Registers and authenticates.
- Views aggregated availability and requests a service.
- Can cancel or reschedule before the service.
- Can suggest changes and accept or reject proposals.
- Receives decisions and notifications.
- Can rate the provider (and the professional) after completion.

### Provider / Provider Admin

- Registers as an individual or a company.
- Manages professionals: add, edit, deactivate.
- Creates teams from existing professionals.
- Selects offered services from the platform catalog.
- Associates professionals and/or teams with each service.
- Defines each professional's availability: working hours, days off, blocked periods.
- Configures manual or automatic acceptance.
- Accepts, rejects, reassigns, reschedules, or cancels work.
- Receives notifications about new requests.
- May suggest changes and accept or reject proposals.

### Professional

- Executes services.
- Has a personal calendar that is the source of truth for availability.
- May belong to multiple teams and executor units.

### Team

- A fixed group of professionals that executes a service together.
- A booking by a team blocks every member's calendar.

---

## 4. Functional requirements

### 4.1 Accounts and structure

- The system must allow Clients and Providers to register and authenticate.
- A Provider must be registered as an individual or a company.
- A Provider Admin must be able to add, edit, and deactivate professionals.
- A Provider Admin must be able to create teams from existing professionals.
- A Provider Admin must be able to select, from the platform catalog, the services the
  provider offers.
- A Provider Admin must be able to associate professionals and/or teams to each service.
- A Provider Admin must be able to define and edit each professional's availability
  (working hours, days off, blocked periods).

### 4.2 Scheduling

- The system must show the provider's available schedule for each service, calculated
  according to the business rules.
- A Client must be able to request a service at an available schedule.
- The system must prevent double booking of any professional.
- A Provider Admin must configure manual or automatic acceptance.
- In automatic mode, the system must confirm the request immediately and assign an
  executor unit.
- In manual mode, a Provider Admin may accept or reject a request; the request expires if
  there is no response within a set time.
- A Provider Admin must be able to reassign a confirmed service to another executor unit.

### 4.3 Changes and cancellations

- Client and Provider must be able to cancel or reschedule a request before the service,
  and the other party must be notified.
- Client and Provider must be able to suggest changes to a request (reschedule, duration,
  price), and the other party must accept or reject.
- The system must warn the Provider Admin about conflicts with confirmed services when
  availability changes, and require reassignment or cancellation.

### 4.4 Notifications, history, and feedback

- The system must notify the Client of the Provider's decision (accepted or rejected).
- The system must notify the Provider of new requests.
- Client and Provider must be able to view their request history and statuses.
- The Client may rate the provider (and the professional) after completion.

---

## 5. Service pricing models

### 5.1 Fixed price

- The Provider pre-configures the price, duration, and service conditions.
- The Client only chooses an available schedule.

Example: a fixed service priced at R$120.

### 5.2 Per hour

- The Provider configures the hourly rate and the minimum and maximum hours.
- The Client chooses the number of hours within a continuous available window.
- Total price = hourly rate × hours.

Example: R$70/hour.

### 5.3 Budget

- The Client describes the problem (text, photos) and requests a technical visit.
- The Provider may charge a visit fee, which is deductible from the final price if the
  service is hired.
- After the visit, the Provider registers the final price, scope, and duration in the
  system.
- The Client approves or rejects the quote.
- Execution is scheduled only after approval.
- Additional costs during execution require a new quote approved by the Client.

Example: technical visit R$80 + final budget.

---

## 6. Business rules

### 6.1 Availability

- **BR01:** An executor unit is available for a time window only if all its members are
  available (working hours, no blocks, no other booking).
- **BR02:** A service is available for a time window if at least one of its associated
  executor units is available.
- **BR03:** The window must cover the full service duration plus buffer time, as one
  continuous period.
- **BR04:** A professional's calendar is the single source of truth. A booking by a team
  blocks the calendar of every member, and a booking by any unit blocks all other units
  the professional belongs to.
- **BR05:** The Client sees only aggregated availability, never individual professionals'
  calendars.
- **BR06:** The Provider may configure minimum notice and maximum booking horizon.
- **BR07:** All times are stored in UTC and displayed in the user's time zone.

### 6.2 Assignment and booking

- **BR08:** On acceptance (automatic or manual), the system assigns one available unit
  according to the provider's strategy (least loaded, round-robin, or priority).
- **BR09:** A pending request holds its slot until accepted, rejected, or expired, and then
  the slot is released.
- **BR10:** Booking must be atomic, so two requests cannot take the same slot.
- **BR11:** Removing a professional from a service or team does not affect confirmed
  services, unless the Provider Admin reassigns them.

### 6.3 Changes and quotes

- **BR12:** A change proposal re-validates availability. The original booking remains valid
  until the other party accepts.
- **BR13:** In quote-based services, the visit and the execution are separate bookings.
- **BR14:** Price changes after approval require Client consent.

---

## 7. Domain states

### Service request

`pending` → `quoted` → `accepted` → `completed`

Also possible: `rejected`, `cancelled`, `expired`.

- `pending`: awaiting provider decision or quote.
- `quoted`: a quote has been sent and awaits the Client's decision.
- `accepted`: confirmed; a booking exists.
- `rejected`: provider declined.
- `cancelled`: client or provider cancelled.
- `expired`: no response within the allowed time.
- `completed`: service finished.

### Quote

`draft` → `sent` → `accepted` / `rejected` / `expired`.

### Booking

`scheduled` → `in_progress` → `completed`

Also possible: `cancelled`.

---

## 8. Domain invariants and design principles

- **The professional calendar is the source of truth.** All availability and conflict
  checks derive from it.
- **Availability is aggregated for Clients.** Clients never see individual calendars.
- **Booking is atomic.** Two requests must never take the same slot.
- **Pending requests hold their slot** until accepted, rejected, or expired.
- **Status changes are explicit actions.** Use dedicated actions such as accept, reject,
  cancel, and complete instead of generic status updates, so each transition can validate
  permissions and record history.
- **Accepting a quote creates the booking.** There is no separate direct booking creation
  operation.
- **Automatic acceptance needs no manual action.** When acceptance is automatic and a slot
  is free, the system accepts at creation time.
- **Availability is computed, not stored as free-form data.** It applies the rules for
  solo providers, team services, and individual units.
- **Confirmed work is protected.** Structural changes do not silently invalidate confirmed
  bookings; the Provider Admin must reassign or cancel.
- **Time is stored in UTC and presented in the user's time zone.**

---

## 9. Guidance for LLM-assisted work

- Preserve the glossary and business rules when proposing changes.
- Treat BR01–BR14 as normative requirements, not suggestions.
- Do not assume specific library versions, infrastructure, or deployment details; consult
  the repository's setup documentation when those details matter.
- When a requirement is not yet implemented, prefer implementing it according to these
  rules rather than inventing a conflicting behavior.
- If a change affects availability, assignment, booking atomicity, or state transitions,
  check the impact on every business rule above.
- Update `README.md`, `DOCUMENTATION.md`, and this file when product behavior changes.
