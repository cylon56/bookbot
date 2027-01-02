# Dashboards in Fava

`bookbot init` writes starter dashboards into each new book: `books/<name>/dashboards.tsx`. The main file turns
them on with one line:

```beancount
2026-01-01 custom "fava-extension" "fava_dashboards" "{'config': 'dashboards.tsx'}"
```

They need the Python package [fava-dashboards](https://github.com/andreasgerstmayr/fava-dashboards) 2.0.3 or later.
It comes with the `fava` extra: `pip install "bookbot-ledger[fava]"`. Start Fava and choose "Dashboards" in the
sidebar:

```
fava --host 127.0.0.1 -p 5077 books/personal/main.beancount
```

Or, in the books folder, `bookbot fava`: it starts Fava on `127.0.0.1` only (port 5077, or the next free one; a
`--port` from 1024 to 65535), prints where, and opens the Dashboards page in your browser (`--no-browser` does not).
Ctrl+C stops it, and Fava with it (a SIGTERM too). `--book ID` picks the book when books.yaml has more than one.
`bookbot fava --read-only` serves Fava read-only: then nothing can change through Fava at all. That
turns off Fava's built-in editor (and its other ways to change a file) and the Bookbot page (its buttons run
nothing, not even a dry run). `--strict-port` makes a port that is taken an error: no other port is tried.
`bookbot shortcut --no-dry-run` puts a double-click launcher for your books on the Desktop (`docs/init.md`).

<p align="center"><img src="img/dashboard-overview.png" alt="The Overview dashboard of the demo book: number cards, net worth by month, income and expenses, spending by category, the largest expenses" width="880"></p>

## Open the books: `bookbot open` and `--household`

```
bookbot open                                        # open your books in the browser, and start them if needed
bookbot fava --household                            # the same server, in this terminal
bookbot fava --read-only --port 5078 --strict-port  # a server that cannot save, for a browser agent
```

With `--household`, the pages of bookbot can save. You see a preview in plain words, and you click. Fava itself is
read-only. With `--read-only`, nothing can save. Both serve Fava and the routes of bookbot (`/_bookbot/`) from one
process, on `127.0.0.1` only. `SECURITY.md` says what protects a save, and what does not.

`bookbot open` first asks the port (5077, or `--port`) who is there:

- Your books: it opens them in the browser.
- Nothing: it starts `bookbot fava --household` in the background, waits until it answers, and opens the browser. The
  server runs until you end it or restart the computer. Its log is `.ingest/household.log` (at most 1 MB, and one older
  copy).
- Another program, or another books folder: it says so and starts nothing.

**The first page.** `http://127.0.0.1:5077/` leads to the page that `dashboard-prefs.yaml` names (`view.home`), or to
Overview. The address of a book in Fava is its title. After a change of the title, an old bookmark still leads to the
same page. A title that is an address of Fava itself, such as "Static", gives `/book-static/`.

**When a page does not work**, open `http://127.0.0.1:5077/_bookbot/help`. bookbot makes this page itself, with no
dashboards and no Fava. It opens also when the pages, the settings or the books are broken. It says how your books are,
undoes the last change, and puts the standard pages back.

### The sidebar and the first page of Fava

`bookbot init` writes these lines into the main file, so that Fava opens the dashboards first and has a link to each
page in its sidebar. For a book that you have already, add them yourself. In place of `/home/`, write the part of the
address that Fava has for your book (its title in lower case, with `-` for each space):

