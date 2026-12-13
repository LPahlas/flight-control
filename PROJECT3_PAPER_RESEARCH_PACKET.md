# Project 3 Paper Research and Verification Packet

This is a working packet for the authors, not a finished paper. Use the verified facts, explanations, citations, and prompts below to draft the paper in your own words. Keep the main manuscript within the assigned **5–8 pages** (cover, references, and appendices excluded), and use the original Project 2 paper as the source for material to retain. The paper should add only what Project 3 needs: the changed design, the experiment, measured evidence, interpretation, and limitations.

## 1. What to claim—and what not to claim

### Verified design and requirements

- The application is a Python 3.12 / FastAPI airline API; Docker Compose runs the API and PostgreSQL services.
- The **booking database is one write primary plus one physical streaming standby**. The application sends holds, bookings, cancellations, and current seat-availability reads to the booking primary. The standby is not a second writable booking node and does not coordinate row locks with the primary.
- The separate **flight catalog is partitioned by flight origin-local year**. In the two-node experiment, the 2027 catalog rows belong to `catalog-1` and 2028 rows to `catalog-2`. A search routes first legs to the year owner, queries connection candidates in the year(s) covered by the layover window, and assembles itineraries in the API.
- The project also implements an optional catalog-only scaling controller. The configuration declares a maximum of eight catalog slots, with predeclared Compose services. This is distinct from booking failover and from the fixed one-versus-two search experiment.
- Fresh seed-4340 grader results are in `results/grader/project2-fresh/` and `results/grader/project3-fresh/`.
- Fresh one-versus-two catalog search results are in `results/search-comparison-fresh.summary.json`, `results/search-one-node.summary.json`, and `results/search-two-nodes.summary.json`.
- The accepted recovery cohort is the four `results/recovery-recovery-audit-*.json` reports listed in §3C. Earlier recovery sets are superseded.

### Key caveats

- **Project 3 Test 2 is not a perfect score.** Its fresh full run scored 0.75, passed through 30/s, and failed at 40/s. The fresh failure had timeouts and 71.6% correctness, but no recorded seat-rule violations. State that plainly; do not call the complete Project 3 grader suite a clean pass.
- **The recovery clients recorded many errors.** The four accepted audit trials logged 1,667–1,838 load errors each, mostly `RemoteDisconnected`, with HTTP 500s and HTTP 503s around promotion. The measurements show lost *previously confirmed booking IDs* were zero, not that requests were unaffected or the failover was error-free. Do not equate error count with booking loss or unique users.
- **Two trials per replication mode is a small sample.** Report the individual values and simple medians; do not infer statistical significance or production guarantees. Limit the no-missing-ID statement to the captured confirmed-ID snapshot; no write fence closes the gap from snapshot query to primary stop.
- The final reports do not timestamp the exact elapsed load second at primary shutdown. The ID snapshot is taken after it contains a booking absent from preflight, then the primary is stopped. A small interval remains between the snapshot query and stopping `db`; the reports cannot classify a commit in that interval. Avoid claiming identical second-level failure timing or accounting beyond snapshot IDs.
- The experiments ran on one Docker host. This is not a multi-machine network, independent power/failure-domain, or production resilience test.
- The observed zero-missing-snapshot result is not proof that asynchronous replication cannot lose acknowledged writes. Async permits a primary to acknowledge a commit before the standby catches up. The report also does not audit commits in the gap between the confirmed-ID snapshot and stopping the primary.
- The saved PostgreSQL query plans are ordinary catalog-read plans. They do **not** show a database overload/crash query plan. The instructor clarified that the assignment’s “query plan” also means an application/load/failure scenario; describe the paired benchmark and failover workload separately from SQL `EXPLAIN` evidence.
- Current `git` HEAD at inspection: `d2f7a683ee3673d9b0d648caba3b630227e47755`. The working tree has modified and untracked files, including current results. That HEAD is not sufficient to reproduce the current state until the final changes are committed. Record and link the final commit hash in the submitted paper.

**Report/repository skew to resolve before submission:** the fresh grader, catalog, and recovery reports were generated after the current `git` HEAD (`d2f7a683ee3673d9b0d648caba3b630227e47755`). The working tree has code changes and untracked report artifacts. Commit the intended source and selected evidence together, then record that final commit hash and link it in the PDF. The current HEAD alone cannot reproduce the report set.

**Recovery-audit correction and scope:** `recovery-live-*`, `recovery-paper-*`, and `recovery-final-*` are superseded. Use only the four `recovery-audit-*` files in ?3C. Each accepted baseline is the exact single-statement confirmed-ID set that included a post-preflight booking. It is compared with IDs after promotion. A later commit between that query and primary stop is not fenced or timestamped, so do not claim that interval was audited.

## 2. Project mental model (CS-junior level)

### The three database roles

