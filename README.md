# Quant Trading System — OKX Spot

Hệ thống nghiên cứu định lượng cho OKX Spot với BTC-USDT, ETH-USDT và SOL-USDT.

## Quy tắc lợi nhuận mới

- **Mục tiêu lợi nhuận danh mục mỗi ngày: tối thiểu 1,5%**. Đây là chỉ tiêu đo lường, không phải mức lợi nhuận bảo đảm; hệ thống không mở lệnh cưỡng ép chỉ để cố đạt mục tiêu.
- **Mức lợi nhuận ròng tối thiểu để bán một vị thế: 1,5%** trên tổng giá vốn gồm giá mua và phí mua, sau khi trừ phí bán.
- **Không bán lỗ ở bất kỳ mức nào.** Nếu PnL ròng âm dù chỉ một lượng rất nhỏ, lệnh bán bị chặn. Nếu PnL dương nhưng chưa đạt 1,5%, vẫn giữ vị thế.
- Bộ mô phỏng dùng Decimal để kiểm tra PnL và giá bán tối thiểu mà không làm tròn trước khi ra quyết định.
- Take-profit được mô phỏng khi giá High của nến chạm giá bán tối thiểu đã tính phí. Tín hiệu SELL chỉ được thực hiện tại Open nến kế tiếp nếu qua profit guard.
- Không force-close vị thế cuối kỳ. Vị thế chưa đạt mục tiêu được giữ mở và báo cáo PnL chưa thực hiện (mark-to-market).

**Hệ quả quan trọng:** quy tắc không bán lỗ có thể giữ vốn trong BTC/ETH/SOL vô thời hạn; giá có thể tiếp tục giảm sâu, thanh khoản có thể suy yếu và giá trị tài sản có thể gần bằng 0. Không bán lỗ không đồng nghĩa không bị lỗ kinh tế. Nếu không có đường hồi phục, vốn bị khóa và không thể tái phân bổ.

**Mục tiêu 1,5% mỗi ngày không thể được bảo đảm bởi mô hình giao dịch.** Khi lãi kép hằng ngày, 1,5%/ngày tương đương khoảng 229 lần vốn sau 365 ngày (trước thuế và các chi phí khác); đây là mức cực kỳ tham vọng. Báo cáo chỉ đo số ngày đạt mục tiêu, không giả định ngày nào cũng đạt.

## Tính năng định lượng

- Dữ liệu nến OKX Spot đã đóng.
- EMA, RSI, ATR, momentum, realized volatility, drawdown, trend alignment, volume z-score.
- Bitcoin Halving Cycle và Halving Event Study.
- Backtest long-only Spot với phí, mức phân bổ vốn và profit-only exit guard.
- Daily performance benchmark, daily hit rate, max drawdown, blocked sell counts, unrealized PnL và open-position report.

## Cài đặt (Windows PowerShell)

\`\`\`powershell
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -e ".[dev]"
\`\`\`

## Chạy kiểm thử

\`\`\`powershell
python -m pytest
\`\`\`

## Chạy phân tích

\`\`\`powershell
python -m quant_okx.cli --bar 4H --limit 300 --initial-cash 1000
\`\`\`

Khung dữ liệu: \`1H\`, \`4H\`, \`1D\`.

## Cấu hình

- \`OKX_FEE_RATE\`: giả định phí mỗi chiều; thay bằng phí thực tế.
- \`INITIAL_CASH\`: vốn mô phỏng USDT.
- \`RISK_PER_TRADE\`: ngân sách sizing theo độ biến động; không còn là mức lỗ tối đa vì không có stop-loss.
- \`MAX_ALLOCATION\`: tỷ lệ vốn tối đa cho một vị thế.
- \`ATR_SIZING_MULTIPLE\`: hệ số ATR dùng để xác định khối lượng, không dùng để đóng vị thế lỗ.
- \`MIN_NET_PROFIT_PCT\`: mặc định 1.5; không cho phép thấp hơn 1.5%.
- \`DAILY_RETURN_TARGET_PCT\`: mặc định 1.5; mục tiêu đo lường theo ngày UTC, không phải bảo đảm.

Ví dụ PowerShell:

\`\`\`powershell
$env:MIN_NET_PROFIT_PCT = "1.5"
$env:DAILY_RETURN_TARGET_PCT = "1.5"
$env:OKX_FEE_RATE = "0.001"
python -m quant_okx.cli --bar 4H --limit 300
\`\`\`

## Halving Event Study

Chuẩn bị CSV BTC daily thực với các cột \`timestamp,open,high,low,close,volume\`, đủ phạm vi lịch sử cần nghiên cứu:

\`\`\`powershell
python -m quant_okx.cli --bar 4H --limit 300 --btc-daily-csv .\data\BTC-USDT-1D.csv
\`\`\`

## Giới hạn

- Đây là backtester nghiên cứu; chưa có chức năng gửi lệnh thật hoặc quản lý lệnh đang mở trên OKX.
- PnL mark-to-market là giá trị ước tính, không phải tiền đã chốt.
- Mô phỏng nến không đảm bảo lệnh limit được khớp thực tế; còn thiếu order-book queue, partial fills, market impact, latency và exchange filters.
- Không bán lỗ là một ràng buộc có thể làm tài khoản mắc kẹt trong tài sản giảm giá. Cần xem cả drawdown và thời gian giữ vị thế, không chỉ tỷ lệ lệnh thắng.
- Không dùng tiền thật chỉ vì backtest có kết quả tích cực; cần out-of-sample, walk-forward và OKX Demo Trading.

## Tài liệu

- [OKX API V5](https://www.okx.com/docs-v5/en/)
- [Bitcoin Halving](https://bitcoin.org/en/halving)
- [Mempool.space API](https://mempool.space/docs/api/rest)
