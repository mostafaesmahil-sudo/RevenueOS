# RevenueOS

**Every card sale, followed to the bank and to the ledger.**

RevenueOS shows a finance team where the money of its card and online sales is: sold, confirmed by the provider, arrived in the bank, and booked in the accounts. What is missing is named, with its amount, its reason and the original line of the file.

It runs on your own computer or server. It works without internet, unless you connect it to your own systems.

![The overview](docs/pictures/overview.png)

## What it answers

| Question | Where |
|---|---|
| How much of our sales reached the bank? | Overview: by day, branch, channel, provider and bank account |
| What may never arrive? | Overview, then Cases: every problem has an owner, notes and evidence |
| Are we charged more than the contract says? | Reconciliation, Fees |
| Does the closing balance of the sales account equal the money still to arrive? | Accounting, Sales accounts |
| Does the bank account in the ledger agree with the statement? | Accounting, Bank accounts |
| Which entries are missing in our accounting system? | Accounting: a file for NetSuite, SAP, Odoo, Oracle Fusion or any other system |
| Can we close the month? | Accounting, Month end |

## What it handles

- Several companies, banks, providers, branches and currencies
- One channel paid through several banks, and a channel that moves to another bank during the period
- One provider file that holds several accounts, channels or merchant numbers
- Payment gateways that are not banks
- Deposits by day, batch, terminal or merchant, before or after fees and VAT
- Refunds, chargebacks, short payments, payments in parts and duplicates
- Excel and CSV files with any column titles, in English or Arabic, several at once
- Pages in English and Arabic

## Two ways to get it (Windows)

| | Full version | Light version |
|---|---|---|
| For | Anyone. Nothing to install | People who have, or want, their own Python and PostgreSQL |
| Get it | **RevenueOS 1.7.0 Full (Windows).zip** from [Releases](https://github.com/mostafaesmahil-sudo/RevenueOS/releases/latest) | The files of this page: **Code, Download ZIP** |
| Size | 56 MB, 153 MB unzipped | 1.3 MB, and about 1.2 GB for the programs it needs |
| Start | Unzip it to a folder such as `C:\RevenueOS`, then double-click **1 Try with invented data** | The three steps below |

Windows may warn about the full version, because it is not signed.

## Start the light version in three steps

1. Install [Python 3.13](https://www.python.org/downloads/) and [PostgreSQL 18](https://www.postgresql.org/download/). Keep the PostgreSQL administrator password you choose.
2. Double-click **1 Install.bat**. It needs internet once.
3. Double-click **2 Try with invented data.bat**. The browser opens after about a minute, and no password is needed. Everything is deleted when you close the window.

For your own data, double-click **3 Set up for real work.bat** once, then **4 Start.bat** each day. Read the [User guide](docs/USER_GUIDE.md) and [Operations](docs/OPERATIONS.md) first.

## Rules it never breaks

- Nothing is matched by the reference alone, and an uncertain match is only suggested.
- Every amount is matched, suggested or open, exactly once. The database refuses a run that does not add up.
- Original rows and finished runs are never changed. A correction is a new version with a reason.
- Nobody approves their own work.
- Files in which full card numbers are found are refused.
- It never posts to your accounting system. You take the file and import it.

## Connect your systems, only if you want it

Files are always enough. An administrator can also connect the systems you already use, in **Setup, Connected systems**:

| System | What it reads |
|---|---|
| Odoo | Ledger entries, payments at the till, payments of the online shop |
| NetSuite | Ledger entries |
| Another sales or accounting system | Records given as JSON from a web address |

It only reads, and never writes to the other system. A record that is already here is not added again. Keys stay on the computer that runs the program, outside the database and the backup. The bank statement stays a file.

## Your own AI, only if you want it

It is off until an administrator opens it. Each person can then connect an AI on their own computer or, when allowed, on the internet. It receives totals only, shows exactly what is sent, and never decides.

## Speed

Measured on one laptop. The full table is in [Security and speed](docs/SECURITY_AND_SPEED.md).

| Step | 100,000 sales | 500,000 sales |
|---|---|---|
| Read the sales, provider and ledger files | 39 s | 4.3 min |
| Match everything | 31 s | 4.0 min |
| Prove the sales account | 9 s | 2.1 min |
| Open the overview of a run | 2 s | 7 s |
| Make the Excel report | 10 s | 63 s |
| Size of the database | 406 MB | 2.0 GB |

## Honest limits

- Tested with invented data. The full version was tried on one computer only. Try it beside your present way of working for one month before you rely on it.
- The files for accounting systems follow their usual import layouts. They were not imported into a live system. Try one entry first.
- The connections to Odoo, NetSuite and other systems were tested with imitations built from the public guides, not with a real account. Press **Test** first, and compare the first month with an exported file.
- Docker, use over a network with a real certificate, and many people at the same moment are not tested.
- An independent security test is needed before customers use it on the internet.
- PDF statements and old `.xls` files are not read.

## For developers

Python 3.13, FastAPI and PostgreSQL 18 with row-level security. React 19 and TypeScript for the pages. See [Architecture](docs/ARCHITECTURE.md) and [Developer notes](revenueos/README.md). The [48 worked cases](docs/scenarios/SCENARIOS.md) show what the matching must answer, and the tests check every one.

© 2026 Mostafa Ismail. All rights reserved. You may read and try this software; commercial use needs written permission. See [LICENSE.txt](LICENSE.txt).