1. **Booking primary:** authoritative transactional data for `holds`, `bookings`, their flight-leg tables, idempotency request/reply records, service state, and the flight rows used for locking seat updates. Only this database accepts booking writes in normal operation.
2. **Booking standby:** a physical PostgreSQL replica initialized with a base backup, then updated from the primary’s PostgreSQL write-ahead log (WAL) stream. It is a full copy for recovery, not a catalog shard. It can be promoted manually; after promotion, the drill restarts the API pointed at it.
3. **Catalog shards:** separate PostgreSQL services holding catalog schedule rows by generation. They serve read/search distribution and do not accept booking transactions. In the two-node benchmark each owns one year; in a one-node run, that node stores both years.

The application also seeds a copy of flight inventory on the booking primary because booking logic must lock flight rows there. Thus “catalog partitioning” does not mean booking writes are partitioned across catalog nodes.

### Search and reservation request paths

**Search**

1. A traveler, UI, or grader sends origin, destination, and date to `/search`.
2. `CatalogRouter` selects the catalog node for the first-leg travel year. It queries date-indexed rows, derives permitted connection windows, checks an adjacent calendar year when those windows cross New Year, and combines returned flights into itineraries.
3. The API reads seat availability from the booking primary. It excludes itineraries whose current seat snapshot cannot support the requested passenger count.
4. The result is a snapshot. Another traveler may take seats immediately afterward, so the later hold must recheck capacity.

**Hold**

1. Resolve the itinerary into flight IDs.
2. Start one PostgreSQL transaction and lock the relevant booking-primary `flights` rows in sorted ID order (`SELECT ... FOR UPDATE`). A stable ordering helps avoid deadlocks when transactions share multiple legs.
3. Count seats in confirmed bookings and unexpired active holds for every leg.
4. If every leg has capacity, write the hold and all `hold_flights` rows in the same transaction. Holds expire after 60 seconds.
5. Commit. If any leg is full, return 409 and do not create a partial hold.

**Booking**

1. Lock the idempotency-key record and compare the incoming request body with the original request body.
2. For a first attempt, lock and validate the hold and all flight rows, check expiry and payment result, then write the booking and all `booking_flights` rows and mark the hold booked in one transaction.
3. Persist the response status/body with the idempotency record. A retry with the same key returns the original response instead of creating a second booking.
4. Commit latency is timed around the transaction commit itself and exposed in `Server-Timing`; it is not the whole API response time.

**Cancellation** marks a confirmed booking cancelled in a transaction while retaining the booking row for lookup/audit. Availability counts only confirmed bookings and active, unexpired holds.

### Why row locks matter

The operation “read remaining seats, then insert reservation” is unsafe if two requests run concurrently without serialization. Both could read one seat remaining and both insert. `FOR UPDATE` row locks serialize the critical section for shared flight IDs: one transaction checks and commits first; the waiter then sees the new booking/hold and must re-evaluate availability. The application locks all itinerary legs in stable sorted order and performs the writes together. The standby receives WAL records but does not participate in these live lock decisions.

### What PostgreSQL replication does here

- PostgreSQL WAL records describe changes needed for recovery. A physical standby replays the primary’s WAL to maintain a database copy.
- Streaming replication is asynchronous unless synchronous replication is explicitly configured.
- Synchronous mode sets `synchronous_standby_names = 'FIRST 1 (booking_standby)'` and `synchronous_commit=on`. A successful top-level write commit waits for the selected standby to flush the commit record to durable storage before PostgreSQL returns commit success. This is a **WAL flush acknowledgement**, not a promise that the transaction is already replayed and query-visible on the standby.
- Async mode clears `synchronous_standby_names`; the standby still streams WAL, but the primary does not wait for its acknowledgement before returning commit success. This reduces commit wait but may leave acknowledged recent transactions missing from the standby at abrupt failure.
- A synchronous setting can also block writes if its required standby disappears. Startup therefore begins with asynchronous commit behavior for initialization, checks that the replica is streaming, and then applies the requested policy before serving traffic.
- Failover is manual: stop `db`, run `pg_ctl promote` on `db-standby`, mark the promoted volume so entrypoint logic does not reclone it, and recreate the airline with `AIRLINE_DB_HOST=db-standby` and asynchronous mode. The former primary is not automatically resynchronized/rejoined by this drill.

**Important distinction:** No global shared/exclusive lock protocol is synchronized across all catalog nodes. Catalog nodes are for read placement. Booking correctness is centralized on the booking primary. Do not describe the system as multi-master or as distributing booking writes among catalog shards.

### Catalog routing and SQL plan

The partition key is the flight’s `origin_local_date` year. The current `cluster.toml` uses `[2027, 2028]`; two active nodes map each year to a node. If there are more active nodes than years, a year can have read replicas and the router round-robins across that year’s owner set. A connection candidate can be in the next local year if its allowable layover window crosses the year boundary.

