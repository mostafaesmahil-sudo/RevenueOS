# RevenueOS: User Guide

For the people who use it every day. The same steps are inside the program under **How to do it**.

## 1. The idea

The program compares four sources. Each one is a file you already have.

| Source | It says | Needed columns | Better with |
|---|---|---|---|
| Sales system | What you sold | Date, amount | Reference, branch, channel, payment method, card, time |
| Card provider or gateway | What was paid by card, and the fees | Date, amount | Fee, VAT, net amount, settlement date, merchant number, terminal, reference |
| Bank statement | What arrived | Date, money in | Money out, balance, description |
| General ledger | What was booked | Date, debit and credit | Account code, document number, description |

The order of the columns does not matter, and the usual titles are known. When the program does not know the titles of a file, open **How the columns were read**, choose the row that holds them, and say what each column is. It remembers this for the next file of the same source. Excel (`.xlsx`) and CSV are read, in English or Arabic. The ledger can be an export from any accounting system. It is needed only for the accounting pages.

## 2. Who does what

| Role | Work |
|---|---|
| Administrator | Lists, people, data, the AI place |
| Preparer | Files, runs, cases, proposals |
| Reviewer | Approves or refuses what others proposed |
| Auditor | Reads everything, changes nothing |

One person has one role. Nobody approves their own work, so real work needs at least two people.

## 3. Prepare once (administrator)

Open **Setup, Lists**, and add in this order:

1. Your companies and their branches.
2. Bank accounts.
3. Card providers and payment gateways.
4. **Channels**, when one provider file holds several of them: which merchant number or terminal belongs to the shops, the application, the website or a marketplace.
5. Ledger accounts, when you want them proved: sales accounts, bank accounts, fees and VAT.
6. One source for each file you will add, such as "Statement, Bank A".

Then add your people in **Setup, People**. A person sees every company until you choose **Only these**. The choice applies at once, also while the person is signed in. An administrator always sees every company.

When one file holds rows of several companies, a person sees only the rows of theirs and not the totals of the file. A person cannot add a file that holds rows of a company they do not work for.

## 4. Every period (preparer)

1. **Files, Add files.** Choose all files together. The program says which source each file belongs to, reads the columns, and shows the rows it will not use, with the reason. Correct its choice if needed, and press **Check again** before you save.
2. **Reconciliation, New run.** Choose the company and the days. The window shows how far each file reaches and fills in the days that the sales and the card file both hold. You do not need to cut a file: a bank statement up to yesterday is fine.
3. The first time, open **Setup, Payment rules**, and let the program find how each provider pays: by day, batch or merchant, before or after fees, after how many days, and to which bank account. A reviewer approves the rule. Until then deposits are only suggested, and money that did not arrive is called "not seen yet", never lost. After the approval, make a new run.

**A comma in an amount.** `12,50` can mean twelve and a half, or it can be a mistake. When the file does not make it clear, the rows are refused until you choose, under **How the columns were read**.

**Cancelled sales and reversals.** A row marked void or cancelled counts as no money. A reversal takes the money back. When a file does not say clearly whether an amount came in or went out, the row carries a warning: look at it before you save.

**No fee column.** When a card file has only the amount and the net, the fee is the difference between them, and its VAT is still inside it. The entry then waits until a person says how much of it is VAT.

**A wrong file.** Open it under **Files** and press **Take this file back**. Nothing is deleted: its rows stay and earlier runs still show them, but new runs leave them out. Then start a new run. A file of a closed month cannot be taken back until the month is opened again.

### Read a system directly instead of its file (optional)

Your **sales system** and your **accounting system** can be read directly, so nobody exports their files. The bank statement and the card provider's file are still added as files. Nothing is connected until you do it, and files keep working beside it.

An administrator does this once, in **Setup, Connected systems**:

1. Add the source under **Lists** first (kind: sales system or general ledger). Then press **Connect a system**, and choose the source and the system.
2. Open **How to prepare it** in that window, and follow the steps in the other system. Give the program a user that can only read.
3. Press **Test**. It asks for the last seven days and saves nothing.

| System | What it reads | What to know |
|---|---|---|
| Odoo 19 or later | Posted ledger entries; payments at the till, or of the online shop | Odoo offers this only on some of its plans, and its key ends after three months at most. Write the new key under **Change**. |
| Odoo 14 to 18 | The same | Needs the name of the database and the user |
| NetSuite | Posted ledger entries | The program makes a certificate, and you give it to NetSuite. It ends after about two years. |
| Another system | Any system that gives its records as JSON at an address | After the test, you say which field is the date, the amount and the reference |

Then a preparer works from the **Files** page:

- **Bring the days** reads every record of the days you choose, 92 at most. It is checked, listed and kept like a file, and you can take it back like a file.
- **Each morning** brings yesterday by itself, while the program is running, and reads a few days before it again. Days that were missed are read the next time.

What is already here is not added again. If a record that was saved before was changed or removed in the other system, the program refuses the new reading, so nothing is counted twice. Take back the earlier file of those days, then bring them again. An empty or stopped reading saves nothing.

Do not add a file and also read the same days directly into two different sources. They would be counted as two sources.

## 5. Read the result

**All companies.** With more than one company, Overview opens with all of them together: the last run of each one, or one period that you choose. **Look at these first** lists the largest open points. Press a company to open its own page. Currencies are never added together, so choose the currency at the top. A company without a finished run is named and is not in the figures.

**Overview** of one company shows the sales, the match rate, what arrived, what may never arrive, the fees and any overcharge. Choose a company, period, branch, channel or provider at the top. Press any figure, day or name to see the rows behind it. The match rate counts the size of every amount, and says 100% only when nothing is open. Cash and delivery sales are shown apart, because no card file can prove them. Overcharge says **Not assessed** when there is no approved contract. With a branch or channel chosen, deposits and fees are hidden, because one deposit holds the sales of many branches.

