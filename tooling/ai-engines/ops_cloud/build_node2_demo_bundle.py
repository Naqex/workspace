"""Build the hash-pinned Node2 Demo bridge source and execution preset."""

from __future__ import annotations

import hashlib
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[3]
EXPORTS = REPO_ROOT / "tooling" / "ai-engines" / "exports"
CONFIGS = REPO_ROOT / "tooling" / "ai-engines" / "configs" / "demo_execution"
SOURCE = EXPORTS / "Naqex_Master_Prop7E_v103.mq5"
PRESET = CONFIGS / "T3_BALANCED_EV_P1_RESEARCH_REFERENCE.set"
SOURCE_OUTPUT = CONFIGS / "Naqex_Master_Prop7E_v103_Node2_DemoBridge.mq5"
PRESET_OUTPUT = CONFIGS / "T3_BALANCED_EV_P1_NODE2_DEMO.set"
BASE_SOURCE_SHA256 = (
    "e6b1b88be00a8470505c86dd1878664e08ce12d8e45203c05f733825f35c9ef5"
)
BASE_PRESET_SHA256 = (
    "5d64b777ebe6fe84bd34dda24cb61d17689255f3dfdd291ed09821ba36d935fa"
)
DEMO_CONTRACT_SKU = "NODE2_T3_DEMO_PAIRED_10K_P1_BOUND24H"
INTENT_FILE = "NODE2_T3_DEMO_INTENTS.csv"
PRODUCER_KEY_FILE = "NODE2_T3_DEMO_PRODUCER.key"


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def require_once(text: str, anchor: str) -> None:
    if text.count(anchor) != 1:
        raise ValueError(f"Expected one builder anchor: {anchor}")


def build_source() -> str:
    if sha256(SOURCE) != BASE_SOURCE_SHA256:
        raise ValueError("Pinned T3 signal source hash drifted")
    text = SOURCE.read_text(encoding="utf-8")
    input_anchor = (
        "input bool   InpWritePrimaryHeartbeat       = false;      "
        "// true ONLY when explicitly promoted to sole account authority"
    )
    require_once(text, input_anchor)
    text = text.replace(
        input_anchor,
        input_anchor
        + '\ninput bool   InpNode2DemoRunnerBridge       = false;      '
        "// Node2 Demo: bridge intents to the owner runner; direct EA send is forbidden",
        1,
    )

    init_anchor = "int OnInit()\n{\n"
    require_once(text, init_anchor)
    text = text.replace(
        init_anchor,
        init_anchor
        +
        "   if(!InpNode2DemoRunnerBridge || "
        f'InpContractSku!="{DEMO_CONTRACT_SKU}" || IsDryRunFailClosed()) '
        "return INIT_PARAMETERS_INCORRECT;\n"
        ,
        1,
    )

    bridge_anchor = (
        "double ComputePhaseRiskMultiplierV103(const double dailyDdPct, "
        "const double staticDdPct,"
    )
    require_once(text, bridge_anchor)
    bridge = f"""
void WriteNode2DemoIntentV103(const NaqexSignalIntent &it, const double riskMult,
                              const double allowedRiskPct, const double lots,
                              const double stopLoss)
{{
   int kh = FileOpen("{PRODUCER_KEY_FILE}", FILE_READ | FILE_TXT | FILE_ANSI);
   if(kh == INVALID_HANDLE) return;
   string producerKey = FileReadString(kh);
   FileClose(kh);
   if(StringLen(producerKey) < 64) return;
   bool header = !FileIsExist("{INTENT_FILE}");
   int fh = INVALID_HANDLE;
   for(int attempt = 0; attempt < 6; attempt++)
   {{
      fh = FileOpen("{INTENT_FILE}",
                    FILE_READ | FILE_WRITE | FILE_CSV | FILE_ANSI |
                    FILE_SHARE_READ, ',');
      if(fh != INVALID_HANDLE) break;
      Sleep(15);
   }}
   if(fh == INVALID_HANDLE) return;
   FileSeek(fh, 0, SEEK_END);
   if(header)
      FileWrite(fh, "utc_ts", "account_login", "intent_id", "engine_id", "magic",
                "symbol", "side", "sl_price", "base_risk_pct", "risk_mult",
                "proposed_lots", "signal_price", "allowed_risk_pct",
                "tick_lag_ms", "contract_sku", "producer_auth");
   string payload = StringFormat(
      "%I64d|%I64d|%s|%s|%I64d|%s|%s|%.8f|%.8f|%.8f|%.8f|%.8f|%.8f|%I64d|%s",
      (long)it.signal_utc, CNaqexPropGuard::CurrentAccountLogin(),
      it.intent_id, it.engine_id, it.magic, it.symbol,
      it.is_buy ? "BUY" : "SELL", stopLoss, it.base_risk_pct, riskMult,
      lots, it.signal_price, allowedRiskPct, (long)it.tick_lag_ms,
      InpContractSku);
   string material = producerKey + "|" + payload;
   uchar data[], emptyKey[], digest[];
   StringToCharArray(material, data, 0, StringLen(material), CP_UTF8);
   if(!CryptEncode(CRYPT_HASH_SHA256, data, emptyKey, digest)) return;
   string producerAuth = "";
   string hex = "0123456789abcdef";
   for(int i = 0; i < ArraySize(digest); i++)
      producerAuth += StringSubstr(hex, (digest[i] >> 4) & 15, 1) +
                      StringSubstr(hex, digest[i] & 15, 1);
   FileWrite(fh, (long)it.signal_utc, CNaqexPropGuard::CurrentAccountLogin(),
             it.intent_id, it.engine_id, it.magic, it.symbol,
             it.is_buy ? "BUY" : "SELL", DoubleToString(stopLoss, 8),
             DoubleToString(it.base_risk_pct, 8), DoubleToString(riskMult, 8),
             DoubleToString(lots, 8), DoubleToString(it.signal_price, 8),
             DoubleToString(allowedRiskPct, 8), it.tick_lag_ms, InpContractSku,
             producerAuth);
   FileFlush(fh);
   FileClose(fh);
}}

"""
    text = text.replace(bridge_anchor, bridge + bridge_anchor, 1)

    send_anchor = (
        "   g_trade.SetExpertMagicNumber(it.magic);\n"
        "   CNaqexPropGuard::ConfigureFillingMode(g_trade, it.symbol);"
    )
    require_once(text, send_anchor)
    text = text.replace(
        send_anchor,
        "   if(InpNode2DemoRunnerBridge)\n"
        "   {\n"
        "      WriteNode2DemoIntentV103(it, riskMult, allowedRiskPct, lots, normSl);\n"
        "      g_signals.MarkEngineTraded(it.magic, it.session_day_key);\n"
        "      return;\n"
        "   }\n"
        + send_anchor,
        1,
    )
    return text


