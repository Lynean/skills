# Day-2 Bring-Up & Failure Forensics

Use this reference when bringing up new physical hardware on the bench or diagnosing a real failure in hardware, firmware, or software. Never guess a root cause from code alone — measure and reproduce first.

## Hardware Bench Bring-Up (In Strict Order)
Stop before energizing hardware unless the user authorized it.

1. **Visual & Continuity Check (Power OFF):**
   - Inspect under magnification for solder bridges, tombstoned passives, reversed diodes/LEDs/polarized caps, and IC pin-1 orientation.
   - Measure resistance to `GND` on `VBUS`, `VBAT`, and every regulated rail (`VDD`). A near-short (`< 10 Ω` on a low-power logic rail) stops bring-up immediately.
2. **Current-Limited First Power-Up:**
   - Power from a bench supply with current limit set to `~1.5×` expected idle draw (e.g., `20–50 mA` for a wearable/MCU board) **before** connecting a LiPo cell.
   - Verify no component heats up and measure each regulator output (`VDD`) against its datasheet tolerance.
   - **Before steps 3–4 (flashing / radios / active peripherals):** raise the current limit to expected peak draw from the datasheet plus margin, and check for supply current-limiting before diagnosing any reset or flash failure as a firmware fault.
3. **Debug / Programming Interface:**
   - Confirm SWD/JTAG/USB-UART enumerates and reads the MCU device ID cleanly before flashing application firmware.
4. **Bus & Peripheral Sanity (One Subsystem at a Time):**
   - Run an I2C/SPI bus scan; confirm every expected address ACKs and every `WHO_AM_I` register matches its datasheet value.
   - Verify interrupts, charging current/termination, and sleep current individually before running the full application loop.

## Evidence-First Bug Fix & Forensics Loop

**Side-effect safety check first:** Before re-running any failing command, check whether it writes, deletes, sends, migrates, or flashes/powers hardware. If it does, run on a copy, dry run, or mock — or ask the user first. Never reproduce a short, overheating, or actuator fault without explicit authorization.

### Tier 1 — Obvious Mechanical Fix (Fast Path)
Allowed **only** when ALL of the following hold:
- You reproduced the exact failure first (when safe) so you actually observed `fail` before editing.
- The defect is strictly mechanical and verified at its definition (e.g., missing import of an installed module, misspelled identifier or dict key confirmed at the producer).
- The fix touches **1 file** and does **not** add `try/except`, `.get()`/default/`None` guards, signature changes, or test edits.

**Procedure:** Apply the 1-file fix → re-run the failing command to prove `fail → pass` → run the **existing test suite** (allow no new failures; if no tests exist, say so). Tier 1 explicitly skips `engine.py mistakes` and blind review.

### Tier 2 — Full Forensics Loop (Required Otherwise)
Required whenever the root cause isn't obvious from the traceback, the fix touches **>1 file** / an interface / a test, adds a fallback/guard, **Attempt #1 failed** (Attempt #2+ circuit-breaker), or the error is remote/hardware-only:
1. **Reproduce on a safe surface:** Capture exact failing inputs, measurements, logs, or oscilloscope/logic traces. Record the failing command or bench setup.
   - **Authorized remote runners (e.g., Colab / cloud GPU):** If the user already authorized remote runs, treat that remote runner as a valid reproduction surface within the run budget — don't stop to re-ask permission on every failure.
   - **If not reproducible on any authorized surface (hardware-only / unavailable):** Do **not** silently rewrite behavior. Add diagnostic logging only, or stop at the evidence boundary, label the cause **unproven**, and ask the user for the authorized remote rerun/measurement.
2. **List 2–3 competing hypotheses:** Do not anchor on the first guess.
3. **Eliminate by measurement:** Instrument or probe to rule hypotheses out until one surviving mechanism is proven.
4. **Apply the smallest root-cause fix:** Fix the first wrong decision, not the symptom. Never revert failed attempts with `git checkout` or `git reset` (which can wipe uncommitted user work) — undo only your own failed hunks.
5. **Prove `fail → pass` + no regressions:** Re-run the exact original reproduction AND the existing test suite.
6. **Encode permanently:** Add a unit test, HAL mock test, or checker rule (`verify_design.py`, `pcb_check.py`, `fw_check.py`) that fails if this bug ever returns (and run `engine.py mistakes` + blind review for non-trivial fixes).

### Bounded Remote Provisioning & Cleanup
When provisioning or running remote GPUs/VMs (e.g., Colab L4/T4, cloud runners):
- Put a **hard timeout** on every provision/exec command and cap retries at **max 2 failures**.
- Before retrying or spawning a replacement session, **list existing sessions** and reuse or stop orphaned ones (prevents runaway GPU billing and stuck tasks).
- After 2 provisioning failures, **stop and report the infra blocker** with captured diagnostics instead of looping; continue local work meanwhile.

### Optional Mechanical Guard (`scripts/error_guard.py`)
To enforce the Attempt #2+ circuit-breaker, anti-masking guard, and 3-cycle no-progress tuning breaker mechanically (beyond markdown), wire `python <skill>/scripts/error_guard.py` into your host's hooks:
- `UserPromptSubmit` → `python <skill>/scripts/error_guard.py prompt` (detects pasted tracebacks/failures and opens an incident)
- `PreToolUse` (Edit/Write) → `python <skill>/scripts/error_guard.py pre-edit` (blocks Attempt #2+, >1-file edits, `.get()`/`try`/`None` masking, or ≥3 non-improving tuning cycles on one file with exit code `2`)
- `PostToolUse` (Bash/run) → `python <skill>/scripts/error_guard.py post-run --hook-event PostToolUse` (clears incident ONLY when the recorded repro command or a real test runner passes)
- `PostToolUseFailure` (Bash/run, required on Claude Code) → `python <skill>/scripts/error_guard.py post-run --hook-event PostToolUseFailure` (records observed failure and advances attempt count)
- Record tuning evals: `python <skill>/scripts/error_guard.py record-eval --file <path> --metric <float> [--verdict pass|fail] [--sweep]`
- Unlock Tier-2 edits after diagnosis: `python <skill>/scripts/error_guard.py diagnose --root-cause "..." --hypotheses "..."`