```beancount
2026-01-01 custom "fava-option" "default-page" "extension/FavaDashboards/"
2026-01-01 custom "fava-sidebar-link" "Overview" "/home/extension/FavaDashboards/?dashboard=overview"
2026-01-01 custom "fava-sidebar-link" "Money flow" "/home/extension/FavaDashboards/?dashboard=money-flow"
2026-01-01 custom "fava-sidebar-link" "Transactions" "/home/extension/FavaDashboards/?dashboard=transactions"
2026-01-01 custom "fava-sidebar-link" "To sort" "/home/extension/FavaDashboards/?dashboard=to-sort"
2026-01-01 custom "fava-sidebar-link" "Accounts" "/home/extension/FavaDashboards/?dashboard=accounts"
2026-01-01 custom "fava-sidebar-link" "More charts" "/home/extension/FavaDashboards/?dashboard=more-charts"
2026-01-01 custom "fava-sidebar-link" "Data & Connections" "/home/extension/FavaDashboards/?dashboard=data_connections"
2026-01-01 custom "fava-sidebar-link" "Settings" "/home/extension/FavaDashboards/?dashboard=settings"
2026-01-01 custom "fava-sidebar-link" "Net worth" "/home/extension/FavaDashboards/?dashboard=net-worth"
2026-01-01 custom "fava-sidebar-link" "Spending" "/home/extension/FavaDashboards/?dashboard=spending"
2026-01-01 custom "fava-sidebar-link" "Income, expenses" "/home/extension/FavaDashboards/?dashboard=income-and-expenses"
```

The last three lead to the parts of More charts. A link of an older bookbot to Review or to Cash and cards still works.
`bookbot doctor` says when a household book lacks a line for one of the eight pages, and gives the lines for your book.

Then run `bookbot check.all`. The links do not follow a change of the title in plain `bookbot fava`. With `--household`
and `--read-only` they do.

## The settings: `dashboard-prefs.yaml`

This file is next to `dashboards.tsx`. It says how the dashboards look. It changes no entry of the books.
`bookbot init --household` writes one with these groups: Home, Food, Getting around, Health, Fun, Bills, Everything
else. A book with no such file has the defaults below.

```yaml
version: 1
view: {home: overview, simple: true, spending_includes_taxes: true}
accounts: []          # account, name, order, hidden
categories: []        # account, name, group
groups: []            # id, name, color
mixed_stores: []      # stores that sell many kinds of things: no automatic suggestion
cash: {account: Assets:Cash, untracked: Expenses:Cash:Untracked}
automation: {morning_check: false, time: "07:00", update_check: false}
```

| Key | What it is |
|---|---|
| `version` | The version of the form of this file: 1. |
| `view.home` | The id of the first page: a starter page (`overview`, `money-flow`, `transactions`, `to-sort`, `accounts`, `more-charts`, `connections`, `settings`), a part of More charts (`net-worth`, `spending`, `income-and-expenses`) or a custom page. An id that no page has gives Overview. |
| `view.simple` | `true`: the pages show the simple view ("The simple view" below). |
| `view.spending_includes_taxes` | `true`: taxes count as spending, on every page. Each total says "Taxes included" or "Taxes not counted". |
| `accounts` | For a bank, card or cash `account`: its `name` to show, its `order` (a whole number, 0 first), and `hidden: true` to leave it out. |
| `categories` | For an Expenses or Income `account`: its `name` to show, and the id of its `group`. |
| `groups` | An `id` (lowercase letters, digits and `-`), a `name`, and a `color`: `blue`, `orange`, `green`, `red`, `teal`, `yellow`, `purple`, `pink`, `brown` or `gray`. |
| `mixed_stores` | Names of stores that sell many kinds of things. bookbot suggests no category for them. |
| `cash.account` | The account of the cash in your wallet. |
| `cash.untracked` | The category for cash that you do not remember. The pages call it "Cash, not tracked", or the name that you give it in `categories`. |
| `automation.morning_check` | `true`: the bank check in the morning is on. It is off by default. |
| `automation.time` | The time of that check, such as `"07:00"`. |
| `automation.update_check` | `true`: bookbot asks GitHub once a day which versions of bookbot there are. It is off by default. |

- A category that no group names is in the group "Everything else".
- A name is one line of text, at most 60 characters. HTML, CSS (such as `margin: 0px` or `fill: red`) and a color
  value such as `#ff0000` are refused. "Kids: school" and "Flat #204" are fine.
- A file that bookbot cannot read, or one of a newer version, does not stop the pages: they use the defaults and show a
  banner. bookbot never writes over such a file. A key that is there two times, a key above with nothing after it, a
  file that says only `null`, and a file of more than 256 KB count as such a file too. An empty file is fine.
- bookbot keeps a key that it does not know, but it does not use it. A save writes the file in a fixed form, so a
  comment does not stay.

## The pages

