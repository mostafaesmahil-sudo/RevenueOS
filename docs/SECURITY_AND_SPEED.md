# Phase 8: Security, Speed and Backup

**Date:** 27 December 2026
**Data:** invented only

## 1. Accepted when

| Condition | Result |
|---|---|
| Security checks pass | Passed. A test tries 320 pairs of role and action. |
| A backup is restored on a clean database with the same totals | Passed, with 100,000 and 500,000 sales. Every table is compared. |
| Performance is measured and published | Section 2 |

All automatic tests pass. In a real browser, 144 pages in English and Arabic, on a wide screen and a phone, showed no error, and passwords, roles and stopped accounts were tried there too.

## 2. Speed

Seconds. Each size was measured once, with no other test running.

| Step | 100,000 sales | 500,000 sales |
|---|---|---|
| Import the sales | 11.22 | 59.91 |
| Import the provider file | 16.51 | 107.62 |
| Find the payment rule | 2.72 | 18.39 |
| Reconcile | 31.40 | 240.07 |
| Import the ledger | 11.61 | 91.56 |
| Prove the sales account | 9.27 | 126.66 |
| Compare the bank account | 0.08 | 0.14 |
| Open the run | 0.44 | 1.13 |
| A page of matches | 0.15 | 0.10 |
| Search one reference | 0.52 | 2.55 |
| Search an amount | 0.50 | 2.41 |
| A page of open items | 0.02 | 0.13 |
| The overview | 0.05 | 0.05 |
| The dashboard | 1.56 | 7.08 |
| The month's list | 1.39 | 6.92 |
| The Excel report | 9.81 | 63.12 |
| Back up | 7.04 | 22.42 |
| Restore and compare every table | 17.27 | 112.02 |

| Size | 100,000 sales | 500,000 sales |
|---|---|---|
| Files read, MB | 13.1 | 65.9 |
| Database, MB | 406 | 2,007 |
| Excel report, MB | 18.8 | 94.2 |
| Backup, MB | 22.6 | 112.2 |
| Most memory while importing and matching, MB | 383 | 1,543 |
| Most memory while reading, reporting and restoring, MB | 126 | 174 |
| Least free memory on the computer, MB | 2,147 | 472 |

| Were the planted problems found? | 100,000 sales | 500,000 sales |
|---|---|---|
| Sales missing from the provider's file | 200 of 200 | 1,000 of 1,000 |
| Different amounts | 100 of 100 | 500 of 500 |
| Sales matched | 99,700 | 498,500 |
| Deposits matched | 28 of 28 | 28 of 28 |

**Computer:** Intel Core i7-12650H, 16 threads, 16 GB of memory, of which about 3.0 GB was free, Windows 11, Python 3.13.9, PostgreSQL 18. The database and the program were on this one computer. The temporary database server saves faster than a real one, because it does not wait for the disk, so real imports can be slower.

## 3. What was added

| Area | Protection |
|---|---|
| Accounts | Own password at the first sign-in; new first password, new role or stop by an administrator, at once |
| Sign-in | Lock after 5 wrong passwords; wait after 20 from one computer; session ends after 60 minutes without work |
| Requests | Only the program's own name, own pages, right type and right size are accepted |
| Network | It does not open to other computers without HTTPS |
| Card numbers | Searched in files, file names, notes and evidence. A refusal never repeats the number. |
| Backup | Saved with the totals and a fingerprint of every table; compared after the restore |

## 4. Faults found and corrected

The work was read by a second, separate reviewer (an AI reviewer that did not see the first conclusions). These are the important faults from that reading, the tests and the measurements:

| Fault | Correction |
|---|---|
| A good backup could look different on a server in another time zone | Values are compared in one form. Tested with a server in another country's settings. |
| A failed restore left an empty database that blocked the next try | It is removed, and a second try is tested |
| Card numbers were missed in Word tables, packed e-mails and attached files | Each of these is now opened and searched |
| A real card number was missed beside two ordinary references | One is enough in a short list |
| Some Saudi account numbers (IBAN) were refused as card numbers | Real account numbers are recognised. 4,000 were tried. |
| Two administrators could stop each other at the same moment | One waits for the other |
| A sign-in could survive a password change made at the same moment | The password is checked again when the session starts |
| Going back to an older version let stopped people in again | They stay stopped |
| Dates could not be read on a server with another date setting | The program asks for one form |
| The search for a reference took 9.7 seconds with 500,000 sales | It finds the record first, then its match (2.55 seconds) |
| A refusal repeated what was typed, including a password | It names the field only |
| The Excel report was slow | A new writer. Every total is still checked against the run. |
| A deposit that arrived in part was booked with the missing part as a loss | Only what arrived is cleared; the rest stays on the sales account |
| A proof made before a later file still let the month close | A proof older than its files or its run stops the month |
| A sale paid more than 15 days later was counted twice in the account | It is followed to the earlier run |
| A minus in the debit column of a ledger was read as a plus | The sign is kept |
| A changed column could be saved without a new check | The file must be checked again first |
| A wrong file could not be undone | It can be taken back, and nothing is deleted |
| The filters of the overview did not reach the figures, because of a change in a library | They do, and a test now asks through the page's own address. Another test checks that every parameter listens to its own name. |
| Filters by branch showed the deposits of the whole company | Deposits and fees are hidden with those filters, and every link keeps the filter |

Two reviewers read the finished program: one the money logic, one access and the screens. Together they found 30 faults. All were corrected, and the cases on the money logic are now permanent tests (`test_books_review.py`).

## 5. Known limits

- About one in ten ordinary numbers with the length and first digits of a card also pass the card check, and are refused. In a file with more than ten such numbers, a few real card numbers may be missed.
- Pictures and PDF files cannot be searched for card numbers.
- Somebody can lock an account on purpose with wrong passwords, for 15 minutes at a time. Have two administrators.
- A backup is not encrypted.

## 6. Not tested

- Docker, and use over a network with a real certificate
- Many people working at the same moment
- Real files of a bank or a provider
- A screen reader
- An independent security test. It is needed before real customers.
