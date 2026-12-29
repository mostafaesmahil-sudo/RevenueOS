# RevenueOS: Architecture and Financial Design

**Date:** 26 December 2026
**Status:** The design that the program was built from. Some details changed while it was built. Where they differ, the code, the User guide and the Release notes are right.
**Covers:** domain architecture (6), database relationships (7), reconciliation and fee calculation (8).

---

## 6. Domain architecture

One application, divided into modules with clear borders (a modular monolith). The financial engine is a set of pure functions: records in, results out. It knows nothing about the database, the web or the screen.

```mermaid
flowchart LR
  F[Files] --> I[Imports and data quality]
  I --> L[(Original rows)]
  I --> N[(Canonical transactions)]
  N --> M[Matching engine]
  R[Rules, versioned] --> M
  M --> X[(Match results by run)]
  C[Contracts, versioned] --> E[Fee engine]
  X --> E
  N --> E
  X --> S[Settlement control]
  E --> P[Exceptions]
  S --> P
  X --> P
  P --> A[Review and approval]
  X --> Q[Reports and exports]
  E --> Q
  S --> Q
  P --> Q
```

| Module | Responsible for | May call |
|---|---|---|
| `identity` | Organisations, users, roles, sessions | none |
| `reference` | Entities, branches, terminals, providers, banks, calendars | `identity` |
| `imports` | Files, mapping, validation, original rows | `reference` |
| `systems` | Reads a sales or accounting system, and gives its records to `imports` | `imports` |
| `ledger` | Canonical transactions and their links to original rows | `reference` |
| `rules` | Matching rules and versions | `reference` |
| `matching` | Runs, matches, open balances | `ledger`, `rules` |
| `fees` | Contracts, expected fees, variances | `ledger`, `matching` |
| `settlement` | Expected dates, ageing, expected inflows | `ledger`, `matching`, `reference` |
| `exceptions` | Cases, owners, notes, evidence, approval | results of the three above |
| `audit` | The record of every change | called by all, calls none |
| `reporting` | Read-only views and exports | reads all, writes none |

### Technical choices

| Area | Choice | Reason |
|---|---|---|
| Backend | Python 3.13, FastAPI, SQLAlchemy, Alembic | As preferred; the engine is already in Python |
| Database | PostgreSQL | Exact decimals, row-level security, constraints |
| Processing | Pandas for reading; plain integers for matching | Measured: 100,000 sales match in 5.3 s with the current Python engine |
| Frontend | React, TypeScript | As preferred |
| Long jobs | One worker process with a job table in PostgreSQL | No extra server needed |
| Deployment | Docker Compose | Not tested yet |

### Principles

1. **Original rows never change.** Corrections create new records.
2. **A run is frozen.** It records its data, rules, contracts and engine version. A new run never replaces an old one.
3. **Money is exact.** Amounts are stored as decimals and matched as whole minor units (halalas, cents, fils), using the right number of decimals for each currency.
4. **Uncertain means exception.** If two answers are possible, the engine does not choose.
5. **Every total proves itself.** See the control equations in section 8.

---

## 7. Database relationships

```mermaid
erDiagram
  ORGANIZATION ||--o{ LEGAL_ENTITY : owns
  ORGANIZATION ||--o{ USER_ROLE : grants
  LEGAL_ENTITY ||--o{ BRANCH : has
  LEGAL_ENTITY ||--o{ BANK_ACCOUNT : holds
  BRANCH ||--o{ TERMINAL : has
  PROVIDER ||--o{ TERMINAL : operates
  PROVIDER ||--o{ FEE_CONTRACT : "signs, one record per version"
  FEE_CONTRACT ||--o{ FEE_RULE : contains
  DATA_SOURCE ||--o{ IMPORT_BATCH : receives
  IMPORT_BATCH ||--o{ SOURCE_ROW : contains
  SOURCE_ROW ||--o{ TXN_SOURCE : supports
  TXN ||--o{ TXN_SOURCE : built_from
  SETTLEMENT ||--o{ SETTLEMENT_LINE : contains
  TXN ||--o{ SETTLEMENT_LINE : settled_in
  RECON_RUN ||--o{ MATCH : produces
  RULE_VERSION ||--o{ MATCH : explains
  MATCH ||--o{ MATCH_LINE : has
  TXN ||--o{ MATCH_LINE : takes_part
  RECON_RUN ||--o{ FEE_ASSESSMENT : produces
  FEE_RULE ||--o{ FEE_ASSESSMENT : applies
  RECON_RUN ||--o{ EXCEPTION_SIGHTING : finds
  EXCEPTION_CASE ||--o{ EXCEPTION_SIGHTING : seen_in
  EXCEPTION_CASE ||--o{ EXCEPTION_ACTION : history
```

