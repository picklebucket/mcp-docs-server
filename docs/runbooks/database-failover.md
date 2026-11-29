# Postgres Database Failover

Our primary Postgres cluster runs on a managed service with one primary and two
read replicas across availability zones. Automatic failover normally completes in
under 60 seconds. This runbook covers when automatic failover does **not** happen.

## Symptoms

- API error rate above 5% with `connection refused` or `too many connections`
- Replication lag alert on the `pg-replica-lag` dashboard above 30 seconds
- Health check `GET /healthz/db` returning HTTP 503

## Manual failover procedure

1. Confirm the primary is unhealthy from two sources (dashboard and `nw db status`).
2. Announce in the incident channel that you are starting a manual failover.
3. Promote the replica with the lowest lag:

   ```bash
   nw db promote --cluster prod-main --replica <replica-id>
   ```

4. The connection pooler (PgBouncer) picks up the new primary through DNS within two
   minutes. Restart the API pods if errors persist: `nw k8s restart api`.
5. Verify writes with the smoke test: `nw db smoke-test --cluster prod-main`.

## Afterwards

Recreate the lost replica so the cluster returns to three nodes, and record the
failover in the incident timeline. Never run a failover drill in production without
approval from the database owners in `#data-platform`.
