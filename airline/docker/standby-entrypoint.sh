#!/bin/sh
set -eu

# A promoted standby has no standby.signal. Preserve it across container
# restarts when the recovery drill has marked the data directory as promoted.
if [ -f "$PGDATA/.promoted" ]; then
    :
elif [ ! -s "$PGDATA/PG_VERSION" ] || [ ! -s "$PGDATA/standby.signal" ]; then
    until pg_isready -h db -U "$POSTGRES_USER" -d "$POSTGRES_DB"; do
        sleep 1
    done
    find "$PGDATA" -mindepth 1 -maxdepth 1 -exec rm -rf -- {} +
    export PGPASSWORD="$POSTGRES_REPLICATION_PASSWORD"
    pg_basebackup \
        --dbname="host=db port=5432 user=airline_replicator password=$POSTGRES_REPLICATION_PASSWORD application_name=booking_standby" \
        --pgdata="$PGDATA" \
        --wal-method=stream \
        --write-recovery-conf \
        --progress \
        --slot=booking_standby
fi

exec /usr/local/bin/docker-entrypoint.sh "$@"