| Page | What it shows |
|---|---|
| Overview | This month: what came in, what went out, what is left, and how many lines wait for you. Each month of the last 12, spending this month by category against a usual month, and the largest expenses. |
| Money flow | Where the money of a month or a year came from, and where it went, as one picture. "Show as a list" gives the same numbers as a table. A narrow window shows what came in as rows, and a picture of where it went. |
| Transactions | All transactions, with a search and filters: category, account, store, days, money in or out, waiting, and split bills. The newest or the largest first. The filters are in the address, so a bookmark and the Back button work. |
| To sort | The lines that wait for a decision, by store: a transaction with the flag `!`, or a line on an `Uncategorized` account. You sort many of them and save one time. |
| Accounts | Your bank accounts and cash, and your cards and loans, with your names and in your order (`accounts` in the settings), and the date of the last entry of each. The cash in your wallet, your net worth, and cash and what you owe by month. These lists have the accounts that hold only the operating currency. |
| More charts | Net worth: what you own, what you owe and your net worth by month, and each account now and 12 months ago. Spending: by category and month, this year against the same months of last year, and the largest expenses. Income and expenses: by month, with the savings rate, and income by source. |

A press on a card, a bar, a part of the picture or a row opens a dialog in the page, with the transactions behind the
number. A press on one of them shows it: the day, the name, the amount, what paid it, what the bank wrote, and the
category or the parts.

Each page begins with the same strip: **+ Add cash**, when your banks were checked, and your last change with **Undo**
or **Put it back** ("The strip at the top" below).

Net worth, Spending and Income and expenses were pages of their own in bookbot 0.6. Their old addresses
(`?dashboard=net-worth`, `spending`, `income-and-expenses`) lead to their part of More charts. Review is called To sort
now, and Cash and cards is called Accounts. Their old addresses (`?dashboard=review`, `cash-and-cards`) lead there.

Each figure follows Fava's filters (time, account, tag). "This month" is the month of the newest entry that the
filter keeps. Money flow and Transactions say it when the address has a time filter.

### Change a transaction in the browser

Open your books with `bookbot open`. Then the dialog of a transaction has fields:

- **Name.** Your own name for the store. What the bank wrote stays with the entry.
- **Category.** Search, or choose from the groups. When you sorted this store before, the dialog suggests that category
  and says why ("11 of 12 times"). It suggests nothing for a store of `mixed_stores`. "+ New category" asks for a name
  and a group, and says when you have nearly the same name already.
- **Always sort this store.** Off by default. It makes a rule from the text of the bank, for any card or only for this
  one. It changes no line that is in the books.
- **Split bill.** Type the amount of each part. The last part that you did not touch takes the rest, and "Fill
  remaining" gives the rest to the part that you are in. Amounts are positive, also for a refund. You can go on only
  when "What's left" is 0. The browser keeps the categories of the last split of a store, and never an amount.

"Look it over" shows in plain sentences what will change. "Save" saves exactly that, in one commit. The message after it
has **Undo**, and then **Put it back**. Undo takes back only that save: when something else changed since, it says so
and does nothing. The group of a new category is a setting of the pages, so it is saved in a commit of its own, before
the change of the books. Undo leaves it.

Some entries cannot change here: one in a closed month or year, in another currency, an investment, one between two of
your own accounts, and one whose parts go both ways. The dialog says why.

With `bookbot fava --read-only`, with plain `bookbot fava`, and when the server is gone, the pages show the same
numbers and have no button to change anything. Plain `bookbot fava` does not give the pages your settings: they use the
defaults, with names made of the accounts and the group "Everything else".

### To sort

The page asks bookbot for the lines, so it has all of them, also when the address has a time filter. The store with the
most lines comes first. For a whole store, or for each line of it:

- **Category.** When you sorted this store before, the page says where its lines went ("11 of 12 times").
- **Split.** The parts of a bill. For several lines with other amounts, the parts are percents.
- **Skip.** The line stays waiting. "Bring back" is at the end of the page.
- **Payment to my card** and **Between my own accounts.** Money that stays with you is no spending. Choose the other
  account. The page looks there for the same amount the other way, at most 10 days apart, and says when it is not there.
  Both sides meet in a transfer account (`Assets:Transfers:...`). A new one is opened when you have none for this.
  "Payment to my card" is not there for money that came in at a bank: such a line pays no card.
