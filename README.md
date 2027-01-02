<p align="center"><img src="docs/assets/naqex-workspace.svg" width="800" alt="Naqex Workspace"></p>

<p align="center">
  <a href="https://github.com/Naqex/workspace/actions/workflows/workspace.yml"><img src="https://github.com/Naqex/workspace/actions/workflows/workspace.yml/badge.svg" alt="Workspace checks"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-Naqex_Source_Available-blue" alt="Naqex Source Available License"></a>
</p>

Không gian làm việc chung của [Naqex](https://github.com/Naqex): kế hoạch, nghiên cứu, thiết kế UI và công cụ dùng chung. Code từng sản phẩm nằm ở repo riêng.

## Cài đặt

```powershell
git clone https://github.com/Naqex/workspace.git
cd workspace
git submodule update --init -- projects/trader projects/quant-trading
```

Thêm tích hợp AI khi cần:

```powershell
git submodule update --init -- projects/integrations/TradingAgents projects/integrations/paperclip projects/integrations/rd-agent projects/integrations/hermes-agent
```

## Các repo

| Repo | Mô tả |
|---|---|
| [Naqex/trader](https://github.com/Naqex/trader) | Replay, backtest, nhật ký và Live MT5 |
| [Naqex/quant-trading](https://github.com/Naqex/quant-trading) | Nghiên cứu định lượng offline |
| [Naqex/TradingAgents](https://github.com/Naqex/TradingAgents) | Phân tích thị trường bằng AI agent |
| [AI integrations](tooling/integrations/README.md) | Paperclip, RD-Agent và Hermes |

## Tài liệu

| Nội dung | Đường dẫn |
|---|---|
| Trạng thái hiện tại | [CURRENT-CONTEXT.md](planning/CURRENT-CONTEXT.md) |
| Báo cáo nghiên cứu | [planning/research/README.md](planning/research/README.md) |
| Kế hoạch Naqex Trader | [PRODUCT-COMPLETION-PLAN.md](planning/trader/PRODUCT-COMPLETION-PLAN.md) |
| Hướng dẫn & lệnh kiểm tra | [docs/development/README.md](docs/development/README.md) |
| Quy trình Git / PR | [tooling/github-workflow/README.md](tooling/github-workflow/README.md) |
| Design system & học trading | [UI-Systems](UI-Systems/README.md) · [UI](UI/README.md) · [education](education/README.md) |

## License

[Naqex Source Available License](LICENSE) ([chi tiết](docs/licensing.md)) · Thành phần bên thứ ba: [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
