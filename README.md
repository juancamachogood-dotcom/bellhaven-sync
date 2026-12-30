# Bellhaven Sync

Bellhaven Sync compares a fictional senior living operator’s public directory with a sandbox CRM. It helps a reviewer spot facilities under the wrong parent, missing accounts, duplicates and outdated details. Python handles matching and a local SQLite database stores evidence and decisions.

**The daily job only reads from the CRM.** A reviewer can inspect each proposal in the local web app. Approval triggers a fresh check of the account and billing data, a write through the API and a read-back to verify the result. Rejections stay in SQLite.

## How it works

| Stage | What to look for |
| --- | --- |
| [Collect](pipeline.py) | Scrape the directory, validate CRM pagination and replace the local snapshot in one transaction. |
| [Match](matching.py) | Compare six normalized fields. Check the parent only after matching, since a wrong parent is one of the errors the app needs to catch. |
| [Propose](proposals.py) | Separate cosmetic changes from ownership changes. Preserve accounts with both revenue history and open receivables during an ownership transfer. |
| [Review](review.py) | Show evidence and alternatives, save decisions and guard against stale or repeated approvals. |
| [Verify](audit.py) | Check the database, approved fields and ownership links after a refresh. |

You can run the tests offline without a CRM token. Fetching live data requires an assessment sandbox token. The repository excludes credentials, CRM snapshots and review history.

## Run the app

Use macOS or Linux, Python 3.10 or newer, and SQLite 3.35 or newer. Open a terminal in this folder.

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m unittest -v
.venv/bin/python audit.py --refresh
.venv/bin/python review.py
```

Supply the personal CRM token at each hidden prompt, or export `BELLHAVEN_TOKEN` from a trusted local environment. Open [the review queue](http://127.0.0.1:8765/) in a browser. Use Ctrl+C to stop the server. To resume the same queue, run only the last command. Keep the SQLite file private and use a separate working directory per sandbox. The source archive excludes the database and decision history.

- **Review queue** shows the exact proposed changes, both source values, score breakdown, other candidate accounts, administrator evidence and billing values. Search by name, city or account ID. Review each item independently.
- **Approve & write** applies one displayed proposal. **Reject** records a local decision. Both actions are saved to History. The server never accepts a client-supplied CRM payload.
- **History** shows the original proposal and a verification link for each completed write. The assessment's own CRM browser includes the token in its URL. Keep the address bar out of screenshots and recordings.
- **All facilities** includes clean matches and cases where preserving the current fields is intentional. **Refresh sources** downloads fresh snapshots without CRM writes.
- **Check & resume** is for an interrupted, previously approved operation. Inspect the CRM before retrying. If a create outcome cannot be established, the server blocks another POST. Reconcile this manually before proceeding.

## Operating the daily job

`daily.cron` supplies an example for 06:15 local time. Adjust the working directory to the checkout. The file referenced by the cron entry should set `BELLHAVEN_TOKEN` and be readable only by its owner. The example is not installed automatically.

`audit.py --refresh` checks the directory counts, validates the account and contact pages, then publishes all inputs in one SQLite transaction. It recomputes the review queue and verifies previously approved fields against the refreshed snapshot. Use `audit.py` without arguments to inspect the saved snapshot offline. Run the same command twice to check decision persistence. Pending counts may change when the underlying data changes.

The following sections walk through the individual components. For routine use, run the commands above.

## Step 1 · Find the community pages

From this folder, set up Python once.

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
```

Run discovery and inspect the SQLite database.

```sh
.venv/bin/python discover.py
sqlite3 -header -column bellhaven.sqlite3 < check_links.sql
```

The script reads the public homepage and follows the directory's Next links. It checks the number of unique URLs against the directory count, then compares the combined set against the homepage total. If a count is missing or disagrees, inspect the site before refreshing the database. Either the site copy or the scraper could be out of date.

Each row in `discovered_links` records where a facility was linked. If two pages feature the same community, both rows matter as evidence. Use `SELECT DISTINCT facility_url FROM discovered_links` to visit each detail page once. A successful run replaces this table's contents in one transaction. This step does not contact the CRM.

## Step 2 · Extract addresses and care offerings

Use Python 3.10+ with SQLite 3.35+ for the `RETURNING` clause. Run discovery first when refreshing the website. The detail step reads the URLs already stored in SQLite.

### Follow one page through the parser

In this folder, start `.venv/bin/python`. Try this example in the Python prompt. It reads one public page and prints the parsed result without writing to the database.

