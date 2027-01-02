# RevenueOS: Release Notes

## 1.9.0 (1 January 2027)

**The sales statement: opening balance, sales, collected, closing balance, transaction by transaction.** It is in **Accounting, Sales statement**, and in Excel with live sums. A sale of December that the bank paid in January is in the closing balance of December and leaves it in January. One matching rule changes, for late money (see below). No saved result changes, and the database stays as it is.

- The closing balance of a period is always the opening balance of the next one.
- The money received in the bank stands beside the collected sales, with the fees and the VAT between them.
- A table by month of sale shows how much of each month came in this period.
- The page says how many sales are left out because their days were never matched, and how much only waits for an answer.
- **Corrected in the sales accounts: the missing rest of a deposit is open until it arrives.** When only a part of a deposit came, the proof of the next month counted the rest as collected as soon as that month was matched. Now it stays in the balance. Proofs saved before keep their figures. If a part of a deposit was ever missing at the end of a month, prove the months after it again.
- **Late money is joined to its deposit, however late it is.** After a month or a year, the whole deposit or only its rest, in one line or in several. Three things must be true: the bank line quotes the batch number, the amount is exactly what is missing, and nothing else fits. If one of them is not true, both stay open and a person decides. A batch number that is used again belongs to the newer deposit.
- The late money is found from both sides: run the month of the sale again, or run the month in which the money came. It is counted once.
- The entry proposed for the bank stays right when the parts of one deposit are in two months. The first part carries the fees, and a later part only closes the rest of the sales account.
- Saved runs keep their results. This is matching engine 8: run a month again to use it.

## 1.8.0 (1 January 2027)

**A new look.** Every page opens on a black band with its title, and the work is on light paper. Orange marks the main button, the links and the open page. No figure, rule or file format changes, and the database stays as it is.

- **Red now means money that may never arrive.** It was orange, which is now the colour of the program itself. Green still means arrived, and blue means suggested.
- The heading row of the Excel reports is black instead of dark blue.
- For developers: two library numbers in `frontend/package-lock.json` were wrong in 1.7.0 and are correct again.

## 1.7.0 (1 January 2027)

**The program no longer says "final" or "proved" when another answer is possible.** An audit before release found nine faults. Each one is corrected and has a test that stays. The database does not change.

Some deposits that were final are now **suggested**. Old runs keep their results. Make a new run to get the new ones. **Check this run again** answers "made by an older engine" for a run from before this version.

Results:

- **An account is proved only when everything in it agrees.** Two mistakes could cancel each other, and the account was called proved because the balance was equal. Now the opening balance, the sales, the collections and the closing balance must each agree. Otherwise the page says so, and the month list asks for a reason. An account with sales but no ledger lines cannot be proved with a typed balance. The list, the dashboard and a new month-end check also apply this to proofs made before.
- **A CSV file with an open quotation mark is refused, with its line.** The rows after such a mark were lost without a word.
- **One bank line that fits two equal deposits is only suggested.** So is one deposit that fits two bank lines. When each has its own partner, they stay final.
- **A transfer, a loan, a salary or a refund is never a final deposit by its words.** A line that says only "settlement", "merchant" or "retailer" is also only suggested. The number of the settlement, a wording that such a number proved before, or the approved words of the provider still make it final.
- **The branch counts.** The same reference and amount in another branch is only suggested, unless the machine or the authorisation code is the same. When most pairs disagree about the branch, the branches are not compared: check the machines in **Setup**.
- **A payment that comes again with its settlement day, fee or VAT is not left out in silence.** The file is refused and says what to do: take the earlier file back, then add the new one.

Safety:

- **Dropped connections no longer stop the program on Windows**, nor do hundreds of open ones.
- **One very long cell or a strange evidence file no longer holds up everybody.**
- **Full card numbers are refused in more ways of writing them**: with an expiry date, dots, slashes or a letter in front, and under titles such as CardNumber, Card# and cc_num. One single card number under a title that says nothing about cards cannot be told from an ordinary reference, so it is not refused.

## 1.6.0 (29 December 2026)

