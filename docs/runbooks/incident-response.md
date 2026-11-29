# Incident Response Runbook

Use this runbook whenever a customer-facing service is degraded or down, or when a
security event is suspected.

## Severity levels

| Severity | Definition                                              | Response time |
|----------|---------------------------------------------------------|---------------|
| SEV1     | Full outage or data loss affecting many customers       | 15 minutes    |
| SEV2     | Major feature unavailable or severe performance issues  | 30 minutes    |
| SEV3     | Minor degradation with a workaround                     | Next business day |

When in doubt, declare the higher severity. It is cheap to downgrade.

## Declaring an incident

1. Run `/incident declare` in Slack. This creates a dedicated channel, starts a
   timeline and pages the on-call engineer through PagerDuty.
2. Assign an **Incident Commander** (IC). The IC coordinates; they do not debug.
3. Assign a **Communications Lead** for SEV1 and SEV2 incidents. They update the
   public status page at least every 30 minutes.

## During the incident

- Stabilise first, find the root cause later. Rolling back the last deployment is
  usually the fastest mitigation: `nw deploy rollback <service>`.
- Write every action and observation in the incident channel with a timestamp.
- If customer data may have been exposed, page the security on-call immediately and
  follow the Security Policy breach-notification procedure.

## Closing and postmortem

The IC closes the incident once the impact has ended and monitoring is stable for 30
minutes. Every SEV1 and SEV2 needs a blameless postmortem within **five business
days**, covering timeline, impact, root cause, and action items with owners.
