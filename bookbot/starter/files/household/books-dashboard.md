---
name: books-dashboard
description: Build the owner's own dashboard page for the household books - ask what they want to keep an eye on, suggest a few panels (a total, a monthly trend, a breakdown by category, this year against last year, the largest items), show the numbers of the preview, then save only what the owner approves. Use it when the owner says "make me a dashboard", "I want a page for my travel", or types /books-dashboard.
---

# Build a dashboard page

Follow the skill `books-household`: plain words, bookbot tools only, no commands, no file edits. Building a page was
not among bookbot's measured household tasks.

1. `dashboards_list`: the pages the owner has. The starter pages stay; a custom page comes after them.
2. Ask in plain words what the owner wants to see. Suggest two to five panels, each one of:
   - a total (`kpi_total`) for a window: this month, last month, this year so far, the last 12 months, or all time;
   - a month-by-month trend (`monthly_trend`) over 6, 12 or 24 months, as bars or a line;
   - a breakdown by category (`category_breakdown`);
   - this year against last year, month by month (`yoy_comparison`);
   - the largest items (`top_expenses`), up to 50 rows.
   Each panel takes accounts of the books (a whole root such as `Expenses`, or an account such as
   `Expenses:Travel`; `review_list` gives the categories), and may keep only one shop (`payee`) or one tag. Never
   invent an account: a name that matches no account shows nothing, and the preview warns about it.
   A panel cannot mix Income, Liabilities or Equity with Assets or Expenses: they count with opposite signs, so the
   amounts would add up instead of netting. Make two panels (or point the owner to the Overview or Net worth page).
   A total is the money that moved during the window (a change, not an ending balance). "This month" is the month of
   the newest transaction in the books, not the calendar month.
3. Give the page a short id (lowercase letters, digits and dashes, such as `travel`) and a name with some plain
   letters or digits (Fava makes the link of the page from them). `dashboards_save` with `dry_run: true`: tell the
   owner the numbers of each panel from the preview, in a short table, and its warnings (a posting with no price in
   the main currency is left out; a setting that the panel does not use). Change it until the owner likes it.
4. When the owner says yes: the same call with `dry_run: false` and `commit: true`. The owner types DASHBOARD in the
   confirmation box. Then tell them to reload the Dashboards page in the browser (or open it with "My Books
   (Dashboards)").
5. To change a page, save it again with the same id. To take it away: `dashboards_remove` (a preview first, then the
   owner types DASHBOARD).
6. If the preview warns that the dashboards file has no slot for custom pages, the page is saved but Fava does not
   show it yet: tell the owner plainly, and that someone who helps with the computer can refresh the dashboards file
   (docs/dashboards.md of bookbot). Never edit that file yourself.
