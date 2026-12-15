# Ledgerwise - Plan 2: Adding a useful financial agent to the system

Status: IN PROGRESS. Plan 1 is finished. Phase 1 (read-only chat with safe tools and the audit log) is built, in the `agent` app. Everything else below is still a plan.

## Goal
An AI assistant inside Ledgerwise that helps the owner or admin find data, explain it, predict, and prepare work. Other roles can use it too, but only for what their role already allows.

## 1. Guardrails (the most important part)
These are enforced in code, not only in the prompt.

- The agent has no database access of its own. It can only call tools, and each tool runs as the logged-in user.
- Tools reuse the existing permission checks, `visible_projects` and company isolation. If the user cannot see it on screen, the agent cannot fetch it.
- Another company's data is never reachable. Every tool call carries the company of the user.
- Sensitive data (salary, payroll, bank and payment account details) is tagged. It is only returned to roles that already hold that permission.
- Payroll and salary data is visible only to HR and the company admin. "Admin" here means the owner, CEO or managing director level. No other role gets it, through the agent or otherwise.
- Human in the loop: the agent never sends an email or changes a record by itself. It prepares a draft and asks for approval from an admin or HR. Only after approval does the system send it.
- Read-only at first. Any action (send an email, set a reminder, change a record) needs the user to confirm first.
- Every question and tool call is logged: who, when, which tool, what was returned. This also feeds the future auditing system.
- Answers say where the numbers came from, and show "not allowed" instead of guessing when access is denied.
- Rate limits and a monthly cost cap per company.
- Prompt-injection defence: text inside documents, invoices or emails is treated as data, never as instructions.

## 2. What it can do

### For the owner / admin
- Answer questions in plain English: "Which clients pay late?", "What was our margin last quarter?", "Who is on the bench?"
- Pull payroll, expenses, invoices, leave and project data from one prompt.
- Explain numbers: why landed revenue fell short, what changed since last month.
- Predictive analysis and what-ifs: "What if we hire two engineers?", "What if this client leaves?"
- Advice to improve invoicing: slow payers, invoices stuck in draft, unbilled hours, suggested payment terms.
- Draft the note on a shortfall alert for the admin to approve.
- Prepare reports and drafts: monthly summary, payment reminder emails, invoice descriptions.

### Reminders and watches set by the CEO
- "Email me if landed payments in a month fall below 60,000."
- "Tell me when client X pays."
- "Remind me every Friday of overdue invoices."
- Stored as rules, checked by a scheduled job, delivered by email and in-app notification. Creating a rule needs confirmation.

### Customer feedback
- Send clients a short feedback email after a project milestone or month end, about the project and the engineer.
- Collect replies, summarise them, and show them to the owner.
- Emails go out only after approval at first.

### Documents (RAG)
- Upload contracts, receipts, bank statements and policies.
- The agent searches them and answers with the source shown.
- Match bank statement lines to invoices and payments.
- Documents inherit permissions: a user only searches documents they may open.

### Other roles
- Employee: own timesheets, leave balance, payslips, "how many leave days do I have?"
- Manager: own team and projects.
- HR: people and leave data.
- Finance: invoices, payments, expenses.
- The tool list the agent sees is built from the user's role, so it never even knows about tools the user cannot use.

### Company growth section
A dedicated page, built mostly from the agent's analysis, for admins.

- Suggestions on how this specific company can grow, based on its own numbers.
- Financial problems it spots: slow payers, falling margin, rising costs, cash gaps, too much dependence on one client.
- Overheads tracked and analysed (these come from the expense categories in Plan 1, part E):
  - tax collection and tax paying (dues, deadlines, late-payment risk)
  - rent and office costs
  - laptops and equipment
  - internet and software subscriptions
  - salaries and contractor payments
- Profit margins per month, per project and per client, after all of the above.
- It must be visual, not only text: charts for margin trend, cost breakdown, revenue vs cost, and cash flow. The agent explains the chart, and the chart is always shown beside the explanation.
- Each suggestion shows the numbers behind it, so the admin can check it.
- Admin-only. Payroll-based figures follow the payroll rule above.

### Market insights and leads module
A separate module that adapts to the kind of company using Ledgerwise.

- Each company sets its industry (IT / software, electrical, civil works, and so on).
- The agent gives market analysis for that industry: which segments are growing, demand, pricing trends, and what competitors charge.
- It suggests useful leads: types of clients, companies, or opportunities worth contacting. These are suggestions to review, never sent automatically.
- Content is written for the industry. An IT company sees IT insights, an electrical company sees electrical ones, a civil works company sees civil works ones.
- Sources are shown with every insight. Uses web search and public data. It must not invent leads or figures.
- Contacts and outreach drafts need human approval, same as every other email.
- Open question: which data sources and how often it refreshes.

