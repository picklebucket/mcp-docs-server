---
title: Engineering Onboarding Guide
owner: platform-team
---

# Engineering Onboarding Guide

Welcome to Northwind Labs engineering. This guide covers your first two weeks. Your
onboarding buddy will check in daily during week one.

## Day 1: Accounts and access

Your manager raises an access request before your start date. On day one you should
receive invitations for:

- **Google Workspace** (email, calendar, Drive)
- **GitHub** organisation `northwind-labs` - accept the invite and enable two-factor
  authentication before you can see private repositories
- **Okta** single sign-on (SSO) for every internal tool
- **Slack** - join `#eng-general`, `#eng-help` and your team channel

If an invite is missing after 10:00 local time, post in `#it-helpdesk` with your
employee ID. Do not ask colleagues to share their credentials.

## Day 2: Development environment

All services run locally with Docker Compose. Install Docker Desktop, Python 3.12,
Node.js 22 LTS and the `nw` CLI:

```bash
brew install northwind-labs/tap/nw
# This is a comment, not a heading - the indexer ignores headings inside code fences
nw auth login
nw dev up
```

`nw dev up` starts Postgres, Redis and the API gateway. The first run downloads about
4 GB of images, so do it on a fast connection.

## Week 1: Your first pull request

Pick an issue labelled `good-first-issue` in the `platform` repository. Follow the
code review guidelines (`handbook/code-review-guidelines.md`): keep the PR under 400 lines, include tests, and request
review from your buddy. Merging your first PR in week one is the goal, not a rule.

## Week 2: On-call shadowing

New engineers shadow one on-call shift in week two. You will not be paged directly.
Read the incident response runbook beforehand and join the `#incidents` channel.
You join the primary on-call rotation after 90 days.

## Who to ask

| Topic                     | Channel / contact      |
|---------------------------|------------------------|
| Laptop, accounts, SSO     | `#it-helpdesk`         |
| Local environment issues  | `#eng-help`            |
| Payroll and benefits      | people-ops@northwind.example |
| Security questions        | `#security`            |
