# Ledgerwise - Plan 1: Next Features (non-agentic)

Status: IN PROGRESS. Parts A, B, C and D are built and merged. Part E is partly built, in PR 5: company costs (overheads), tax tracking, repeating costs, monthly margin report and dashboard charts. Still to do in E: margins per project and per client.
Rule for every PR: at most 17 files, no inline scripts, money is Decimal, another company's record gives 404.

## Build order
1. Payment accounts module (part C below), because invoices and "landed" tracking depend on it
2. Ten months of demo data (part A)
3. Dashboard projection (part B)
4. Targets, shortfall alerts and notes (part D)

---

## A. Ten months of demo data
Goal: see the whole app working under real load.

- Extend the demo seed so it covers the past 8 to 10 months.
- Projects start on different dates and have different rates and billing patterns.
- Timesheets run daily for each assigned employee.
- Expenses cover every category, with a mix of approved, pending and rejected.
- Client invoices are issued monthly.
- Payments land on time, late, partly, or not at all. This gives a real mix of paid, partial and overdue invoices.
- Payroll runs every month, with leave, allowances and recoveries.
- Use generated data with realistic names, rates, seasonality and growth. A public name or company list can be used for flavour only.
- The seed must be safe to re-run and must never touch a real company's data.

## B. Dashboard projection
The dashboard stays company-wide (not per project). Add a projection panel.

- Shows the month-end expectation for invoices issued and for payments landed.
- Shows a range: low, expected, high.
- Calculated from:
  - invoices already issued or due this month
  - approved hours logged so far this month and the average daily pace
  - each project's rate and billing pattern
  - the run rate of the last several months
- If an admin has set a manual target for the month, show it next to the projection.
- Start simple. It gets better once part A gives enough history.

## C. Payment accounts and payment modes
Every client invoice records HOW the client will pay and WHICH of our accounts receives it.

New module "Payment accounts":
- Payment mode: local bank (Pakistan), Payoneer, Wise, US bank transfer, and others added later.
- Account profile: profile name, mode, currency, bank name, account title, account number or IBAN, routing/SWIFT where needed, notes, active flag.
- A company can have many accounts. One client can use a different account from another.
- Sensitive: account details are visible only to roles with a finance or payment-accounts permission. Numbers are masked in lists.

On client invoices:
- Add a "Payment account" field (and so the mode) when the invoice is raised.
- Show it on the invoice and PDF so the client knows where to pay.
- Payments are recorded against the account that received them.
- Keep the two invoice models separate. Approving a project expense still creates and emails the client invoice.

## D. Targets, "landed" tracking, shortfall alerts
Definitions:
- Invoiced = total invoices issued in the month.
- Landed = payments actually received in the company's accounts.
- These are tracked separately. Example: 100,000 invoiced, 85,000 landed.

Parts:
- Monthly target per company. An admin sets it by hand, or it is calculated from the projection.
- A scheduled job runs when a month closes and compares landed against target.
- If it is short, create an alert (for example "15,000 landed less than anticipated"), show it in the app, and email the admins.
- Admins can add a note on why it happened and set a status: open, explained, resolved.
- Who gets the email: anyone with the finance permission (confirm before building).

## E. Company overhead expenses (needed for margins and the agent's growth section)
Today expenses are mostly project expenses. A company also has its own running costs, and profit margin is only true once these are included.

- Add company-level expense categories: tax payments, rent and office, laptops and equipment, internet and utilities, software subscriptions, salaries and contractor payments, other.
- Support one-off and recurring costs (monthly rent, yearly subscriptions), with due dates.
- Tax tracking: tax due, paid, deadline, status.
- Profit margin views per month, per project and per client, after overheads and salaries.
- Charts for cost breakdown and margin trend on the dashboard.
- Salary figures follow the payroll rule: only HR and the company admin can see them.

## Questions for you to answer (write your answer under each one)

### Demo data (A)
1. Which industry should the demo company be? (IT services is my default.)
2. How many clients, projects and employees should the demo have? (Default: about 12 clients, 20 projects, 30 employees.)
3. Which currencies should the demo invoices use? (Default: USD mostly, plus some GBP, EUR, AED.)
4. Should the demo include deliberately bad cases (very late payers, rejected expenses, a client that never pays)? (Default: yes.)

### Projection (B)
5. If an admin has set a manual target, should the projection show it only as a comparison, or should the projection use it?
6. Should the projection be in invoiced amount, landed amount, or both side by side? (Default: both.)
7. Should the projection count hours that are logged but not yet approved? (Default: count them at a lower weight.)

### Payment accounts (C)
8. Which payment modes do you need on day one? (Local Pakistani bank, Payoneer, Wise, US bank transfer. Any others, such as PayPal, crypto or cheque?)
9. Can one invoice be paid across two accounts, or always one account per invoice?
10. Is the account attached to the client by default, with the option to change it on each invoice?
11. Which roles may see full account numbers? Others see them masked. (Default: admin and finance only.)
12. If a client pays in a different currency from the account's currency, who records the exchange rate and the fees?
13. Should bank fees and currency conversion losses be recorded as expenses automatically?

### Targets and alerts (D)
14. Should the target default to the projection when no manual target is set?
15. Alert on landed shortfall only, or also on invoiced shortfall? (Default: landed only.)
16. At what size of gap should an alert fire: any gap, or only above a percentage? (Example: more than 5 percent.)
17. Who gets the alert email: everyone with the finance permission, or only the owner/admin roles?
18. When is a month "closed" for the check: the last day of the month, or a few days later to allow late landings?
19. What statuses do you want on an alert? (Default: open, explained, resolved.)

### Overheads (E)
20. Which overhead categories do you want on day one? (Default: tax, rent, equipment, internet and utilities, software, salaries and contractors, other.)
21. Which country's tax rules should the tax tracking follow first? (Pakistan, US, or both?)
22. Should tax be a plain tracker (amount, due date, paid or not), or should it calculate the amount owed?
23. Who may add and approve company-level expenses?
24. Should recurring costs create entries automatically each month?

### General
25. Do you want this plan built in the order given (payment accounts, demo data, projection, alerts, overheads), or a different order?
26. Any rule on how many PRs per part? (Each PR stays at 17 files or fewer.)