## 3. More ideas for later
- Tax calendar and reminders: filing dates, advance tax, withholding, with amounts estimated from the books.
- Subscription and tool audit: finds unused or duplicate software costs.
- Equipment register: laptops and devices, who has what, when they are due for replacement.
- Rent and contract renewals: warns before they end and compares prices.
- Client concentration risk: warns when one client is too large a share of revenue.
- Pricing advice: suggests rate changes using margins and market insight.
- Hiring plan: works out when the company can afford another hire and what it does to margin.
- Break-even view: how much must land each month to cover all costs.
- Scenario planner: lose a client, win a client, raise rates, with charts.
- Goal tracking: the owner sets yearly goals, the agent reports progress each month.
- Budget vs actual per category with alerts.
- Multi-currency exposure: warns about currency swings when invoices and costs are in different currencies.
- Anomaly detection: duplicate expenses, unusual hours, invoices with no matching timesheets, approvals that skip the usual pattern. This is the bridge to the auditing system.
- Cash-flow forecast: expected landing dates by client based on payment history.
- Utilisation and bench report: who is under-billed, which projects burn hours without invoices.
- Project health: hours burned against budget, early warning.
- Rate and margin advice per client.
- Leave and payroll clash warnings before a payroll run.
- Weekly digest to the owner, written by the agent.
- Bank integration (later): read-only bank feeds to confirm money has really landed, and auto-match payments to invoices.
- Voice or chat on mobile for quick questions.

## 4. How it would be built
- Chat panel in the app, backed by a Django endpoint.
- A tool layer: small, typed functions (get_invoices, get_payroll_summary, get_projection, search_documents...). Each calls existing services and checks permissions.
- An LLM with tool calling, model choice kept behind a setting.
- RAG: document store with embeddings, filtered by company and permission.
- Background jobs for reminders, watches and feedback emails.
- Audit log table for every agent request.
- Evals: a test set of questions per role, including "must refuse" cases, run in CI.

## 5. Suggested phases
1. Read-only chat with a few safe tools (invoices, expenses, projections) and the audit log.
2. Role-aware tools across payroll, leave, projects. Guardrail tests.
3. Reminders and watches, with approval and email.
4. RAG over documents.
5. Customer feedback emails (draft, then approval).
6. Company growth section with charts.
7. Market insights and leads module.
8. Anomaly checks and auditing hooks.
9. Bank integration.

## Decisions made
- LLM provider: Gemini first. Anthropic and OpenAI are also supported, and the provider and model are switched only in `.env` (`AGENT_PROVIDER`, `AGENT_MODEL`, `AGENT_API_KEY`). The key lives only in the real `.env`, never in the repo.
- Data sent to the provider: summaries and totals only. No per-person pay and no bank or account details (tools never return them, and a redaction step strips those keys as a safety net).
- When access is denied the agent says plainly that the user is not allowed to see it.
- First version has both a chat panel and fixed buttons/pages. The chat panel with ready-made question buttons is built; fixed insight pages come next.
- Payroll and salary: visible only to HR and the company admin (owner, CEO, managing director level).
- The agent never sends emails itself. Admin or HR must approve each one.
- Growth numbers must be shown as charts, not only described.
- Market insights follow the company's industry.

## Questions for you to answer (write your answer under each one)

### Model and data
1. Which LLM provider do you want? (You said you will decide later.)
2. Is it fine to send company data to an outside provider, or must some data stay inside your own servers? (Salary and bank details are the sensitive ones.)
3. Should each company be able to turn the agent off entirely?
4. Should there be a monthly cost cap per company? If yes, who pays: you, or the company?

### Roles and guardrails
5. Which roles exist today that should get the agent? (Owner/admin, HR, finance, manager, engineer. Anyone else?)
6. What exactly can managers and engineers ask? (Default: only their own team, projects, timesheets and leave.)
7. Should finance see payroll totals (not per person) for margin work? Payroll per person stays HR and admin only.
8. Who approves an agent draft: the admin, HR, or either? Does it depend on the type (client email vs. employee email)?
9. Should the agent be able to say "you are not allowed to see that", or should it just say it has no data? (Default: say it is not allowed.)
10. How long should we keep the agent's audit log?

### Reminders and watches
11. Who may create reminders: only admins, or any user for their own data?
12. Where should reminders be delivered: email, in-app notification, both?
13. How often should watches be checked: hourly, daily?

### Customer feedback
14. What should the feedback email ask? (Rating, free text, both?)
15. After which event: project end, monthly, or after each invoice?
16. Should the engineer see the client's feedback about them? Who else?
17. Do clients need an unsubscribe option, and do you need consent rules for any country?

### Documents and RAG
18. Which documents should the agent read first: contracts, receipts, bank statements, invoices, policies?
19. Are some documents more sensitive than others? (For example employee contracts.)
20. Where should files be stored: your own server, or a cloud bucket?
21. Should the agent read scanned documents (OCR), or only text PDFs and spreadsheets?

### Company growth section
22. Which numbers should the growth page chart first? (Default: margin trend, cost breakdown, revenue vs cost, cash flow.)
23. Is the agent only advising, or should some advice turn into tasks that someone owns?
24. How far back should it look for trends: 6 months, 12 months, all history?
25. Should it compare the company against any benchmarks, or only against itself?

### Market insights and leads
26. Which industries must be supported first? (IT, electrical, civil works. Any others?)
27. Which data sources are acceptable: web search only, paid market reports, government data, your own CRM?
28. How often should insights refresh: weekly, monthly?
29. Are leads only company names and types, or also named contacts? (Named contacts need care with privacy rules.)
30. Where do approved leads go: a list inside Ledgerwise, or exported to another tool?

### Banking
31. Which banks or services would you integrate first? (Local Pakistani bank, Payoneer, Wise, US bank?)
32. Read-only bank feeds only, or ever allow the agent to start payments? (Default: read-only, always.)

### Build order
33. Is the phase order in section 5 right, or do you want the growth section or the market module earlier?
34. Should the first version be a simple chat panel, or a set of buttons and pages with chat later?
- Monthly cost cap per company?
