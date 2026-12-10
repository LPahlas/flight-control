#!/bin/sh
set -eu

if [ ! -s "$PGDATA/PG_VERSION" ]; then
    until pg_isready -h db -U "$POSTGRES_USER" -d "$POSTGRES_DB"; do
        sleep 1
    done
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
