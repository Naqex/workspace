"""Offline source/compiled-pure-policy checks; never launches MQL/MT5 or a broker."""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[4]
EXPORTS = ROOT / "tooling/ai-engines/exports"
ORIGINAL = EXPORTS / "Naqex_Master_Prop7E_v103.mq5"
RESEARCH = EXPORTS / "Naqex_Master_Prop7E_v103_ParityResearch.mq5"


def function(source: str, name: str) -> str:
    match = re.search(r"\b(?:void|bool|int|double|string|uint)\s+" + re.escape(name) + r"\s*\(", source)
    if match is None:
        raise ValueError(f"Missing function: {name}")
    opening = source.index("{", match.end())
    depth = 0
    for end in range(opening, len(source)):
        depth += (source[end] == "{") - (source[end] == "}")
        if depth == 0:
            return source[opening : end + 1]
    raise ValueError("Unbalanced source")


def require_recovery_contract(source: str) -> None:
    reconcile = function(source, "ReconcileInFlightOrdersV103")
    load = function(source, "LoadInFlightJournalV103")
    save = function(source, "SaveInFlightJournalV103")
    process = function(source, "ProcessIntentAtomicallyV103")
    init = function(source, "OnInit")
    decision = function(source, "InFlightResolutionV103")
    if "sent_utc > 120" in reconcile or "nowUtc -" in reconcile:
        raise ValueError("Timeout must not release an unknown submission")
    if "ticket == 0" not in decision or "!snapshotOk" not in decision or "activeOrder" not in decision:
        raise ValueError("Unknown/partial snapshot resolution is unsafe")
    if "HistoryOrderSelect(ticket)" not in reconcile or "OrdersTotal()" not in reconcile:
        raise ValueError("Resolution requires terminal history and active-order reconciliation")
    if "RegisterInFlightV103(it, actualRiskPct, 0, true);" not in process:
        raise ValueError("Missing durable reservation before submission")
    if process.index("RegisterInFlightV103(it, actualRiskPct, 0, true);") > process.index("g_trade.Buy("):
        raise ValueError("Reservation was written after submission")
    if "LoadInFlightJournalV103()" not in init or init.index("LoadInFlightJournalV103()") > init.index(
        "RunMasterCycleV103()"
    ):
        raise ValueError("Recovery must complete before entries")
    if any(
        token not in load
        for token in (
            "InFlightHeaderV103()",
            "InFlightChecksumV103(payload)",
            "!ended",
            "InFlightRowV103(loaded[count]) != line",
        )
    ):
        raise ValueError("Partial/corrupt/unbound journal can be accepted")
    if any(token not in save for token in ("FILE_COMMON", "FileFlush(fh)", "FileMove(tmp", "written !=")):
        raise ValueError("Journal promotion is not fail-closed")
    if "existsError != ERR_FILE_NOT_EXIST" not in load:
        raise ValueError("Explicit initialization must distinguish a missing journal from filesystem errors")
    if (
        'StringReplace(diskPayload, "\\n", "\\r\\n")' not in save
        or "written != (uint)StringLen(diskPayload)" not in save
    ):
        raise ValueError("TXT journal byte count must account for native CRLF conversion")
    if function(source, "IsDryRunFailClosed").strip() != (
        "{\n   // This research copy cannot be armed by changing a preset. "
        "No grant/deployment is implied.\n   return true;\n}"
    ):
        raise ValueError("Research fork can be armed")


def test_original_and_shared_includes_are_unchanged():
    expected = {
        "Naqex_Master_Prop7E_v103.mq5": "e6b1b88be00a8470505c86dd1878664e08ce12d8e45203c05f733825f35c9ef5",
        "Include/Naqex_PropGuard.mqh": "9d7fb3c966688df9cd13ec376b7ea9d4770f5c30bb97b7e5a978d1fe0840e5ed",
        "Include/Naqex_Signals_7E.mqh": "2f5b7d7ccd7b8a88b7b9896259cbda846e5553cf6ceb868866f9566a860be738",
    }
    for name, digest in expected.items():
        assert hashlib.sha256((EXPORTS / name).read_bytes()).hexdigest() == digest


def test_recovery_wiring_rejects_timeout_reservation_and_checksum_mutations():
    source = RESEARCH.read_text(encoding="utf-8")
    require_recovery_contract(source)
    with pytest.raises(ValueError):
        require_recovery_contract(ORIGINAL.read_text(encoding="utf-8"))
    for mutated in (
        source.replace(
            "if(resolution == 0) continue;",
            "if((long)nowUtc - (long)g_inFlight[i].sent_utc > 120) g_inFlight[i].active = false;",
        ),
        source.replace("RegisterInFlightV103(it, actualRiskPct, 0, true);", "// reservation removed"),
        source.replace("InFlightChecksumV103(payload)", "0"),
        source.replace("ticket == 0 || !historyFound", "!historyFound"),
        source.replace("existsError != ERR_FILE_NOT_EXIST", "existsError != 0"),
        source.replace('StringReplace(diskPayload, "\\n", "\\r\\n");', "// newline conversion removed"),
    ):
        with pytest.raises(ValueError):
            require_recovery_contract(mutated)


def test_risk_formula_and_lot_arithmetic_are_not_changed():
    original = ORIGINAL.read_text(encoding="utf-8")
    source = RESEARCH.read_text(encoding="utf-8")
    assert function(source, "ComputePhaseRiskMultiplierV103") == function(original, "ComputePhaseRiskMultiplierV103")
    for start, end in (
        ("   double bal = AccountInfoDouble(ACCOUNT_BALANCE);", "   // Fail-closed DryRun / ShadowCompare gate"),
    ):
        original_process = function(original, "ProcessIntentAtomicallyV103")
        process = function(source, "ProcessIntentAtomicallyV103")
        assert (
            process[process.index(start) : process.index(end)]
            == original_process[original_process.index(start) : original_process.index(end)]
        )


