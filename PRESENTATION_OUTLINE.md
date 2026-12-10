# Project 3 Presentation Outline

Plan for a 10-minute talk. The live UI and failover demonstration are outside
the 8–12 minute speaking time. Use measured charts from `results\figures`; do
not fill in result values until the trials have run.

| Slide | Time | Layout and content |
|---|---:|---|
| 1. Goal and change since Project 2 | 1 min | Left: the challenge—search a larger catalog while protecting the last seat. Right: three short changes: year-sharded search, a single booking primary, and a synchronous standby. |
| 2. System at a glance | 1.5 min | Show the overview from [DATA_FLOW_DIAGRAM.md](./DATA_FLOW_DIAGRAM.md). Point out that catalog shards hold different flight records, while the booking standby is a full copy. Keep the instructor dashboard outside the airline boundary. |
| 3. API sequence and catalog routing | 2 min | Use the appendix sequence in [DATA_FLOW_DIAGRAM.md](./DATA_FLOW_DIAGRAM.md). Trace one search to the shard for its flight year; then trace a hold and booking through the primary and its standby. Explain that booking writes are not distributed across catalog shards. |
| 4. Search and load evidence | 2 min | Show `grader-ab.svg`, `catalog-latency.svg`, `catalog-trials.svg`, and `catalog-components.svg` from `results\figures`. State the seed, request count, worker count, and that both database nodes share one Docker host. The five-trial run found no two-node speedup; use the trial and component charts to show the variability and where time was spent. Avoid claiming causes the measurements do not establish. |
| 5. Replication and recovery | 1.5 min | Show `recovery-time.svg`, `recovery-loss.svg`, and `booking-latency.svg`. State how many trials were run in each mode, what “recovered” means, and how many confirmed booking IDs were missing. Explain that synchronous commits wait for standby acknowledgement; asynchronous commits can be lost if the primary fails before replication catches up. |
| 6. Concurrency decision and limitation | 1 min | Walk through the last-seat race: lock flight rows, check active holds and bookings, write all itinerary legs in one transaction. Mention the tradeoff: requests for the same flight wait; the project uses one booking primary rather than a multi-primary booking cluster. |
| 7. Conclusion | 1 min | Summarize the lesson: search can be partitioned, but seat correctness depends on one coordinated transaction path. End with the best-supported result and one limitation. |

## Demo checklist

The demo does not count toward the speaking time:

1. Open `http://localhost:8080/ui/`, search a route, and create a hold.
2. Confirm the hold into a booking and show its reference.
3. During a separate recovery trial, run booking traffic and launch
   `airline\scripts\recovery_drill.py`; show the promoted standby and report.

## Before presenting

- Run Project 2 and Project 3 grader tests 2–5 with the same seed.
- Run five alternating one-node and two-node search trials with the same workload settings.
- Run at least two synchronous and two asynchronous failover trials.
- Generate the SVG figures with
  `uv run python airline\scripts\make_presentation_figures.py`.
- Replace any general statement with the measured result and its unit. If a
  trial could not be completed, state that rather than implying it passed.
