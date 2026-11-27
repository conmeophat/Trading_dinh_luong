# Quant Trading System — OKX Spot (Rust Core)

Hệ thống nghiên cứu định lượng OKX Spot cho BTC-USDT, ETH-USDT và SOL-USDT. **Bộ não tính toán giao dịch được biên dịch thành native Rust extension**; Python đảm nhiệm kết nối dữ liệu OKX, cấu hình và báo cáo.

## Kiến trúc

\`\`\`
OKX REST API
    |
    v
Python data adapter (pandas / httpx)
    |
    | OHLCV JSON
    v
PyO3 native boundary
    |
    v
RUST QUANT ENGINE
  - EMA20 / EMA50
  - RSI14 / ATR14
  - Strategy BUY / SELL / HOLD
  - ATR-based position sizing
  - Fee-aware Decimal PnL
  - Minimum net-profit sell gate
  - Profit-only backtesting
  - Daily target and drawdown statistics
    |
    | JSON result
    v
Python reports / Halving research / Telegram / future NiceGUI
\`\`\`

### Phân chia trách nhiệm

| Thành phần | Ngôn ngữ | Vai trò |
|---|---|---|
| OKX REST data adapter | Python | Lấy nến Spot đã đóng |
| Halving calendar / event study | Python | Phân tích chu kỳ và báo cáo lịch sử |
| Descriptive research factors | Python | Thống kê phục vụ nghiên cứu |
| EMA / RSI / ATR | Rust | Chỉ báo phục vụ chiến lược |
| BUY / SELL / HOLD | Rust | Bộ quy tắc tín hiệu |
| Position sizing | Rust | Tính khối lượng theo ATR / vốn |
| PnL / phí / exit gate | Rust | Tính Decimal và kiểm tra bán |
| Backtesting / daily metrics | Rust | Mô phỏng, drawdown, target hit rate |
| UI / Telegram | Python (lớp giao diện) | Trình bày báo cáo, không quyết định giao dịch |

## Quy tắc lợi nhuận và thoát vị thế

- **Mục tiêu ngày: 1,5%** là chỉ tiêu đo lường, không phải lợi nhuận được bảo đảm. Engine không mở lệnh cưỡng ép để cố đạt chỉ tiêu.
- **Chỉ bán khi lợi nhuận ròng sau phí mua + phí bán đạt ít nhất 1,5%.**
- PnL ròng âm dù chỉ một lượng nhỏ: không bán.
- PnL bằng 0: không bán.
- PnL dương nhưng dưới 1,5%: vẫn giữ.
- Tính PnL và giá bán tối thiểu bằng \`rust_decimal::Decimal\`, không làm tròn thành số thực trước khi kiểm tra.
- Engine có một lớp kiểm tra cuối trong hàm đóng vị thế; nếu điều kiện lợi nhuận không đạt, Rust từ chối đóng.
- Không force-close vị thế khi hết dữ liệu backtest. Vị thế chưa đạt mục tiêu được báo cáo là vị thế mở, cùng PnL chưa thực hiện và giá bán tối thiểu.

**Rủi ro:** Quy tắc không bán lỗ có thể khóa vốn vô thời hạn trong tài sản giảm giá. Giá trị tài sản vẫn có thể giảm rất sâu; không bán lỗ không có nghĩa là không lỗ kinh tế. 1,5% mỗi ngày không thể được bảo đảm bởi bất kỳ bộ máy giao dịch nào.

## Cấu trúc mã nguồn

\`\`\`
rust/
  quant_engine/
    Cargo.toml
    src/lib.rs              # Native Rust core + PyO3 bindings
src/quant_okx/
  _rust_engine             # Native extension được maturin biên dịch khi cài đặt
  backtest.py              # Python adapter, gọi Rust
  indicators.py            # Python adapter, chỉ báo do Rust tính
  strategy.py              # Python adapter, tín hiệu do Rust tính
  okx_client.py            # OKX public market-data client
  halving_cycle.py         # BTC halving cycle context
  quant_factors.py         # Descriptive research factors
  event_study.py           # Historical halving event study
  cli.py                   # Command line / report orchestration
tests/
\`\`\`

## Cài đặt trên Windows PowerShell

### 1. Cài Rust toolchain

Mở PowerShell và chạy:

\`\`\`powershell
winget install Rustlang.Rustup
\`\`\`

Hoàn tất cài đặt, đóng PowerShell và mở cửa sổ mới. Nếu được nhắc, cài Visual Studio C++ Build Tools theo hướng dẫn của bộ cài Rust.

Kiểm tra:

\`\`\`powershell
rustc --version
cargo --version
\`\`\`

Nếu PowerShell chưa nhận lệnh, kiểm tra PATH có thư mục:
\`$env:USERPROFILE\\.cargo\\bin\`

Hướng dẫn chính thức: [Install Rust](https://rust-lang.org/install).

### 2. Tải dự án và cài Python package

\`\`\`powershell
git clone https://github.com/conmeophat/Trading_dinh_luong.git
cd Trading_dinh_luong

py -3.14 -m venv .venv
.\.venv\Scripts\Activate.ps1

python -m pip install --upgrade pip
python -m pip install -e ".[dev]"
\`\`\`

Lệnh \`pip install -e ".[dev]"\` dùng maturin để biên dịch Rust extension và cài package vào môi trường Python hiện tại. Cần Rust toolchain trước khi chạy lệnh này.

Nếu máy đang dùng Python 3.11 hoặc 3.12, thay \`py -3.14\` bằng phiên bản đã cài, ví dụ \`py -3.12\`.

### 3. Kiểm thử cả Rust và Python

\`\`\`powershell
cargo test --manifest-path rust/quant_engine/Cargo.toml
python -m pytest -q
\`\`\`

## Chạy Quant Engine

\`\`\`powershell
python -m quant_okx.cli --bar 4H --limit 300 --initial-cash 1000
\`\`\`

Khung hỗ trợ: \`1H\`, \`4H\`, \`1D\`.

Đổi danh sách tài sản:

\`\`\`powershell
python -m quant_okx.cli --instruments BTC-USDT,ETH-USDT,SOL-USDT --bar 4H --limit 300
\`\`\`

Trong báo cáo, trường \`engine\` phải là \`rust\`. Nếu extension chưa được biên dịch/cài đặt, package sẽ báo lỗi import; không âm thầm chuyển sang thuật toán Python dự phòng.

## Halving Event Study

Chuẩn bị CSV BTC daily thực với các cột \`timestamp,open,high,low,close,volume\`, đủ phạm vi lịch sử cần nghiên cứu:

\`\`\`powershell
python -m quant_okx.cli --bar 4H --limit 300 --btc-daily-csv .\data\BTC-USDT-1D.csv
\`\`\`

Halving calendar và event study là lớp nghiên cứu Python; nó chưa được dùng làm tín hiệu mua/bán hay thay đổi khối lượng lệnh trong Rust Core.

## Cấu hình

- \`OKX_BASE_URL\`: mặc định \`https://www.okx.com\`.
- \`OKX_INSTRUMENTS\`: \`BTC-USDT,ETH-USDT,SOL-USDT\`.
- \`OKX_BAR\`: \`1H\`, \`4H\`, \`1D\`.
- \`OKX_FEE_RATE\`: giả định phí mỗi chiều; phải thay bằng phí tài khoản OKX thật.
- \`INITIAL_CASH\`: vốn backtest USDT.
- \`RISK_PER_TRADE\`: ngân sách sizing theo độ biến động; đây không phải mức lỗ tối đa vì chiến lược không có stop-loss bán.
- \`MAX_ALLOCATION\`: tỷ lệ vốn tối đa cho một vị thế.
- \`ATR_SIZING_MULTIPLE\`: hệ số ATR dùng để sizing, không dùng làm stop-loss.
- \`MIN_NET_PROFIT_PCT\`: mặc định 1.5; không cho thấp hơn 1.5.
- \`DAILY_RETURN_TARGET_PCT\`: mặc định 1.5; là benchmark đo lường.

Ví dụ:

\`\`\`powershell
$env:MIN_NET_PROFIT_PCT = "1.5"
$env:DAILY_RETURN_TARGET_PCT = "1.5"
$env:OKX_FEE_RATE = "0.001"
python -m quant_okx.cli --bar 4H --limit 300
\`\`\`

## CI và kiểm thử

GitHub Actions kiểm tra:
- Rust unit tests bằng Cargo.
- Cài native extension bằng maturin.
- Python integration tests.
- Python 3.11, 3.12 và 3.14.

Xem tại: [GitHub Actions](https://github.com/conmeophat/Trading_dinh_luong/actions).

## Giới hạn trước khi chạy tiền thật

- Hiện tại chỉ là research/backtest engine; **chưa gửi lệnh thật lên OKX**.
- Chưa có vòng đời quản lý lệnh live, xử lý partial fills, lot size / tick size, lệnh limit được xếp hàng, reconnect WebSocket hoặc đồng bộ trạng thái vị thế.
- Mô phỏng candle high chạm take-profit không đảm bảo lệnh limit thực tế chắc chắn được khớp.
- Không bán lỗ có thể khiến vốn bị khóa vô hạn. Cần đánh giá cả max drawdown, thời gian giữ vị thế và tỷ lệ vốn mắc kẹt, không chỉ win rate.
- Phải kiểm định out-of-sample, walk-forward và OKX Demo Trading trước khi cân nhắc tiền thật.

## Tài liệu kỹ thuật

- [OKX API V5](https://www.okx.com/docs-v5/en/)
- [PyO3](https://pyo3.rs/)
- [Maturin](https://www.maturin.rs/)
- [Rust installation](https://rust-lang.org/install)
