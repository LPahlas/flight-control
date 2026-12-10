SET synchronous_commit = 'local';

SELECT format(
    'CREATE ROLE airline_replicator WITH LOGIN REPLICATION PASSWORD %L',
    :'replication_password'
)
WHERE NOT EXISTS (
    SELECT 1 FROM pg_roles WHERE rolname = 'airline_replicator'
)
\gexec

SELECT format(
    'ALTER ROLE airline_replicator WITH LOGIN REPLICATION PASSWORD %L',
    :'replication_password'
)
\gexec

SELECT format(
    'SELECT pg_create_physical_replication_slot(%L) WHERE NOT EXISTS '
    '(SELECT 1 FROM pg_replication_slots WHERE slot_name = %L)',
    'booking_standby',
    'booking_standby'
)
\gexec
