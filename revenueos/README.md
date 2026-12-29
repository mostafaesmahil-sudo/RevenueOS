# RevenueOS

The platform described in `docs/`. All nine phases are built: the database, sign-in, roles, history, file imports, matching, fees, cases, decisions, reports, screens, accounting, month closing, security checks, backup and the release package.

## Try it first

Double-click `2 Try with invented data.bat` in the project folder, or run `.\.venv\Scripts\python -m revenueos try`. After about a minute the browser opens with an invented shop. You choose a role and work without a password. It uses its own private database server, and everything is deleted when you close the window.

## Start it

Run these in the project folder. PostgreSQL must be running.

| Command | What it does |
|---|---|
| `.\.venv\Scripts\python -m revenueos setup` | Adds a database named `revenueos` and two limited logins. It asks for the PostgreSQL administrator password, uses it once and does not save it. Other databases are not touched. |
| `.\.venv\Scripts\python -m revenueos admin` | Makes the first organisation and its administrator |
| `.\.venv\Scripts\python -m revenueos serve` | Starts the program on this computer only. Open http://127.0.0.1:5720 in the browser |
| `.\.venv\Scripts\python -m revenueos upgrade` | Applies later changes to the database structure |
| `.\.venv\Scripts\python -m revenueos backup FILE` | Saves everything in one file, with its totals beside it |
| `.\.venv\Scripts\python -m revenueos restore FILE` | Restores it on a server without RevenueOS, and compares every table |

`docs/OPERATIONS.md` explains people, passwords, backups and use by several computers.

The connection is saved outside this project, in `.revenueos\connection.json` in your user folder. Do not share that file: it holds the two generated passwords.

## What the database guarantees

- An organisation cannot see, change or point to the records of another.
- Original rows, transactions and the change history can be added, never edited or deleted. A correction is a new version with a reason.
- Every transaction shows the original row it came from.
- The same file is accepted once. An import closes only when the stored rows equal the rows read.
- Every amount has a currency and the right number of decimals. Fee and VAT are separate records.
- Every change to a list, a role or an import is recorded with the person and the time.

A database administrator can still switch these protections off. Keep that password with one person.

## File imports

| Address | What it does |
|---|---|
| `POST /api/imports/preview?source=ID` | Shows what would happen. Nothing is stored. |
| `POST /api/imports?source=ID` | Imports the file, completely or not at all |
| `GET /api/imports`, `/api/imports/ID`, `/api/imports/ID/rows?quality=rejected` | The imports, one report, and its rows with their reasons |

- Every row is accepted, accepted with a mark, rejected, or set aside by a named rule. The database refuses to close an import whose counts or amounts do not agree.
- The same file is refused under any name. In overlapping files, a row that is already stored is set aside. A row that cannot be proved to be the same is kept and marked.
- An unclear amount such as `12,50` is rejected until a person says what the comma means.
- Files with full card numbers or security codes are refused. Card numbers are found by the column title, or when nearly all values in a column are valid card numbers. A single card number inside a long text may not be found, so mask the files first.
- Column choices made by a person are remembered for that source, as versions.
- `POST /api/imports/ID/take-back` marks the records of a wrong file as not used. Nothing is deleted, and the program cannot do it any other way. A closed month, or a later file that repeats its rows, refuses it.
- Limit: 100 MB a file. The measured times are in `docs/SECURITY_AND_SPEED.md`.

## Connected systems

Optional, and off until an administrator adds one. `revenueos/systems/` reads Odoo, NetSuite or a web address that gives JSON, and hands the records to the same checks as a file. A reader for another system is one more module there. It only reads.

## Matching

| Address | What it does |
|---|---|
| `POST /api/runs` | Reconciles one company for a period and freezes the result |
| `GET /api/runs`, `/api/runs/ID` | The runs, and one run with its files, rules and totals |
| `GET /api/runs/ID/matches?step=3&final=false` | The matches, each with its sentence and original rows |
| `GET /api/runs/ID/open?step=3&kind=potential leakage` | What is not matched, and why |
| `POST /api/settlement-rules/simulate` | Finds how a provider pays, or tries a rule. Nothing is stored. |
| `POST /api/settlement-rules`, `/api/settlement-rules/ID/approve` | Proposes a rule; a second person approves it |

- Step 1 compares sales with card records. Step 3 compares the expected deposits with the bank statement.
- A sale is matched automatically only with the same reference, amount and currency, and close dates. If two records fit equally, a person decides.
- Until a provider's rule is approved, deposits are only suggested, unless the bank line quotes their number.
- A gap of up to 10% of a deposit is a short payment. A larger gap means a part is still to come.
- A run never changes. A new file or a new rule needs a new run, and the old one stays.
- The database refuses a run unless every amount is matched, suggested or open, exactly once.

## Fees

| Address | What it does |
|---|---|
| `POST /api/fee-contracts`, `/api/fee-contracts/ID/approve` | Proposes a contract version; a second person approves it |
| `GET /api/runs/ID/fees?by=scheme` | Charged and expected fees, and the effective rate, by card, category, branch, day or month |
| `GET /api/runs/ID/fees/checks?kind=proposed overcharge` | Each fee check, with its contract, rule and reason |
| `POST /api/fee-claims`, `/api/fee-claims/ID/decide` | Claims an overcharge or explains a difference; a second person decides |

