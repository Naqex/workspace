# Node2 T3 Demo execution gate

Use this only for the bounded 10K T3 Demo lane on Node2. It is not a Live
execution grant and does not authorize another host, strategy, account, or
24-hour window.

## Required sequence

1. Require PR/branch policy code to be merged into the current base and CI green.
2. Load the tracked policy at
   `tooling/ai-engines/configs/demo_execution/node2_t3_demo_10k_v1.json`.
3. Keep the owner Ed25519 private key outside Git, for example
   `%USERPROFILE%\.naqex\keys\demo-owner\node2_demo_owner_ed25519`. The public
   key is pinned in the tracked contract. Produce a 24h owner authorization JSON
   receipt binding exact account/server, policy commit/hash, source/preset/binary
   hashes, CI receipt hash, Holdout `0`, spend `0 VND`, and expiry; sign its exact
   bytes with:

   ```powershell
   ssh-keygen -Y sign -n naqex-node2-demo-authorization-v1 `
     -f "$HOME\.naqex\keys\demo-owner\node2_demo_owner_ed25519" `
     "C:\Naqex\ops\node2-t3-demo\owner-demo-authorization.json"
   ```

4. Build the arm through
   `tooling/ai-engines/ops_cloud/node2_demo_execution.py`. It reads the policy,
   signature, CI receipt, binary manifest and executable once from the canonical
   Node2 runtime root, rejects reparses/changed bytes, acquires the policy-pinned
   Windows Named Mutex, and then reads the current MT5 account directly from the
   logged-in terminal. A second process/root cannot bypass the global mutex.
5. Arm only after `validate_arm()` returns `ARM_ALLOWED`. The direct MT5 snapshot
   must be at most 5 seconds old and exactly match the owner-signed private
   account identity on `FTMO-Demo`, Demo USD 10K, 1:100, connected, Algo ON,
   flat, no orders, and `metatester64.exe = 0`.
   Preserve the preflight receipt, authorization signature, lease and exact
   source/preset/binary hashes.
6. Before every entry order, `validate_admission()` rereads the MT5 terminal
   directly. It calculates one-lot loss from `order_calc_profit`, margin from
   `order_calc_margin`, and open-position risk from broker state, adjusting MT5
   broker server tick timestamps (`UTC+2` standard / `UTC+3` US DST). Missing or
   wrong directional SL, stale quotes, margin >85%, over-cap symbol/factor risk,
   or insufficient headroom reject only that intent (logged to
   `node2-t3-demo-intent-skips.jsonl`) without killing the run. Proposed lots
   above policy lots are capped down to the step-rounded policy limit instead of
   aborting. Identity drift, forged auth, and losing >5% of the 10K capital
   remain fatal.
7. Run at most 24 hours with a 180-second reconnect grace (`reconnect_grace_seconds`)
   to survive the nightly FTMO-Demo disconnect. While armed, exact 10K is still
   required at arm time, whereas post-trade balance/equity drift is allowed down
   to the 95% loss floor. At deadline or owner stop, write `FLATTEN_ALL`;
   `_flatten_all()` waits until `terminal_info().connected` is true before
   declaring flat, and requires positions/orders/inflight/orphan-no-SL = 0,
   Algo OFF, and terminal process 0 before declaring kill-flat complete.
8. Persist TCA and admission traces in `.runtime/`; never put account login,
   password, IP, or raw secret into tracked artifacts.

## Pinned owner runner

The execution preset is
`tooling/ai-engines/configs/demo_execution/T3_BALANCED_EV_P1_NODE2_DEMO.set`.
It is generated from the tracked research reference with deterministic
`build_node2_demo_bundle.py`; only dry-run/shadow/runner metadata changes.
The matching EA bridge is
`Naqex_Master_Prop7E_v103_Node2_DemoBridge.mq5`: with the bridge preset loaded,
`OnInit()` fails unless the Node2 runner bridge is enabled, and every intent is
written to `NODE2_T3_DEMO_INTENTS.csv` before the EA's trade branch returns
without calling `Buy` or `Sell`.

`ops_cloud/node2_demo_runner.py` is the only entry-order runner; the EA bridge
never calls `Buy` or `Sell` for entries, though it still closes/cancels its own
open positions on clock flatten, session close, and red-news pre-flatten while
`InpDryRunLogOnly=false`. It must run
in the logged-in Session 1 as one Scheduled Task, first in `--prearm-watch`
mode with Algo OFF. The watcher requires a fresh direct MT5 Demo snapshot,
the pinned bridge/preset hashes, zero positions/orders and MetaTester 0, and
writes `node2-t3-demo-heartbeat.json`. In `--run` mode, the runner archives any
stale `NODE2_T3_DEMO_INTENTS.csv` (in `mt5_files_root`) and cursor file before
writing the new producer key, skips intents older than 120 seconds, and checks
each cursor-committed intent with `validate_admission()` immediately before the
single `order_send` call; identity/auth/cursor violations fail closed, while
intent-level admission rejections and non-fatal broker reject retcodes are
recorded in `node2-t3-demo-intent-skips.jsonl`. Run mode also writes
`node2-t3-demo-tca.jsonl` (using actual sent volume and a `±1 day` deal window
for server timezone offset), flattens all positions/orders after verifying
terminal connectivity, closes the MT5 process, and requires a zero-process
kill-flat receipt before releasing the executor lease.

## Mandatory fail-closed outcomes

Reject the arm for Live/Real mode, wrong login/server, wrong currency/leverage,
non-10K balance/equity, invalid/forged/expired owner signature, missing
source/preset/binary pin, missing merged-policy commit or green CI, existing
Named Mutex/lease, non-flat or stale MT5 preflight, missing SL, broker sizing
drift, over-risk/over-lot, Holdout access, spend, or incomplete kill-flat driver.

## Evidence

Required receipts:

- account preflight;
- arm decision;
- executor-lock lifecycle;
- admission/TCA trace;
- kill-flat postcondition;
- full process cleanup;
- Holdout rows `0`, order_send_count equal only to the explicitly authorized
  Demo run, and spend `0 VND`.

No receipt from this lane is permission for Live, paid challenges, payout, or
Holdout 2025+.