- **Cash from the bank.** The page asks what happened to it: "In my wallet", "Spent on one thing" or "I don't remember".
  "This was not cash" brings the category, Split and the two buttons above for such a line.

"Accept these suggestions" fills in the stores that bookbot knows well: at least 3 earlier lines, all in one category,
and not one of `mixed_stores`. It saves nothing.

"Look them over", at the foot of the page, shows in plain sentences all that will change. "Save" saves it in one commit,
and one Undo takes all of it back. One save takes 200 lines. With more, the first 200 are saved and the rest stays
ready. A choice that is not saved is still there when you come back from another tab, and the browser asks before it
loads the page again. When another tab or program sorted a line in the meantime, nothing is saved over it: the page says
so, and keeps your other choices.

### Cash and accounts

- **+ Add cash** is for cash that you spent. It asks how much, where, what for and when. You can split it. When the
  books have an entry with the same amount, at most 3 days apart, the page shows it, and you decide. When a withdrawal
  of the last 31 days was booked as spending already, the page says that the same money would count twice.
- **Cash in your wallet** is what your books say. With **Fix** you count your cash. bookbot books the difference as
  "Cash, not tracked", in one new entry.
- **Net worth** needs a starting balance for each account that has an entry. Until then, the pages show "Add your
  starting balances" in its place, here and on More charts. Say what your bank shows today, or count the cash in
  your wallet, and bookbot works out the start: one entry on the first day of the account, against
  `Equity:Opening-Balances`. For a new account that is 0.
- "On its way" is money between two of your accounts whose other side is not in your books yet.

### The strip at the top

- **Help** opens the page `/_bookbot/help`: how your books are, the last change, and the way back to the standard pages.
- **Banks checked** says how old the last good check is. A bank that was not checked with the others has its name there.
- **Last change** is the newest commit of your books, and Undo takes back that one: an edit, a sorted line, cash, a
  preference or an import. One that you made on these pages goes back with one press. For any other one, such as an
  import, bookbot first shows what goes back. A new bank connection or bank file source has no Undo, because it changes
  `sources.yaml`. The preview says so before you save.
- With `bookbot fava --read-only`, the strip shows only when the banks were checked.

### Money flow

- The picture goes from what came in, through your groups, to the categories. A group with one category in it has no
  part of its own.
- When more went out than came in, "Beyond money in" is the difference. When less went out, it is "Left over".
- Lines that wait are "Not sorted yet", whatever category they have for now.
- A category that got more back than it cost cannot flow backwards. It is money that came in ("Refunds"), and a
  sentence names it.
- When taxes do not count as spending, they are still in the picture, as "Taxes (not counted as spending)". What is
  left is always after taxes.
- A posting with no price in the operating currency is not in the picture, and a sentence says how many there are.
- The amounts are whole cents. The cards, the picture, the list and a query of the same days agree to the cent. (With a
  second currency, each category is rounded to the cent, and the totals are the sum of what you see.)

### For every person and every screen

- **The keyboard is enough.** Tab goes to each field and button, with a line around the one that has the focus. In the
  list of categories, type a part of the name, choose with the arrow keys, and press Enter. Escape closes the list
  first and then the dialog, and the focus goes back to where it was. A change that is not saved is never dropped
  without a question.
- **A screen reader** gets the name of each field, button and dialog, and hears the messages after a save. The picture
  of Money flow has the same numbers in "Show as a list".
- **On a phone, or at 200% zoom,** nothing scrolls sideways but a wide table or chart, in its own box. On a phone a row
  of a table is a name, its details below it, and the amount beside it: no amount is out of sight. The names of the
  colors of a chart are text above it, on as many lines as they need.
- **The buttons of a dialog** are at its foot, always in view. Only the form above them scrolls.
- Text has at least 15px, and what you press at least 44px. Texts have a contrast of at least 4.5:1, light and dark.
- When a save fails (the books are busy, a hook of git refuses it, a check fails), the dialog says so and keeps what you
  chose. Press **Save** again, or go back. When the computer stops in the middle of a save, the next start puts the
  books back as they were before it.