### Main records

| Record | Holds | Important rule |
|---|---|---|
| `import_batch` | File name, size, content fingerprint (SHA-256), mapping version, control totals, who and when | The same content cannot be imported twice for one organisation and source |
| `source_row` | Sheet, row number, all original values as text, quality result and reasons | Insert only |
| `txn` | Kind, direction, date, posting date, currency, gross amount, cleaned reference, branch, terminal, method, channel | One currency per record; a correction adds a new version |
| `txn_component` | Fee, VAT on fee, other deduction, each separate | Fee and VAT never share one amount |
| `txn_source` | Which original rows a transaction came from | At least one for every transaction |
| `settlement` | Provider, batch, expected and actual dates, gross, deductions, net | Net must equal gross less its listed deductions |
| `recon_run` | Scope, input batches, rule and contract versions, engine version, result totals | Frozen when finished |
| `match` | Run, rule version, type, differences, explanation, confidence class | Insert only |
| `match_line` | Transaction and the **amount allocated** to this match | Total allocated can never exceed the transaction |
| `fee_assessment` | Expected fee, actual fee, variance, VAT parts, class | Points to the exact fee rule used |
| `fx_difference` | Rate used, rate source, difference | Never added to a fee variance |
| `exception_case` | Type, amount, status, owner, priority | One case lives across many runs |
| `exception_action` | Every change, note, file and approval, with the person | Insert only |
| `decision` | A manual match, an accepted loss, a confirmed exchange, or taking one of these back | Counts only after a second person approves it |
| `audit_log` | Who, what, when, before, after | The application's database user cannot update or delete it |

### Why `match_line` holds an amount

It is the one structure that covers every case without double counting:

| Case | Lines in the match |
|---|---|
| One to one | 1 sale, 1 provider record |
| Many to one | 40 provider records, 1 settlement |
| One to many | 1 settlement, 4 bank credits |
| Partial | 1 settlement of 1,000 with 600 allocated; 400 stays open |

### Separation between organisations

Every business table carries the organisation ID. PostgreSQL row-level security enforces it in the database, so a mistake in one query cannot show another organisation's data.

---

## 8. Reconciliation and fee calculation design

### 8.1 The path of the money

```text
POS sale  ->  Provider transaction  ->  Settlement  ->  Bank credit
   Step 1: sale by sale     Step 2: grouping     Step 3: bank
```

Each step is reconciled separately, and gross is only ever compared with gross, net with net.

### 8.2 Checks before anything can match automatically

All must be true:

1. Same organisation and legal entity.
2. Same currency.
3. Same direction (a sale never matches a refund).
4. Date difference inside the rule's limit.
5. Same kind of amount (gross with gross, net with net).
6. Not already fully allocated.
7. Exactly one valid candidate.

### 8.3 Rule order

| Priority | Rule | Automatic? |
|---|---|---|
| 1 | Reference, amount, currency and date window | Yes |
| 2 | Same as 1, plus terminal, authorisation code or closest time, when a reference repeats | Yes, if one candidate remains |
| 3 | Settlement by batch or terminal, total equal | Yes |
| 4 | Settlement by an approved provider rule (day, card, before or after fees) | Yes. Without approval: **Suggestion** |
| 5 | Split settlement: several credits that carry the same batch or machine number | Yes |
| 6 | Group with no shared number, found from amounts only | **Suggestion** |
| 7 | Same reference, different amount | **Exception**, linked for review |
| 8 | Same amount, close date, no reference | **Suggestion** |
| 9 | Reversal of an earlier sale in the same source | Yes with the same reference and terminal; otherwise suggestion |

Rules 6 and 8 never become final without a person. Rule 6 also stops when more than one combination gives the same total.

### 8.4 What every match records

Run ID, rule ID and version, original row IDs, match type, amounts and difference, dates and difference, fee treatment, evidence used, and one plain sentence. Example:

> Settlement S-1042 matched to bank line B-88: 412 sales of 2 March, net after fees, terminal 7710 found in the bank text, received 1 day later, difference 0.02 within the limit of 0.06. Rule SET-04 version 3, run 57.

