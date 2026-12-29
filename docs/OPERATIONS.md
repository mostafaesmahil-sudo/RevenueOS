# RevenueOS: Operations

For the person who installs RevenueOS and keeps it running. All commands are run in the project folder.

## 1. First installation

| Step | Command | Result |
|---|---|---|
| 1 | `.\.venv\Scripts\python -m revenueos setup` | Adds one database and two limited logins to your PostgreSQL server. The administrator password is used once and is not saved. |
| 2 | `.\.venv\Scripts\python -m revenueos admin` | Makes the organisation and its first administrator |
| 3 | `.\.venv\Scripts\python -m revenueos serve` | Starts the program. Open http://127.0.0.1:5720 on the same computer. |

After a new version of the program, stop it, make a backup, run `.\.venv\Scripts\python -m revenueos upgrade`, then start it again. `admin` and `setup` are not repeated.

## 2. People

- The administrator adds each person in **Setup, People**, with a first password. The person must choose their own at the first sign-in.
- One person has one role. The person who proposes a decision can never approve it.
- When somebody leaves, open their name and press **Stop this account**. Their sessions end at once, and their past work stays under their name.
- An administrator cannot stop their own account or change their own role, so one administrator always stays.
- Add a second administrator. There is no other way to help an administrator who forgot the password, or whose account somebody locks on purpose with wrong passwords.
- Going back to an older version of the program keeps stopped people out. A person who works in several organisations and was stopped in one is then stopped in all of them. Somebody who still has a first password no longer has to change it.

**Companies.** Choose the companies of each person in **Setup, People**. The database applies the choice itself, on every table that belongs to a company. Providers, calendars, payment methods and channels are shared by all companies.

**The seal of the history.** Every line of the activity log has a fingerprint, and the seals join them into a chain. On **Activity log**, open **Was the history changed?** and press **Check the history**. It finds a line that was changed, removed or written by another way. The owner of the database could rewrite the fingerprints too, so keep the number and fingerprint of the last seal outside the computer, for example after each month end.

## 3. Sign-in protection

| Protection | Value |
|---|---|
| Password length | 12 characters or more; the easiest ones are refused |
| Wrong passwords for one account | Locked for 15 minutes after 5 |
| Wrong passwords from one computer | Refused for up to 10 minutes after 20, for any account |
| Session without work | Ends after 60 minutes |
| Longest session | 10 hours |
| History | Failed sign-ins, locks, sign-ins, refused actions and password changes are recorded. Passwords are not. |

## 4. Backup

```
.\.venv\Scripts\python -m revenueos backup D:\Backups\revenueos-2026-12-26.backup
```

It makes two files. The second one, ending in `.json`, holds the number of rows, a fingerprint and the totals of every table, taken at the same moment as the backup. Keep both together.

- Make a backup every working day and before each upgrade. Windows Task Scheduler can run the command.
- Keep one copy on another computer or disk.
- **A backup holds all the data and is not encrypted.** Keep it in a place only you can open, such as an encrypted disk.
- An existing backup is never replaced.

## 5. Restore

Restore on a server that has no RevenueOS database:

```
.\.venv\Scripts\python -m revenueos restore D:\Backups\revenueos-2026-12-26.backup
```

1. A damaged or changed backup is refused before anything is made.
2. Every table is compared with the `.json` file.
3. If the restore fails, or one table is different, the new database and its two logins are removed. Nothing is left in the way of the next try.
4. The two logins get new passwords. People keep their own.

The command never replaces an existing database or connection. Try a restore every three months on another computer. A backup that was never restored is only a hope.

## 6. Use by several computers

RevenueOS answers this computer only. It refuses to open to a network without HTTPS, because passwords could be read on the way.

To open it, put a web server that provides HTTPS, such as Caddy, nginx or IIS, on the same computer, and set:

| Setting | Value |
|---|---|
| `REVENUEOS_NETWORK` | `https` |
| `REVENUEOS_NAMES` | The name people type, such as `recon.example.com`. Other names are refused. |

The web server must pass on the original name (the `Host` header) and the address of the visitor (`X-Forwarded-For`). **This way of working is not tested yet with a real web server or certificate.** Try it with invented data, and have it checked by a security specialist before real use.

`docker-compose.yml` opens the program to the same computer only. It is not tested.

## 7. What to protect

| What | Why |
|---|---|
| `.revenueos\connection.json` in your user folder | It holds the two database passwords. Setup lets only you read it. |
| The PostgreSQL administrator password | Its owner can switch every protection off |
| The folder `.revenueos\keys` in your user folder | It holds the keys of connected systems |
| Backups | They hold all the data, but not the keys of connected systems |
| The Windows account that runs the program | It can read the connection file |

**Connected systems.**

- The program only reads. Give it a user of the other system that can only read as well.
- A key is never written in the database, the history, the backup or an answer. On Windows it is encrypted for the Windows account that runs the program. On other systems the file can be read by that account only.
- After a restore on another computer, write the keys again. A NetSuite connection needs a new certificate.
- A key is used only for the address it was given for. When the address changes, it must be written again.
- Addresses must use `https`, except a system on the same computer. A system on your own network is allowed. When other people host the program for you, set `REVENUEOS_OUTSIDE_ONLY` to `1`, and only public addresses are allowed.
- The daily reading works only while the program is running.

## 8. When something goes wrong

| What you see | What to do |
|---|---|
| "The database is not set up yet" | Run `setup`, or `restore` with your last backup |
| "Too many attempts" | Wait 10 minutes, or start the program again |
| A person cannot sign in | Wait 15 minutes, or let an administrator give a new first password |
| "This name does not belong to RevenueOS" | Open the exact address above, or add the name to `REVENUEOS_NAMES` |
| "The system refused the key" | The key ended or was changed. An administrator writes the new one in **Setup, Connected systems, Change** |
| "The key of this connection is not on this computer" | The data came from a backup. Write the key again |
| An import stopped half way | Import the file again. A half import leaves nothing. |
| "Something went wrong" | The window of the program shows the technical reason, without values |

## 9. Card data

- Files with full card numbers or security codes are refused at import. Nothing from them is stored.
- Notes, reasons, file names and evidence files are searched for full card numbers and refused. This covers Excel, Word, CSV, text and e-mail, with the Excel, Word and text files attached to an e-mail.
- **Pictures and PDF files cannot be searched, also when they are attached to an e-mail.** Hide the card numbers in them first.
- About one in ten ordinary numbers that have the length and the first digits of a card also pass the card check, so an innocent reference can be refused. Remove it, or keep its last four digits. Bank account numbers (IBAN) of the Gulf and nearby countries are recognised and accepted.
- In a file with more than ten such numbers, a few real card numbers among many references may be missed.
- One full card number alone in a long description column of an import may be missed. Ask the bank or the sales system for files with only the last four digits.

## 10. Space

- The program stores the rows of the files, not the files. **Setup, Data and storage** shows the size of each part.
- A run repeated for the same company and period keeps its details. To remove the details of runs that a newer one replaced:

```
.\.venv\Scripts\python -m revenueos tidy 30
```

- It asks first, and touches only runs older than the given days. Runs with a decision, a claim or a proved account are always kept in full. Totals, files, records and history stay.
- Make a backup before it. Nobody can work during the minute it needs.

## 11. The AI place

- It is off. An administrator opens it in **Setup** for AI on this computer only, or for any address.
- Only totals are sent: no rows, names, references, cards or account numbers. The page shows the exact text.
- The key stays in the person's browser. The program records the address that was asked, never the key, the question or the answer.
- With "any address", the totals leave your computer. Decide it like any other sharing of company figures.
