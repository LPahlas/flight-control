CREATE TABLE IF NOT EXISTS catalog_flights (
    generation INTEGER NOT NULL,
    flight_id TEXT NOT NULL,
    flight_number TEXT NOT NULL,
    origin TEXT NOT NULL,
    destination TEXT NOT NULL,
    departure TIMESTAMPTZ NOT NULL,
    arrival TIMESTAMPTZ NOT NULL,
    origin_local_date DATE NOT NULL,
    capacity INTEGER NOT NULL CHECK (capacity > 0),
    base_fare_cents INTEGER NOT NULL CHECK (base_fare_cents >= 0),
    distance_mi INTEGER NOT NULL CHECK (distance_mi > 0),
    PRIMARY KEY (generation, flight_id)
);

CREATE INDEX IF NOT EXISTS catalog_flights_by_origin_date
    ON catalog_flights (generation, origin, origin_local_date, departure);

CREATE INDEX IF NOT EXISTS catalog_flights_by_origin_time
    ON catalog_flights (generation, origin, departure)
    INCLUDE (destination, flight_id, flight_number, arrival, origin_local_date,
             capacity, base_fare_cents, distance_mi);
