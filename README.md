# Quant Trading System — OKX Spot (Rust Core)

Hệ thống nghiên cứu định lượng OKX Spot cho BTC-USDT, ETH-USDT và SOL-USDT. **Bộ não tính toán giao dịch được biên dịch thành native Rust extension**; Python đảm nhiệm kết nối dữ liệu OKX, cấu hình và báo cáo.

## Phiên bản và trạng thái hiện tại

| Hạng mục | Hiện trạng |
|---|---|
| Phiên bản package | Python `0.9.0` / Rust `0.7.0` |
| Môi trường | Python `>=3.11`, Rust `>=1.85` |
| Thị trường | OKX Spot: `BTC-USDT`, `ETH-USDT`, `SOL-USDT` |
| Khung phân tích chính | `1H`, `4H`, `1D`; xác nhận ngắn hạn `30S`, `5M`, `15M` |
| Động cơ | Native Rust qua PyO3; Python phụ trách dữ liệu, cấu hình, điều phối và giao diện Telegram/CLI |
| Quản lý tài khoản | Sổ vị thế cục bộ `data/portfolio_state.json`; hiện nhập/đối soát thủ công |
| Học tăng cường | DQN tự kiểm tra vị thế lỗ ròng từ 10%; chỉ được dùng để lọc phân bổ mua mới ở `/recommend` |
| Thực thi lệnh | Chưa gửi lệnh mua/bán thật lên OKX; các kế hoạch và phân bổ chỉ là nghiên cứu/tham khảo |

### Các nhóm chức năng

- **Quant Core:** chỉ báo, trạng thái thị trường, tín hiệu, sizing, PnL sau phí và backtest.
- **DCA / Hybrid Brain:** lập kế hoạch nhiều tầng và đề xuất phân bổ; không tự đặt lệnh.
- **Probability Forecast:** mô phỏng kịch bản Monte Carlo, đối chiếu prediction markets và chấm điểm dự báo sau hạn.
- **AI News Intelligence:** nhận đánh giá BTC/ETH/SOL do AI web tạo và người dùng nhập vào; không tự quét Internet 24/7.
- **Telegram:** báo cáo, tin tức, forecast, danh mục, khuyến nghị tài khoản và trạng thái học tăng cường.
- **Reinforcement Learning:** lấy OHLCV công khai để tự tạo dữ liệu mô phỏng; chỉ thay checkpoint khi vượt các cổng kiểm định.

> **Lưu ý quan trọng:** Đây là hệ thống nghiên cứu và hỗ trợ quyết định, không phải bot giao dịch tự động. Không có đồng bộ tài khoản OKX riêng tư hoặc xác nhận lệnh khớp thực tế. Các ngưỡng lợi nhuận/điểm số không bảo đảm kết quả tương lai.

## Trạng thái dự án

| Hạng mục | Trạng thái hiện tại |
|---|---|
| Python package | `0.9.0` |
| Native Rust engine | `0.7.0` |
| Thị trường | OKX Spot — BTC-USDT, ETH-USDT, SOL-USDT |
| Khung nến chính | 1H, 4H, 1D |
| Xử lý dữ liệu | OKX public REST API; nến đã đóng; phân trang lịch sử |
| Giao diện | CLI và Telegram Bot (long polling) |
| Trạng thái giao dịch | Research / backtest / lập kế hoạch; **chưa đặt lệnh thật** |

Dự án chia rõ phần tính toán định lượng và phần giao tiếp. Rust là lõi tính chỉ báo, chiến lược, quản trị SELL, backtest, mô phỏng xác suất và DQN; Python lấy dữ liệu, quản lý cấu hình/sổ danh mục cục bộ, điều phối và trình bày báo cáo.

## Kiến trúc

```text
OKX public REST API
  ├─ OHLCV / historical candles
  └─ ticker / last price
          |
          v
Python data adapters + application services
  ├─ OKX pagination / closed-candle filtering
  ├─ news & AI forecast import
  ├─ portfolio ledger (local, manual reconciliation)
  └─ CLI / Telegram long polling
          |
          | validated JSON
          v
PyO3 boundary
          |
          v
NATIVE RUST ENGINE
  ├─ Multi-factor Quant: trend / momentum / ADX-DMI / volume / volatility
  ├─ Grid / Darvas / DCA planning and position sizing
  ├─ Decimal PnL guard and profit-only SELL gate
  ├─ Backtesting and daily / weekly scorecards
  ├─ Monte Carlo probability ensemble
  └─ DQN reinforcement-learning train / inference
          |
          | structured JSON
          v
Python reports / Telegram responses / local research records
```

### Phân chia trách nhiệm

| Thành phần | Ngôn ngữ | Vai trò |
|---|---|---|
| OKX public data adapter | Python | Lấy ticker và nến Spot đã đóng; phân trang lịch sử |
| Multi-factor indicators / signals | Rust | EMA, RSI, ATR, MACD, ADX/DMI, volume flow, cấu trúc giá, BUY/SELL/HOLD |
| Grid / Darvas / DCA planning | Rust + Python adapter | Tạo kế hoạch, kiểm tra cổng rủi ro và ngân sách |
| PnL / fees / SELL guard | Rust | Decimal PnL; kiểm tra lợi nhuận ròng sau phí |
| Backtesting / scorecards | Rust | Mô phỏng giao dịch, drawdown và thống kê ngày/tuần |
| Probability engine | Rust + Python adapter | Monte Carlo ensemble, kết quả xác suất và định dạng báo cáo |
| DQN reinforcement module | Rust + Python adapter | Huấn luyện, suy luận và kiểm định checkpoint |
| Portfolio / P2P ledger | Python | Sổ tài sản cục bộ do người dùng nhập/đối soát |
| CLI / Telegram | Python | Điều phối tác vụ, bảo vệ truy cập và trình bày kết quả |

## Quy tắc lợi nhuận và thoát vị thế

- **Mục tiêu ngày: 1,5%** là chỉ tiêu đo lường, không phải lợi nhuận được bảo đảm. Engine không mở lệnh cưỡng ép để cố đạt chỉ tiêu.
- **Chỉ bán khi lợi nhuận ròng sau phí mua + phí bán đạt ít nhất 1,5%.**
- PnL ròng âm dù chỉ một lượng nhỏ: không bán.
- PnL bằng 0: không bán.
- PnL dương nhưng dưới 1,5%: vẫn giữ.
- Tính PnL và giá bán tối thiểu bằng `rust_decimal::Decimal`, không làm tròn thành số thực trước khi kiểm tra.
- Engine có một lớp kiểm tra cuối trong hàm đóng vị thế; nếu điều kiện lợi nhuận không đạt, Rust từ chối đóng.
- Không force-close vị thế khi hết dữ liệu backtest. Vị thế chưa đạt mục tiêu được báo cáo là vị thế mở, cùng PnL chưa thực hiện và giá bán tối thiểu.

**Rủi ro:** Quy tắc không bán lỗ có thể khóa vốn vô thời hạn trong tài sản giảm giá. Giá trị tài sản vẫn có thể giảm rất sâu; không bán lỗ không có nghĩa là không lỗ kinh tế. 1,5% mỗi ngày không thể được bảo đảm bởi bất kỳ bộ máy giao dịch nào.

## Cấu trúc mã nguồn

```text
.
├─ pyproject.toml
├─ .env.example
├─ Procfile
├─ rust/
│  └─ quant_engine/
│     ├─ Cargo.toml
│     └─ src/
│        ├─ lib.rs                  # PyO3 exports + native Quant / backtest
│        ├─ probability.rs          # Monte Carlo probability engine
│        └─ reinforcement.rs        # Native DQN train / inference
├─ src/quant_okx/
│  ├─ config.py                    # Settings + automatic .env loading
│  ├─ okx_client.py                # Public OKX ticker / candle history
│  ├─ indicators.py                # Rust indicator adapter
│  ├─ strategy.py                  # Rust signal adapter
│  ├─ backtest.py                  # Rust backtest adapter
│  ├─ portfolio_brain.py           # Grid / Darvas / DCA / Quant plan
│  ├─ account_brain.py             # Cross-asset capital allocation
│  ├─ portfolio_store.py           # Local P2P / balance ledger
│  ├─ dca.py                        # Multi-level DCA planning
│  ├─ probability_engine.py         # Forecast orchestration
│  ├─ forecast_tracking.py         # Forecast outcomes / Brier score
│  ├─ ai_forecasts.py              # ChatGPT / DeepSeek / Gemini imports
│  ├─ news_intelligence.py         # News prompt / score validation
│  ├─ reinforcement_learning.py    # DQN training / trigger / publisher
│  ├─ multi_timeframe.py           # 30S / 5M / 15M confirmation
│  ├─ halving_cycle.py             # Bitcoin halving context
│  ├─ event_study.py               # Halving historical event study
│  ├─ quant_factors.py              # Descriptive research factors
│  ├─ prediction_markets.py        # Public prediction-market context
│  ├─ cli.py                        # Command-line interface
│  └─ telegram_bot.py              # Telegram long-polling bot
├─ models/reinforcement/
│  └─ README.md                    # Active checkpoint publishing notes
├─ tests/                           # Python integration / unit tests
└─ README.md
```

Tệp dữ liệu phát sinh trong `data/` như sổ danh mục, lịch sử tin tức, dự báo và checkpoint cục bộ được loại khỏi Git bằng `.gitignore`. Không xóa hoặc đưa dữ liệu tài khoản cá nhân vào repository công khai.

## Cài đặt trên Windows PowerShell

### 1. Cài Rust toolchain

Mở PowerShell và chạy:

```powershell
winget install Rustlang.Rustup
```

Hoàn tất cài đặt, đóng PowerShell và mở cửa sổ mới. Nếu được nhắc, cài Visual Studio C++ Build Tools theo hướng dẫn của bộ cài Rust.

Kiểm tra:

