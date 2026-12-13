# Project 3 Presentation: Speaker Guide

Target a 9–10 minute talk; the live UI and failover demo are outside the
8–12 minute speaking window. Split the main talk between both presenters.

| Slide | Time | Presenter | What to show and say |
|---|---:|---|---|
| 1. Goal and evolution | 0.5 min | A | Project 2 established correct single-primary bookings. Project 3 adds a year-partitioned search catalog and a synchronous booking standby. State the question: can search be spread across nodes without weakening seat correctness or recovery? |
| 2. System architecture | 1 min | A | Show `architecture.svg`. The active topology currently has three catalog nodes: 2027 is on `catalog-1`, while 2028 is read-replicated on `catalog-2` and `catalog-3`. The booking standby is a separate full copy of booking data, not a catalog shard. |
| 3. Catalog routing | 1 min | A | Define routing as the coordinator selecting catalog node(s) for a search. First-leg reads use the travel date’s year partition; connection reads query the relevant year owner(s), including year-boundary overlap. The API/coordinator is the logical “master,” not a database node accepting all data writes. |
| 4. API sequence and seat correctness | 1.5 min | A | Show `api-sequence.svg`. Search reads catalog rows, then checks seat availability. Holds, bookings, and cancellations use the booking primary; sorted row locks plus one transaction protect all itinerary legs. The synchronous standby acknowledges WAL flush before commit acknowledgement. It does not share live row locks. |
| 5. Project 2 vs Project 3 load | 1.5 min | B | Show `grader-ab.svg` and `grader-load-p95.svg`. Latest full seed-4340 runs: Project 2 Test 2 passed through 40/s; Project 3 passed through 30/s, failed at 40/s (84.3% correctness, timeouts, three seat-rule violations). Full-run p95 at 20/s was 42.4 ms vs 398.2 ms; at 30/s, 43.2 vs 62.2 ms. Project 3 Tests 3–5 scored 1.0. A separate isolated Test 2 rerun scored 0.75 with no seat-rule violations; do not mix its data with the full-run chart. |
| 6. One vs two catalog nodes | 1.5 min | B | Show `catalog-latency.svg`, `catalog-trials.svg`, and `catalog-components.svg`. Five alternating paired trials used 400 requests per run, 16 workers, 25 warm-up requests before each run, and seed 4340. Median full response was 142.7 ms with one node and 140.9 ms with two; median trial p95 was 188.4 vs 195.3 ms, and throughput was 108.5 vs 105.1 requests/s. This is mixed evidence, not a general speedup; both nodes shared one Docker host. |
| 7. Query-plan evidence | 0.75 min | B | Show `search-comparison-one-node.explain.json` or the two-node counterpart. The route used `catalog_flights_by_origin_date`, an index scan, 8 rows, and 0.110 ms execution in the one-node sample. It confirms index use for that query, not a whole-API speedup. The instructor email uses “query plan” to mean the test/load scenario too, so show the paired benchmark setup on Slide 6. |
| 8. Recovery results | 1.5 min | B | Show `commit-latency.svg`, `recovery-time.svg`, `recovery-loss.svg`, `recovery-errors.svg`, and `booking-latency.svg`. Four 60s/eight-worker trials verified new booking activity before primary shutdown. Median booking commit was 5.214 ms sync vs 5.074 ms async; median recovery was 29.016 s vs 29.812 s. All audits found zero previously confirmed IDs missing. Load clients reported 1,609–1,736 errors; use `recovery-errors.svg` and disclose the interruption cost. |
| 9. Takeaway and limitation | 0.5 min | A+B | Recommend synchronous replication for confirmed bookings: its measured median commit cost was only 0.140 ms above async, and commits wait for standby WAL acknowledgement. Recovery medians were similar (29.016 s sync vs 29.812 s async); zero prior bookings were missing in these small trials, which does not prove async has no loss risk. Failover interrupted many requests (1,609–1,736 errors/trial), so present that availability cost plainly. |

## Evidence notes for both presenters

- **Flight Control A/B:** Project 2 and Project 3 used seed 4340. Both scored
  1.0 on Tests 3–5 in latest full runs. Project 2 Test 2 passed through 40/s; Project 3 passed through 30/s, failed at 40/s (84.3% correctness, timeouts, three seat-rule violations). An isolated rerun scored 0.75, passed through 30/s, and had no seat-rule violations; keep its data separate.
  At 20/s p95 was 42.4 ms (Project 2) vs 398.2 ms (Project 3); at 30/s it was 43.2 vs 62.2 ms. See
  `grader-load-p95.svg`.
- **Catalog comparison:** Each of five paired trials reused the same seeded
  query mix and alternated topology order. There were 25 warm-up requests
  before each run and 2,000 measured requests per topology in total. The
  reported medians summarize the five per-run statistics; per-trial spread is
  visible in `catalog-trials.svg`.
- **Component timings:** Median catalog server timing was 62.2 ms with one
  node and 58.4 ms with two. Seat-availability timing was 18.0 vs 17.8 ms.
  These are subcomponents of API time; they are not additive independent
  experiments.