```python
import requests
from discover import DIRECTORY
from details import fetch, parse_facility

url = DIRECTORY + "/bellhaven-meadows-of-findlay"
with requests.Session() as session:
    page = fetch(session, url)

print(page.select_one("dl.detail").prettify())
print(parse_facility(page, url))
```

Read the heading for the name. Each `dt` label describes the following `dd` value. The address has a line break before the city, state and ZIP. ZIP stays text so a leading zero survives. Each care badge contributes one label, even if it contains an ampersand.

### Run all pages

Leave the Python prompt with `exit()` and run these commands in the terminal.

```sh
.venv/bin/python details.py
sqlite3 -header -column bellhaven.sqlite3 < check_details.sql
.venv/bin/python -m unittest -v
```

The parser validates every page before saving. The database update runs as one transaction. If any page fails, stop there and investigate before using the previous results for matching. The tests use sample HTML and an in-memory database.

Running `details.py` also adds the phone column to older databases. It keeps the displayed formatting and stores missing phones as SQL `NULL`.

### Read the relationships

| Table | What one row represents | How duplicates are prevented |
| --- | --- | --- |
| `facilities` | A community page, address and optional phone | Unique facility URL |
| `care_offerings` | A care label shared by communities | Unique label |
| `facility_care_offerings` | A community offering one type of care | Primary key on both IDs |

In the initial run, Findlay and Erie each had two badges. The other 33 communities each had one. The join therefore produced 37 rows for 35 facilities. Count distinct facility IDs after joining to avoid double-counting.

The facility URL identifies a page locally. If it stays the same, a rename keeps the local ID. If the URL changes, the old row remains with `is_listed = 0` and the new URL gets its own row. A missing page alone does not prove a closure or sale. Filter on `is_listed = 1` for the latest successful detail run. Local IDs are separate from CRM IDs.

## Step 3 · Validate and save CRM accounts

```sh
.venv/bin/python crm.py
```

Enter the sandbox token at the hidden prompt, or supply it through the `BELLHAVEN_TOKEN` environment variable. Keep credentials out of the source code. The default command checks the pages in memory. To save the validated accounts locally and inspect them, run the following commands. Both modes use only GET requests to the CRM.

```sh
.venv/bin/python crm.py --save
sqlite3 -readonly -header -column bellhaven.sqlite3 < check_crm.sql
```

Each row in `crm_accounts` represents one CRM account, identified by the full `account_id`. Two accounts can share a name or address. The 18 API fields retain their source names. ZIP codes and account IDs stay text, blank parent references stay empty strings, and SQLite stores the boolean flag as 0 or 1. Billing amounts keep the integer values returned by the API.

The save replaces only the current local CRM snapshot in a single transaction. Empty results are rejected. If an insert fails, SQLite rolls back the entire refresh. The four website tables remain separate. Keep the database out of any shared code archive.

The first page sets the expected total. Each following page must agree with that total and have the expected page number, page size and row count. The extractor tracks the page where it first saw each account ID. A repeated ID can mask a missing record even when the row count looks correct.

If the pages disagree, the extractor logs the discrepancy and retries the entire read once. A second inconsistency stops the run. Distinct IDs with similar facility details remain available for matching. These checks cannot detect every concurrent update if the API changes data while keeping the same total.

To see the duplicate and retry cases offline, run `.venv/bin/python -m unittest -v test_crm`.

## Step 4 · Normalize values for comparison

Open `normalize.py` in VS Code. In the integrated terminal, run the walkthrough from this project folder after steps 1–3.

```sh
python3 walk_normalization.py
```

Press Enter for the next example, type a number from 1 to 5 to jump, or type `q` to exit. Use `python3 walk_normalization.py --all` for a single report. The program opens SQLite in read-only mode. It needs no token or network connection.

| Step | Check against the original values |
| --- | --- |
| 1 · Streets | In Owosso, split the street into words, abbreviate known words and rejoin them. The house number, direction and units still matter. Leave ambiguous abbreviations such as `Pk` alone. |
| 2 · Names | Compare the Grove City spellings of rehabilitation and nursing. Check that the two operators in Erie remain distinct. |
| 3 · Phones | Compare the website number with both Owosso accounts. A missing or unusable number on either side gives an unknown result. |
| 4 · ZIP codes | Keep the first five digits of a valid US ZIP or ZIP+4 as text. The conflicting Portsmouth ZIP codes must stay different. |
| 5 · Coverage | Count each listed facility once if any CRM row shares its nonempty street and ZIP. A shared address alone cannot establish which account represents a facility. |

