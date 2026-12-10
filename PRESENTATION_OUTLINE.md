# Project 3 Presentation: Speaker Guide

Target a 9–10 minute talk; the live UI and failover demo are outside the
8–12 minute speaking window. Split the main talk between both presenters.

| Slide | Time | Presenter | What to show and say |
|---|---:|---|---|
| 1. Goal and evolution | 0.5 min | A | Project 2 established correct single-primary bookings. Project 3 adds a year-partitioned search catalog and a synchronous booking standby. State the question: can search be spread across nodes without weakening seat correctness or recovery? |
| 2. System architecture | 1 min | A | Show `architecture.svg`. The catalog nodes contain different year partitions; the booking standby is a full replica of the booking database, not another catalog shard. |
| 3. Catalog routing | 1 min | A | 2027 routes to `catalog-1`; 2028 routes to `catalog-2`. Search first legs by origin-local date. Connection candidates are routed by their local departure-time window, including both partitions if a layover crosses New Year. |
| 4. API sequence and seat correctness | 1.5 min | A | Show `api-sequence.svg`. Search reads catalog rows and then checks seat availability. Holds, bookings, and cancellations all use the booking primary; row locks and one transaction protect all itinerary legs. The standby acknowledges synchronous WAL before a successful write returns. The catalog shards never accept booking writes. |
| 5. Project 2 vs Project 3 load | 1.5 min | B | Show `grader-ab.svg` and `grader-load-p95.svg`. With seed 4340, both versions scored 1.0 on tests 2–5 and passed Test 2 at every offered rate through 40/s. At 40/s, Test 2 p95 server latency was 38.7 ms for Project 2 and 77.4 ms for Project 3. This is a latency trade-off, not a correctness failure; 40/s was the highest tested step, not a proven capacity limit. |
| 6. One vs two catalog nodes | 1.5 min | B | Show `catalog-latency.svg`, `catalog-trials.svg`, and `catalog-components.svg`. Five alternating paired trials used 400 requests per run, 16 workers, 25 warm-up requests before each run, and seed 4340. Median full response time was 142.7 ms with one node vs 140.9 ms with two; median-of-trial p95 was 188.4 vs 195.3 ms. The median improvement is small and the tail/throughput did not improve, so do not claim a general speedup. Both nodes shared one Docker host. |
| 7. Query-plan evidence | 0.75 min | B | Show the saved `EXPLAIN` excerpt. The lookup used `catalog_flights_by_origin_date` and an index scan, returning eight rows; execution was about 0.10 ms for this route. This confirms the index is used, not that two nodes make the whole API faster. |
| 8. Recovery results | 1.5 min | B | Show `recovery-time.svg`, `recovery-loss.svg`, and `booking-latency.svg`. Two synchronous and two asynchronous trials each ran 60 seconds of booking traffic with eight workers. Recovery, measured from primary stop to API health on the promoted standby, ranged from 22.8 to 23.6 seconds. No previously confirmed booking IDs were missing in any trial. Async replication can still lose an unreplicated commit; zero loss in two trials is an observation, not a guarantee. |
| 9. Takeaway and limitation | 0.5 min | A+B | The design keeps booking correctness centralized and partitions read-mostly catalog data. On this single host, two nodes gave only a small median-latency difference and no tail-latency advantage. Failover promotion is manual; the trials are small and do not establish production-scale behavior. |

## Evidence notes for both presenters

- **Flight Control A/B:** Project 2 and Project 3 used seed 4340. Both scored
  1.0 on tests 2–5. Test 2's p95 server latency by offered rate is plotted in
  `grader-load-p95.svg`; it should not be summarized as merely the score chart.
- **Catalog comparison:** Each of five paired trials reused the same seeded
  query mix and alternated topology order. There were 25 warm-up requests
  before each run and 2,000 measured requests per topology in total. The
  reported medians summarize the five per-run statistics; per-trial spread is
  visible in `catalog-trials.svg`.
- **Component timings:** Median catalog server timing was 62.2 ms with one
  node and 58.4 ms with two. Seat-availability timing was 18.0 vs 17.8 ms.
  These are subcomponents of API time; they are not additive independent
  experiments.
- **Failover accounting:** The recovery load generator reports requests
  interrupted by the failover window as errors. That count is separate from
  the confirmed-booking-ID audit; explain that distinction if asked.
- **Synchronous semantics:** The tested setting was
  `synchronous_commit=on`; the standby reported `sync_state=sync`. Say that
  commit acknowledgement waits for the synchronous standby's WAL flush, not
  that every change has already been replayed on the standby.
- **Automatic scaling:** The scaler was started successfully and observed the
  two-node topology, but idle CPU/RAM stayed well below its configured
  80% CPU / 85% RAM scale-up thresholds, so it took no action. The fixed
  one-vs-two-node benchmark is the controlled result. If the class expects an
  autoscaling demonstration, perform a separate, controlled scale-up/down
  trial; do not mix it into the fixed-topology comparison.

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

## Before presenting

- Confirm the current API health, two-node topology, and synchronous standby.
- Regenerate charts from the recorded data. Pass only the four controlled
  recovery reports to `make_presentation_figures.py`; exclude the earlier
  `localhost` load trial from booking-latency figures.
- Replace `[TEAM / PRESENTER NAMES]` and the date on the title slide.
- Rehearse the demo separately and have a screenshot/video backup for the
  paper requirement.