The catalog table has a B-tree index beginning `(generation, origin, origin_local_date, departure)`. The fresh one-node `EXPLAIN (ANALYZE, BUFFERS)` record reports an index scan on `catalog_flights_by_origin_date`, eight actual rows, eight shared buffer hits, and 0.121 ms SQL execution. The fresh two-node representative plan reports the same index scan, eight rows, seven buffer hits, and 0.299 ms execution. These are one-off route samples, with different catalog generations and cache/system state. **Do not conclude from those two plans that two nodes make the query slower.** The five-pair application benchmark is the intended topology comparison.

An `EXPLAIN ANALYZE` plan exposes plan-node choice, estimated versus actual rows, node timings, and (with `BUFFERS`) buffer hits/reads. Its execution time covers that SQL statement, not the complete API request, application routing, seat lookup, JSON encoding, or client/network time. `ANALYZE` executes the query, so use it carefully for modifying statements.

### Catalog scaling (separate feature/experiment)

Configuration uses a predeclared pool, not arbitrary dynamic container creation. The current `cluster.toml` sets up to eight catalog slots, CPU average `>=0.80` OR max RAM `>=0.85` held for 800 ms to request scale-up, low candidate CPU and RAM `<0.35` for 1500 ms to request scale-down, and a five-second cooldown. Automatic mode has a minimum of two nodes; catalog-only scaling is outside the booking replication test. Transaction response time is measured and available as a metric but is not in the current default scale-up expression. The separate synthetic CPU exercise demonstrates the control path, not the benefit under realistic traveler demand.

## 3. Verified experiment results

### A. Fresh Flight Control grader, seed 4340

Files: `results/grader/project2-fresh/summary.csv`, `results/grader/project3-fresh/summary.csv`, and their `test-N-seed-4340.json` details. Fresh results are distinct from older summaries under `project2/` and `project3/`.

| Test | Project 2 | Project 3 | What the fresh JSON says |
|---|---:|---:|---|
| 2: load by offered request rate | 1.0; passed through 40/s | 0.75; passed through 30/s, failed 40/s | P2 40/s correctness 0.997, p95 55.2 ms. P3 40/s correctness 0.716, p95 78.6 ms; 234 search timeouts, 68 hold timeouts, 46 booking timeouts, and one >5 s operation. No seat-rule violation in this particular P3 result. |
| 3: concurrent seat correctness | 1.0 | 1.0 | Ten of ten targeted rounds exact for both. |
| 4: restart/recovery | 1.0 | 1.0 | P3 service down 29.5 s; all 418 post-recovery travelers correct. The run records 155 connection errors during the restart window. |
| 5: repeats, idempotency, cancellations | 1.0 | 1.0 | P3: `everything matches`, 1,724 travelers all correct, no violations. |

P2 Test 2 per-rate p95 values: 5/s 32.8 ms; 10/s 33.4 ms; 20/s 38.4 ms; 30/s 42.3 ms; 40/s 55.2 ms. P3: 40.3, 135.4, 46.3, 59.0, and 78.6 ms at those rates. The P3 10/s p95 is unusually high (135.4 ms) despite 0.972 correctness; treat per-step latency as run-specific evidence, not a smooth scaling curve. Both tests used the same seed and rates, but each is a single run, not a repeated statistical benchmark.

### B. Fresh paired catalog search benchmark

Source: `results/search-comparison-fresh.summary.json`, per-topology summaries, CSV, and `search-comparison-fresh-{one-node,two-nodes}.explain.json`.

| Metric | One node | Two nodes | Interpretation |
|---|---:|---:|---|
| Requests | 2,000 | 2,000 | Five paired trials, 400 measured requests per topology per run |
| Successful responses | 2,000 | 2,000 | No non-200 search responses in these benchmark runs |
| Median full API response | 167.779 ms | 164.845 ms | Two-node median was lower by 2.934 ms (~1.75%) |
| Aggregate p95 | 221.112 ms | 212.260 ms | Two-node p95 lower by 8.852 ms (~4.0%); spread was broad |
| IQR | 31.194 ms | 28.956 ms | Middle-half spread for aggregate request samples |
| Median throughput | 89.638 requests/s | 90.814 requests/s | Two-node median higher by 1.176 requests/s (~1.3%) |
| Median app server timing | 146.750 ms | 140.950 ms | API measured timing includes catalog and booking-primary availability lookup |
| Median catalog component | 72.579 ms | 69.017 ms | Difference 3.562 ms in this experiment |
| Median seat availability lookup | 21.361 ms | 21.380 ms | Essentially unchanged in this run |

Run protocol: 16 worker threads, 25 warm-up requests before each measured run, 400 measured requests per topology per trial, five paired trials with alternating order, and seed 4340. One and two nodes were tested on the same host with same catalog years and query mix. This is a small improvement in median/p95/throughput for these runs, not proof of a general scale-out benefit. Seat availability still uses the booking primary, so adding catalog nodes does not distribute that read bottleneck.

