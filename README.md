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

## 3. Start the airline and database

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
summary CSV under `results/grader`.

```powershell
uv run python airline\scripts\run_grader_suite.py --url http://localhost:8080 --seed 4340 --label project3
```

For the Project 2 baseline, the last pre-Project-3 commit is `3059620`. From
this repository root, create a separate worktree and start its airline:

```powershell
git worktree add ..\flight-control-project2 3059620
Set-Location ..\flight-control-project2
docker compose up --build -d
```

In another terminal at the current Project 3 repository, run:

```powershell
uv run python airline\scripts\run_grader_suite.py --url http://localhost:8080 --seed 4340 --label project2
```

Then stop the Project 2 containers with `docker compose down` from its
worktree, return to this repository, start Project 3, and run the first
command with `--label project3`. Tests 2–5 clear the airline's holds and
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

Always use a fresh project name and free host port for each trial. A promoted
standby volume is now a primary and cannot be reused as a standby. Before
starting the measured load, verify the standby is streaming with `sync_state=sync`
(or `async` for asynchronous trials). The updated API fails fast if synchronous
mode has no streaming synchronous standby.

Run each trial in an isolated Compose project with a unique project name and
free host port. This gives each trial its own containers and database volumes;
the drill stops only the primary belonging to the project you specify. Do not
reuse a project name after a failover, and do not restart that trial's old
primary after promotion. Keep the project name, port, mode, load-report path,
and recovery-report path paired throughout the trial.

### Synchronous example

Start an isolated synchronous trial from the repository root. Remove the
PowerShell overrides after Compose has created the containers so they do not
affect later Compose commands in that terminal:

```powershell
$env:AIRLINE_PORT = "8084"
$env:AIRLINE_REPLICATION_MODE = "synchronous"
docker compose --project-name recovery-sync-6 up --pull always --build -d
Remove-Item Env:\AIRLINE_PORT
Remove-Item Env:\AIRLINE_REPLICATION_MODE
```

Wait until the airline, database, and standby report healthy:

```powershell
docker compose --project-name recovery-sync-6 ps
Invoke-RestMethod "http://127.0.0.1:8084/health"
Invoke-RestMethod "http://127.0.0.1:8084/admin/cluster/replication" | ConvertTo-Json -Depth 5
```

Before collecting a measured trial, run a short preflight in another terminal.
This catches setup errors before the measured load begins:

```powershell
uv run python airline\scripts\booking_load.py --url http://127.0.0.1:8084 --duration 30 --workers 4 --output results\preflight-recovery-sync-6.json
$preflight = Get-Content results\preflight-recovery-sync-6.json -Raw | ConvertFrom-Json
if ($preflight.bookings -lt 1 -or $preflight.errors -gt 0) { throw "Preflight failed; do not run the measured trial." }
```

Confirm replication reports a streaming standby with `sync_state` set to
`sync`. Start the measured load and leave it running:

```powershell
uv run python airline\scripts\booking_load.py --url http://127.0.0.1:8084 --duration 300 --workers 8 --output results\load-recovery-sync-6.json
```

While that command runs, trigger the drill in a third terminal. The drill stops
the primary, promotes the standby, restarts the API against the promoted
standby, waits for the load report, and writes a timestamped recovery JSON:

```powershell
uv run python airline\scripts\recovery_drill.py --project recovery-sync-6 --port 8084 --mode synchronous --load-report results\load-recovery-sync-6.json
```

Check that the API responds and inspect the report under `results` for recovery
seconds and confirmed bookings lost. Errors during the failover window can be
expected; the preflight is the check that the stack handled bookings before
the drill.

### Asynchronous comparison and repeat trials

Use the same duration and worker count for both replication modes. For each
additional trial, choose a new project name and free port. For example, the
first asynchronous trial can use `recovery-async-6` and port `8085`:

```powershell
$env:AIRLINE_PORT = "8085"
$env:AIRLINE_REPLICATION_MODE = "asynchronous"
docker compose --project-name recovery-async-6 up --pull always --build -d
Remove-Item Env:\AIRLINE_PORT
Remove-Item Env:\AIRLINE_REPLICATION_MODE
```

Repeat the health and replication checks, preflight, and measured load for
that project, changing the URL and output filenames consistently:

```powershell
uv run python airline\scripts\booking_load.py --url http://127.0.0.1:8085 --duration 30 --workers 4 --output results\preflight-recovery-async-6.json
$preflight = Get-Content results\preflight-recovery-async-6.json -Raw | ConvertFrom-Json
if ($preflight.bookings -lt 1 -or $preflight.errors -gt 0) { throw "Preflight failed; do not run the measured trial." }
uv run python airline\scripts\booking_load.py --url http://127.0.0.1:8085 --duration 300 --workers 8 --output results\load-recovery-async-6.json
```

While the measured load is running, start the matching drill from another
terminal:

```powershell
uv run python airline\scripts\recovery_drill.py --project recovery-async-6 --port 8085 --mode asynchronous --load-report results\load-recovery-async-6.json
```

Collect at least two trials per replication mode, using new project names,
ports, and result filenames each time. Keep the worker count, load duration,
and machine the same across trials. The drill leaves the promoted standby
running as the new primary. Preserve each `recovery-*.json` report and its
associated `load-*.json` file for reproducibility.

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

For the current controlled runs, use:

```powershell
uv run python airline\scripts\make_presentation_figures.py --recovery `
  results\recovery-recovery-sync-3-20261210T043320Z.json `
  results\recovery-recovery-sync-4-20261210T043540Z.json `
  results\recovery-recovery-async-1-20261210T043753Z.json `
  results\recovery-recovery-async-2-20261210T044021Z.json
uv run python airline\scripts\render_diagrams.py
```

The chart generator writes SVG charts to `results\figures`, including grader
scores and load latency, catalog latency and per-trial results, search
component timings, failover recovery time, lost confirmed bookings, and booking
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
