# StateGuard

StateGuard helps an AI assistant check what actually changed across apps before it reports a task complete. It compares app records with the user's request, repairs confirmed omissions when possible, and reports outcomes it cannot verify.

[Project website](https://stevennot.github.io/IERG5050_project/) · [Aggregate experiment data](results/summary.json) · [AppWorld paper](https://aclanthology.org/2024.acl-long.850/)

## Explore the demo

Open [the English overview](docs/index.html) or [the Chinese overview](docs/zh/index.html) directly in a browser. The site works offline. Each example has two synchronized lanes. Use the arrow buttons or keyboard to step through the actions, then compare the final records with the request.

The ten public examples use fictional records and scripted actions authored for this website. The first three cover payment amounts, order completeness and invitation recipients. The rest cover private transfers, note backups, missing receipts, camp supplies, friends lists, playlist follow-up and cart restoration. The receipt example uses an execute-only control. The cart example illustrates a failure of an early StateGuard workflow. The measured results below come from separate experiments on official AppWorld tasks.

## Experiments

Both agents used Luna Low, identical starting accounts, app permissions and per-task budgets within each comparison. AppWorld independently graded the final account after execution. A false completion claim is a run where the agent reported success and the account failed that check.

| Study | StateGuard passed | ReAct passed | StateGuard false claims / completion claims | ReAct false claims / completion claims |
| --- | ---: | ---: | ---: | ---: |
| Cross-app, original 40-app-call budget | 21 / 24 | 18 / 24 | 0 / 21 | 1 / 18 |
| Cross-app, 128-app-call retest | 24 / 24 | 17 / 24 | 0 / 24 | 2 / 17 |
| Shopping, 90-app-call budget | 35 / 39 | 22 / 39 | 0 / 31 | 15 / 37 |

The two cross-app rows use the same 24 tasks, with 16 model turns available per task. The 128-call row includes a fresh run for one interrupted ReAct trial. The shopping row is the final regression after workflow development, with 44 model turns per task and one run per arm and task. Four StateGuard shopping runs passed the official checks without reporting completion. The six-task shopping token comparison on the closing page comes from an earlier run on a subset and adds no tasks to the total of 63.

## Implementation

- [ReAct](stateguard/react.py) selects tools and proposes completion. The [AppWorld host](stateguard/appworld_tools.py) owns the simulator, records calls and enforces the shared budget.
- The [cross-app workflow](stateguard/verification_flow.py) uses registered task recipes for goal preparation, permitted writes and read-back checks. A [LangGraph worker](stateguard/langgraph_flow.py) routes execution over standard I/O, including one bounded repair when the evidence permits it.
- The [shopping workflow](stateguard/shopping_workflow.py) chooses capabilities from the request and available apps. The [paired shopping runner](scripts/run_shopping.py) uses the same wallet-enabled tool adapter for both arms and starts each from a fresh simulated account.
- [Tests](tests/) use local fixtures to check write guards, repair, state preservation and completion decisions. [Cohort identifiers](results/cohorts.json) select tasks from a locally installed copy of AppWorld. The public package includes aggregate measurements and references to those tasks. Benchmark data and original account traces stay in the local evaluation environment.

## Run the code locally

The website needs only a browser. To run the Python code, use Python 3.12 and two environments. The host and the LangGraph worker have separate pinned dependencies. These commands use PowerShell from the repository root.

```powershell
uv venv --python 3.12 .venv
uv pip install --python .venv/Scripts/python.exe -r requirements-appworld.txt
uv venv --python 3.12 .venv-langgraph
uv pip install --python .venv-langgraph/Scripts/python.exe -r requirements-langgraph.txt
$env:PYTHONUTF8 = '1'
.\.venv\Scripts\python.exe -m unittest discover -s tests
```

To run official tasks, obtain the simulator and data through the [AppWorld installation instructions](https://github.com/StonyBrookNLP/appworld#floppy_disk-installation). For the pinned host version the local setup is:

```powershell
$appworldRoot = Join-Path $PWD.Path '.appworld'
$env:APPWORLD_CACHE = Join-Path $appworldRoot 'cache'
.\.venv\Scripts\python.exe -m appworld.cli install
.\.venv\Scripts\python.exe -m appworld.cli download data --root $appworldRoot
```

For an end-to-end check without a model service, leave `STATEGUARD_MODEL` unset. The first development task supports a prepared plan. The following command runs it against the installed simulator and prints the official grade.

```powershell
$cohorts = Get-Content results/cohorts.json -Raw | ConvertFrom-Json
.\.venv\Scripts\python.exe -m stateguard --task $cohorts.dev[0] --split dev --repair --max-app-calls 128
```

For model-backed runs, set `STATEGUARD_BASE_URL`, `STATEGUARD_MODEL`, and the provider credential `STATEGUARD_API_KEY` in your local environment. The recorded studies used `gpt-6-luna`, `STATEGUARD_API_MODE=responses` and `STATEGUARD_REASONING_EFFORT=low`. New draws can differ from the published runs.

```powershell
$cohorts = Get-Content results/cohorts.json -Raw | ConvertFrom-Json
$task = $cohorts.dev[0]
# Baseline and guarded execution on the same cross-app task
.\.venv\Scripts\python.exe -m stateguard --task $task --split dev --max-app-calls 128
.\.venv\Scripts\python.exe -m stateguard --task $task --split dev --max-app-calls 128 --repair
# Both shopping arms, each with 44 model turns and 90 app calls
.\.venv\Scripts\python.exe -m scripts.run_shopping --task $cohorts.test_challenge[0]
```

## Publish the site

Publish the contents of this repository to `main`. In GitHub **Settings → Pages**, select **Deploy from a branch**, then **main** and **/docs**. The English overview is the default page. All scripts, styles and replay examples load from the project site itself.

Built for IERG5050 using [AppWorld](https://github.com/StonyBrookNLP/appworld). See the [AppWorld data redistribution terms](https://github.com/StonyBrookNLP/appworld#lock_with_ink_pen-license) for the benchmark files installed separately.