Plans: the representative one-node query used the `(generation, origin, origin_local_date, departure)` index; it returned eight rows with eight shared buffer hits and 0.121 ms execution. The two-node example returned the same eight rows with seven shared buffer hits and 0.299 ms execution. These are **single plans from different runs/generations**; the variability and incomparable state mean they are illustrative plan evidence only. The paired benchmark, not a one-pair comparison of plan runtimes, is the performance evidence.

### C. Synchronous versus asynchronous recovery, final accepted audit cohort

Use only these four completed reports; all earlier recovery cohorts are superseded:

- `results/recovery-recovery-audit-sync-a-20261213T054040Z.json`
- `results/recovery-recovery-audit-sync-b-20261213T054516Z.json`
- `results/recovery-recovery-audit-async-a-20261213T054259Z.json`
- `results/recovery-recovery-audit-async-b-20261213T054734Z.json`

Each run used a fresh Compose project/volume and port, a clean 20-second/four-worker preflight, and a 60-second/eight-worker booking load. The drill verified the standby state, then compared a preflight confirmed-ID set to one-statement confirmed-ID snapshots until a snapshot included at least one new ID. That exact qualifying snapshot became the before-failure audit baseline. It then stopped the primary, promoted the standby, restarted the API, timed until `/health` returned, and compared baseline IDs with the post-promotion confirmed-ID snapshot. Sync standby state was `streaming/sync`; async was `streaming/async`. The separate activity count is diagnostic only; audit membership comes from the ID snapshot.

| Mode / trial | Commit samples | Mean | Median | p95 | Recovery | Audit snapshot -> after | Snapshot IDs missing | Load errors |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Sync A | 609 | 4.992 ms | 4.580 ms | 8.351 ms | 28.219 s | 647 -> 659 | 0 | 1,838 |
| Sync B | 653 | 5.735 ms | 5.307 ms | 9.240 ms | 29.890 s | 647 -> 662 | 0 | 1,698 |
| Async A | 690 | 5.679 ms | 5.329 ms | 8.398 ms | 29.719 s | 636 -> 649 | 0 | 1,667 |
| Async B | 656 | 5.561 ms | 5.219 ms | 8.378 ms | 31.000 s | 654 -> 665 | 0 | 1,769 |
| **Summary** | **Sync n=1,262; async n=1,346** | **Pooled mean: sync 5.376 ms; async 5.621 ms** | **Median trial medians: sync 4.944 ms; async 5.274 ms** | **Median trial p95: sync 8.796 ms; async 8.388 ms** | **Median: sync 29.055 s; async 30.360 s** | **—** | **0 / 4 snapshots** | **1,667–1,838 / run** |

Pooled mean weights samples by trial sample count. Median trial median is the median of the two trial-level median summaries, not a raw pooled median. Here, pooled mean and median-of-trial-medians favor sync, but median trial p95 favors async. With only two trials per mode, treat these as descriptive, not statistically established. Recovery medians differ by about 1.3 seconds, which does not establish a general mode advantage.

**Request interruptions:** load clients exited nonzero; errors were 1,667–1,838 per trial, mostly `RemoteDisconnected`, with HTTP 500/503 also present. These operation errors are not unique travelers or lost confirmed-ID counts. The reports show zero baseline snapshot IDs missing after promotion, but they do not fence writes or timestamp the interval from the snapshot query to primary stop. Do not claim absolute zero acknowledged booking loss over that entire interval; state the precise audited snapshot result and the unmeasured interval.

### D. Charts and tabular exhibits

Current chart files in `results/figures/`:

- `grader-ab.svg`: fresh Project 2 vs Project 3 test scores.
- `grader-load-p95.svg`: fresh per-rate Test 2 p95 response times.
- `catalog-latency.svg`, `catalog-trials.svg`, `catalog-components.svg`: fresh one-vs-two-node benchmark.
- `commit-latency.svg`, `recovery-time.svg`, `recovery-loss.svg`, `recovery-errors.svg`, `booking-latency.svg`: final accepted recovery-audit cohort.
- `architecture.svg`, `api-sequence.svg`: system diagrams, not measured charts.

Use a compact table for the four recovery trials (above) as well as the summary chart. The error chart is essential context: a zero-loss graph alone hides the interrupted client traffic. Regenerate these charts only from the four final `recovery-audit-*` files listed in ?3C; older sets are superseded. For the final paper, label units and series clearly, name the sample size, and mention that p95/median figures summarize small single-host workloads.

## 4. Explanation framework for the paper’s required analysis

Use a repeated **design choice → evidence → limitation** pattern. The report should be your own prose; these are questions and verified facts to organize it.