- **Failover accounting:** The latest cohort has two 60-second/eight-worker
  trials per mode, each with live booking activity verified before shutdown.
  Median booking commit/p95 was 5.214/8.258 ms sync and
  5.074/8.079 ms async. Median recovery was 29.016 s sync and 29.812 s async.
  All four audits found zero previously confirmed IDs missing. Load clients had
  1,609–1,736 errors, including disconnects and 5xx/503 responses around promotion; disclose them separately from booking loss. The separate
  300-second sync-7 run is excluded from the matched comparison.
  
- **Commit metric:** `booking_commit_latency_ms` times the PostgreSQL COMMIT
  call after the SQL statements have run. It differs from whole booking API
  response time. Synchronous commits include waiting for the standby WAL
  acknowledgement under the configured policy.
- **Synchronous semantics:** The tested setting was
  `synchronous_commit=on`; the standby reported `sync_state=sync`. Say that
  commit acknowledgement waits for the synchronous standby's WAL flush, not
  that every change has already been replayed on the standby.
- **Automatic scaling:** A separate synthetic CPU stress triggered a scale-up
  from two to three catalog nodes. 2028 is now stored on both `catalog-2` and
  `catalog-3`; routing round-robins reads between them. This proves the control
  path, not that realistic traveler demand benefits from scaling. Keep the
  stress test separate from the fixed one-vs-two benchmark.

## Presenter reference: how this system works

- **Three kinds of database node:** Catalog shards store different flight-year data; extra shards can hold read copies of a year. The booking primary owns authoritative holds and bookings. Its standby is a complete copy for recovery. The standby is not a catalog shard.
- **Search:** The API receives origin, destination, and date. The catalog router reads first legs from the year-owning shard, queries connection candidates when needed, then the API checks current seat availability in the booking database. Search availability is only a snapshot; a later hold performs a fresh locked check.
- **Hold and booking correctness:** For a hold, PostgreSQL locks every flight row in a stable sorted order, counts confirmed passengers and active unexpired holds, and inserts all itinerary legs in one transaction. Competing requests for those flights wait, then see committed reservations. Booking locks the hold and the same flight rows before writing booking records. The standby receives WAL; it does not receive or coordinate the primary’s live row locks.
- **Why keep booking centralized:** If catalog shards independently accepted booking writes, requests on different nodes could both allocate the same last seat. One booking primary is the authority; catalog partitioning is for read/search distribution, not parallel seat writes.
- **Storage and query evidence:** PostgreSQL indexes help locate catalog rows and reservation legs; indexes consume space and add write work. The saved plan shows an index scan and eight rows for one route. Its roughly 0.11 ms SQL execution is one sample and does not represent total API latency.
- **What the measurements say:** The five paired catalog trials show a small median improvement with two nodes, but worse p95 and slightly lower throughput. All containers shared one host, and availability checks remain on the booking database. This test does not show a general scaling benefit.
- **What the recovery results say:** The latest two sync and two async trials each verified live booking activity before primary shutdown. All four audits found zero previously confirmed IDs missing. Median booking commit was 5.214 ms sync vs 5.074 ms async; median recovery was 29.016 s vs 29.812 s. Loads recorded 1,609–1,736 errors, including disconnects and 5xx/503 responses around promotion; disclose interruption cost separately from booking loss.
- **Autoscaling demo:** CPU stress—not traveler workload—crossed the configured trigger and caused a two-to-three shard scale-up. The extra node stores a read copy of 2028 and distributes reads. This verifies the scaler path, not the performance benefit of scaling under realistic user demand.

## Suggested presenter split

- **Presenter A:** Slides 1–4, then share the demo introduction.
- **Presenter B:** Slides 5–8, including the measured-results caveats.
- **Both:** Slide 9 and questions. Adjust the split so speaking time is equal
  if the instructor requires equal participation.

## Demo checklist (outside the talk time)

1. Search in the working UI and show a returned itinerary and availability.
2. Hold seats and point out the hold confirmation/expiry behavior.
3. Confirm a booking and keep its reference ready.
4. Demonstrate failover only if the disposable demo environment is prepared;
   show the promoted standby and verify the booking still exists.

## After the presentation

- The main paper is delayed; write it yourselves after the presentation. It still
  needs interpretation of measured commit-only latency, published sources, and the exact repository commit,
  and UI screenshot/video evidence to meet the paper rubric.
- Each person submits their own Statement of Work Effort `.txt` assignment.
- Ask Enoch how content from the earlier paper should be divided between the
  short and main papers.

## Before presenting

- Confirm current API health, the three-node catalog topology, and the
  synchronous booking standby. Explain that the controlled one-vs-two
  experiment is separate from this current autoscaled topology.
- Regenerate recovery charts from the four `recovery-live-*` reports named in README;
  they verify live activity; show `recovery-errors.svg`, disclose interruption counts, and exclude sync-7.
- Replace `[TEAM / PRESENTER NAMES]` and the date on the title slide.
- Rehearse the demo separately and have a screenshot/video backup for the
  paper requirement.
