# Airline Reservation System: Data Flow

## System overview

The airline API coordinates two kinds of data work. Flight searches are routed
to catalog shards that own different flight years. Holds and bookings go to
one booking database primary, where seat changes are serialized; a synchronous
standby keeps a full copy for manual failover. The instructor dashboard is
outside the airline system.

```mermaid
flowchart LR
    traveler["Traveler"]
    browser["Booking website"]
    grader["Flight Control grader"]
    dashboard["Instructor dashboard"]

    subgraph airline["Airline service"]
        api["API coordinator"]
        router["Catalog router"]
        shard1[("Catalog shard A")]
        shard2[("Catalog shard B")]
        primary[("Booking database<br/>Primary")]
        standby[("Booking database<br/>Synchronous standby")]
    end

    shardDisk1[("Shard A volume")]
    shardDisk2[("Shard B volume")]
    primaryDisk[("Primary volume")]
    standbyDisk[("Standby volume")]
    scaler["Catalog scaler"]
    docker["Docker Compose and Engine"]

    traveler --> browser
    browser --> api
    api --> browser
    grader --> api
    grader -.-> dashboard
    api --> router
    router -->|"year-routed search"| shard1
    router -->|"year-routed search"| shard2
    shard1 --> router
    shard2 --> router
    router --> api
    api -->|"hold, book, cancel"| primary
    primary --> api
    primary -->|"synchronous WAL replication"| standby
    shard1 --- shardDisk1
    shard2 --- shardDisk2
    primary --- primaryDisk
    standby --- standbyDisk
    scaler --> docker
    docker --> shard1
    docker --> shard2

    classDef user fill:#e7f0ff,stroke:#2864a5,color:#142b45
    classDef search fill:#e2f5f4,stroke:#258074,color:#123b36
    classDef concurrency fill:#fff0d9,stroke:#c87500,color:#422600
    classDef durable fill:#e5f4e8,stroke:#32804a,color:#16351f
    classDef operations fill:#f0e9fa,stroke:#7650a1,color:#2c1e42
    classDef instructor fill:#f1f2f4,stroke:#626b75,color:#252a30

    class traveler,browser,grader user
    class api,router,shard1,shard2 search
    class primary concurrency
    class standby,shardDisk1,shardDisk2,primaryDisk,standbyDisk durable
    class scaler,docker operations
    class dashboard instructor

    linkStyle 0,1,2,3 stroke:#2864a5,stroke-width:2px
    linkStyle 5,6,7,8,9,10 stroke:#258074,stroke-width:2px
    linkStyle 11,12 stroke:#c87500,stroke-width:2px
    linkStyle 13,14,15,16,17 stroke:#32804a,stroke-width:2px
    linkStyle 18,19,20 stroke:#7650a1,stroke-width:2px
```

### Diagram key

- **Blue — user activity:** Travelers and Flight Control send requests to the
  airline; the instructor dashboard displays grader results and is not part of
  the airline.
- **Teal — search routing:** The coordinator asks the catalog router to find
  schedule data on the shard that owns the requested flight year. Connection
  searches also check a neighboring year when a layover window crosses New
  Year's Day.
- **Orange — booking concurrency:** A single primary coordinates seat changes
  for holds, bookings, and cancellations.
- **Green — durable data:** Each database has its own persistent Docker volume.
  The booking standby receives primary changes synchronously.
- **Purple — operations:** The scaler and Docker manage the predeclared catalog
  node pool.

The booking primary also keeps the flight inventory rows used to lock seats
while a hold or booking is written. The catalog shards divide search data;
they do not divide or independently accept booking transactions.

## Appendix: request and recovery detail

```mermaid
sequenceDiagram
    actor Traveler
    participant API as Airline API coordinator
    participant Router as Catalog router
    participant Shards as Year-owned catalog shards
    participant Primary as Booking primary
    participant Standby as Synchronous standby

    Traveler->>API: Search origin, destination, date
    API->>Router: Route search by flight year
    Router->>Shards: Read first legs and connection candidates
    Shards-->>Router: Matching schedule rows
    Router-->>API: Assemble valid itineraries
    API->>Primary: Read current seat availability
    Primary-->>API: Available seats
    API-->>Traveler: Search results

    Traveler->>API: Request a hold
    API->>Primary: Begin transaction; lock flight rows
    Primary->>Primary: Check seats and write the hold
    Primary->>Standby: Stream transaction WAL
    Standby-->>Primary: Confirm synchronous write
    Primary-->>API: Commit complete
    API-->>Traveler: Hold confirmation

    Traveler->>API: Confirm payment and book
    API->>Primary: Lock hold and flight rows; write booking
    Primary->>Standby: Stream transaction WAL
    Standby-->>Primary: Confirm synchronous write
    Primary-->>API: Commit complete
    API-->>Traveler: Booking confirmation

    Note over API,Primary: Cancellation is also a transaction on the booking primary.
    Note over Primary,Standby: A commit waits for the standby acknowledgement.
```

### Catalog routing and scaling

Each year of flights is stored on its assigned shard. With two catalog years
and two active nodes, each node owns one year. If more nodes than years are
active, the router adds read replicas of a year and round-robins searches
across them. A connection search checks another year only when its layover
window crosses the calendar-year boundary.

When the active shard count changes, the coordinator writes a new catalog
generation to the selected shards, updates the shared topology record, then
switches new searches to that generation. Searches already using the previous
generation finish before its rows are removed. A scale-down stops a node only
after traffic has moved away from it.

The scaler observes Docker CPU and memory usage and booking-response timing.
The default rules add a node when the configured CPU or memory threshold is
held for its time window. They remove a node only after the configured
low-use window, and never reduce below the configured automatic minimum. The
node pool is declared in Compose; the public API does not control Docker.

### Booking correctness and recovery

The booking database is the single authority for seat reservations. Its
transactions lock the relevant flight rows before checking availability and
writing a hold or booking. A transaction writes all legs together, so an
itinerary cannot be partly reserved. Concurrent requests for the same last
seat wait for that lock and recheck availability after the earlier transaction
commits.

In synchronous mode, PostgreSQL does not acknowledge a commit until the
standby has received and written the transaction log. This protects confirmed
bookings if the primary fails, at the cost of waiting for the standby. In
asynchronous mode, the primary can acknowledge before the standby catches up,
so a sudden primary loss may discard recent confirmed writes. The failover
drill promotes the standby manually and records both recovery time and
confirmed booking IDs missing after promotion.

Each PostgreSQL data directory is backed by a separate Docker named volume.
Restarting or recreating a container does not delete its volume. The airline
API can reconnect to a promoted standby after its database host is changed;
the old primary must be rebuilt as a standby before it can safely rejoin.