| Design choice | Evidence available | Limitation / question for authors |
|---|---|---|
| Centralize booking writes on one primary; serialize conflicting seat changes with sorted row locks | Tests 3 and 5 pass in fresh runs; Test 3 got 10/10 exact targeted rounds; Test 5 returned “everything matches” and no violations. | What workload or failure modes are not represented by the grader? The primary is a single write bottleneck. |
| Split only the read-mostly catalog by year | Five paired benchmark runs had 2,000 successful responses per topology; median full response 167.779 vs 164.845 ms. | Both topologies shared one host; small difference; seat lookup still hits booking primary. What explains per-trial spread? |
| Use synchronous booking replication for high-value confirmations | Final audit cohort: pooled means were 5.376 ms sync vs 5.621 ms async; median trial medians were 4.944 vs 5.274 ms; four snapshot comparisons had zero missing IDs. | Only two trials/mode; substantial client errors; the snapshot-to-stop interval is unfenced; one host. These descriptive statistics do not establish a stable latency winner. |
| Test asynchronous mode as latency/durability contrast | Async pooled mean was 5.621 ms and median trial median was 5.274 ms; standby streaming, promotion, and API health recovery succeeded in two trials. | Async can lag at failure; zero missing IDs from two snapshots do not prove there is no loss risk. No network partition or host-failure scenario was tested. |
| Promote manually for the drill | Final accepted trials reached API health in 28.219–31.000 s; two per mode. | This includes Compose/API restart and polling; promotion is manual, former-primary rejoin is outside the drill, and the snapshot-to-stop gap is not fenced. |
| Autoscale only catalog shards with a predeclared local pool | Config and policy code support CPU/RAM thresholds, time windows and a maximum pool. A synthetic CPU stress verified the scale-control path (see prior experiment notes). | Do not claim the 5-pair one-vs-two benchmark proves autoscaling improves realistic traffic. The exercise does not show multi-host or production behavior. |

Do not say the system synchronizes exclusive/shared locks among every database node. The implemented design has a booking-primary lock authority; the catalog shards store schedule rows and do not accept competing reservation writes.

## 5. Recommended compact manuscript structure (5–8 pages)

Retain the useful Project 2 introduction, database/transaction explanation, UI description, and conclusion, but remove repeated generic PostgreSQL paragraphs and appendices from the main narrative. A viable page budget is roughly:

1. **Introduction and problem** (~0.5–0.75 page): original capacity/concurrency/durability problem, then the Part B questions (catalog partitioning and booking failover).
2. **Design and implementation** (~1–1.25 pages): Figure 1 updated data-flow architecture; clarify catalog shards vs booking primary/standby; origin-local-year routing; transaction locks; synchronous config and manual promotion.
3. **Experimental method** (~0.75–1 page): fresh grader seed; paired catalog benchmark details; four recovery-trial protocol, preflight, activity gate, failure trigger, timing definition, and booking-ID audit.
4. **Results and analysis** (~2–3 pages): fresh grader table, load chart, catalog chart/plan, four-trial recovery table plus commit/recovery/loss/error charts; explain what each result supports and what it does not.
5. **Conclusion** (~0.5 page): answer the replication recommendation question with measured tradeoff, error/availability caveat, and one or two limitations/future steps.
6. **References** (outside main-page count): cite PostgreSQL docs and relevant scholarly work. **Appendices**: detailed commands/config, all per-trial values/status breakdowns, plans, extra figures, UI evidence.

Keep the current Data Flow Diagram as Figure 1 but update its labels for year partitioning and distinguish booking primary from standby. Include a readable **API sequence diagram** for search → availability → hold → confirm, including the booking primary and standby acknowledgement. A compact EXPLAIN excerpt can be a callout or appendix rather than a large standalone section. The instructor’s clarification means also explain the application-level query/load/failure scenario: same search request set, same worker count and seed, repeated trials, then primary failure during booking traffic.

## 6. CS concepts to learn well enough for the individual questions

### Transactions, locking, and invariant preservation

A transaction is a logical group of database operations that commit together or roll back together. The system’s key invariant is that for each flight, confirmed seats plus active held seats must not exceed capacity. The hold path locks each affected flight row before reading the capacity state; concurrent conflicting transactions wait on those row locks. Sorting flight IDs gives every multi-leg transaction a common lock acquisition order, reducing deadlock cycles. The work on the hold/booking and all legs sits in one transaction so a partial itinerary cannot be committed.

**Explain aloud:** What exact state is checked? Which row is locked? Why before checking? What changes on commit? What happens to a waiting request? Why does a read/search result not reserve a seat?

### Idempotency

Networks can fail after a server commits but before a client receives its response. A client may retry. The idempotency-key table stores request body and response so a retry with the same key returns the prior outcome rather than producing a duplicate booking. The recent Test 5 failure exposed a subtle issue: adding a per-attempt commit-latency field to only the first JSON response made first and replayed replies differ. The fix keeps timing in the response `Server-Timing` header and out of the persisted response body. Fresh Test 5 then passed. This is a useful concrete debugging story, but do not let it distract from the paper’s Part B replication focus.