### 8.5 Control equations

These must hold for every run. If one fails, the database refuses the run and nothing from it is saved.

```text
Import:      rows in file = accepted + rejected + ignored by a named rule
Import:      amount in file = accepted amount + rejected amount (readable values)
Step 1:      POS total = matched + POS only + amount differences
Step 2:      provider gross - refunds - fees - VAT on fees +/- other items = settlement net
Step 3:      settlement net = received + in transit + overdue + short or over
Allocation:  allocated amount <= transaction amount, for every transaction
Totals:      unexplained difference is always shown as its own line
```

### 8.6 Fee calculation

```text
variable  = base amount x rate
raw fee   = variable + fixed amount
fee       = raw fee, not below the minimum and not above the maximum
VAT       = fee x VAT rate
net       = gross - fee - VAT
variance  = actual fee - expected fee      (VAT is compared separately)
effective rate = actual fee / gross
```

Rounding method and level (per sale or per settlement) belong to the contract version.

| Example | Expected fee | VAT 15% | Net |
|---|---|---|---|
| Percentage 0.6% on 12.35 | 0.07 | 0.01 | 12.27 |
| Fixed 1.00 on 50.00 | 1.00 | 0.15 | 48.85 |
| Hybrid 2% + 1.00 on 200.00 | 5.00 | 0.75 | 194.25 |
| 1% with minimum 0.50 on 10.00 | 0.50 | 0.08 | 9.42 |
| 0.8% with maximum 20.00 on 5,000.00 | 20.00 | 3.00 | 4,977.00 |

If the hybrid example was actually charged 5.40, the variance is **0.40** and the VAT variance is 0.06. They are reported apart.

**Choosing the rule:** the most specific rule valid on the transaction date wins (entity, branch, method, card category, transaction type). If two rules are equally specific, the contract version cannot be activated. If a rule depends on a detail that the file does not show, the fee is "cannot assess".

**Monthly, chargeback and other service fees** are assessed once per period or event. They are never spread over sales as if they were transaction fees.

### 8.7 From variance to overcharge

| Class | Meaning |
|---|---|
| Within tolerance | Rounding only |
| Cannot assess | No active contract, or a detail is missing. The reason is stated. |
| Estimated (not built yet) | No active contract; compared with past charges only |
| VAT difference | The fee agrees, but its VAT does not |
| Unexplained variance | Differs from the contract, reason not known |
| Explained variance | Reason recorded, such as a different card category |
| Undercharge | Charged less than the contract |
| **Confirmed overcharge** | Needs all of: active contract version, complete data, variance above tolerance, evidence attached, and approval by a second person |

The system can propose an overcharge. Only a person can confirm it.

### 8.8 Leakage classes

| Class | Example |
|---|---|
| Timing difference | Settlement not due yet |
| Unresolved variance | Difference under investigation |
| Potential leakage | Settlement overdue beyond the provider's limit, or a sale the provider never received |
| Confirmed loss | Approved by a reviewer, with evidence |

Reports always show the four apart, never as one "lost revenue" figure.

### 8.9 Expected settlement date

```text
sale time after cut-off?  -> use the next day
add the provider's number of business days
skip weekends and holidays of the provider's calendar
overdue = today - expected date, in business days
```

### 8.10 Exception workflow

```text
New -> Investigating -> Pending External Response -> Resolved -> Reviewed -> Closed
                ^______________________|                 |
                ^________________ sent back _____________|
```

- The person who resolves cannot review the same case.
- Manual matches, write-offs and confirmed overcharges need a second person.
- If a later run finds the same problem, it is added to the same case.
- If a later run no longer finds it, the case is marked for review. It is not closed silently.
- A resolved or closed case opens again only if a later run finds more than was resolved, or if the problem had gone and came back.
- The program cannot write a status. It adds an action, and the database moves the case, so no change exists without a name and a time.
- An approved manual match, accepted loss or confirmed exchange is used by the next run. The database refuses a run that uses a decision without two people.
- Taking a decision back is a decision too, with two people. Nothing is erased.

### 8.11 Foreign currency

- The original amount and currency are always kept.
- A reporting amount is an extra value, with its rate, date and source.
- Records in different currencies never match directly. They need a recorded conversion.
- The conversion difference is stored in its own record, outside the fee variance.

### 8.12 AI

AI may read approved results and write explanations that point to record numbers. It has no permission to create matches, change data or approve anything. The product must work fully with AI turned off.