`scripts/browser_check.py` of the bookbot repo checks all of this in Chromium, with axe, on six books: the demo, an
empty one, one with 700 lines that wait, one with a closed year, and two with no settings or damaged ones. An automatic
check finds many problems and not all of them. CI runs it on Linux and macOS, and not on Windows. Tell us when a page
does not work for you.

### The simple view

With `view.simple: true`, the pages hide the accounting parts of Fava while the dashboards are open: the sidebar (with
the journal, the query page, the editor and the trial balance) and the filter boxes. No page and no dialog then links to
them. The style hides them and removes nothing. "Show accounting menu (experts)" at the end of Overview turns the simple
view off.

### Data & Connections

Each bank and each file that feeds your books, with the last good check, the date of the newest line, and what is wrong
with the one thing to do about it: a check that failed, a file that waits, a file that bookbot cannot read, a month with
no line, an account at the bank that is not in your books. For SimpleFIN it says how many checks of today are used
("3 of 6").

- **Check now**, for one bank or for all. bookbot shows what would come in: how many new lines, on which accounts, how
  many your rules sort, and how many wait. **Confirm** adds exactly those. SimpleFIN is asked one time, in the check, so
  a check that you do not confirm is used too. Each bank is a change of its own: when one fails, the others still come
  in, and the page names the one that failed. A check goes on when you go to another page or load it again.
- **Connect a bank (SimpleFIN).** Paste the setup token of SimpleFIN. bookbot uses it once and keeps the access in the
  keyring of your computer. Then choose the accounts (retirement and investment accounts start turned off), give them
  names, and look at the starting balances: "On Sep 1, 2026 you had $812.50. Right?" bookbot works them out of the
  balance of today and the lines of the last six weeks. When a step fails, go on from there: the token is not needed
  again. When SimpleFIN refuses the access later, "Connect it again" at that bank takes a new token for it.
- **Add a bank file.** Drop a CSV, OFX, QFX, QBO or QIF file, or choose one. For a bank that is there, bookbot looks at
  its lines. For a new one, say its name and what kind of account it is: bookbot opens a new account with that name. (Or
  choose an account that you have.) The preview shows it all before anything is saved. The account, its name and the
  bank are one change: when the save fails, nothing of it is in your books. A PDF or an Excel file is refused, with what
  to download in its place. A file that you do not use is removed within a day.
- **Automatic checks** are off until you turn them on. Then bookbot checks your banks once a day at the time that you
  choose, or as soon as the computer is awake after it, while your books are open in the background
  (`bookbot shortcut --sign-in`, `docs/init.md`). It adds new lines at the end of the import files and sorts them with
  your rules. It never changes a line that is there. When a check of the books fails, all of it goes back. It does not
  try again on that day. The page shows the last checks: when, what came in, what waits and what went wrong. On a day
  with a scheduled `bookbot pipeline.execute` there is no morning check, and the other way round (`docs/connectors.md`).

Undo does not take back a new bank: it is in `sources.yaml`, which no undo changes.

### Settings

- **Names and groups**: the names and the order of your accounts, the names, groups and colors of your categories, and
  the stores that sell many kinds of things. They are for the pages: no account in the books gets another name.
- **Recent changes**, in plain English, with Undo on the newest one.
- **Is everything OK?** What `bookbot doctor` says of your books and of this computer, the problems first, each with
  what to do.
- **Updates**: the version that you have, and the steps for a new one (`bookbot update`, `docs/init.md`). bookbot looks
  for one only when you press the button, or once a day when you turn that on.
- **For experts**: the accounting menu of Fava.

## How the numbers are made

- The pages use no account name of their own. They work by the roots `Assets`, `Liabilities`, `Income` and
  `Expenses`, and by the operating currency of the ledger (the first `option "operating_currency"`). In a chart by
  category, a category is the second part of an account name: `Expenses:Food:Groceries` is in "Food". Money flow and
  Transactions show each account. The names come from `dashboard-prefs.yaml`, else from the account.
- Spending is all of `Expenses`, with or without taxes (`Expenses:Taxes` and below): `view.spending_includes_taxes`.
  What is left, what is saved and the savings rate count all expenses, taxes too: saved = income less expenses.
