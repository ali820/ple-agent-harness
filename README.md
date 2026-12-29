# Verification-First Agent Harness for Physical-Engineering's Last Exam (PLE)

A verification-first engineering agent harness built on the official PLE `custom-openai` protocol (`taskbridge.py`), designed to maximize **hard-constraint compliance (`G = 1`)**, **deliverable format correctness**, and **optimized objective value (`O'`)** on constrained physical-engineering tasks.

## Target model & environment

- Submitted `model_api`: `google-cloud/gemini-4-hydrogen` (one of the official sponsored competition models listed on the Evaluation page).
- Protocol: official WebSocket JSON protocol (`serve.py`, `taskbridge.py`), communicating only with the declared model endpoint through the egress proxy.
- Runtime dependencies: `openai==3.26.1` and `websockets==15.0.1`, installed **fully offline** during `install` from bundled Linux wheels in `wheels_runtime/` (`uv pip install --no-index --find-links {src}/wheels_runtime ...`) so the build never depends on PyPI reachability.

## Key design components (all toggleable via env vars for controlled ablations)

1. **Offline engineering library preloading (`PRELOAD_LIBS`, default on)**:
   - Task containers are disconnected (`--network none`); models otherwise waste turns running `pip`/`apt` or hand-writing broken `.xlsx`/STEP XML.
   - Harness bundles ~200 MB of Linux wheels (`wheels/`: numpy, scipy with MILP, pandas, shapely, openpyxl, python-docx, ezdxf, lxml, pymupdf, ifcopenshell) and extracts them directly into `/tmp/ple_sitepkgs` via `zipfile` (no pip needed in task container), exporting `PYTHONPATH` for all `bash`/`run_python` calls and all reviewer checks.
2. **Drawing and document reading (`view_image`)**:
   - On multimodal endpoints (e.g., Gemini 4): renders PDF pages natively to bounded-size JPEG inside the task container (PyMuPDF) and attaches them via vision context, with automatic fallback if endpoint returns HTTP 400 on image input.
   - On text-only endpoints (e.g., DeepSeek `deepseek-v4-pro` or `gpt-oss`): automatically disables image attachments and returns **positioned text spans and vector geometry coordinates** extracted from PDFs, so models still receive spatial layout facts without burning turns on unreadable images.
3. **Local MCP auto-discovery bridge (`/tmp/ple_mcp.py`)**:
   - Many PLE tasks run local apps (OpenProject case tracking on `8108`, Wiki.js on `8111`, mail on `8105`, calendar on `8100`) with Streamable-HTTP MCP servers on loopback inside the task container even when protocol `mcp_servers` is empty.
   - During workspace precheck, harness discovers these local MCP endpoints in parallel, deploys a stdlib-only client (`/tmp/ple_mcp.py`) that handles SSE/JSON responses, 307/308 POST redirects, and auto-retries `{"request": ...}` parameter wrapping on schema errors, and injects discovered ports/tool samples into the initial context.
4. **Deliverable audit, exact-path mirroring & premature-exit gate (`deliverables.py`, `mirror_deliverables`)**:
   - Programmatic format audit: zip integrity + exact internal arcname listing, `.xlsx` readability with `openpyxl` (`data_only=True`) plus uncached-formula detection, `.docx`/`.pdf`/`.ifc`/`ezdxf` parsing checks.
   - Recognizes when candidate filenames are already satisfied **inside** `submission.zip` (preventing false-missing nudges that make agents scatter loose copies).
   - Mirrors deliverables to exact absolute output paths named in the instruction (including the `/filesystem/filesystem/...` variant listed in official `dev_set.yaml`), blocks exits with unfinished-intent phrases (e.g., "Let me check API access"), and ensures zero-deliverable runs do not terminate silently.
5. **Context management & effort discipline**:
   - Structured persistent engineering notes (`update_notes`) re-injected across context compaction (`COMPACT_AT_TOKENS = 90000`, safe for 128k-context sponsored models).
   - Default `REASONING_EFFORT = "medium"` and `MAX_OUTPUT_TOKENS = 16384`, with per-call watchdog `PER_CALL_TIMEOUT_SEC = 300` so a single slow stream cannot stall a 6-hour run. Prompt encourages prototype-first Python computation (write small scripts that print intermediate tables rather than thinking out full code in internal monologue) and optimization via exhaustive enumeration in code.
6. **Bounded, anti-over-intervention reviewer (`ENABLE_VERIFIER`, default on)**:
   - One fresh-context read-only review round (time-bounded), sharing preloaded offline libraries and read-only MCP tools.
   - Prompt restricts FAIL verdicts to **objective, verifiable defects** (path/zip/schema/format errors, numerical hard-constraint violations, superseded revision usage) and explicitly forbids overriding compliant cheaper designs on subjective "engineering habit". Worker fix pass is hard-capped at 8 tool steps.

## Honest provenance & local evaluation disclosure

- Official rules permit local development runs and generation of `artifacts/` using personal API models or self-hosted open-weight models (documented in the Competition Guide and Evaluation page, with the local model and judge disclosed in the Kaggle Writeup).
- **Harness code never reads `artifacts/`, git history, or ground-truth data, and contains no hardcoded task answers.** All task reasoning happens at runtime from `instruction` and project files via the declared model endpoint (`MODEL_NAME`, `MODEL_BASE_URL`, `MODEL_API_KEY` read from environment).

## Reproducing official checks

```bash
# From official google-research/ple checkout:
uv run python -m kit check /path/to/ple-eng-harness
uv run python -m kit artifacts /path/to/ple-eng-harness
```


---

## Repository & artifacts provenance note

- This repository hosts the competition harness implementation and its offline dependency wheels. It never contains Hugging Face PLE raw task data, task `task.toml` files, or hardcoded task answers.
- `artifacts/` (when generated via official `eval/run.py`) is committed as an unpacked directory together with `manifest.json` for server-side verification.
