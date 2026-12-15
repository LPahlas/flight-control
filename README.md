# Flight Control

Follow these steps to download Flight Control, start its reference airline
and PostgreSQL database, and run the tests. The commands below are for
Windows PowerShell.

## 1. Install the prerequisites

Install:

- [Git for Windows](https://git-scm.com/download/win)
- [Docker Desktop](https://www.docker.com/products/docker-desktop/) and start
  Docker Desktop before continuing
- [uv](https://docs.astral.sh/uv/getting-started/installation/)
- Python 3.12 or newer

## 2. Clone the repository from GitHub

On the Flight Control GitHub repository page, select **Code**, choose **HTTPS**,
and copy the repository URL. Open a PowerShell terminal and run the following
commands. They clone the repository into your Documents folder:

```powershell
Set-Location "$HOME\Documents"
git clone https://github.com/LPahlas/flight-control.git
Set-Location "$HOME\Documents\flight-control"
uv sync
```

`uv sync` installs Flight Control and its dependencies. The last command also
sets the current directory to the repository root, which contains
`pyproject.toml`. Run the remaining `uv` and `docker compose` commands from
this directory. If you cloned the repository somewhere else, replace
`$HOME\Documents\flight-control` in the commands below with your clone's
location.

## 3. Open Docker, Start the airline and database
Open up Docker Desktop. There you will see the airline container, and later its standby counterparts reside there.

Keep the first PowerShell terminal open. From the repository root, start the
services:

```powershell
docker compose up --build
```

This starts the booking PostgreSQL primary and standby, two catalog shards,
and the airline API. The default configuration uses two catalog nodes and
synchronous booking replication. On its first start, the application creates
the database schema and loads the 2027 and 2028 schedules; this can take a
little while. Wait until the `airline` service is healthy. PostgreSQL data is
kept in Docker volumes, so it remains when the services stop and start again.

## 4. Test Airline as user & Extra Credit Dashboard

Wait for the `airline` service status to show **healthy** and for the health
request to return a response before continuing.

Leave the first terminal running. Open a **second PowerShell terminal** and
change its directory to the repository root:

```powershell
Set-Location "$HOME\Documents\flight-control"
docker compose ps
```

Check that the airline API responds:

```powershell
curl.exe http://localhost:8080/health
```

The API does not require an API key. The airline's traveler website is at
[http://localhost:8080/ui/](http://localhost:8080/ui/). You can search for
flights, hold seats, confirm a booking with a demo payment, and look up or
cancel a booking using its reference.

The website at "http://localhost:8080/ui/" is the extra credit frontend

## 5. Run the project test suite

In the second terminal, still at the repository root, run the automated
project tests:

```powershell
uv run pytest
```

## 6. Run Flight Control tests 2–5 with the project seed

The assignment asks for the same seed on Project 2 and Project 3. Run this
command once against each version, changing the label and saving each result
set. Tests run in order and the script saves the full JSON responses and a
summary CSV under `results/grader`. Check each test's `score` and `gates_ok`; a passing pytest suite does not imply that the Flight Control grader tests passed. Fresh seed-4340 grader results are saved under `results/grader/project2-fresh` and `results/grader/project3-fresh`. Project 2 Tests 2–5 scored 1.0. Project 3 Test 2 scored 0.75 (passed through 30/s; failed at 40/s with timeouts); Tests 3–5 scored 1.0. The current grader graphs use these fresh result summaries.

```powershell
uv run python airline\scripts\run_grader_suite.py --url http://localhost:8080 --seed 4340 --label project3
```

Stop the Project 3 container in Docker, using the square next to the container, before running Project 2 and its measurements.
For the Project 2 baseline, the last pre-Project-3 commit is `3059620`. From
this (Project 3's) repository root, create a separate worktree and start its airline with this command:

```powershell
git worktree add ..\flight-control-project2 3059620
Set-Location ..\flight-control-project2
docker compose up --build -d
```
If project 2 fails to load up, try the above command again, potentially on a fresh terminal under Project 3's repository ("flight-control").

In another terminal at the current Project 3 repository ("flight-control"), run:

```powershell
uv run python airline\scripts\run_grader_suite.py --url http://localhost:8080 --seed 4340 --label project2
```

Then stop the Project 2 containers with `docker compose down` from its
worktree, return to this repository, start Project 3, and run the first
command with `--label project3`.
```powershell
Set-Location "$HOME\Documents\flight-control"
docker compose up --build
uv run python airline\scripts\run_grader_suite.py --url http://localhost:8080 --seed 4340 --label project3
```
Tests 2–5 clear the airline's holds and
bookings before running. Use a development database whose data can be reset.
Test 4 restarts the airline; Docker Compose starts it again automatically.
Keep the seed, test list, and API port the same for both runs.

## 7. Compare one and two catalog nodes

The catalog is split by flight year: in the two-node layout, 2027 and 2028
are stored on different nodes. If more nodes than catalog years are active,
the extra nodes hold read replicas of a year so searches can be spread across
them. Keep `catalog.mode = "two_nodes"` while comparing; the benchmark changes
the active topology through the admin rebalance endpoint and restores two
nodes when it finishes.
In [Cluster.toml](Cluster.toml), ensure mode = "two_nodes" under catalog. 
If it wasn't configured that way, make the change and restart the container.
```powershell
docker compose down
```
```powershell
docker compose up --build
```


Then, compare 1 versus 2 catalog nodes:
```powershell
uv run python airline\scripts\benchmark_search.py --url http://127.0.0.1:8080 --requests 400 --workers 16 --seed 4340 --warmup-requests 25 --compare-trials 5 --output results\search-comparison.csv --explain
```

Each paired trial runs one node and two nodes; the order alternates to reduce
order and cache bias. The warm-up requests are not included in measurements.
The CSV records each request's full response time and server timings for the
catalog search, booking-database availability lookup, and total API time.
Per-topology summaries include all five trials, and `--explain` saves plans
for one representative route in each topology. The script leaves the catalog
in its default two-node state.

Use the same catalog years, seed, request count, worker count, and machine
when repeating the comparison. The topology and plan endpoints are available
at `/admin/catalog/topology` and `/admin/catalog/explain`.

## 8. Try automatic catalog scaling

Set `catalog.mode = "automatic"` in `airline\cluster.toml`, rebuild the airline,
and start the scaler from a second terminal:

```powershell
docker compose up --build -d airline
uv run python airline\scripts\scale_catalog.py
```

The controller reads Docker CPU/RAM statistics and airline booking-latency
metrics, then starts or stops nodes from the predeclared eight-node pool.
Scaling decisions and thresholds are in `cluster.toml`; transaction latency
is measured but is not part of the default scale-up rule. The Docker Engine
must have at least the configured 4 GiB reserve plus 256 MiB for each active
catalog node. Press **Ctrl+C** to stop the controller.

## 9. Measure booking failover

Each failover trial must use a **new Compose project name and a free host port**.
After a standby is promoted, its volume is a primary and must not be reused as
a standby. Use a separate project for every trial. Do not remove volumes until
you are certain you no longer need the trial data.

### Configure a trial once

In the PowerShell terminal at the repository root, set the result number and
base port here. These are the only two values you need to change when choosing
a different result-number suffix or moving the trial to another port:

```powershell
$resultNumber = 4
$basePort = 8098
```

Set the trial identity and replication mode. The example below is the first
synchronous trial. The port is calculated from `$basePort`; use a different
`$portOffset` for each additional trial so that every trial gets a distinct
port.

```powershell
$trial = "sync-a"
$portOffset = 0
$mode = "synchronous"

$port = $basePort + $portOffset
$projectName = "recovery-$trial-final$resultNumber"
$preflightReport = "results\preflight-$projectName.json"
$loadReport = "results\load-$projectName.json"

New-Item -ItemType Directory -Force results | Out-Null
if (Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue) {
    throw "Port $port is already in use. Choose another base port or port offset."
}
```

For the four matched trials, use these settings, recalculating the derived
variables (`$port`, `$projectName`, `$preflightReport`, and `$loadReport`) after
each change:

| Trial | `$trial` | `$portOffset` | `$mode` |
|---|---|---:|---|
| Synchronous A | `sync-a` | `0` | `synchronous` |
| Synchronous B | `sync-b` | `1` | `synchronous` |
| Asynchronous A | `async-a` | `2` | `asynchronous` |
| Asynchronous B | `async-b` | `3` | `asynchronous` |

For example, before the second trial, change the three trial settings and
recalculate the derived values:

```powershell
$trial = "sync-b"
$portOffset = 1
$mode = "synchronous"

$port = $basePort + $portOffset
$projectName = "recovery-$trial-final$resultNumber"
$preflightReport = "results\preflight-$projectName.json"
$loadReport = "results\load-$projectName.json"
```

The same pattern applies to the asynchronous trials; change `$trial`,
`$portOffset`, and `$mode` to the values in the table. Keep `$resultNumber`
and `$basePort` unchanged for all four trials. If a selected port is occupied,
choose a different base port once, or adjust the offsets while keeping all four
ports distinct and free.

### Start the trial and verify replication

Start the Compose project. The environment variables are set only for this
command; the values are passed into Compose when it creates the containers:

```powershell
$env:AIRLINE_PORT = "$port"
$env:AIRLINE_REPLICATION_MODE = $mode
docker compose --project-name $projectName up --pull always --build -d
Remove-Item Env:\AIRLINE_PORT
Remove-Item Env:\AIRLINE_REPLICATION_MODE
```

Wait until the API and databases are healthy, then verify the standby mode:

```powershell
docker compose --project-name $projectName ps
Invoke-RestMethod "http://127.0.0.1:$port/health"
Invoke-RestMethod "http://127.0.0.1:$port/admin/cluster/replication" | ConvertTo-Json -Depth 5
```

For synchronous mode, `booking_standby` must show `state=streaming` and
`sync_state=sync`. For asynchronous mode, it must show `state=streaming` and
`sync_state=async`. Do not continue when the API is unhealthy or the standby
state is wrong.

### Preflight, measured load, and failure

Run the 20-second preflight. It must complete bookings with no errors:

```powershell
uv run python airline\scripts\booking_load.py --url "http://127.0.0.1:$port" --duration 20 --workers 4 --output $preflightReport
$preflight = Get-Content $preflightReport -Raw | ConvertFrom-Json
if ($preflight.bookings -lt 1 -or $preflight.errors -gt 0) { throw "Preflight failed; stop and diagnose." }
```

Start the measured load in one terminal and leave it running:

```powershell
uv run python airline\scripts\booking_load.py --url "http://127.0.0.1:$port" --duration 60 --workers 32 --output $loadReport
```

While the measured load is running, start the drill from another terminal at
the repository root. First define the same trial variables in that terminal
(the values must match the load terminal), then run:

```powershell
uv run python airline\scripts\recovery_drill.py --project $projectName --port $port --mode $mode --load-report $loadReport --load-report-timeout 300 --load-activity-timeout 30
```
If the worker load does not trigger failover, increase number of workers above 32.

The drill waits for an increase in confirmed bookings to verify live traffic
before stopping the primary. It then promotes the standby, switches the API
to it, and measures the time until `/health` returns. After recovery it waits
for the load report file, then compares confirmed booking IDs before and
after promotion. The load report records booking-only commit, all-write
commit, and API response timing separately.

The load client may exit nonzero if a request times out during the planned
outage. Preserve its JSON report and distinguish interrupted requests from
confirmed booking IDs missing after recovery. Never hide an error count; rerun
or exclude a trial if its load failed before the planned outage or recorded no
successful bookings.

After the drill and load have finished, stop that trial's containers while
keeping its data volume:

```powershell
docker compose --project-name $projectName down
```

Do not use `down --volumes` unless you intentionally want to delete that
trial's database data. Do not reuse the same Compose project name for another
trial after standby promotion.

### Four matched trials and figures

Repeat the sequence for two synchronous and two asynchronous trials using the
settings table above. Keep each load and recovery report paired. Use identical
60-second, 32-worker measured loads, the same machine, and the same failure
procedure. The preflight is a separate short run and is not included in the
measured data. A different-duration load (such as a 300-second run) is
supplemental and must not be mixed into the matched four-trial comparison.

Regenerate presentation charts from the four live-activity-verified reports
using the exact paths from your completed trials. For example, if the recovery
drill created the four report files shown below, run:

```powershell
uv run python airline\scripts\make_presentation_figures.py --recovery `
  results\recovery-recovery-live-sync-a-20261213T022249Z.json `
  results\recovery-recovery-live-sync-b-20261213T022719Z.json `
  results\recovery-recovery-live-async-a-20261213T022501Z.json `
  results\recovery-recovery-live-async-b-20261213T022941Z.json
uv run python airline\scripts\render_diagrams.py
```

The generator writes commit-only latency, API response latency, recovery-time,
and confirmed-booking-loss charts to `results\figures`. It rejects reports
without measured commit-latency samples. The load generator's commit measurement
is the time spent in PostgreSQL COMMIT, including synchronous standby
acknowledgement in synchronous mode; it is not the full request time.

## 10. Regenerate all figures and diagrams

Run these commands from the repository root after updating the grader results,
search summaries, or recovery reports:

```powershell
uv run python airline\scripts\make_presentation_figures.py
uv run python airline\scripts\render_diagrams.py
```

With no `--recovery` argument, the chart generator selects reports with a
60-second load and at least 500 completed bookings, then requires at least two
synchronous and two asynchronous trials with matched load durations. For
presentation charts, pass the four intended recovery reports explicitly so
exploratory or older runs are not mixed in. Keep worker count, load duration,
and failure procedure matched.

These exact recovery paths were used to create the current matched-cohort figures.

```powershell
uv run python airline\scripts\make_presentation_figures.py --recovery `
  results\recovery-recovery-live-sync-a-20261213T022249Z.json `
  results\recovery-recovery-live-sync-b-20261213T022719Z.json `
  results\recovery-recovery-live-async-a-20261213T022501Z.json `
  results\recovery-recovery-live-async-b-20261213T022941Z.json
uv run python airline\scripts\render_diagrams.py
```

Each latest trial used a 60-second/eight-worker load, and the drill observed new
bookings before primary shutdown. No previously confirmed bookings were missing
in any audit. Load errors were high (1,609–1,736 per trial) due to requests
interrupted during promotion; disclose those counts. Median booking commit was
5.214 ms sync vs 5.074 ms async, and recovery was 29.016 s vs 29.812 s. These
are small single-host observations, not general guarantees. Exclude sync-7's
separate 300-second run from the matched cohort.

The chart generator writes SVG charts to `results\figures`, including grader
scores and load latency, catalog latency and per-trial results, search
component timings, failover recovery time, lost confirmed bookings, failover-load request errors, and booking
response latency. The separate diagram renderer writes exactly two additional
SVGs: `architecture.svg` and `api-sequence.svg`. Those two are design diagrams,
not data charts. After each new trial, rerun both commands; the first refreshes
the graphs using current result files and the second refreshes the diagrams.

## Stop the services

When finished, return to the first terminal and press **Ctrl+C** to stop the
foreground Compose services. To stop and remove the containers while keeping
the database volume, open a terminal at the repository root and run:

```powershell
docker compose down
```

To intentionally delete the database and all its saved data as well, run
`docker compose down --volumes` instead.

For the API contract and more information about the reference airline, see 
[CONTRACT.md](CONTRACT.md), [airline/README.md](airline/README.md),
[DATA_FLOW_DIAGRAM.md](DATA_FLOW_DIAGRAM.md), and
[PRESENTATION_OUTLINE.md](PRESENTATION_OUTLINE.md).