- Other commodities (shares, funds, crypto, points). A balance is valued in the operating currency at the last
  price on or before the end of each month (a `price` entry, either way round). A commodity with no such price is
  left out, and More charts names it ("Not counted"). An income or expense line is converted at the price of
  its own date. A line in a commodity with no price is left out.
- A new book with no transaction yet: each page says so in a calm sentence ("No transactions yet. Import your first
  statement to see your numbers here."). fava-dashboards itself (2.1.0: its `v2_ledger` endpoint) answers such a book
  with an error, "no transactions found". It loads `dashboards.tsx` before it asks, so the starter pages put a book
  that begins and ends today in place of that one answer. The household server gives that one answer with the status
  200, so the console of the browser stays clean. Every other error still shows. `bookbot fava` sees an empty
  book too: it opens the main page of Fava and says "No transactions yet — import your first statement to see your
  dashboards."
- A table has one row for each posting. A receipt that is split over two categories is two rows, each with its own
  amount, and both open the same transaction. (The page Transactions has one row for each transaction.)

## Custom pages (no code)

A book can have pages of its own after the starter pages, with no code and no Node: a closed, data-only spec in
`custom-dashboards.yaml`, next to `dashboards.tsx`. An agent builds one with the owner (the MCP prompt
`build_dashboard`, the household skill `/books-dashboard`), or you run the operations yourself:

```
bookbot dashboards.list [--evaluate]                    # the starter pages and the custom pages
bookbot dashboards.save --json '{"page": {...}}'        # a dry run: the numbers of each panel
bookbot dashboards.save --json '{"page": {...}}' --no-dry-run --commit
bookbot dashboards.remove --id travel --no-dry-run --commit
```

On MCP and on the api surface a real write needs the word DASHBOARD. A page:

```yaml
pages:
- id: travel                     # 1 to 41 lowercase letters, digits and '-'; not a starter page id
  name: Travel & subscriptions   # one line of text, at most 60 characters; not a starter page name
  panels:                        # 1 to 12
  - kind: kpi_total
    title: Travel this year
    accounts: [Expenses:Travel]
    window: ytd
  - kind: monthly_trend
    title: Subscriptions by month
    accounts: [Expenses:Subscriptions]
    months: 12
    chart: line
    width: full
  - kind: top_expenses
    title: The largest travel costs
    accounts: [Expenses:Travel]
    window: last_12_months
    limit: 10
```

| Key | Values | Default | Used by |
|---|---|---|---|
| `kind` | `kpi_total` (a total), `monthly_trend` (one value per month), `category_breakdown` (by category), `yoy_comparison` (this year against the same months of last year), `top_expenses` (the largest single postings) | (required) | |
| `title` | one line of text, at most 80 characters | (required) | all |
| `accounts` | 1 to 20 roots (`Assets`, `Liabilities`, `Income`, `Expenses`, `Equity`) or account names | (required) | all |
| `window` | `this_month`, `last_month`, `ytd`, `last_12_months`, `all_time` | `ytd` | `kpi_total`, `category_breakdown`, `top_expenses` |
| `months` | 6, 12 or 24 | 12 | `monthly_trend` |
| `chart` | `bar`, `line` | `bar` | `monthly_trend` |
| `payee` | keep only the transactions whose payee (or, with no payee, narration) holds this text, in any case | none | all |
| `tag` | keep only the transactions with this tag (letters, digits, `_`, `-`; no `#`) | none | all |
| `limit` | 1 to 50 | 15 | `top_expenses` |
| `width` | `full`, `half`, `third` | `half` | all |

The file is plain YAML: one with anchors or aliases (`&` and `*`) is refused as a whole.

Any other key, an account that is not a name, a text with a line break, a control, an invisible or a bidirectional
character, a text with `<<<` or `>>>` (they mark the preview in the MCP question), or a tag with other characters is
refused. So is a panel that mixes Income, Liabilities or Equity with Assets or Expenses: they count with opposite
signs here, so their amounts would add up instead of netting (make two panels, or use Overview or More charts). A page
name needs at least one ASCII letter or digit, and two names may not give the same Fava link: fava-dashboards links a
page by its name with each other character as `-`, a run of `-` as `_`, in lower case (`Trips 2026` and `Trips-2026`
are the same link, and `More-charts` is the starter page). A page that you made before a starter page got its name
("Transactions", for example) still works: it has " (custom)" after its name. `window` is used by `kpi_total`,
`category_breakdown` and `top_expenses`, `months` and `chart` by `monthly_trend`, `limit` by `top_expenses`:
`dashboards.save` warns when a panel sets one that its kind does not use. Nothing of the spec becomes code or a query:
the queries are fixed texts, and the accounts, the payee and the tag filter the rows after the query.

The numbers. A panel counts the money that moved during its window (a flow: a change, not an ending balance). A
posting counts when its account is an account of the panel or below it, in the operating currency (converted at the
price of its date). A posting with no such price (a commodity or a currency with no `price` entry) is left out, and
the panel says so, in the dry run and in Fava, in the same words: "2 postings in GBP, HOOL left out (no price in
USD)". A book with no `option "operating_currency"` cannot have custom pages. Income, Liabilities and Equity count
with the sign changed, so money earned and an amount charged to a card are positive, like an expense. "This month"
is the month of the newest transaction. The category of a posting is the next part of its account below the account
of the panel (`Expenses:Food:Groceries` under `Expenses:Food` is "Groceries"; under `Expenses` it is "Food").
`bookbot.dashboards.custom.evaluate_page` computes the numbers in Python (the dry run shows them); the page in Fava
computes the same numbers in the browser. Fava's filters (time, account, tag) apply in Fava only.

