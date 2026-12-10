# Airline service setup

The airline is started from the repository root with Docker Compose. Install
Docker Desktop, start its Linux engine, and run:

```powershell
docker compose up --build
```

Wait for the `airline` service to become healthy. The API listens at
`http://localhost:8080`; it does not require an API key. The traveler website
is at `http://localhost:8080/ui/`. PostgreSQL stores booking data in named
volumes, and the first startup loads the 2027 and 2028 flight schedules.

For the full Windows setup, same-seed Flight Control test commands, one- versus
two-shard search comparison, scaling controller, and failover experiments, see
the [repository README](../README.md).

## Cluster layout

- The API coordinator routes catalog searches by flight year. With the
  2027–2028 catalog, the default two-node layout places one year on each shard.
  Additional nodes hold read replicas of years so searches can be spread
  across them.
- Holds, confirmed bookings, and seat locks use one PostgreSQL booking
  primary. Its synchronous standby stores a full replica of that database.
- The default settings are in `cluster.toml`: catalog years and node counts,
  memory limits, scale rules, and replication mode.
- Catalog rebalancing writes a new generation before switching searches to it.
  The booking database is not split across catalog nodes.
- The included failover drill promotes the standby manually. It does not
  rebuild the old primary as a standby; use a new Compose project for each
  recorded trial.

## Useful local endpoints

| Endpoint | Purpose |
|---|---|
| `/health` | API and booking-database readiness |
| `/search?origin=BOI&destination=JFK&date=2027-05-04` | Search flights |
| `/admin/catalog/topology` | Active catalog shards and year ownership |
| `/admin/catalog/explain?origin=BOI&destination=JFK&date=2027-05-04` | PostgreSQL search plan |
| `/admin/cluster/metrics` | Recent API request times |
| `/admin/cluster/replication` | Current replication mode and standby state |