### WAL, durability, synchronous commit, and promotion

WAL lets PostgreSQL record changes in a log so it can recover a database after a process/host restart. Physical streaming replication transfers WAL from primary to standby. With `synchronous_commit=on` and the configured synchronous standby, PostgreSQL waits for the standby’s flush acknowledgement before confirming commit to the application. That protects an acknowledged commit against loss of only the primary, assuming standby storage and failure domains remain sound. It does not mean the standby has replayed the change for reads (`remote_apply` is the stronger visibility wait). In asynchronous mode, the primary may acknowledge a commit while standby WAL is still in flight; promotion of a lagging standby can lose that tail.

**Do not conflate:** service availability (can a request get a response?), data durability (does an acknowledged booking remain?), and recovery time (elapsed until API health returns). This project measured them separately: high interrupted-request errors, zero pre-failure IDs absent in these trials, and ~29–30 s health recovery.

### Indexes, query plans, and physical behavior

The catalog uses a B-tree index whose leading columns are generation, origin, and origin-local date, followed by departure. For a search filtered on generation/origin/date and ordered by departure, the index can restrict the rows read and provide useful ordering. `EXPLAIN ANALYZE` actually executes SQL; `BUFFERS` indicates shared-buffer hits/reads. The plan’s estimated cost is a planner cost unit, not milliseconds. `Execution Time` is SQL executor time for that statement, not API/network latency. The recorded 0.121 ms and 0.299 ms single-query plans are illustrative only; the many-request paired benchmark is stronger evidence for the topology comparison.

### Catalog benchmark interpretation

The five trials alternate topology order to reduce order/cache bias. Each topology/run has 25 warm-ups and 400 measured searches, 16 workers, same route mix and seed. Each topology therefore has 2,000 successful responses total. Compare both central tendency and spread: two-node median/p95 were slightly lower and throughput slightly higher, but effect sizes are modest and all containers ran on one host. Catalog partitioning reduces data ownership per node; it does not guarantee faster results because fixed application, connection, booking-availability, scheduling, and host costs remain.

## 7. Published sources and quote guidance

### PostgreSQL primary source

Use the version 17 PostgreSQL documentation because the Compose file uses the PostgreSQL 17 image family. A short direct quote that matches the implementation is:

> “each commit of a write transaction will wait until confirmation is received that the commit has been written to the write-ahead log on disk of both the primary and standby server.”

Cite PostgreSQL Global Development Group, **“Synchronous Replication,” PostgreSQL 17 Documentation**, section 26.2.8, plus section 19.6 for `synchronous_standby_names`. Explain immediately that this project used `synchronous_commit=on`, which waits for flush, and not `remote_apply` replay. Use the official `EXPLAIN` documentation to ground plan interpretation and its limitations.

### Candidate scholarly source 1 (bibliographic record verified)

Polyzois, C. A., & García-Molina, H. (1994). “Evaluation of remote backup algorithms for transaction-processing systems.” *ACM Transactions on Database Systems, 19*(3), 423–449. https://doi.org/10.1145/185827.185836

The abstract describes remote backup, 1-safe/2-safe categories, and evaluating performance/availability tradeoffs. A 1992 SIGMOD conference version also exists: Polyzois & García-Molina, “Evaluation of remote backup algorithms for transaction processing systems,” *Proceedings of the 1992 ACM SIGMOD International Conference on Management of Data*, 246–255. DOI https://doi.org/10.1145/130283.130321. Prefer citing the journal version unless you read and specifically need the conference version. Do not quote detailed quantitative findings without checking the paper’s full text.

### Candidate scholarly source 2 (citation details verified; terminology caveat)

Humborstad, R., Sabaratnam, M., Hvasshovd, S.-O., & Torbjørnsen, Ø. (1997). “1-Safe Algorithms for Symmetric Site Configurations.” *Proceedings of the 23rd International Conference on Very Large Data Bases (VLDB 1997)*, 316–325. Bibliographic record: https://dblp.org/rec/conf/vldb/HumborstadSHT97.html (also indexed at https://openalex.org/W1502559188).

The abstract frames 1-safe algorithms as availability-preserving remote backup algorithms and evaluates performance/availability by simulation. Its theoretical terminology is not identical to a claim that “PostgreSQL async = exactly algorithm X.” Use it to discuss conceptual consistency/availability tradeoffs, and read the paper before summarizing its algorithms/results. The title “symmetric site configurations” is about the backup-site model; it does not mean that the project synchronizes shared/exclusive SQL locks across catalog shards.

### How to use sources without overclaiming