How it gets into Fava. `dashboards.save` writes `custom-dashboards.yaml` and changes one line of `dashboards.tsx`:
the line between

```ts
// BOOKBOT-CUSTOM-DASHBOARDS-START
var CUSTOM_DASHBOARDS_JSON = "[]";
// BOOKBOT-CUSTOM-DASHBOARDS-END
```

which gets the pages as one JSON string (every character that could end the string or the script is escaped). The
custom-page code of the starter dashboards (`src/pages/custom.tsx`) reads it and checks it again. No other line of
the file changes, so your own edits stay. `dashboards.save` never changes a `dashboards.tsx` from before this slot
(bookbot 0.5): the yaml is saved and a warning says what to do. To add the slot, keep a copy of your file, then copy
the starter bundle of this bookbot (`bookbot/starter/dashboards/dashboards.tsx`) over it and save the page again; or
bring `src/pages/custom.tsx` and the `customPages()` line of `src/pages/index.tsx` into your own sources and build
again.
`changes.undo` does not undo a change of `dashboards.tsx` (it undoes data only): remove a page with
`dashboards.remove`.

## Change them

The file in your book is yours: `bookbot init` writes it once, and bookbot never replaces a file that you edited without
asking you. Two ways to change it:

1. Edit `books/<name>/dashboards.tsx` itself. It is one file for fava-dashboards 2.x: a kit (colors, formats,
   queries) first, then one block for each page, then the list of pages at the end. Fava reads it again when you
   reload the page. The choices (the roots, the tax accounts, the flag, the Uncategorized accounts) are at the top of
   the block `// src/pages/data.tsx`. The bundle has no comments: they are in the sources.