**Your sales system and your accounting system can be read directly.** This is optional and off until an administrator adds it in **Setup, Connected systems**. Files work as before, and the bank statement stays a file. The way sales and deposits are matched did not change. The database gets one change, made by the program itself. Make a backup first.

- **Odoo** (ledger entries, payments at the till, payments of the online shop), **NetSuite** (ledger entries), and **another system** that gives its records as JSON.
- **It only reads.** What it reads is checked and kept like a file, with its original rows, and can be taken back.
- **Nothing twice.** A record that is already here is not added again. When a saved record was changed in the other system, the reading is refused with the reason.
- **Each morning by itself**, when a preparer asks for it.
- **Keys** stay on the computer that runs the program, outside the database and the backup.

New package: `cryptography`, which signs the questions to NetSuite. Install the requirements again when you upgrade.

**Not proved yet:** the connections were tested with invented systems on the same computer, built from the public guides of Odoo and NetSuite. They were not tested with a real Odoo or NetSuite account. Press **Test** first, and compare the first month with an exported file.

## 1.5.0 (28 December 2026)

**Figures you can defend, and results you can check yourself.** The way sales and deposits are matched did not change. The database gets one change, made by the program itself. Make a backup first.

Control:

- **A closed month takes no decision.** A match by hand, an accepted loss, a fee claim or a ledger match that touches a closed month is refused, on the screen and in the database. Two people can open the month again, or the correction goes into the next open month. A proposal that waited can still be refused. Notes and evidence can be added, and are marked **added after closing**. A month does not close while its last run is older than an approved decision, or while a fee claim waits.
- **People see only their companies.** In **Setup, People**, an administrator gives a person every company or only some. It applies at once to every page, report, file and address, and in the database itself. Everybody keeps every company until an administrator changes it.
- **Each day is counted from one run.** The list of runs says which run counts, and for which days. A person can choose an older one, with a reason. A later run replaces it again.
- **Check this run again.** Under **How it was made**, the program calculates a run again from the files, rules, contracts and decisions it used, and compares every line with what was stored. The answer is: the same, different (with the place), or made by an older engine.
- **Was the history changed?** On **Activity log**, the program checks the fingerprint of every line and shows the last seal. Keep it outside the computer.

Easier to trust:

- **Excel with formulas.** The Excel report of a run with live formulas, so you can follow every total.
- **Compare with my sheet.** Add the sheet you made by hand beside a run. The program shows what is only in one of them.
- **Where is my money.** One list of what each provider still owes, how late it is, and a message ready to send. The program sends nothing.
- **My view.** Hide or move the parts of the page, and keep filters under a name.
- **A new source from its file.** Add a file nobody has set up, and the program proposes its source. One workbook may hold several files.

What this version does not do: it does not post entries, consolidate companies, or match between companies.

## 1.4.0 (28 December 2026)

**Card terminals, self-service kiosks and terminal portals are matched by the number of each payment.**

- A payment number that the statement breaks into two words is put together again. A provider that pays every machine every day is matched payment by payment, not by the total of the day.
- When a sale does not carry the first number of its payment, the second one is used.
- A provider rounds a payment once, its file rounds the fee of every sale. When the number of the payment is quoted, the room for rounding grows with the number of sales, never above one cent for each. The difference is shown in the match.
- When most payments of the first or last day are larger than the card file, the file starts or stops in the middle of them. The rest is shown as **No file for these days**. One payment that is too large stays a difference.
- An old sale that the provider paid in this period is included, however old it is.
- An Excel file that a reporting tool wrote (Power BI, for example) opens. Before, some were refused as damaged although they were sound.
- More titles are known: "DOB" (date of business), "Day of ...", and those of kiosk and terminal portals. An empty column no longer takes the place of a full one. A time such as 93015 is read as 09:30:15.

A record now also keeps its time when the file writes it without colons. If a file from before this version is in the program, and a newer file holds the same days, take the old one back first.

## 1.3.0 (28 December 2026)

**Files no longer need to stop on the same day.** The database gets one small change, made by the program itself.