- Use PostgreSQL docs for exact `synchronous_commit`, WAL flush, standby state, and failover mechanics.
- Use the papers for the conceptual tradeoff and definitions of 1-safe/2-safe remote backup only after reading the source.
- Contrast literature expectations with measured values; do not claim the small Docker-host study proves general performance or durability guarantees.
- The user-provided PostgreSQL 15 citation is valid for the historical paper text, but current app/Compose inspection points to PostgreSQL 17; use version 17 docs for this implementation and keep the version consistent in references.

## 8. Figures, tables, and appendices to assemble

### Keep in the main body

1. **Figure 1: Updated Data Flow Diagram.** Reuse and update `DATA_FLOW_DIAGRAM.md`/its rendered figure: origin-local-year catalog shards; booking primary; streaming standby; API; distinct persistent volumes; catalog-only scaler. The prior figure can remain but its dataflow labels must match actual code.
2. **Figure 2: API sequence diagram.** Use `results/figures/api-sequence.svg` as a starting point, then ensure it shows search→year route→catalog rows→booking-primary availability, then hold/book transaction and standby WAL flush ACK. It must be readable at paper scale.
3. **Project 2 vs Project 3 A/B load:** `results/figures/grader-ab.svg` and `grader-load-p95.svg`, generated from the fresh `project2-fresh` and `project3-fresh` summaries. Report P3 Test 2’s 0.75, not a blanket pass.
4. **One vs two catalog nodes:** `catalog-latency.svg`, `catalog-trials.svg`, and optionally `catalog-components.svg`; include sample settings and small single-host limitation in caption/text.
5. **Recovery:** `commit-latency.svg`, `recovery-time.svg`, `recovery-loss.svg`, `recovery-errors.svg`, optionally `booking-latency.svg`. Keep the four-trial data table in §3C; distinguish client error count from lost confirmed IDs.
6. **UI evidence:** capture a current screenshot or short video with a search result, hold confirmation/expiry, booking confirmation/reference. No verified screenshot/video was found in this repository during this review. Add real evidence; do not substitute a mockup or infer a successful screenshot.

### Useful appendices

- **Appendix A — reproducibility manifest:** final git commit hash, machine/OS/CPU/RAM, Docker version, Python version, PostgreSQL image tag, seed, exact commands, UTC date, project names/ports, configuration, and file paths. Current files lack a complete hardware specification, so gather it from the actual host.
- **Appendix B — full grader detail:** fresh P2/P3 summary CSVs, per-rate Test 2 tables, and concise Test 3–5 results.
- **Appendix C — recovery raw table:** include trial IDs, mode, standby state, duration/workers, activity gate total, successes, errors and status classes, commit sample count/median/p95, recovery time, before/after confirmed counts, lost IDs. Raw JSON is already in `results/`.
- **Appendix D — SQL plan excerpts:** both fresh explain JSONs with the exact route and index scan. State these are separate one-off plans, not a paired latency experiment.
- **Appendix E — implementation/reference material:** important API routes, safe redacted replication config, table/key summary, and diagram legend. Do not include `.env` secrets.
- Keep each student’s Statement of Work Effort in the separately requested `.txt` submission, not as a shared paper appendix unless the instructor explicitly says otherwise.

## 9. Author work queue and writing prompts

### Introduction (retain the useful Project 2 base, then add Part B)

- Which airline reservation invariants did Project 2 establish?
- Why is “search can scale separately from writes” a useful design question?
- What does Part B compare: one/two catalog nodes, and sync/async booking replication?
- What are the three metrics the replication rubric explicitly requires?

### Design (organize by ownership and operation)

- Explain what data lives on each node; which node is the sole booking writer?
- Explain the year key, lookup routing, cross-year connection case, and why availability still checks the booking primary.
- Explain hold → confirm at transaction level and why sorted row locks matter.
- State actual synchronous settings and what the ACK means. Explain how async differs.
- Distinguish tested manual promotion from automatic orchestration and catalog autoscaling.

### Method (make reproduction possible)

- Provide exact environment and final commit after the current edits are committed.
- Explain fresh grader commands and same-seed P2/P3 comparison.
- Catalog: five alternating pairs; 400 measured requests per topology per pair; 16 workers; 25 warm-up requests; seed 4340; same host/query mix; 2,000 measured requests per topology.
- Recovery: two sync/two async trials; each 60 seconds/eight workers, separate Compose project and volume, same preflight, expected standby mode/state, new confirmed booking activity gate, one-statement confirmed-ID audit snapshot after that gate, manual promotion, API `/health` recovery timer, and post-promotion ID comparison. Use only the final `recovery-audit-*` report set; the team has asked not to run additional trials.
- Define commit latency as the time around PostgreSQL transaction commit. It excludes SQL statements before the commit call and differs from request round-trip/API timing.
- State that the audit uses a post-gate single-snapshot ID set, while the reports do not timestamp the exact load-second offset or fence transactions between that snapshot and primary stop.

### Results and analysis (write around the evidence table)

For every key choice, answer these in the authors’ own words: **Why this design? What does the measured evidence support? What can’t this experiment establish?**