2. Edit the sources and build again. The sources are in bookbot: `bookbot/starter/dashboards/src/` (`kit/` and
   `pages/`). Copy them into your repo, change them, and bundle them into one file. This needs Node and npx:

   ```
   python -m bookbot.dashboards.build --entry mydashboards/pages --out books/personal/dashboards.tsx
   ```

   fava-dashboards reads one file and resolves only the imports `fava-dashboards` and `react`, so the build puts
   the kit and the pages into that one file. When `--kit` is omitted, it defaults to the packaged starter kit dir.
   A page imports the kit as `@kit` (from `--kit`) or `@bookbot-kit` (always aliased to the packaged starter kit dir,
   so downstream repos do not need to vendor a copy).

   Optional build flags (0.8):

   - `--minify`: minify whitespace and syntax without mangling identifiers (keeps `CUSTOM_DASHBOARDS_JSON` and the
     deterministic `{stamp}` `body_hash` intact).
   - `--pretransform-jsx`: transform JSX to `React.createElement` / `React.Fragment` at build time instead of
     preserving JSX for browser compilation.

   New formatting helpers in `@bookbot-kit/format` (0.8):

   - `units(commodity, value, maxDecimals?)`: adaptive decimal unit formatting (up to 8–18 decimals without `0.00`
     truncation); accepts a number or a plain decimal string.
   - `compactMoney(ccy, value)`: compact display for large figures (for example `compactMoney("USD", 245900000)`
     gives `"$245.9M"`).

   UI and server updates in 0.8:

   - **Live dark mode and calm charts:** `.bb-*` theme colors use CSS custom properties (`--bb-*`) responding live to
     `@media (prefers-color-scheme: dark)` and Fava `[data-theme="dark"]` / `color-scheme: dark` with no reload.
     `monthChart()` sets `animation: false`.
   - **Performance:** Overview uses a targeted waiting count (`waitingCount(ledger)` via `/_bookbot/waiting?limit=1`
     `total` or targeted BQL) instead of scanning all historical postings; `GET /_bookbot/bootstrap` returns
     `{session, prefs, categories, banks, history}` in one round trip; `/_bookbot/waiting` accepts `limit` up to `500`;
     the household server avoids repeated reloads across concurrent GETs after a save (keying loaded state by
     `(file_stamps, writes)`) and caches `slug()` `ledger.changed()` polling for 500ms; and Transactions memoizes its
     `<datalist id="bb-stores">`.
   - **Multiple operating currencies:** `Household._home()` uses `operating_currency[0]` when more than one
     operating currency is declared.

Check a change with the render check. It runs every panel against a read-only Fava, with no browser, and names each
panel that fails (an error, a rejected query, NaN, "undefined"):

```
python -m bookbot.dashboards.render --book books/personal/main.beancount
```

### Refresh the pages after an update of bookbot

The header of `dashboards.tsx` has the version of bookbot and a hash of the rest of the file. So bookbot knows if you
edited it. A custom page is not an edit.

- **You did not edit the file.** The next start of `bookbot fava --household` (or `bookbot open`) replaces it with the
  pages of the new version, in one commit of its own, with your custom pages. This works for the files of bookbot
  0.5.0, 0.6.0 and 0.6.1 too. bookbot leaves the old file when the books folder has other changes that are not
  committed, when another program holds the ledger lock, or when the checks fail. The help page then says why.
- **You edited the file.** bookbot leaves it. "Use the standard pages" on the help page replaces it, after a preview.
  Your edits go away, and Undo brings them back, byte for byte, also when you did not commit them (git keeps them under
  `refs/bookbot/pages/` in this folder). When other files have changes that are not committed, when git has a staged
  version of the pages that is not the one in the folder, or when the checks fail, nothing changes and the help page
  says why.
- **You took an update of the pages back.** The older pages stay until you choose "Use the standard pages".

To get the newer pages with no household server:

1. Commit the books folder, so that you can go back. If you edited `dashboards.tsx` by hand, keep a copy: step 2
   replaces those edits, and you bring them back yourself.
2. Copy the pages of the installed bookbot over the copy in the book. In the books folder, with the Python that has
   bookbot:

   ```
   python -c "import shutil, bookbot.starter as s; shutil.copyfile(s.DASHBOARDS, 'books/personal/dashboards.tsx')"
   ```

3. If you have custom pages (`custom-dashboards.yaml`, next to it), save one of them again with `dashboards.save`. The
   yaml holds all of them and did not change, and a save writes every page of it into the new file.
4. Reload the page in the browser, and commit.

To turn the dashboards off, remove the `fava-extension` line from the main file.

With no Fava at all: `bookbot view` writes one read-only HTML page with the same kind of numbers and every custom
page, and `bookbot export` writes a summary for a CPA (`docs/export-and-view.md`).

## For the maintainers of bookbot

The bundle that `init` copies is `bookbot/starter/dashboards/dashboards.tsx`. After a change of its sources, build
it again and commit both:

```
python -m bookbot.starter.build_dashboards          # needs Node and npx
python -m bookbot.starter.build_dashboards --check  # exit 1 when the bundle is out of date
```

A test checks that the bundle is a fresh build of the sources (it skips without Node), and one runs the render
check on the demo book.