| Word | Meaning |
|---|---|
| Matched | Proved by reference and amount, or approved by a person |
| Suggested | One likely answer that waits for a person |
| Timing difference | Not due yet, or on the edge of the period |
| No file for these days | Only one of the two files reaches this day. It is no difference |
| Unresolved variance | Different on both sides. Somebody must look. |
| Potential leakage | It should have arrived and did not |
| Confirmed loss | A second person accepted that it is lost |

**Excel report** holds the whole run. **This view in Excel** holds only what the filters show. **Print or PDF** makes a page to send.

**Which run counts.** You can run the same days as often as you like. **Reconciliation** says which run counts. The newest one counts for its days, and nothing is added twice. To use an older one, open it, press **Use this run**, and write the reason. In a closed month this is not possible.

**Check a run again.** Open **How it was made** and press **Check again now**. The program calculates the run from what it used at the time and compares every line. Files that came later do not matter.

## 6. Work on what is open

Each problem is a **case** with an owner, a status, notes and evidence. You can match by hand, claim an overcharge, or accept a small loss. A reviewer decides in **Approvals**, and the decision counts from the next run.

## 7. Prove the accounts

**The sales statement.** **Accounting, Sales statement** answers one question for any days you choose: what was open on the first day, what was sold, what was collected, and what is open on the last day. Every sale has its own line. A sale of December that the bank paid in January is in the closing balance of December, is in the opening balance of January, and leaves it on the day the money came. The closing balance of one period is always the opening balance of the next. **Statement in Excel** holds all the transactions, with live sums and the file and row of each.

It needs no ledger, only matched sales. Days that were never matched are not in it, and the page says how many sales that leaves out. Collected is before the fees; the fees, the VAT and the money received in the bank stand beside it. Money that is only suggested counts as open until a person says yes. When a part of a deposit arrived, its sales stay open and the part is taken off in one line.

**The sales account.** You booked sales of 100,000 and 90,000 arrived. The balance must be 10,000, and it must be the same 10,000 the program finds as not arrived. **Accounting, Sales accounts** compares the two and lists the reasons for any difference: a sale not booked or booked twice, fees not taken out, a receipt on the wrong account. When only a part of a deposit arrived, the rest stays in the balance until it comes. A rest that comes late is joined to its deposit however late it is, when the bank line quotes the batch number and the amount is exactly what is missing. Without that, both stay open and the account shows the receipt as booked without a collection. An equal balance is not enough: the opening balance, the sales and the collections must agree too, because two mistakes can cancel each other. A balance that is explained only up to an older date must be proved again, and the month list says so.

**The bank account.** **Accounting, Bank accounts** starts from the ledger balance, adds what is missing on each side, and must reach the statement balance. When the statement file has no balance column, type the balance yourself.

The same amount is matched by itself only within 3 days, and only when the numbers on the two lines do not disagree. Otherwise it is a suggestion. A difference that two people accepted has its own line, and is not counted as a fee.

**Entries to post.** The missing entries are shown with debit and credit. Take them as a file for NetSuite, SAP, Odoo, Oracle Fusion or any other system. Try one entry there first. For an account in another currency, the Odoo file is not made, because Odoo also needs the rate: use the general file. The program never posts by itself.

## 8. Close the month

**Accounting, Month end** lists what is finished and what is not. A preparer asks to close, with a reason for the items still open. Lines that are on the statement but not in the ledger, or the other way round, are listed with their number and amount even when the balances agree. A reviewer approves. After that no new file rows, no new proofs, no new runs and no decisions enter the month. A loss belongs to the month of its records, and a match to the month of its later record. When something must still be corrected, two people open the month again with a reason, or the correction goes into the next open month. Notes and evidence can be added at any time.

## 9. Space

The program stores the rows of your files, not the files. In a measured month, 100,000 card sales with everything around them took about 406 MB, and a backup of them 23 MB. When you repeat a run for the same period, the old details can be removed by the owner of the database with the `tidy` command. Totals, files and records stay. **Setup, Data and storage** shows the size.

## 10. Your own AI (optional)

It is off. An administrator opens it in **Setup** for AI on this computer only, or for any address. Each person enters their own address, model and key, which stay in their browser. Only totals are sent, and the page shows them. Its answer is an explanation, not a result: check it against the figures.

## 11. When you are stuck

| You see | Do this |
|---|---|
| "Suggested" on all deposits | Approve the payment rule, then make a new run. If the bank writes only the provider's name, or "transfer", add those words to the rule |
| "Another settlement or bank line with the same total fits as well" | Two deposits are equal. Look at the dates, then match them by hand |
| "Another branch" on a sale | The sale and the machine belong to different branches. Check the machine in **Setup**, or the sale |
| "...already here with another settlement day, fee or VAT" | The provider completed the payment later. Take the earlier file back, then add the new one |
| "...opens a quotation mark that is never closed" | Open the file at that line and remove the mark, or export it again |
| "The balance agrees, but the movements do not" | Read the reasons under it. Correct the ledger, add its file again, then prove the account again |
| Many sales "not at the provider" | Check that the provider's file covers the same days, and the same reference column |
| A file is refused as already stored | The same content was added before, perhaps under another name |
| A file or its columns were wrong | Take the file back, then add it again |
| Rows are rejected | Open the import to see each row with its reason. Correct the source file and add it again. |
| "The month ... is closed" | Two people open it again in **Accounting, Month end**, or record the correction in the next open month |
| "decision made later" in the month list | A decision was approved after the last run. Make a new run |
| A company or a file is missing | Ask your administrator which companies you may see |
| A deposit has no owner | Add the missing provider file, or its merchant number in Channels |