- A rule is a percentage, a fixed amount or both, with an optional minimum and maximum. It can be for a card, a card category, a branch, a refund, a chargeback or a month.
- Each sale uses the contract valid on its own date, and the most specific rule. A contract with two rules that could both apply is refused.
- Fee and VAT are compared apart.
- Every charge gets one answer in each run. When a detail is missing, the answer is "cannot assess" with the reason.
- The engine only proposes an overcharge. It is confirmed with evidence and a second person.
- Amounts are sent as exact text, such as `"1843.110"`, never as approximate numbers.

## Cases and decisions

| Address | What it does |
|---|---|
| `GET /api/cases?status=open`, `/api/cases/summary` | The cases, and their totals by status and class |
| `GET /api/cases/ID` | One case: its lines with file and row, the runs that found it, its decisions and its history |
| `POST /api/cases/ID/steps` | Note, assign, priority, investigate, wait, resolve, review, send back, close or reopen |
| `POST /api/evidence?case=ID`, `GET /api/evidence/ID` | Adds or reads a file: PDF, picture, Excel, Word, CSV, text or e-mail, up to 10 MB |
| `POST /api/decisions`, `/api/decisions/ID/decide`, `/api/decisions/ID/undo` | A manual match, an accepted loss or a confirmed exchange; a second person decides |
| `POST /api/exchange-rates`, `/api/exchange-rates/ID/approve` | A rate agreed with the provider; a second person approves it |
| `GET /api/runs/ID/exchange` | Deposits paid in another currency, each with its own difference |

- Every run opens or updates cases by itself. The same problem in a later run stays in the same case.
- Similar differences share a case. A difference with two sides is counted once.
- The person who resolves a case cannot review it.
- A decision counts from the next run. Earlier runs do not change.
- A provider's rule can give the due date: working days after the sale, a cut-off time, and a calendar with its weekend and holidays.
- Evidence files are stored inside the database. Excel, Word, CSV, text and e-mail files with what looks like a full card number are refused. Pictures and PDF files cannot be searched, so hide the numbers first.

## Channels and several banks

- A merchant number or a terminal says which channel a card record belongs to. This is a list in Setup, not code.
- A payment rule can send each channel to its own bank account, from a date. The program finds the rule from the files, and a second person approves it.
- A gateway is a provider with its own file. Its deposits arrive in a bank account like any other.

## Accounting

| Address | What it does |
|---|---|
| `POST /api/account-checks` | Proves a sales account: its balance against the sales that have not arrived |
| `POST /api/bank-runs` | Compares a bank account in the ledger with the statement, line by line |
| `GET .../entries/netsuite` (also `sap`, `odoo`, `oracle`, `csv`) | The missing entries as a file |
| `GET /api/month`, `POST /api/month`, `/api/month/ID/decide` | What is finished, asking to close or reopen, and the second person's answer |

- A ledger is imported like every other file. A minus in the debit column takes back what was written.
- A deposit that arrived in part clears only that part. The difference is never written off by itself, except up to 1.00 of rounding.
- A proof that is older than a file or a run it depends on stops the month.
- Importing, proving and closing wait for each other, so a file cannot slip in half way.

## The person's own AI

Off until an administrator opens it. The browser holds the address and the key, one set for each person. The server sends only a sheet of totals, which the page shows, and refuses addresses inside the network.

## Screens and reports

- The pages are in English and Arabic. The button is at the top.
- One person needs one role. A person who works alone needs three sign-ins: administrator, preparer and reviewer.
- Every total opens the list behind it, and every record opens its original row.
- **Excel report** on a run gives a summary, a tie-out, and every difference, match, deposit, fee check and case. The file is refused if one total differs from the run.
- The source of the pages is in `frontend/`, and the ready pages are in `revenueos/web/`. Node.js is needed only to change them: `npm install`, then `npm run build` in `frontend/`.

## Security

- A person chooses their own password at the first sign-in. The administrator can give a new first password, change a role or stop an account, and the person's sessions end at once.
- An account is locked for 15 minutes after 5 wrong passwords, and a computer has to wait after 20. A session ends after 60 minutes without work.
- The program answers only to its own name, refuses requests from other sites, and does not open to a network without HTTPS.
- A refusal never repeats the value that was typed.
- A test tries every action with every role. A new action without a line in that test stops the tests.

## Tests

The tests need a few more packages: `.\.venv\Scripts\python -m pip install -r requirements-revenueos.txt`. PostgreSQL 18 must be installed.

`sh revenueos/tests/run.sh` runs all test files side by side. Each starts a temporary PostgreSQL server and deletes it. The installed server is not used.

`python revenueos/tests/screens.py` tries the pages in Microsoft Edge. It needs the `playwright` package.

`python -m revenueos.tests.performance.measure 100000` measures the whole journey, from import to restore. It stops by itself when memory is low. Results: `docs/SECURITY_AND_SPEED.md`.

## Not tested yet

- `Dockerfile` and `docker-compose.yml`: Docker is not installed on the development computer.
- Use over a network. The program accepts connections from this computer only, unless a web server with HTTPS stands before it (`docs/OPERATIONS.md`). That was not tried.
- An independent security test. It is needed before real customers use the program.