def build_preset() -> str:
    if sha256(PRESET) != BASE_PRESET_SHA256:
        raise ValueError("Pinned T3 research preset hash drifted")
    text = PRESET.read_text(encoding="utf-8")
    replacements = {
        "; OFFLINE RESEARCH ONLY. NEVER DEPLOYED. External phase progression.":
            "; NODE2 DEMO PAIRED RUN ONLY. Owner runner is the sole order sender.",
        "InpGuardDryRunLogOnly=true": "InpGuardDryRunLogOnly=false",
        "InpDryRunLogOnly=true": "InpDryRunLogOnly=false",
        "InpShadowCompareMode=true": "InpShadowCompareMode=false",
        "InpContractSku=OFFLINE_RESEARCH_T3_BALANCED_EV_P1":
            f"InpContractSku={DEMO_CONTRACT_SKU}",
        "InpAllowManualHaltFile=false": "InpAllowManualHaltFile=true",
        "InpManualHaltFile=naqex_manual_halt.flag":
            "InpManualHaltFile=NODE2_T3_DEMO_STOP.flag",
    }
    for old, new in replacements.items():
        require_once(text, old)
        text = text.replace(old, new, 1)
    anchor = "InpWritePrimaryHeartbeat=false"
    require_once(text, anchor)
    text = text.replace(
        anchor,
        anchor + "\nInpNode2DemoRunnerBridge=true",
        1,
    )
    return text


def build() -> None:
    CONFIGS.mkdir(parents=True, exist_ok=True)
    SOURCE_OUTPUT.write_text(build_source(), encoding="utf-8", newline="\n")
    PRESET_OUTPUT.write_text(build_preset(), encoding="utf-8", newline="\n")


if __name__ == "__main__":
    build()