- The program reads how far each file reaches. What only one file holds is shown apart, as **No file for these days**. It is no difference, opens no case and is not in the match rate. A gap inside the days that both files hold is still a difference.
- **New run** shows how far each file reaches, and fills in the days that the sales and the card file both hold.
- A bank line that writes the terminal, the kind of card and the day in one word is understood. So one payment day in several lines, with its fees on other lines, is found to the cent.
- A card file that dates sales after midnight on the day before is understood at the end of the sales file too.
- A payment with a refusal as its answer counts when the file says it was settled, and the row is marked.

Files keep their place. To count refused but settled payments in a file that was added before, take it back and add it again. Then make a new run.

## 1.2.1 (28 December 2026)

**The file of an online payment gateway is read by itself.** No change to the database is needed.

- The number that the bank also knows (the acquirer reference number) is taken as the reference, before the gateway's own order number.
- In a column of answers from the bank, only an approved answer is a sale. Every other answer is a refused payment and counts as no money.
- A date and time written in UTC is moved to the clock of the shop's country, so a sale after midnight falls on the right day.

A file of this kind that was added before should be taken back and added again.

## 1.2.0 (27 December 2026)

**All companies on one page.** Overview opens with every company together when there is more than one. No change to the database is needed.

- Sales, match rate, money arrived, money that may never arrive, fees and overcharge for the whole group. Each figure is the sum of the companies' own pages. Currencies are never added together.
- **Where the deposits are now:** arrived, suggested, on its way, not seen yet, or may never arrive.
- **Look at these first:** the largest open points of all companies. Each one opens its own list.
- **Sales and money arrived**, for each day or so far.
- Companies side by side, then channels, branches, providers and bank accounts. The same view in Excel, and for print.
- A company without a finished run is named, and the page says when the companies cover different days.

## 1.1.0 (27 December 2026)

Corrections of the figures, found by a full review of 1.0.0. Each one has a lasting test. No change to the database is needed.

- **Reading files:** reversals and returned chargebacks keep their direction, cancelled sales count as no money, a fee is worked out from the net when there is no fee column, and a person can point at the title row of a file with unknown titles.
- **Sales to provider:** the same reference with another authorisation code and another terminal is only suggested.
- **Provider to bank:** a day with more refunds than sales is taken from the next deposits. Nothing is called lost before the way of paying is approved.
- **Ledger to bank:** the same amount more than 3 days apart, or with other numbers, is only suggested. A difference accepted by two people is no longer counted as a fee, and gets its own entry.
- **VAT:** a bank fee "including VAT" is split, and a fee whose VAT is not known waits for a person.
- **Month end:** open lines are listed even when the balances agree. A closed month takes no new run.
- **Overview:** the rate counts the size of each amount, sales that no card file can prove are shown, and overcharge says when nothing could be assessed.

**After the change:** results of older runs stay as they were. Make a new run to see the corrected figures. A file with reversals or cancelled rows that was added with 1.0.0 should be taken back and added again.

## 1.0.0 (27 December 2026)

First complete version. The trial and the examples use invented data only.

**Files:** Excel and CSV from any system, several at once, recognised by themselves; every row is used or explained. A file added by mistake can be taken back without deleting anything.

**Matching:** sales to provider, provider to bank. Several banks, providers, channels, gateways, currencies and companies. A channel can be paid through several banks, and can move from one to another.

**Fees:** charged against the contract, with VAT apart. Overcharges are proposed, claimed and approved.

**Cases:** each problem has an owner, notes, evidence and history. A second person decides.

**Accounting:** the sales account proved against the money still to arrive, the ledger against the bank statement, missing entries as files for NetSuite, SAP, Odoo, Oracle Fusion or any other system, and month closing.

**Overview:** by day, branch, channel, provider and bank account, with filters. Every figure opens its rows. Excel, print and PDF.

**People and security:** four roles, own passwords, full history, separation of organisations inside the database, tested backup and restore.

**Languages:** English and Arabic.

**Own AI (optional):** off by default, totals only, never decides.

### Not included

- Direct connections to banks or accounting systems. Files are taken in and given out by hand.
- PDF statements and old `.xls` files.
- Sending e-mail.
- Arabic for the program's explanation of a single item or match, and for the Excel report. They are in English.

### Not tested

Real company files, Docker, use over a network, many people at the same moment, a live import into an accounting system, and an independent security test.