The functions return comparison values without changing the source fields. A missing value is never evidence of agreement. Run `python3 -m unittest -v test_normalize` for the normalization tests.

## Step 5 · Generate candidate pairs

Run `python3 matching.py` to count the pairs in the local snapshot. Each listed facility is paired with every CRM account, including accounts with different ZIP codes or billing addresses. Each pair retains both source records and their full IDs. The generator yields one pair at a time. This step only reads SQLite and makes no match decisions.

`candidate_pairs` prepares each row once before entering the nested loops. For example, `account.street` holds the normalized street and `account.raw["billing_street"]` preserves the CRM value for review. City and state comparisons ignore case and extra whitespace. Prepared records exist only in memory for the current run.

## Step 6 · Inspect the scores

`python3 matching.py` groups pairs by score and the fields that earned points. Exact agreement after normalization earns 35 points for street, 25 for name, 15 for ZIP, 10 each for city and phone, and 5 for state. A disagreement earns zero. Missing or unusable values on either side appear as `None` in the breakdown and contribute zero. The maximum stays at 100. Parent ID is excluded because ownership can be stale.

The score measures agreement across fields. It is not a probability. For example, the street, city, state and ZIP can all describe the same address, and several CRM accounts can share it. Pair counts can include several accounts for a single facility. Run `python3 -m unittest -v test_matching` to check the scoring examples.

## Step 7 · Classify and propose

`matching.py` ranks candidates for each listed facility. The first check compares the two highest scores. A gap of 10 points or less sends the facility to manual review, even for a weak tie. Otherwise, scores of at least 85 are confident, 60–84 need review, and lower scores are unlikely. Confidence refers to facility identity. Every change still requires approval.

`proposals.py` compares current facility accounts across all operators. It excludes parent accounts, inactive duplicates and superseded ownership records. The exploratory score report also shows the original all-account comparison. Active CRM administrators provide extra evidence for the reviewer without changing the score.

| Situation | Suggested action |
| --- | --- |
| No credible candidate | Check again for an existing address and ZIP or a matching name and phone. If absent, propose a new account. A state-only tie still requires human review. |
| Same site, different name | Compare operators, administrators and care offerings. Show a proposed rename. Label equivalent spelling changes separately so they are easy to decline. |
| Conflicting billing data | Keep mailing addresses such as a PO box. Suggest a ZIP correction only when street, city, state, name and phone agree. |
| Strong duplicate evidence | Preserve the same-parent account supported by the website phone. A losing copy with no billing balances can be marked Inactive with a survivor ID and explanatory note. A previous operator at the same address alone is insufficient. |
| Tied plausible accounts | Propose Needs Review with a note rather than selecting a winner by database order. |
| Active Bellhaven child missing from the directory | Propose Needs Review and a note. Preserve the parent and billing history because absence does not establish a sale. |

The website can list several care offerings. The app retains every label and displays the full list. For new accounts the single CRM care field uses the first alphabetic offering, mapping Memory Support to Memory Care and Short-Term Rehabilitation & Nursing to Skilled Nursing. Review the proposed field before approval.

## Step 8 · Protect billing and verify decisions

For a parent change, the planner checks lifetime revenue and outstanding AR. If both exceed zero, CHOW preserves the original record. Approval creates a new account under the correct parent, verifies it, then patches only the old record's `chow_current_account`. A confirmed existing successor can be linked without creating another account. If either balance is zero, the direct move uses the existing account. The server rechecks live data before writing and verifies the result with GET.

SQLite records each decision under a stable fingerprint of the action, source URL, relevant original fields and proposed values. Refresh timestamps and candidate order do not affect that key. An unchanged rejection remains suppressed. A changed proposal can return. A lock serializes local refreshes and decisions. An approval is journaled before the first API mutation, and the created ID is saved before the second CHOW operation.

The sandbox does not offer an atomic two-account operation. A remote change between the last read and a write is still possible. Verification failures remain visible. The audit flags later changes to approved fields for investigation. There is no automatic delete, merge, retry loop or scheduled CRM write.

## Validation and limitations

The offline tests use synthetic accounts, in-memory databases and a simulated API. Coverage includes bad pagination, normalization, score boundaries, close candidates, approval enforcement, both branches of the billing rule, existing successors, lost POST responses, interrupted links and durable rejection. The original directory had 35 facilities and 37 care relationships. Missing records, stale operators, and mailing addresses justify manual review.

For larger datasets I would combine indexed lookups on several independent fields, retain uncertain cases, and measure errors against reviewed examples. A production deployment would also need reviewer authentication, shared audit storage and API-supported concurrency controls.
