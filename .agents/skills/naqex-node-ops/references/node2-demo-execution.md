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
6. Before every order, `validate_admission()` rereads the MT5 terminal directly.
   It calculates one-lot loss from `order_calc_profit`, margin from
   `order_calc_margin`, and open-position risk from broker state; it rejects
   missing/wrong directional SL, stale quotes, lot rounding drift, margin >85%,
   over-cap symbol/factor risk, and any fake derived sizing fields.
7. Run at most 24 hours. At deadline or owner stop, write `FLATTEN_ALL`; require
   positions/orders/inflight/orphan-no-SL = 0, Algo OFF, and terminal process 0
   before declaring kill-flat complete.
8. Persist TCA and admission traces in `.runtime/`; never put account login,
   password, IP, or raw secret into tracked artifacts.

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
