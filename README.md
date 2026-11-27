# Quant Trading System — OKX Spot

Hệ thống nghiên cứu giao dịch định lượng cho **OKX Spot** với ba cặp mặc định:

- BTC-USDT
- ETH-USDT
- SOL-USDT

## Phạm vi bản nền tảng

- Đọc dữ liệu nến Spot công khai từ OKX API V5.
- Chỉ giữ nến đã đóng để tránh tạo tín hiệu từ nến chưa hoàn tất.
- Tính EMA, RSI và ATR.
- Theo dõi chu kỳ Bitcoin Halving: giai đoạn chu kỳ, số ngày từ Halving gần nhất, tiến độ ước tính, block còn lại và ETA Halving tiếp theo.
- Phân biệt Halving trực tiếp của BTC với biến bối cảnh vĩ mô BTC đối với ETH/SOL.
- Tạo tín hiệu nghiên cứu BUY / SELL / HOLD theo chiến lược xu hướng + pullback.
- Backtest từng cặp, có tính phí giao dịch và giới hạn rủi ro/khối lượng.

**Halving không phải tín hiệu mua độc lập.** Lớp Halving hiện được đưa vào báo cáo/ngữ cảnh nghiên cứu, không tự động thay đổi BUY/SELL hoặc tăng giảm vốn. Cần kiểm định ngoài mẫu và walk-forward để đánh giá xem biến chu kỳ có cải thiện chiến lược hay không. Ngày Halving tiếp theo là ước tính theo chiều cao block, không phải lịch cố định.

**Không phải hệ thống cam kết lợi nhuận.** Kết quả backtest không bảo đảm hiệu quả tương lai. Trước khi dùng tiền thật cần kiểm tra dữ liệu, phí thực tế, trượt giá, out-of-sample, walk-forward và OKX Demo Trading.

## Cấu trúc

\`\`\`
src/quant_okx/
  config.py        # Tài sản và tham số
  okx_client.py    # OKX public market data
  indicators.py    # EMA, RSI, ATR
  halving_cycle.py # Lịch Halving BTC và cycle features
  strategy.py      # Quy tắc tín hiệu
  backtest.py      # Backtest long-only Spot
  cli.py           # Chạy từ terminal
tests/
\`\`\`

## Cài đặt (Windows PowerShell)

\`\`\`powershell
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -e ".[dev]"
\`\`\`

Nếu PowerShell chặn kích hoạt môi trường, có thể gọi trực tiếp:
\`\`\`powershell
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
\`\`\`

## Chạy kiểm thử

\`\`\`powershell
python -m pytest
\`\`\`

## Chạy phân tích và backtest

\`\`\`powershell
python -m quant_okx.cli --bar 4H --limit 300 --initial-cash 1000
\`\`\`

Có thể đổi khung nến:
\`\`\`powershell
python -m quant_okx.cli --bar 1H --limit 300
python -m quant_okx.cli --bar 1D --limit 300
\`\`\`

Chỉ định tài sản:
\`\`\`powershell
python -m quant_okx.cli --instruments BTC-USDT,ETH-USDT,SOL-USDT
\`\`\`

## Halving model

- Các mốc đã hoàn tất: 28-11-2012 (block 210,000), 09-07-2016 (420,000), 11-05-2020 (630,000), 20-04-2024 (840,000).
- Mốc kế tiếp: block 1,050,000; lịch ước tính thay đổi theo tốc độ tạo block.
- Hệ thống thử đọc chiều cao block hiện tại từ mempool.space. Nếu endpoint không khả dụng, hệ thống dùng ước tính 10 phút/block và đánh dấu nguồn dữ liệu là \`time_estimate\`.
- Dữ liệu lịch sử trong backtest dùng ước tính block từ thời gian; không phải lịch sử block height tái dựng từ node Bitcoin.
- Với ETH-USDT và SOL-USDT, đây chỉ là biến đại diện chu kỳ BTC, không phải Halving của ETH hoặc SOL.
- Không sử dụng Halving một mình để quyết định mua/bán. Chỉ bật tác động đến vị thế sau khi kiểm định thống kê, out-of-sample và walk-forward.

## Cấu hình phí và quản trị rủi ro

Các tham số có thể truyền qua biến môi trường:

- \`OKX_BASE_URL\`: mặc định \`https://www.okx.com\`.
- \`OKX_INSTRUMENTS\`: mặc định \`BTC-USDT,ETH-USDT,SOL-USDT\`.
- \`OKX_BAR\`: mặc định \`4H\`.
- \`OKX_FEE_RATE\`: giả định phí mỗi chiều; mặc định 0.001 (0.10%). Hãy thay bằng mức phí thực tế của tài khoản.
- \`INITIAL_CASH\`: vốn backtest tính bằng USDT; mặc định 1000.
- \`RISK_PER_TRADE\`: phần vốn tối đa chịu rủi ro theo khoảng cách stop; mặc định 0.005 (0.5%).
- \`MAX_ALLOCATION\`: tỷ lệ vốn tối đa phân bổ cho một vị thế; mặc định 0.25 (25%).
- \`HALVING_BLOCK_HEIGHT_URL\`: tùy chọn URL cung cấp block height dạng văn bản; mặc định mempool.space.

Ví dụ PowerShell:
\`\`\`powershell
$env:OKX_FEE_RATE = "0.001"
$env:INITIAL_CASH = "1000"
$env:RISK_PER_TRADE = "0.005"
python -m quant_okx.cli
\`\`\`

Phí mặc định chỉ là giả định phục vụ mô phỏng, không phải biểu phí xác nhận của OKX.

## Bảo mật và giới hạn an toàn

- Phiên bản nền tảng này **không cần API Key/Secret/Passphrase**.
- Không có chức năng đặt lệnh, hủy lệnh hoặc rút tài sản.
- Không dùng Futures, margin hay đòn bẩy.
- Không đưa API Secret vào mã nguồn hoặc commit lên GitHub.
- Chỉ cân nhắc tích hợp Demo Trading sau khi có kiểm thử và kiểm soát rủi ro riêng.

## Tài liệu API

- [OKX API V5](https://www.okx.com/docs-v5/en/)
- Endpoint nến: \`GET /api/v5/market/candles\`
- [Bitcoin halving schedule](https://bitcoin.org/en/halving)
- [Mempool.space block-height API](https://mempool.space/docs/api/rest)

Lưu ý: tên miền API thực tế có thể phụ thuộc khu vực tài khoản OKX. Có thể thay \`OKX_BASE_URL\` theo tài liệu/khu vực tài khoản được hỗ trợ.