```powershell
rustc --version
cargo --version
```

Nếu PowerShell chưa nhận lệnh, kiểm tra PATH có thư mục:
`$env:USERPROFILE\\.cargo\\bin`

Hướng dẫn chính thức: [Install Rust](https://rust-lang.org/install).

### 2. Tải dự án và cài Python package

```powershell
git clone https://github.com/conmeophat/Trading_dinh_luong.git
cd Trading_dinh_luong

py -3.14 -m venv .venv
.\.venv\Scripts\Activate.ps1

Copy-Item .env.example .env
notepad .env

python -m pip install --upgrade pip
python -m pip install -e ".[dev]"
```

Lệnh `pip install -e ".[dev]"` dùng maturin để biên dịch Rust extension và cài package vào môi trường Python hiện tại. Cần Rust toolchain (Rust 1.85 trở lên) trước khi chạy lệnh này.

Lệnh `Copy-Item .env.example .env` tạo tệp cấu hình riêng. Mở `.env` để điền Telegram token và các tuỳ chọn cần thiết; `config.py` tự nạp tệp này khi ứng dụng khởi động. Tệp `.env` đã được Git ignore. Không commit hoặc gửi token thật lên GitHub.

Nếu máy đang dùng Python 3.11 hoặc 3.12, thay `py -3.14` bằng phiên bản đã cài, ví dụ `py -3.12`.

### 3. Kiểm thử cả Rust và Python

```powershell
cargo test --manifest-path rust/quant_engine/Cargo.toml
python -m pytest -q
```

## Chạy Quant Engine

```powershell
python -m quant_okx.cli --bar 4H --limit 300 --initial-cash 1000
```

Khung hỗ trợ: `1H`, `4H`, `1D`.

Đổi danh sách tài sản:

```powershell
python -m quant_okx.cli --instruments BTC-USDT,ETH-USDT,SOL-USDT --bar 4H --limit 300
```

Trong báo cáo, trường `engine` phải là `rust`. Nếu extension chưa được biên dịch/cài đặt, package sẽ báo lỗi import; không âm thầm chuyển sang thuật toán Python dự phòng.


Chạy mô phỏng xác suất:
```powershell
python -m quant_okx.cli --forecast --bar 4H --forecast-simulations 6000
```

Tạo prompt cho ba AI:
```powershell
python -m quant_okx.cli --forecast-prompts --bar 4H
```

Chạy Telegram bot sau khi đã điền `TELEGRAM_BOT_TOKEN` và `TELEGRAM_ALLOWED_USER_IDS` trong `.env`:
```powershell
python -m quant_okx.telegram_bot
```

## Halving Event Study

Chuẩn bị CSV BTC daily thực với các cột `timestamp,open,high,low,close,volume`, đủ phạm vi lịch sử cần nghiên cứu:

```powershell
python -m quant_okx.cli --bar 4H --limit 300 --btc-daily-csv .\data\BTC-USDT-1D.csv
```

Halving calendar và event study là lớp nghiên cứu Python; nó chưa được dùng làm tín hiệu mua/bán hay thay đổi khối lượng lệnh trong Rust Core.

## Cấu hình

Ứng dụng tự đọc tệp `.env` tại thư mục dự án thông qua `python-dotenv`. Biến môi trường của hệ điều hành vẫn được ưu tiên hơn giá trị trong `.env`. Bắt đầu bằng cách sao chép `.env.example`; chỉ điền token khi thực sự dùng Telegram hoặc bật xuất bản checkpoint DQN.

Tệp `.env.example` chứa mẫu biến môi trường. Tạo `.env` cục bộ một lần:

```powershell
Copy-Item .env.example .env
notepad .env
```

Điền các giá trị phù hợp, đặc biệt là `TELEGRAM_BOT_TOKEN` và `TELEGRAM_ALLOWED_USER_IDS` nếu dùng Telegram. Package tự nạp `.env` bằng `python-dotenv` khi khởi động. Không commit `.env`, token Telegram, GitHub token hoặc dữ liệu danh mục riêng tư lên repository.

Nếu chạy trên máy chủ, đặt các giá trị tương ứng trong phần Secrets/Variables của nền tảng triển khai thay vì tạo tệp `.env` trên GitHub.

- `OKX_BASE_URL`: mặc định `https://www.okx.com`.
- `OKX_INSTRUMENTS`: `BTC-USDT,ETH-USDT,SOL-USDT`.
- `OKX_BAR`: `1H`, `4H`, `1D`.
- `OKX_FEE_RATE`: giả định phí mỗi chiều; phải thay bằng phí tài khoản OKX thật.
- `INITIAL_CASH`: vốn backtest USDT.
- `RISK_PER_TRADE`: ngân sách sizing theo độ biến động; đây không phải mức lỗ tối đa vì chiến lược không có stop-loss bán.
- `MAX_ALLOCATION`: tỷ lệ vốn tối đa cho một vị thế.
- `ATR_SIZING_MULTIPLE`: hệ số ATR dùng để sizing, không dùng làm stop-loss.
- `MIN_NET_PROFIT_PCT`: mặc định 1.5; không cho thấp hơn 1.5.
- `DAILY_RETURN_TARGET_PCT`: mặc định 1.5; là benchmark đo lường.

Ví dụ:

```powershell
$env:MIN_NET_PROFIT_PCT = "1.5"
$env:DAILY_RETURN_TARGET_PCT = "1.5"
$env:OKX_FEE_RATE = "0.001"
python -m quant_okx.cli --bar 4H --limit 300
```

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


## AI News & Market Intelligence (BTC / ETH / SOL)

Mô-đun này hỗ trợ quy trình **ChatGPT bản web + nhập điểm thủ công**. Nó không hứa hẹn thu thập mọi tin trên Internet và không tự động cập nhật khi bạn không chạy prompt. AI phải ghi nguồn, thời điểm sự kiện, dữ liệu thiếu và mức độ xác minh.

### Quy trình trên Windows PowerShell

1. Tạo prompt theo mốc thời gian và lần đánh giá gần nhất:

```powershell
python -m quant_okx.cli --news-prompt > .\news_prompt.txt
notepad .\news_prompt.txt
```

2. Sao chép toàn bộ nội dung trong `news_prompt.txt`, dán vào ChatGPT bản web có bật tìm kiếm Internet. Chờ AI hoàn thành nghiên cứu và sao chép **khối máy đọc ở cuối báo cáo** vào tệp `ai_news_result.txt`.

```powershell
notepad .\ai_news_result.txt
```

3. Nhập kết quả và lưu vào lịch sử cục bộ:

```powershell
python -m quant_okx.cli --import-news-score .\ai_news_result.txt
```

4. Chạy phân tích định lượng bình thường. Báo cáo mỗi tài sản sẽ có thêm trường `news_intelligence`:

```powershell
python -m quant_okx.cli --bar 4H --limit 300 --initial-cash 1000
```

Lịch sử được lưu tại `data/news_assessments.jsonl` (đã đưa vào `.gitignore`, không đẩy kết quả nghiên cứu cá nhân lên GitHub). Lần chạy prompt tiếp theo sẽ bắt đầu từ `AS_OF` của lần đánh giá trước. Lần đầu tiên sẽ rà soát tối thiểu 72 giờ gần nhất.

### Mô hình chấm điểm

Có 9 nhóm với trọng số cố định: vĩ mô 15%, ETF/tổ chức 15%, cá voi/on-chain 15%, spot 10%, phái sinh 10%, tâm lý 10%, pháp lý/địa chính trị 10%, nội tại mạng lưới 10%, thị trường liên quan 5%.

Mỗi nhóm có điểm từ -100 đến +100. Prompt yêu cầu AI xuất 27 điểm thành phần (9 nhóm x 3 tài sản), cùng 3 điểm tổng, độ tin cậy, độ bao phủ, thời điểm đánh giá và số sự kiện chưa xác minh. Khi đủ 9 điểm thành phần cho một tài sản, Python tự tính lại điểm có trọng số; nếu tổng AI báo cáo lệch hơn 3 điểm, báo cáo sẽ đánh dấu `integrity_warning` và không xem điểm đó là dữ liệu đủ điều kiện.

### Kiểm tra độ mới và chất lượng

Mặc định điểm tin tức chỉ được đánh dấu `fresh` khi:
- `AS_OF` có múi giờ và không quá 6 giờ.
- Độ tin cậy của tài sản ít nhất 60/100.
- Tỷ lệ bao phủ ít nhất 60%.
- Không có chênh lệch lớn giữa tổng AI báo cáo và tổng hệ thống tự tính.

Điểm thiếu metadata vẫn được lưu để tham khảo nhưng sẽ có trạng thái như `unverified_timestamp` hoặc `incomplete_metadata`. Tuổi tối đa có thể thay đổi bằng `--news-max-age-hours 3`.

Nếu chỉ dán ba dòng `BTC=...`, `ETH=...`, `SOL=...`, hệ thống vẫn lưu được điểm nhưng đánh dấu là chưa xác minh thời điểm/độ bao phủ. Khuyến nghị dán toàn bộ khối máy đọc do prompt tạo ra.

### Giới hạn tích hợp có chủ đích

- Điểm AI được đưa vào báo cáo dưới `news_intelligence` và gắn với BTC/ETH/SOL.
- **Điểm này chưa được dùng để thay đổi BUY/SELL/HOLD, sizing, điều kiện chốt lời hoặc bất kỳ lệnh nào trong Rust.** Đây là lớp bối cảnh nghiên cứu để bạn kiểm tra trước; không có cơ chế tự động thực thi lệnh.
- ChatGPT bản web không chạy nền 24/7. Quy trình này cần người dùng tạo prompt, dán vào AI và nhập kết quả. Tự động hóa thực sự cần một nhà cung cấp AI/API, lịch chạy máy chủ và cơ chế kiểm soát chi phí riêng.
- Không AI nào có thể đảm bảo không bỏ sót mọi tin tức. Hệ thống ghi nhận phạm vi, nguồn và dữ liệu không truy cập được để tránh tạo cảm giác bao phủ tuyệt đối.

### Kiểm thử mô-đun tin tức

```powershell
python -m pytest tests/test_news_intelligence.py -q
```


## Telegram Bot — nhận báo cáo Quant qua Telegram

Bot dùng Telegram Bot API ở chế độ long polling và chỉ sử dụng thư viện `httpx` đã có trong dự án. Bot có thể chạy trên máy Windows khi bạn mở PowerShell, hoặc chạy như một worker process trên máy chủ luôn bật.

### Các lệnh

| Lệnh | Kết quả |
|---|---|
| `/start`, `/help` | Hướng dẫn và danh sách lệnh |
| `/whoami` | Hiển thị Telegram user ID để đưa vào whitelist |
| `/report` | Báo cáo Quant BTC/ETH/SOL từ nến Spot OKX |
| `/brain BTC CASH [AVG_ENTRY QTY DCA_BUDGET]` | Phân tích Grid / Darvas / DCA / Quant cho một tài sản |
| `/dca ASSET AVG_ENTRY QTY BUDGET` | Lập kế hoạch DCA nhiều tầng |
| `/forecast [ASSET|ALL] [SIMULATIONS]` | Chạy forecast xác suất; ví dụ `/forecast ALL 6000` |
| `/ai-prompts` | Tạo prompt riêng cho ChatGPT, DeepSeek và Gemini |
| `/ai-forecast` | Xem dự báo AI đã nhập và mức độ bất đồng |
| `/ai-import` | Hướng dẫn gửi JSON dự báo AI vào bot |
| `/forecast-score` | Chấm các dự báo đã đến hạn bằng dữ liệu OKX / Brier score |
| `/news` | Tạo prompt cập nhật tin tức BTC/ETH/SOL để dán vào ChatGPT web |
| `/score` | Xem điểm tin tức AI đã nhập gần nhất |
| `/status` | Kiểm tra trạng thái bot và dữ liệu tin tức |
| `/import` | Hướng dẫn nhập khối điểm tin tức AI |
| `/portfolio`, `/balances` | Xem sổ USDT/BTC/ETH/SOL |
| `/p2p` | Bắt đầu ghi nhận khoản nạp USDT bằng P2P |
| `/editbalances` | Đối soát số dư và giá vốn theo số liệu thực tế trên OKX |
| `/recommend` | Phân tích và phân bổ ngân sách nghiên cứu BTC/ETH/SOL |
| `/learning` | Kiểm tra ngay trạng thái giám sát và học tăng cường DQN |
| `/cancel` | Hủy quy trình nhập liệu đang thực hiện |

Bạn cũng có thể gửi trực tiếp khối máy đọc gồm `BTC=...`, `ETH=...`, `SOL=...` trong một tin nhắn. Bot xác thực, lưu lịch sử điểm và trả lại kết quả. Tin nhắn dài được chia thành các phần nhỏ hơn giới hạn Telegram.

### Tạo bot Telegram

1. Mở Telegram, tìm tài khoản chính thức `@BotFather`.
2. Gửi `/newbot`, làm theo hướng dẫn và lưu token BotFather cung cấp. Không gửi token vào GitHub, nhóm chat hoặc cuộc trò chuyện công khai.
3. Mở cuộc trò chuyện với bot mới tạo và bấm Start.

### Chạy trên Windows PowerShell

Trong thư mục dự án, kích hoạt môi trường ảo đã cài Quant Engine:

```powershell
cd C:\Users\<TEN_NGUOI_DUNG>\Trading_dinh_luong
.\.venv\Scripts\Activate.ps1
```

Đặt token vào biến môi trường của cửa sổ PowerShell hiện tại (thay giá trị minh họa bằng token BotFather):

```powershell
$env:TELEGRAM_BOT_TOKEN = "TOKEN_CUA_BAN"
$env:TELEGRAM_ALLOWED_USER_IDS = ""
python -m quant_okx.telegram_bot
```

Mở Telegram và gửi `/whoami`. Bot trả về ID số của chính tài khoản đó. Dừng bot bằng `Ctrl+C`, sau đó cấu hình ID vừa nhận:

```powershell
$env:TELEGRAM_ALLOWED_USER_IDS = "123456789"
python -m quant_okx.telegram_bot
```

Thay `123456789` bằng ID thật. Từ thời điểm này, chỉ các ID trong danh sách mới có thể dùng các chức năng. Có thể khai báo nhiều ID, phân cách bằng dấu phẩy.

### Luồng nghiên cứu tin tức qua Telegram

1. Gửi `/news`; bot trả prompt.
2. Sao chép prompt sang ChatGPT bản web có tìm kiếm Internet.
3. Khi ChatGPT hoàn tất, sao chép **khối máy đọc cuối báo cáo** và gửi lại bot trong một tin nhắn.
4. Bot xác thực và lưu điểm BTC/ETH/SOL.
5. Gửi `/score` để xem điểm hoặc `/report` để xem kết hợp với báo cáo định lượng.

Đây vẫn là quy trình ChatGPT web có thao tác thủ công; Telegram bot không tự điều khiển phiên đăng nhập ChatGPT web hoặc tự nghiên cứu tin tức khi bạn không gửi prompt.

### Chạy bot tự động 24/7

Để nhận lệnh khi máy tính cá nhân đã tắt, phải chạy tiến trình `python -m quant_okx.telegram_bot` trên máy chủ/worker luôn hoạt động. Tạo các biến môi trường bí mật trên nền tảng lưu trữ:

- `TELEGRAM_BOT_TOKEN`
- `TELEGRAM_ALLOWED_USER_IDS`
- `TELEGRAM_BAR` (mặc định `4H`)
- `TELEGRAM_CANDLE_LIMIT` (mặc định `300`)

Lệnh worker:

```text
python -m quant_okx.telegram_bot
```

Tệp `Procfile` khai báo worker process cho nền tảng hỗ trợ Procfile. Khi triển khai trên Railway, liên kết repository này và thiết lập biến trong phần Variables của service. Không bật đồng thời một bản polling khác với cùng token; Telegram quy định getUpdates và webhook loại trừ nhau, và chỉ nên có một tiến trình polling cho cùng token.

### Ranh giới an toàn

- Bot chỉ sử dụng OKX public market data, không cần OKX API key.
- Bot không gửi lệnh mua/bán, không lưu API key giao dịch và không chuyển tiền.
- `/report` là phân tích/backtest từ dữ liệu lịch sử, không phải trạng thái lệnh đang mở trên tài khoản OKX.
- Điểm AI là bối cảnh nghiên cứu; không điều khiển BUY/SELL/HOLD hoặc sizing trong Rust.
- Token Telegram phải được giữ kín. Whitelist user ID giúp ngăn tài khoản khác điều khiển bot.



## Adaptive Multi-Level DCA — trung bình giá xuống bằng định lượng

DCA được tính bởi Rust core và dùng dữ liệu nến Spot đã đóng của OKX. Đây là **bộ lập kế hoạch nhiều tầng**, không đặt lệnh tự động.

### Telegram command

Cú pháp:

```text
/dca BTC GIÁ_VỐN_BÌNH_QUÂN SỐ_LƯỢNG_ĐANG_NẮM NGÂN_SÁCH_DCA_USDT
```

Ví dụ minh họa:

```text
/dca BTC 95000 0.002 150
/dca ETH 3200 0.5 200
/dca SOL 180 3 120
```

Ý nghĩa tham số:
- Tài sản: chỉ BTC, ETH hoặc SOL.
- Giá vốn bình quân: giá vốn của vị thế hiện tại, nên nhập giá đã tính phí mua.
- Số lượng đang nắm giữ: số BTC/ETH/SOL thực tế.
- Ngân sách DCA: tổng USDT tối đa bạn dự định dùng thêm cho riêng kế hoạch này.

Bot tự lấy tối đa 300 nến đã đóng theo khung cấu hình `TELEGRAM_BAR` (mặc định 4H), sau đó gửi dữ liệu sang Rust.

### Cách Rust tạo các tầng mua

- Tính ATR14 và tỷ lệ ATR so với giá thị trường; biến động cao hơn tạo khoảng cách giữa các tầng rộng hơn.
- Dùng EMA20/EMA50 để xác định xu hướng và phát hiện vùng đáy cục bộ trong lịch sử gần đây.
- Kết hợp vùng đáy cục bộ với thang giá ATR; mỗi tầng phải thấp hơn giá tham chiếu hiện tại và giá vốn đang nắm giữ.
- Số tầng được tính theo độ sâu biến động, khoảng cách ATR, ngân sách, giá trị lệnh tối thiểu và giới hạn kỹ thuật tối đa 20 tầng. Mặc định tối đa 12 tầng; đây là giới hạn bảo vệ, không phải số tầng cố định.
- Phân bổ ngân sách theo hướng các tầng thấp hơn có tỷ trọng cao hơn, nhưng không dùng Martingale nhân đôi vô hạn. Mỗi tầng phải đáp ứng mức lệnh tối thiểu đã cấu hình (mặc định mô hình 10 USDT).
- Tính lượng mua ước tính sau phí và giá vốn bình quân giả định sau từng lần khớp cũng như sau tất cả tầng.

### Cổng kiểm soát rủi ro

Kế hoạch có thể được gắn trạng thái chờ:
- `WAIT_FOR_TREND_STABILIZATION`: giá nằm dưới EMA50 và EMA20 thấp hơn EMA50.
- `WAIT_FOR_VOLATILITY_COOLDOWN`: ATR14 lớn hơn hoặc bằng 6% giá.
- `WAIT_FOR_RSI_RECOVERY`: RSI14 không quá 25.
- `MANUAL_REVIEW_ONLY`: không kích hoạt các cổng chờ trên, nhưng vẫn cần người dùng tự kiểm tra trước khi hành động.

Ngay cả khi trạng thái là `MANUAL_REVIEW_ONLY`, các mức giá vẫn chỉ là đề xuất để xem xét, không phải xác nhận mua.

### Giới hạn quan trọng

- Số lượng và giá vốn hiện tại do người dùng nhập; bot chưa đọc vị thế riêng tư từ tài khoản OKX.
- DCA planner chưa gửi lệnh, không có OKX API key và không thể biết trước lệnh limit có được khớp hay không.
- Kích thước lượng mua chỉ là ước tính. Trước khi đặt lệnh thật cần truy vấn `tickSz`, `lotSz`, `minSz`, giới hạn lệnh, phí tài khoản và thanh khoản thực tế. Hiện chưa làm tròn lượng mua theo metadata từng instrument.
- DCA làm giảm giá vốn danh nghĩa nếu các lệnh mua thấp hơn giá vốn, nhưng đồng thời tăng vốn phơi nhiễm. Giá tài sản vẫn có thể tiếp tục giảm, và giá vốn bình quân thấp hơn không đảm bảo vị thế có lãi.
- Không coi việc không bán lỗ là một lớp bảo vệ vốn; vị thế có thể bị khóa vốn và lỗ chưa thực hiện có thể tăng mạnh.




## Rust Multi-Factor Quant Brain — mô hình định lượng đa yếu tố

Phiên bản mô hình: `multi_factor_v1`. Toàn bộ phép tính chỉ báo, chấm điểm, nhận diện chế độ thị trường, cổng tín hiệu và điều chỉnh sizing trong backtest được thực thi trong native Rust qua PyO3. Python chỉ lấy dữ liệu OKX, cấu hình và trình bày báo cáo.

### Các nhóm tín hiệu được tính trong Rust

| Nhóm | Thành phần | Trọng số |
|---|---|---:|
| Xu hướng | EMA20/EMA50, vị trí so với EMA200, chênh lệch chuẩn hóa theo ATR | 30% |
| Động lượng | RSI14 và MACD histogram chuẩn hóa theo ATR | 25% |
| Sức mạnh xu hướng | ADX14, +DI14 và -DI14 | 15% |
| Dòng khối lượng | OBV flow 20 nến và volume ratio 20 | 15% |
| Trạng thái biến động | ATR14 theo phần trăm giá | 5% |
| Cấu trúc giá | Vị trí Bollinger 20 và vị trí trong biên độ 20 nến trước | 10% |

Mỗi nhóm được đưa về thang điểm \[-100, +100\]. Điểm tổng hợp là tổng có trọng số và cũng nằm trong \[-100, +100\]. Điểm này là mức độ đồng thuận tín hiệu của mô hình, **không phải xác suất tăng giá, không phải phần trăm lợi nhuận và không phải dự báo giá**.

### Market regime và cổng rủi ro

Mô hình phân loại thị trường thành:
- `bull_trend`: ADX đủ mạnh và +DI14 lớn hơn -DI14.
- `bear_trend`: ADX đủ mạnh và -DI14 lớn hơn +DI14.
- `range_or_transition`: chưa có xu hướng đủ mạnh.
- `high_volatility`: ATR14 từ 6% giá trở lên.
- `warming_up_or_range`: chưa đủ dữ liệu để phân loại xu hướng rõ.

Cổng vào lệnh mới:
- Chặn trong biến động rất cao.
- Chặn khi giá dưới EMA50, EMA20 dưới EMA50 và xu hướng dài hạn cũng yếu (nếu đã đủ EMA200).
- Chặn khi độ phủ chỉ báo/độ tin cậy thấp.
- Chỉ phát BUY khi điểm tổng hợp, EMA20, RSI14, ADX14 và các điều kiện rủi ro cùng xác nhận.

Tín hiệu SELL khi đang có vị thế vẫn đi qua lớp kiểm tra cuối bằng Decimal: lợi nhuận ròng phải dương và đạt ngưỡng tối thiểu 1,5% sau cả phí mua lẫn phí bán. Mô hình không thể bỏ qua lớp bảo vệ này.

### Adaptive position sizing

Ngân sách rủi ro cơ sở tiếp tục bị giới hạn bởi `RISK_PER_TRADE`. Rust giảm ngân sách thực tế theo:
- độ tin cậy/độ phủ chỉ báo;
- mức đồng thuận của điểm mô hình;
- tỷ lệ ATR/giá;
- regime tăng, đi ngang hoặc regime còn yếu.

Các hệ số chỉ giảm hoặc giữ nguyên mức rủi ro cơ sở; không tự nâng rủi ro vượt quá cấu hình. Đây không phải stop-loss và không loại bỏ rủi ro gap, thanh khoản hoặc vị thế giảm giá.

### Dữ liệu chẩn đoán xuất ra

`signal.quant_model` có:
- `composite_score`, `confidence_pct`, `regime`, `risk_gate`;
- điểm sáu nhóm yếu tố;
- EMA200, MACD histogram, ADX, +DI/-DI;
- volume ratio và vị trí Bollinger;
- hành động và lý do của mô hình.

Các trường này xuất hiện trong CLI JSON, object Python `Signal` và báo cáo Telegram `/report`.

### Giới hạn và kiểm định cần làm tiếp

- Hiện mô hình đánh giá từng bộ nến đã đóng theo khung đang chọn; chưa hợp nhất dữ liệu order book, funding, open interest hoặc tin tức trực tiếp vào điểm Rust.
- EMA200 cần ít nhất 200 nến mới có giá trị; trước đó mô hình hạ độ phủ/độ tin cậy thay vì giả lập chỉ báo.
- Confidence là thước đo độ phủ và đồng thuận nội bộ, chưa phải xác suất đã được hiệu chỉnh bằng dữ liệu out-of-sample.
- Chưa triển khai walk-forward optimization, purged time-series cross-validation, kiểm thử nhiều chế độ thị trường và chi phí slippage thực tế.
- Chưa có OKX Demo/live order execution. Không sử dụng tín hiệu đơn lẻ để giao dịch tiền thật.

### Kiểm thử mô hình

Rust unit tests kiểm tra:
- điểm số luôn nằm trong giới hạn;
- nhận diện thị trường giảm;
- chặn BUY khi ATR quá cao;
- thị trường đi ngang không tạo tín hiệu mua định hướng;
- sizing vẫn đi theo giới hạn rủi ro;
- lớp profit guard không bị mô hình vượt qua.

Python integration tests kiểm tra schema của điểm mô hình, các trường chỉ báo nâng cao, adapter chiến lược và Telegram.


## Hybrid Strategy Brain — Grid Trading + Darvas + DCA + Quant (Rust)

Phiên bản điều phối: `hybrid_grid_darvas_dca_quant_v1`. Bốn chiến lược không chạy độc lập rồi cộng vốn một cách mù quáng. Rust trước tiên xác định regime và cổng rủi ro bằng Quant, sau đó chỉ bật lớp chiến lược phù hợp.

### Vai trò của từng lớp

| Lớp | Nhiệm vụ | Điều kiện ưu tiên / điều kiện tắt |
|---|---|---|
| Quant đa yếu tố | Chấm xu hướng, động lượng, ADX/DMI, volume flow, biến động và cấu trúc giá | Là lớp quyết định regime, confidence và risk gate cho toàn bộ bộ não |
| Darvas Box | Dựng hộp giá từ các nến trước; phát hiện phá vỡ đỉnh/đáy | Breakout tăng chỉ được xác nhận khi vượt hộp, volume ratio ít nhất 1.20, Quant score từ 35, confidence từ 55% và không ở high volatility |
| Grid Trading | Tạo các rung mua phía dưới giá hiện tại; mỗi rung có giá chốt lời ở rung liền trên | Chỉ tạo lưới khi Quant nhận diện range/transition, ADX dưới 25, ATR dưới 6% và dữ liệu đủ; tắt trong downtrend/high volatility |
| DCA | Tạo nhiều tầng mua thấp hơn giá vốn và giá thị trường, khoảng cách thích ứng ATR và hỗ trợ gần | Chỉ xuất kế hoạch khi người dùng cung cấp giá vốn + số lượng hiện tại + ngân sách; downtrend, RSI quá bán sâu hoặc ATR lớn sẽ kích hoạt cổng chờ |

### Cách điều phối và chia vốn

- Regime đi ngang: Grid là lớp chính, tối đa 60% hạn mức triển khai; DCA nếu có vị thế chỉ được dùng phần hạn mức còn lại.
- Darvas breakout được Quant xác nhận: ưu tiên Darvas, tắt Grid; ngân sách chiến lược chính tối đa 60% hạn mức triển khai.
- Bull trend nhưng chưa có Darvas breakout: Quant trend-following chỉ được xem xét khi tín hiệu Rust là BUY.
- Bear trend hoặc high volatility: không đề xuất Grid và không phân bổ ngân sách chiến lược chính; DCA nếu có chỉ là kịch bản chờ qua execution gate.
- `max_deploy_pct` mặc định 50% và không được lớn hơn 75%. Phần tiền mặt còn lại hiển thị riêng là `unallocated_reserve_usdt`.
- Tổng ngân sách Grid/Darvas/Quant và DCA được giới hạn trong một trần vốn duy nhất. DCA không được phép tự lấy lại phần vốn đã phân bổ cho chiến lược chính.

Các phần trăm trên là giới hạn ngân sách của kế hoạch nghiên cứu, không phải tỷ lệ phân bổ tối ưu đã được backtest chứng minh. Cần kiểm định walk-forward trước khi điều chỉnh.

### Sử dụng trong Telegram

Lệnh mới:

```text
/brain BTC CASH
/brain BTC CASH AVG_ENTRY QTY DCA_BUDGET
```

Ví dụ chỉ đánh giá Grid/Darvas/Quant:

```text
/brain BTC 500
```

Ví dụ đã nắm giữ BTC và muốn lập thêm tầng DCA:

```text
/brain BTC 500 95000 0.002 150
```

Thay `BTC` bằng `ETH` hoặc `SOL`. `CASH` là số USDT khả dụng mà người dùng tự khai báo, không phải số dư được đọc từ tài khoản OKX. `AVG_ENTRY` là giá vốn hiện tại, `QTY` là số lượng coin đang nắm và `DCA_BUDGET` là số USDT tối đa dự định dành thêm cho DCA.

Báo cáo `/report` và CLI cũng bổ sung `portfolio_brain` để xem chiến lược ưu tiên, trạng thái Grid, Darvas, Quant và khoản dự trữ. Khi không truyền thông tin vị thế thì DCA được để là `null`, không tự bịa số lượng đang nắm.

### Sử dụng trực tiếp từ Python

```python
from quant_okx.okx_client import OKXPublicClient
from quant_okx.config import load_settings
from quant_okx.portfolio_brain import evaluate_portfolio_brain

settings = load_settings()
client = OKXPublicClient(settings.base_url)
candles = client.get_candles("BTC-USDT", "4H", 300, closed_only=True)

plan = evaluate_portfolio_brain(
    candles,
    available_cash=500,
    fee_rate=settings.fee_rate,
    max_deploy_pct=0.50,
    average_entry_price=95000,  # bỏ hai trường vị thế nếu chưa nắm BTC
    current_quantity=0.002,
    dca_budget_usdt=150,
)

print(plan["selected_strategy"])
print(plan["quant"]["composite_score"])
print(plan["darvas"]["status"])
print(plan["grid"]["buy_rungs"])
print(plan["dca"]["levels"] if plan["dca"] else None)
```

### Những gì Rust trả về

- `quant`: điểm tổng hợp, confidence, regime, risk gate và các yếu tố cấu thành.
- `darvas`: biên trên/dưới hộp, trạng thái breakout, xác nhận khối lượng, mức vô hiệu và mục tiêu đo lường tham khảo.
- `grid`: các rung mua, rung chốt lời tương ứng, vốn phân bổ và edge ước tính sau phí.
- `dca`: số tầng mua, lượng ước tính, giá vốn giả định sau từng tầng và execution gate.
- `capital`: hạn mức triển khai, ngân sách chiến lược chính, ngân sách DCA được phép, tổng vốn earmark và phần dự trữ.

### Giới hạn quan trọng

- Đây là bộ lập kế hoạch/backtest research, **không đặt lệnh OKX**. Không có API key giao dịch và không biết lệnh thật sẽ được khớp hay không.
- Grid có rủi ro tích lũy coin khi giá phá đáy vùng; Darvas breakout có thể thất bại; DCA làm tăng mức phơi nhiễm khi thị trường tiếp tục giảm.
- Grid rung là giá mô phỏng theo OHLCV; chưa mô phỏng hàng đợi limit, partial fill, maker/taker thật, spread, slippage, funding hay order book.
- Chưa tự làm tròn theo `tickSz`, `lotSz`, `minSz` của từng instrument. Không sao chép các mức giá/lượng này thành lệnh thật khi chưa kiểm tra metadata OKX.
- Dữ liệu vốn, giá vốn và số lượng hiện tại do người dùng nhập; chưa đồng bộ vị thế riêng tư trên tài khoản.
- Confidence của Quant chưa phải xác suất thắng đã hiệu chỉnh. Ngưỡng và tỷ trọng là heuristic, chưa chứng minh có alpha.
- Phải hoàn thành walk-forward, out-of-sample, stress test, mô phỏng phí/slippage, kiểm tra tồn kho Grid và OKX Demo Trading trước khi cân nhắc giao dịch tiền thật.

### Kiểm thử bổ sung

```powershell
python -m pytest tests/test_portfolio_brain.py -q
cargo test --manifest-path rust/quant_engine/Cargo.toml
```


## P2P Deposit Ledger, Account Balances & Account-Wide Allocation

The Telegram bot now keeps a **manual portfolio ledger** for VND-to-USDT P2P deposits and OKX Spot holdings. This is not an OKX private-account API integration: the user records deposits and reconciles balances visible in OKX.

### Telegram commands and buttons

| Command / button | Function |
|---|---|
| `/portfolio` | Open the portfolio menu and current balances |
| `💸 Đã nạp USDT bằng P2P` | Record a completed P2P purchase using VND paid and the VND/USDT rate |
| `✏️ Sửa số dư USDT/BTC/ETH/SOL` | Reconcile the four balances and the three coin average entry prices |
| `/balances` | Show balances and the edit button |
| `/recommend` or `🧠 Engine đề xuất phân bổ` | Fetch BTC/ETH/SOL public candles and ask the Rust account allocator for one shared capital plan |
| `/cancel` | Cancel an unfinished input flow |

### P2P flow

1. Complete the P2P trade and verify that USDT has arrived in OKX.
2. Open `/portfolio` and press **Đã nạp USDT bằng P2P**.
3. Enter the total VND transferred from ATM/bank. Use digits without thousand separators, e.g. `5000000`.
4. Enter the VND price for one USDT at the time of the trade, e.g. `26350`.
5. Review the computed USDT amount and press **Xác nhận đã nhận USDT**.

Formula:

```text
USDT nhận ước tính = VND đã chuyển / tỷ giá (VND cho 1 USDT)
```

For example, VND 5,000,000 at 25,000 VND/USDT adds an estimated 200 USDT to the ledger. The system also records the timestamp, VND amount and rate, and computes the weighted average VND cost of USDT purchases recorded through this P2P flow.

**Important:** the credited amount is an estimate from the two entered fields. If the USDT amount actually credited by OKX differs because of the trade details or your input, press the balance edit button and replace the USDT balance with the real available amount shown by OKX. The historical P2P record remains available.

### Reconcile USDT, BTC, ETH and SOL

Press **Sửa số dư** and send a single message with all seven fields:

```text
USDT=250 BTC=0.001 BTC_AVG=95000 ETH=0 ETH_AVG=0 SOL=2 SOL_AVG=180
```

- `USDT`: currently available USDT, not total lifetime P2P purchases.
- `BTC`, `ETH`, `SOL`: actual coin quantities currently held.
- `BTC_AVG`, `ETH_AVG`, `SOL_AVG`: average entry prices in USDT. A held coin must have a positive average entry price. For a coin not held, enter quantity and average price as zero.

The edit is a replacement of current balances, not an additional deposit. Each reconciliation is added to an adjustment history so a prior snapshot is retained.

### Account-wide Rust recommendations

`/recommend` uses the balances saved in the portfolio ledger and newly fetched closed OKX candles for BTC-USDT, ETH-USDT and SOL-USDT. Each asset is first evaluated by the hybrid Grid/Darvas/DCA/Quant brain; the final cross-asset budget split is then calculated by a dedicated Rust allocator.

Default capital limits:
- Total deployment ceiling: 50% of the current USDT balance. The Rust API refuses a configured ceiling above 75%.
- At most 80% of the deployment ceiling is available for the primary Grid/Darvas/Quant plan; the remaining 20% is reserved as a DCA pool.
- Maximum combined primary + DCA allocation per coin: 25% of the current USDT balance by default.
- DCA funds are assigned only to an existing holding whose DCA gate is `MANUAL_REVIEW_ONLY` and whose market regime is not `bear_trend` or `high_volatility`.
- Money not assigned to a plan remains in the displayed USDT reserve. A coin in a blocked market regime receives no new primary allocation.

The response includes each market regime, Quant score, chosen strategy, capital amount, reference entry price, estimated quantity, Grid levels and any DCA levels that passed the DCA planning gate. The entry price is a research reference, not a guaranteed fill price. Coin quantities are estimates before exchange-specific lot-size rounding.

### Local data and deployment persistence

The ledger is stored in:

```text
data/portfolio_state.json
```

The file is ignored by Git and must not be committed: it contains personal balances and transaction history. You may override the path with:

```text
PORTFOLIO_STORE_PATH=data/portfolio_state.json
```

When deploying the bot to a server, mount a persistent volume at the chosen path and back up the ledger securely. If the host filesystem is ephemeral and is not backed by a persistent volume, the portfolio ledger can be lost on redeploy or restart.

### Tests

```powershell
python -m pytest tests/test_portfolio_store.py tests/test_account_allocator.py tests/test_telegram_bot.py -q
cargo test --manifest-path rust/quant_engine/Cargo.toml
```

### Explicit boundaries

- Telegram does not control the OKX app, read the user's private wallet, or automatically verify P2P completion. The bot trusts the VND amount and rate entered by the user.
- The balance editor is the manual reconciliation mechanism for actual USDT/BTC/ETH/SOL balances and average entry prices.
- The allocator uses public OHLCV candles and heuristic strategy scores; it is not a proven optimal portfolio optimizer and does not guarantee returns.
- No order is placed, canceled or amended at OKX. Before any manual order, verify the live order book, spread, slippage, fees, `tickSz`, `lotSz` and `minSz`.
- Grid inventory, false Darvas breakouts, DCA exposure and crypto price gaps can all cause losses. The report is a research plan, not a personal financial recommendation.


## Probability Forecast Engine — Monte Carlo, Wyckoff, Benner, prediction markets and three AIs

Tính năng forecast được giới thiệu từ giai đoạn phiên bản 0.6.0 và tiếp tục được mở rộng ở các phiên bản sau. Mục tiêu là tạo phân phối giá, nêu rõ bất định và lưu dự báo để có thể kiểm định; không hứa hẹn 100% chính xác.

### Engine tính xác suất như thế nào?

Mỗi tài sản BTC/ETH/SOL được mô phỏng riêng trên các mốc 1, 7, 30 và 90 ngày. Mỗi mốc có tối đa 50.000 đường đi kết thúc, mặc định 6.000 đường. Ensemble gồm:
- Moving block bootstrap (50%): lấy mẫu theo các khối lợi suất lịch sử nhằm giữ lại một phần phụ thuộc ngắn hạn/cluster biến động.
- Student-t (30%): mô hình hóa đuôi dày hơn phân phối chuẩn.
- Gaussian (20%): mô hình tham chiếu đơn giản.
- Drift lịch sử được co về 0 để tránh ngoại suy một đoạn tăng/giảm ngắn thành xu hướng vĩnh viễn.

Báo cáo gồm P(giá cuối kỳ cao hơn hiện tại), P(giảm), P(lãi/lỗ từ 5% và 10%), giá P05/P10/P25/P50/P75/P90/P95, kết quả từng mô hình và sai số Monte Carlo. Đây là **tần suất mô phỏng có điều kiện theo giả định**, chưa phải xác suất thực tế đã hiệu chuẩn. Sai số Monte Carlo không bao gồm sai số mô hình, dữ liệu hay cú sốc.

### Wyckoff và Samuel Benner

Wyckoff được đánh dấu bằng một bộ heuristic nhìn vào biên giao dịch, xu hướng, volume, spring và upthrust. Nhãn chỉ là giả thuyết định lượng để xem xét; không khẳng định phát hiện đúng pha A–E như một sự thật khách quan.

Benner được báo cáo dưới dạng chú thích lịch năm. Trọng số của Benner trong xác suất engine được khóa ở **0%**: sơ đồ lịch sử Mỹ thế kỷ 19 không phải mô hình đã kiểm chứng cho BTC/ETH/SOL. Không ép năm “mua/bán” vào phân phối mô phỏng.

### Prediction markets

Adapter đọc các snapshot công khai của Polymarket Gamma API và Kalshi public market data, không dùng tài khoản hoặc API key giao dịch. Bot hiển thị câu hỏi, xác suất YES, volume/liquidity có sẵn và thời hạn. Xác suất YES chỉ đúng với ngữ nghĩa và điều kiện thanh toán của chính hợp đồng đó. Không gộp hợp đồng khác ngưỡng/khác hạn thành xác suất giá chung; nếu API không truy cập được, lỗi được báo riêng thay vì bịa dữ liệu.

### Ba AI web chatbot — nhập thủ công

Chạy bot:
- `/forecast ALL 6000`: mô phỏng BTC, ETH, SOL.
- `/forecast BTC 10000`: chỉ mô phỏng BTC với 10.000 kịch bản cho mỗi horizon.
- `/ai-prompts`: cập nhật dữ liệu engine và gửi ba prompt chuyên biệt.
- `/ai-forecast`: xem những dự báo AI đã nhập và mức độ bất đồng.
- Dán JSON ở cuối phản hồi AI vào Telegram bot. Hệ thống nhận `provider=chatgpt|deepseek|gemini`, `as_of` có múi giờ và các dòng `forecasts`. Mỗi dự báo có xác suất giá đóng cửa tăng tại đúng horizon, các quantile giá, lý do và URL nguồn.

Vai trò của các prompt:
- ChatGPT: kiểm toán giả định định lượng và phản biện đầu ra engine.
- DeepSeek: xây dựng bear/base/bull và kiểm tra xác suất/đuôi phân phối độc lập.
- Gemini: kiểm tra dữ liệu mới, nguồn, prediction markets và bằng chứng trái chiều.

Mỗi AI được hỏi độc lập. Bot tóm tắt median và độ phân tán giữa các AI, **không tự động gộp thành một xác suất duy nhất** và không dùng confidence do AI tự khai như độ chính xác đã được chứng minh. ChatGPT/DeepSeek/Gemini bản web không được điều khiển tự động; bạn phải tự dán prompt và nhập JSON.

### Chạy bằng CLI

```powershell
python -m quant_okx.cli --forecast --bar 4H --history-limit 2500 --forecast-simulations 6000
python -m quant_okx.cli --forecast-prompts --bar 4H --history-limit 2500
python -m quant_okx.cli --import-ai-forecast .\chatgpt_forecast.json
python -m quant_okx.cli --ai-forecast-consensus
```

Lịch sử AI lưu tại `data/ai_forecasts.jsonl` và được .gitignore loại khỏi GitHub.

### Giới hạn dữ liệu và xác suất

- Forecast, backtest, lệnh DCA, `/report`, `/recommend` và `/brain` mặc định phân trang nến OKX history-candles đến trang cũ nhất mà API còn trả về. Mỗi trang tối đa 100 nến; có safety cap 100.000 nến cho mỗi tài sản. Báo cáo ghi mốc nến đầu/cuối và cờ history_complete/safety_cap_reached. Đây là toàn bộ dữ liệu hiện truy cập được từ OKX, không thể khẳng định luôn trùng chính xác ngày giao dịch đầu tiên của token.
- Wyckoff chỉ dùng một cửa sổ ngắn của nến có sẵn; cần lịch sử dài hơn và volume đáng tin cậy để đánh giá tốt hơn.
- Event study halving hiện có bốn lần halving đã xảy ra; cỡ mẫu nhỏ và không thể suy ra chu kỳ tương lai tất định.
- Polymarket/Kalshi có thể không có hợp đồng crypto phù hợp; hợp đồng có thanh khoản mỏng hoặc spread rộng có thể cho tín hiệu không đáng tin.
- Chưa có bộ hiệu chuẩn walk-forward dài hạn và đủ mẫu cho từng tài sản/horizon. Vì vậy, trường calibration luôn ghi NOT_CALIBRATED.
- Các mô hình mô phỏng hiện độc lập từng coin; chưa mô phỏng tương quan BTC–ETH–SOL hay tail dependence danh mục.
- Đây là hệ thống nghiên cứu, không phải lời khuyên đầu tư, không đặt lệnh và không đảm bảo lợi nhuận.

### Kiểm thử

```powershell
python -m pytest tests/test_probability_engine.py tests/test_ai_forecasts.py -q
python -m pytest -q
```


### Kiểm định dự báo sau khi hết hạn — Brier score

Mỗi lần chạy engine, các xác suất BTC/ETH/SOL theo từng horizon được lưu vào `data/forecast_predictions.jsonl` với giá tham chiếu, thời điểm phát hành, thời điểm mục tiêu, nguồn mô hình và ID duy nhất. Khi horizon đã kết thúc, có thể chạy:
- Telegram: `/forecast-score`
- CLI: `python -m quant_okx.cli --forecast-score`

Bộ chấm điểm lấy nến OKX đã đóng đầu tiên tại hoặc sau thời điểm mục tiêu, rồi ghi kết quả vào `data/forecast_outcomes.jsonl`. Các thống kê theo nguồn/AI/tài sản/horizon gồm:
- Brier score: trung bình `(p - outcome)^2`, càng thấp càng tốt; 0 là dự báo xác suất hoàn hảo trên mẫu đã chấm.
- Directional accuracy: tỷ lệ dự báo đúng hướng khi dùng ngưỡng xác suất 50%.
- Expected calibration error và các nhóm xác suất 10% để so xác suất dự báo với tỷ lệ tăng thực tế.

Các dự báo chưa tới ngày mục tiêu vẫn pending. Nếu dữ liệu lịch sử hiện có không bao phủ mục tiêu thì bỏ qua, không tự lấy nến gần nhất để thay thế. Với dự báo AI, cần AI trả thêm `bar` và `reference_price` đúng theo dữ liệu engine để được ghi vào sổ chấm điểm; nếu thiếu, vẫn lưu bản phân tích AI nhưng không tự chấm điểm đó.

Chú ý: cần tích lũy nhiều dự báo độc lập qua nhiều chế độ thị trường mới có thể đánh giá đáng tin. Một vài kết quả đúng không chứng minh độ chính xác 100%, và Brier thấp trong quá khứ không bảo đảm tương lai.


## PnL Guard + Daily Escalation + Weekly Scorecard — v0.7.0

### 1. Cổng SELL bắt buộc

Không phát tín hiệu SELL nếu PNL ròng dự kiến sau phí mua và phí bán chưa đạt đồng thời:
- PNL ròng USDT > 0.
- Tỷ suất PNL ròng tối thiểu **+1,5%**, tính trên tổng chi phí vị thế gồm phí mua.

Công thức Rust:
`entry_cost = quantity × entry_price + entry_fee`
`net_proceeds = quantity × exit_price × (1 - exit_fee_rate)`
`net_pnl = net_proceeds - entry_cost`
`net_return_pct = net_pnl / entry_cost × 100`

Nếu mô hình kỹ thuật đề xuất SELL nhưng cổng PNL chưa đạt, engine đổi kết quả cuối về HOLD, đồng thời lưu hành động thô và lý do chặn. API tín hiệu khi vị thế đang mở phải nhận quantity và entry price để xác minh; đường gọi cũ thiếu dữ liệu vốn sẽ fail-closed về HOLD. Backtest kiểm tra lại PNL tại giá mở cửa nến kế tiếp trước khi thực thi SELL.

Lưu ý: giá vốn bình quân và phí đầu vào lấy từ dữ liệu sổ vị thế người dùng nhập. Nếu giá vốn/số lượng sai hoặc phí thực tế khác giả định, PNL gate có thể sai. Bot hiện không đồng bộ private balance và không đặt lệnh thật.

### 2. Mục tiêu PNL từng ngày — tính theo ngày Việt Nam

Mục tiêu ban đầu là +1,5% trên equity mark-to-market trong ngày Việt Nam. Nếu không đạt một ngày, mục tiêu ngày kế tiếp tăng thêm 0,5 điểm phần trăm. Khi đạt, mục tiêu ngày sau reset về +1,5%.

| Trạng thái chuỗi | Mục tiêu ngày kế tiếp |
|---|---:|
| Bắt đầu / ngày trước đạt | +1,5% |
| Trượt 1 ngày liên tiếp | +2,0% |
| Trượt 2 ngày liên tiếp | +2,5% |
| Trượt 3 ngày liên tiếp | +3,0% |
| Trượt 4 ngày liên tiếp | +3,5% |
| Trượt 5 ngày liên tiếp | +4,0% |
| Trượt 6 ngày liên tiếp | +4,5% |

Sau đó tiếp tục tăng 0,5 điểm mỗi ngày trượt liên tiếp, giới hạn mục tiêu báo cáo ở 100% để tránh tràn số. Khi đạt mục tiêu thì reset chuỗi. Ngày ở đây là ngày lịch 00:00–23:59:59 theo `Asia/Ho_Chi_Minh`; crypto giao dịch 24/7, không có ngày nghỉ cuối tuần.

Đây là **chỉ tiêu đo lường**, không phải yêu cầu nâng đòn bẩy, tăng vị thế hay bắt buộc mở lệnh để bù ngày thua. Không có giao dịch thì PNL ngày thường là 0% và được tính là chưa đạt mục tiêu.

### 3. Mục tiêu tuần >20%

Engine tổng hợp equity mark-to-market từ đầu đến cuối từng tuần Việt Nam (Thứ Hai–Chủ Nhật). Một tuần chỉ được chấm là tuần hoàn chỉnh khi có đủ bảy ngày dữ liệu. Tuần chỉ được đánh dấu đạt khi weekly return **lớn hơn 20%** (không phải bằng 20%). Báo cáo gồm:
- PNL tuần thực tế và mục tiêu.
- Số tuần hoàn chỉnh được quan sát.
- Số tuần đạt mục tiêu và tỷ lệ đạt.
- Tuần đang diễn ra được đánh dấu riêng, chưa chấm là trượt.

Weekly return là thay đổi equity mark-to-market, bao gồm vị thế đang mở theo giá đóng cửa cuối ngày; không đồng nghĩa toàn bộ lợi nhuận đã được hiện thực hóa bằng lệnh bán.

### 4. Regime thị trường

Rust Quant gắn chính sách theo regime:
- `range_or_transition`: bối cảnh sideway; ưu tiên Grid có kiểm soát, nhưng vẫn phải tuân theo cổng thanh khoản, ADX, biến động và vốn.
- `high_volatility`: observe-only; chặn tạo vị thế mua mới theo ngưỡng ATR hiện có. Không ép chiến lược Grid/DCA hoạt động khi biến động mạnh.
- `bull_trend`: nghiên cứu theo xu hướng; tín hiệu vẫn phải qua kiểm tra rủi ro.
- `bear_trend`: phòng thủ, không mở mua mới theo điều kiện chặn hiện tại.

Sideway/high-volatility là nhãn từ OHLCV và chỉ báo; không phải dự báo chắc chắn về regime tương lai.

### 5. Lịch sử giá và timezone

- Các lệnh backtest / CLI, Telegram `/report`, `/recommend`, `/brain` mặc định lấy nến qua `/api/v5/market/history-candles` cho đến khi không còn trang cũ hơn.
- OKX history-candles tối đa 100 dòng mỗi trang; code phân trang bằng timestamp cũ nhất và nghỉ 0,11 giây giữa các trang. Safety cap 100.000 nến/tài sản.
- Báo cáo hiển thị thời điểm nến đầu/cuối, số nến, chế độ lịch sử và cờ đã chạm hết dữ liệu hay safety cap.
- Tất cả timestamp gửi vào Rust backtest được chuyển về `Asia/Ho_Chi_Minh` UTC+7 trước khi nhóm PNL theo ngày/tuần. Timestamp gốc API vẫn được chuẩn hóa UTC trong khâu nhận dữ liệu.

### 6. late = 0 / latency

`ASSUMED_ADDITIONAL_LATENCY_MS=0` hiện là giá trị giả định/ghi chú trong báo cáo, chưa được áp dụng để dịch thời điểm khớp trong backtest. Nó **không** có nghĩa đường truyền, sàn, xác nhận lệnh hoặc khớp lệnh thực tế có độ trễ bằng 0. Hệ thống chưa có live order execution; backtest vẫn dùng giá mở cửa nến kế tiếp cho tín hiệu chiến lược và giả định chạm TP dựa trên OHLC. Vì vậy, `late=0` chỉ là không cộng thêm độ trễ nhân tạo/được báo cáo, không phải cam kết khớp tức thì hay mô phỏng order-book/microstructure đầy đủ.

### 7. Cấu hình .env

```dotenv
MIN_NET_PROFIT_PCT=1.5
DAILY_RETURN_TARGET_PCT=1.5
DAILY_RETURN_TARGET_STEP_PCT=0.5
WEEKLY_RETURN_TARGET_PCT=20
ASSUMED_ADDITIONAL_LATENCY_MS=0
```

### 8. Chạy và đối chiếu

```powershell
cd "$HOME\Trading_dinh_luong"
git pull origin main
.\.venv\Scripts\Activate.ps1
python -m pip install -e ".[dev]"
python -m pytest -q

# Mặc định: dùng toàn bộ nến lịch sử OKX còn truy cập được
python -m quant_okx.cli --bar 4H

# Forecast mặc định cũng dùng toàn bộ lịch sử còn truy cập được
python -m quant_okx.cli --forecast --bar 4H

# Chỉ dùng 300 nến gần nhất khi muốn kiểm tra nhanh
python -m quant_okx.cli --bar 4H --recent-only
python -m quant_okx.telegram_bot
```

Mục tiêu +1,5% ngày, chuỗi tăng dần và tuần >20% là tham vọng đặt ra cho scorecard, không phải khả năng sinh lời được bảo đảm. Không được tối ưu tham số bằng cách xem trước dữ liệu tương lai; cần walk-forward, phí thực tế, spread, slippage và tập mẫu ngoài giai đoạn huấn luyện trước khi tin các chỉ số này.


### 9. Bộ lọc xác suất scalp 1 ngày sau phí

Báo cáo forecast có thêm `scalp_gate`, tách biệt với xác suất giá tăng thông thường. Bộ lọc lấy kết quả mô phỏng 1 ngày và giả định phí hai chiều theo `OKX_FEE_RATE`:
- `probability_net_gain_at_least_1_5pct_after_fees`: tần suất mô phỏng có PNL cuối horizon đạt ít nhất +1,5% sau phí vào/ra.
- `expected_net_return_after_entry_and_exit_fees_pct`: PNL kỳ vọng mô phỏng sau phí hai chiều.
- Cấu hình lọc mặc định: xác suất đạt mục tiêu >=70% và PNL ròng kỳ vọng >=+1,5%.
- Nếu Rust báo regime `bear_trend`, `high_volatility`, risk gate bị chặn, hoặc Rust không đọc được regime/risk gate, scalp screen trả trạng thái BLOCKED.
- Sideway có thể được gắn nhãn `SIDEWAYS_GRID_SCALP_RESEARCH_CANDIDATE`; nhãn này chỉ là ứng viên nghiên cứu Grid/scalp, không phải lệnh mua.

Giới hạn quan trọng: xác suất này là xác suất giá cuối horizon sau phí, **không phải** xác suất giá chạm take-profit +1,5% trước khi chạm stop-loss trong ngày. Nó không mô phỏng đầy đủ đường đi trong ngày, order book, spread, slippage, tick/lot rounding hay thời gian khớp. Tần suất mô phỏng chưa được hiệu chuẩn ngoài mẫu; ngưỡng 70% là bộ lọc thử nghiệm, không phải ngưỡng đã chứng minh sinh lời.

### 10. Phạm vi mục tiêu tuần

Mục tiêu tuần >20% trong backtest hiện là scorecard mark-to-market **theo từng tài sản / từng báo cáo backtest**, chưa phải một chỉ số PNL hợp nhất toàn tài khoản BTC+ETH+SOL sau nạp/rút, phí chuyển đổi và thay đổi vốn. Không suy diễn rằng đạt mục tiêu trên một tài sản đồng nghĩa tài khoản tổng đạt 20%.


### 11. Rust Probability Engine v2

Từ phiên bản Python **0.8.1** / Rust **0.6.0**, toàn bộ mô phỏng Monte Carlo trong forecast được thực thi bởi extension native Rust (`probability_forecast_json`); Python chỉ làm sạch nến, tạo chuỗi log-return, truyền cấu hình và định dạng báo cáo. Nếu extension Rust không có hoặc lỗi, forecast dừng với lỗi rõ ràng, không âm thầm quay lại mô phỏng NumPy.

Lõi Rust hiện có:
- **50% Circular Block Bootstrap** để giữ một phần cấu trúc phụ thuộc theo cụm của suất sinh lợi lịch sử.
- **30% Student-t (df=5)** đã chuẩn hóa phương sai để mô phỏng đuôi dày hơn phân phối chuẩn.
- **20% Gaussian** làm kịch bản tham chiếu.
- Seed xác định để có thể tái lập kết quả; giới hạn 1.000–50.000 mô phỏng mỗi kỳ hạn.
- Tính xác suất tăng/giảm, xác suất lãi/lỗ theo ngưỡng, lợi nhuận kỳ vọng/trung vị, PNL sau phí hai chiều, phân vị giá P05–P95 và sai số chuẩn Monte Carlo.
- Bổ sung `expected_shortfall_5pct_net_return_pct`: trung bình PNL ròng của 5% kịch bản xấu nhất; và `worst_simulated_net_return_pct` để hiển thị rủi ro đuôi trong tập mô phỏng.

Trong JSON kết quả, `probability_engine.engine` có giá trị `rust` và `algorithm` là `rust_monte_carlo_ensemble_v2` để xác nhận engine thực sự được gọi. Mỗi model con có thống kê riêng và ensemble vẫn giữ trọng số 50/30/20.

**Giới hạn không thay đổi:** đây vẫn là mô phỏng phân phối lợi nhuận cuối kỳ, chưa phải xác suất giá chạm TP trước SL theo đường đi từng nến. Nó chưa thay thế walk-forward/out-of-sample calibration, không dự báo được tin tức bất ngờ, và không mô phỏng đầy đủ order book, spread, slippage hay khớp lệnh thực. Sai số chuẩn Monte Carlo chỉ đo nhiễu do số lần lấy mẫu, không đo sai số mô hình.

### 12. Xác nhận đa khung ngắn hạn 30S / 5M / 15M

Các khung chính của mô hình xác suất vẫn là **1H, 4H, 1D**. Mỗi lần chạy forecast, engine tự tải thêm ba khung xác nhận ngắn hạn để kiểm tra thời điểm vào lệnh/scalp:

| Khung | Nguồn nến | Trọng số trong điểm xác nhận |
|---|---|---:|
| 30 giây (`30S`) | Gộp 30 nến OKX `1s` đã đóng thành một nến 30 giây | 15% |
| 5 phút (`5M`) | Nến native OKX `5m` | 35% |
| 15 phút (`15M`) | Nến native OKX `15m` | 50% |

OKX không cung cấp bar native 30 giây. Adapter chỉ tạo `30S` từ dữ liệu `1s` thực tế; không nội suy từ nến 1 phút. Mỗi nến 30 giây chỉ được chấp nhận khi đủ 30 nến 1 giây đã đóng, vì vậy bucket cuối chưa hoàn chỉnh hoặc thiếu giây sẽ bị loại. Endpoint OKX giới hạn dữ liệu nến `1s` trong ba tháng gần nhất; ứng dụng hiện tải tối đa 9.000 nến 1 giây mỗi tài sản cho khung hỗ trợ 30S, tương đương khoảng 2 giờ 30 phút dữ liệu gần nhất trước khi gộp. Khung 5M và 15M hiện tải tối đa 300 nến đã đóng mỗi khung.

Bộ xác nhận chạy từng tập nến qua Rust Quant. Điểm tổng là trung bình có trọng số 15% / 35% / 50%; trạng thái `BULLISH_CONFIRMED` chỉ xuất hiện khi ít nhất **2/3 khung** có xác nhận tăng và điểm tổng từ **+15** trở lên. Nếu 5M hoặc 15M có risk gate chặn, xác nhận bullish bị chặn. Dữ liệu hỗ trợ thiếu sẽ tạo trạng thái `INCOMPLETE_SUPPORTING_DATA`; forecast chính vẫn trả kết quả nhưng scalp gate chuyển sang `BLOCKED_INTRADAY_CONFIRMATION_UNAVAILABLE`. Tín hiệu giảm/rủi ro ở các khung hỗ trợ cũng chặn scalp theo chính sách.

Các trọng số và ngưỡng trên là quy tắc xác nhận thử nghiệm, không phải xác suất thắng đã hiệu chuẩn. 30S là khung nhiễu cao, chỉ có vai trò phụ; không được dùng riêng để đảo ngược xu hướng chính 1H/4H/1D. Việc lấy đủ dữ liệu 1s tốn nhiều request hơn so với khung nến phút; nếu OKX không trả đủ dữ liệu, engine không tự tạo nến giả mà đánh dấu khung đó không khả dụng.


### 13. Học tăng cường DQN tự động khi vị thế lỗ ròng từ 10%

Python **0.9.0** / Rust **0.7.0** bổ sung bộ học tăng cường DQN native Rust (mạng neural 8 → 12 → 3, ReLU, experience replay, target network và Q-learning). Đây là bộ lọc khuyến nghị cho **cơ hội mua mới**; không phải bot tự giao dịch.

#### Kích hoạt tự động

- Telegram bot kiểm tra sổ vị thế mỗi 5 phút khi `run_forever()` đang hoạt động.
- Giá hiện tại lấy từ public OKX ticker. PNL ròng ước tính tính cả phí mua và phí bán theo cấu hình `OKX_FEE_RATE`.
- Khi vị thế trong sổ tài sản có PNL ròng **<= -10%**, hệ thống tạo một sự kiện học cho định danh vị thế đó. Một vị thế chỉ kích hoạt một lần trong một đợt giảm; nếu phục hồi lên trên **-8%**, bộ đếm được đặt lại. Nếu dữ liệu chưa đủ hoặc kiểm định thất bại, có thể thử lại sau 6 giờ.
- Dữ liệu huấn luyện lấy nến Spot 1H công khai của BTC/ETH/SOL, tối đa 3.000 nến mỗi tài sản. Episode chỉ được chọn khi một vị thế mô phỏng 7 ngày giảm ít nhất 8%; vector đầu vào của DQN vẫn là đặc trưng thị trường 1H (cùng định nghĩa ở huấn luyện và suy luận). Sau đó sinh reward cho ba hành động: `BLOCK_NEW_ENTRY`, `ALLOW_SMALL_RESEARCH_ENTRY`, `WAIT_FOR_CONFIRMATION`.
- Tập dữ liệu chia theo thời gian: 80% trước dùng để huấn luyện, phần sau dùng kiểm định walk-forward; có khoảng embargo 6 giờ để tránh reward horizon ở tập huấn luyện chồng lấn với tập kiểm định.

#### Điều kiện tự động nâng phiên bản

Mô hình mới **chỉ** thay thế mô hình hiện tại nếu có tối thiểu 60 episode lịch sử và tối thiểu 10 episode kiểm định, reward trung bình trên holdout ít nhất +0,05%, phân vị reward P05 không thấp hơn -4%, và policy chọn hành động không-block trên ít nhất 5% mẫu kiểm định. Nếu trượt bất kỳ cổng nào, mô hình cũ được giữ nguyên. Đây là cổng nghiên cứu thử nghiệm, chưa chứng minh lợi nhuận thực tế.

Khi được promote, checkpoint đã làm sạch (chỉ chứa trọng số neural network, phiên bản và thống kê kiểm định) được lưu cục bộ ở `data/reinforcement_model.json`. Trạng thái sự kiện cục bộ lưu ở `data/reinforcement_learning_state.json`. Cả hai đã được `.gitignore` để không đưa số dư, giá vốn, số lượng hoặc lịch sử vị thế riêng tư vào Git. Repository không cần có sẵn `models/reinforcement/active.json`: file này chỉ được tạo/cập nhật sau khi một lần huấn luyện vượt toàn bộ cổng kiểm định và publisher GitHub hoạt động thành công.

#### Tự động xuất bản checkpoint lên GitHub

Để bot có quyền cập nhật duy nhất file mô hình trong repository riêng tư, cần cấu hình **một lần** GitHub Fine-grained Personal Access Token chỉ có quyền `Contents: Read and write` cho repository này. Không gửi token cho người khác và không đưa token vào Git.

Trên PowerShell trước khi chạy bot:

```powershell
$env:GITHUB_TOKEN = "github_pat_TOKEN_CUA_BAN"
$env:GITHUB_REPOSITORY = "conmeophat/Trading_dinh_luong"
$env:RL_GITHUB_MODEL_PATH = "models/reinforcement/active.json"
python -m quant_okx.telegram_bot
```

Có thể cấu hình các biến tương tự trong phần Environment Variables của máy chủ đang chạy bot. Khi DQN vượt kiểm định, publisher tự tạo/cập nhật `models/reinforcement/active.json` bằng một commit trên nhánh `main`. Nếu chưa cấu hình `GITHUB_TOKEN`, mô hình vẫn được cập nhật cục bộ nhưng báo `LOCAL_MODEL_ACTIVE_GITHUB_TOKEN_NOT_CONFIGURED`; không giả vờ đã đồng bộ GitHub.

Lệnh Telegram: `/learning` để kiểm tra ngay và xem lần học gần nhất. Bộ giám sát tự chạy mỗi 5 phút trong khi bot đang hoạt động.

#### Hàng rào an toàn không thể bị DQN ghi đè

- Nếu vị thế hiện tại đang lỗ ròng từ 10% trở lên, một cổng an toàn cứng trong lệnh `/recommend` luôn chặn mọi phân bổ mua/DCA mới cho chính tài sản đó, kể cả khi chưa có checkpoint DQN hoặc huấn luyện chưa đạt điều kiện promote.
- Nếu policy không cho phép `ALLOW_SMALL_RESEARCH_ENTRY`, tài khoản không được cấp ngân sách mua mới cho tài sản đó. Nếu cho phép, phân bổ nghiên cứu bị giới hạn tối đa 10% hạn mức triển khai và tối đa 10% USDT; không tự gửi lệnh.
- DQN hiện được áp dụng vào bước phân bổ nghiên cứu tài khoản của Telegram `/recommend`; chưa thay thế tín hiệu ở mọi lệnh `/report`, `/brain`, CLI hay backtest.
- DQN không tự đặt lệnh, không tự DCA, không tự bán, không can thiệp vị thế đang mở và không được sửa cổng SELL yêu cầu PNL ròng tối thiểu +1,5%.
- **Nguồn vị thế hiện tại vẫn là sổ thủ công `data/portfolio_state.json`**, không phải API tài khoản riêng tư OKX. Vì vậy bot chỉ tự phát hiện các lần mua sau khi số lượng/giá vốn đã được ghi hoặc đối soát trong sổ. Muốn phát hiện từng fill ngay sau khi mua mà không cập nhật sổ thủ công, cần bổ sung kết nối OKX API key chỉ đọc (không cấp quyền trade/withdraw).
- Nếu bot dừng, không có giám sát định kỳ. Máy chạy bot phải hoạt động liên tục; lịch kiểm tra chỉ chạy trong Telegram long polling.

Đây là DQN nhỏ tự huấn luyện trên historical OHLCV với reward mô phỏng, không phải hệ thống deep learning đa tầng quy mô lớn. Việc một checkpoint được promote không bảo đảm mô hình có lợi thế thống kê bền vững; cần tiếp tục kiểm tra paper-trading và theo dõi kết quả thực tế trước khi dùng cho quyết định vốn.