1. **Grader:** P2 full 4-test result vs P3; fresh P3 Test 2 scored 0.75, passed through 30/s, and failed at 40/s with 71.6% correctness and timeouts. This fresh result had no seat-rule violations; do not import older runs’ three-violation result.
2. **Catalog:** report median, aggregate p95, throughput and component timing from §3B. Discuss small differences and variability. SQL plan is index evidence, not proof of topology-level gain.
3. **Replication:** report four accepted trial rows, pooled means, trial medians, and p95s because summaries differ by statistic. Explain sync latency/durability expectation and async acknowledged-write risk. Limit the zero-missing result to IDs in the pre-stop audit snapshot; the snapshot-to-stop interval is not fenced. Include 1,667–1,838 errors and HTTP status/exception detail as interruption/availability evidence.
4. **Recommendation:** make the team’s recommendation from the durability/availability goal and observed evidence. Do not claim a decisive latency winner: pooled commit mean favors sync (5.376 vs 5.621 ms), median-of-trial-medians favors async (4.944 vs 5.274 ms), and p95 favors async (8.796 vs 8.388 ms). Qualify with two trials/mode, one host, severe request interruption, manual promotion, and the audit snapshot-to-stop gap. The observed async snapshots with zero missing IDs do not establish a loss guarantee.

### Conclusion and limitations

- Summarize only claims supported by the saved reports.
- Explicit limitations: small n=2 per replication mode; one host; manual stop/promote; no high-latency/network-partition/host-loss tests; high interrupted-request error totals; no timestamped/fenced transaction boundary between ID snapshot and stop; representative SQL plan is a small route sample; catalog added nodes share underlying host resources.
- Possible next experiments: more trials and order randomization; controlled failure offset and timestamp marker; load levels that avoid overwhelming the one-host test environment; network partition/standby lag; multi-host machines; record client-side per-second request/error and API-health timeline; verify a post-promotion booking in each trial.

## 10. Reproduction command templates

Run grader tools from the repository root after starting each target API on its own port; do not point both runs at one server. The runner sends HTTP requests and writes a JSON result per test plus a summary CSV.

```powershell
uv run python airline\scripts\run_grader_suite.py --url http://127.0.0.1:<PROJECT2_PORT> --seed 4340 --label project2-fresh
uv run python airline\scripts\run_grader_suite.py --url http://127.0.0.1:<PROJECT3_PORT> --seed 4340 --label project3-fresh
```

Run the fresh five-pair one/two-node comparison against Project 3 with the catalog restored to `two_nodes` when finished:

```powershell
uv run python airline\scripts\benchmark_search.py --url http://127.0.0.1:<PROJECT3_PORT> --requests 400 --workers 16 --seed 4340 --warmup-requests 25 --compare-trials 5 --output results\search-comparison-fresh.csv --explain
```

Recovery reproduction: follow README section 9 with a fresh Compose project and volume per trial, free API port, clean preflight, 60 seconds/eight workers, unique load-report path, and the drill running with the load client. The current reports compare a post-gate ID snapshot but do not fence writes until the primary stop. Preserve client errors and never reuse a promoted volume. Do not launch additional recovery trials without team approval.

Then make charts from the exact intended reports, not wildcard auto-selection:

```powershell
uv run python airline\scripts\make_presentation_figures.py --recovery <sync-a.json> <sync-b.json> <async-a.json> <async-b.json>
uv run python airline\scripts\render_diagrams.py
```

## 11. Verified reference list starter

Use the citation style your course specifies; the following metadata was checked against source records.

1. PostgreSQL Global Development Group. (2026). *PostgreSQL 17 Documentation: Log-Shipping Standby Servers, Synchronous Replication, and Using EXPLAIN.* https://www.postgresql.org/docs/17/warm-standby.html ; https://www.postgresql.org/docs/17/using-explain.html ; https://www.postgresql.org/docs/17/runtime-config-replication.html
2. Polyzois, C. A., & García-Molina, H. (1994). Evaluation of remote backup algorithms for transaction-processing systems. *ACM Transactions on Database Systems, 19*(3), 423–449. https://doi.org/10.1145/185827.185836
3. Humborstad, R., Sabaratnam, M., Hvasshovd, S.-O., & Torbjørnsen, Ø. (1997). 1-Safe Algorithms for Symmetric Site Configurations. *Proceedings of the 23rd International Conference on Very Large Data Bases*, 316–325. https://dblp.org/rec/conf/vldb/HumborstadSHT97.html
4. Project repository. Flight Control: https://github.com/LPahlas/flight-control. Insert final commit URL after committing current source/results and ensuring it reproduces the reported test/figure set.

Do not use sources about generic consensus or distributed locks to imply this app implements them. The measured architecture is PostgreSQL physical streaming replication for the booking database and separate application-level year routing for read-mostly catalog data.