def test_recovery_journal_identity_ticket_zero_and_partial_fill_are_preserved():
    source = RESEARCH.read_text(encoding="utf-8")
    row = function(source, "InFlightRowV103")
    assert "row.order_ticket" in row and "row.unknown_state" in row
    valid = function(source, "InFlightRowValidV103")
    assert "(ticket > 0 || unknown)" in valid
    load = function(source, "LoadInFlightJournalV103")
    assert "InpResearchInitializeEmptyJournal" in load
    assert "g_inFlightBoundLogin" in load and "g_inFlightBoundServer" in load
    assert "PositionsTotal() != 0 || OrdersTotal() != 0" in load
    assert "return true;" in function(source, "HasOpenOrInFlightForMagicV103")
    assert "g_inFlight[i].active = false" not in function(source, "OnTradeTransaction")
    assert "ReconcileInFlightOrdersV103" in function(source, "OnTradeTransaction")
    assert "(ret == TRADE_RETCODE_DONE_PARTIAL)" in function(source, "ProcessIntentAtomicallyV103")


def test_research_fork_cannot_be_armed_and_restore_precedes_signal_work():
    source = RESEARCH.read_text(encoding="utf-8")
    for key in ("InpDryRunLogOnly", "InpGuardDryRunLogOnly", "InpShadowCompareMode"):
        assert re.search(r"input bool\s+" + key + r"\s*=\s*true;", source)
        assert "!" + key in function(source, "OnInit")
    assert "return true;" in function(source, "IsDryRunFailClosed")
    init = function(source, "OnInit")
    assert init.index("LoadInFlightJournalV103()") < init.index("g_signals.Init(")
    assert "NOT DEPLOYED" in source and "NO BROKER EXECUTION AUTHORITY" in source


def test_compiled_actual_resolution_and_binding_bodies(tmp_path):
    source = RESEARCH.read_text(encoding="utf-8")
    resolve = function(source, "InFlightResolutionV103")
    bind = function(source, "InFlightBindingMatchesV103")
    csharp = (
        """using System;
public class RecoveryOracle {
const long ORDER_STATE_FILLED=4, ORDER_STATE_CANCELED=2, ORDER_STATE_REJECTED=5, ORDER_STATE_EXPIRED=6;
public static int Resolve(bool connected,bool snapshotOk,bool bindingOk,bool activeOrder,
ulong ticket,bool historyFound,long historyState,bool fillEvidence)
"""
        + resolve
        + "\npublic static bool Bind(long savedLogin,string savedServer,long currentLogin,string currentServer)\n"
        + bind
        + "\n}"
    )
    cs = tmp_path / "recovery.cs"
    cs.write_text(csharp, encoding="utf-8")
    ps = tmp_path / "oracle.ps1"
    ps.write_text(
        """$ErrorActionPreference='Stop'
[System.Diagnostics.Process]::GetCurrentProcess().PriorityClass='BelowNormal'
Add-Type -Path (Join-Path $PSScriptRoot 'recovery.cs')
$rows = foreach($connected in @($false,$true)) { foreach($snapshot in @($false,$true)) {
foreach($binding in @($false,$true)) { foreach($active in @($false,$true)) {
foreach($ticket in @(0,42)) { foreach($history in @($false,$true)) {
foreach($state in @(-1,0,1,2,3,4,5,6)) { foreach($fill in @($false,$true)) {
[pscustomobject]@{connected=$connected;snapshot=$snapshot;binding=$binding;active=$active;ticket=$ticket;history=$history;state=$state;fill=$fill;resolution=[RecoveryOracle]::Resolve($connected,$snapshot,$binding,$active,[System.UInt64]$ticket,$history,[long]$state,$fill)}
}}}}}}}}
$binding = @([RecoveryOracle]::Bind(42,'server-A',42,'server-A'),
[RecoveryOracle]::Bind(42,'server-A',42,'server-B'),
[RecoveryOracle]::Bind(42,'server-A',43,'server-A'),[RecoveryOracle]::Bind(0,'',0,''))
$outFile = Join-Path $PSScriptRoot 'oracle.json'
[pscustomobject]@{rows=@($rows);binding=$binding} | ConvertTo-Json -Depth 5 |
Set-Content -LiteralPath $outFile -Encoding utf8
""",
        encoding="utf-8",
    )
    shell = shutil.which("pwsh") or shutil.which("powershell")
    assert shell, "PowerShell/.NET compiler required for this offline source-body oracle"
    completed = subprocess.run([shell, "-NoProfile", "-File", str(ps)], capture_output=True, text=True, timeout=40)
    assert completed.returncode == 0, completed.stdout + completed.stderr
    output = json.loads((tmp_path / "oracle.json").read_text(encoding="utf-8-sig"))
    assert len(output["rows"]) == 1024
    assert output["binding"] == [True, False, False, False]
    for row in output["rows"]:
        expected = 0
        if (
            row["connected"]
            and row["snapshot"]
            and row["binding"]
            and not row["active"]
            and row["ticket"]
            and row["history"]
        ):
            if row["state"] == 4:
                expected = 1
            elif row["state"] in (2, 5, 6):
                expected = 1 if row["fill"] else 2
        assert row["resolution"] == expected
