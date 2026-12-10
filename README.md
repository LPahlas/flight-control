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

Use an isolated Compose project so the drill does not stop or change the
default project's database. The unique project has its own persistent volumes.
Start it on a free port, for example:

```powershell
$env:AIRLINE_PORT = "8081"
$env:AIRLINE_REPLICATION_MODE = "synchronous"
docker compose --project-name recovery-a up --build -d
Remove-Item Env:\AIRLINE_PORT
Remove-Item Env:\AIRLINE_REPLICATION_MODE
```

Wait for `http://localhost:8081/health`, then generate booking traffic against
that port in a second terminal:

```powershell
uv run python airline\scripts\booking_load.py --url http://127.0.0.1:8081 --duration 300 --workers 8 --output results\load-recovery-a.json
```

Confirm `/admin/cluster/replication` reports a synchronous standby. While the
load command is still running, use a third terminal to promote the standby and
measure recovery:

```powershell
uv run python airline\scripts\recovery_drill.py --project recovery-a --port 8081 --load-report results\load-recovery-a.json
```

The report records recovery time and confirmed booking IDs missing after
promotion under `results`. The drill intentionally leaves the promoted
standby running as the new primary; do not restart the old primary as a
standby without rebuilding its replication state. Use a new project name for
another trial. Keep each result file for the presentation and paper.

For an asynchronous comparison, start a separate project with the mode
override, for example on port 8082:

```powershell
$env:AIRLINE_PORT = "8082"
$env:AIRLINE_REPLICATION_MODE = "asynchronous"
docker compose --project-name recovery-async-a up --build -d
Remove-Item Env:\AIRLINE_PORT
Remove-Item Env:\AIRLINE_REPLICATION_MODE
```

Run the same `booking_load.py` command against port 8082 with an output path,
then:

```powershell
uv run python airline\scripts\recovery_drill.py --project recovery-async-a --port 8082 --mode asynchronous --load-report results\load-recovery-async-a.json
```

Repeat with new project names and ports to collect at least two trials per
mode. Do not compare trials with different worker counts or load durations.

## 10. Create figures for the presentation

After collecting both grader result sets, one-node and two-node search
summaries, and at least two recovery reports per replication mode, create the
SVG figures:

```powershell
uv run python airline\scripts\make_presentation_figures.py --recovery `
  results\recovery-recovery-sync-3-20261210T043320Z.json `
  results\recovery-recovery-sync-4-20261210T043540Z.json `
  results\recovery-recovery-async-1-20261210T043753Z.json `
  results\recovery-recovery-async-2-20261210T044021Z.json
uv run python airline\scripts\render_diagrams.py
```

The charts are written to `results\figures`: Flight Control scores and Test 2
load latency, catalog latency summaries and per-trial p95 latency,
catalog-versus-availability timing, recovery time, confirmed-booking loss, and
booking response latency. Use `--recovery` to select the recovery reports for
the four controlled trials; do not include the earlier `localhost` load trial
when plotting booking latency. The renderer also produces architecture and
API-sequence SVGs. The chart script checks that Project 2 and Project 3 use
the same seed and the catalog trials use the same workload settings.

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
