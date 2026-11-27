# Quant Trading System — OKX Spot

Hệ thống nghiên cứu giao dịch định lượng cho **OKX Spot** với ba cặp mặc định: BTC-USDT, ETH-USDT và SOL-USDT.

## Phạm vi

- Dữ liệu nến OKX Spot đã đóng.
- EMA, RSI, ATR và các yếu tố định lượng: momentum, realized volatility, drawdown, xu hướng EMA, volume z-score.
- Bitcoin Halving Cycle: ngày Halving, block height, tiến độ chu kỳ, giai đoạn trước/sau Halving.
- Halving Event Study: lợi nhuận trước 30 ngày và sau 30/90/180/365 ngày, cùng thống kê max upside và drawdown trong cửa sổ.
- Halving Phase Performance: thống kê lợi nhuận kỳ hạn 30 ngày theo giai đoạn chu kỳ.
- Backtesting từng tài sản, mô hình long-only Spot, phí giả định và giới hạn rủi ro.

**Lưu ý phương pháp:** Halving là sự kiện giảm phát hành BTC, không phải tín hiệu mua độc lập. Các chỉ số factor hiện dùng để mô tả bối cảnh và phục vụ nghiên cứu, không tự thay đổi tín hiệu BUY/SELL hoặc kích thước vị thế. Mẫu Halving lịch sử rất nhỏ; thống kê mô tả không chứng minh quan hệ nhân quả hay khả năng dự báo.

## Cài đặt (Windows PowerShell)

\`\`\`powershell
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -e ".[dev]"
\`\`\`

## Chạy phân tích hiện tại

\`\`\`powershell
python -m pytest
python -m quant_okx.cli --bar 4H --limit 300 --initial-cash 1000
\`\`\`

Chọn khung thời gian:
\`\`\`powershell
python -m quant_okx.cli --bar 1H --limit 300
python -m quant_okx.cli --bar 1D --limit 300
\`\`\`

## Halving Event Study dùng dữ liệu dài hạn

OKX recent candles chỉ trả dữ liệu gần đây; vì vậy không được dùng vài trăm nến mới nhất để tuyên bố đã kiểm định các sự kiện 2012/2016. Hãy chuẩn bị CSV BTC daily đủ bao phủ các mốc cần nghiên cứu, với header:

\`\`\`csv
timestamp,open,high,low,close,volume
2012-11-27T00:00:00Z,.......
2012-11-28T00:00:00Z,.......
\`\`\`

Sau đó chạy:

\`\`\`powershell
python -m quant_okx.cli --bar 4H --limit 300 --btc-daily-csv .\data\BTC-USDT-1D.csv
\`\`\`

CSV phải chứa dữ liệu thực; không nội suy hoặc tự tạo các mức giá còn thiếu. Báo cáo sẽ để \`null\` cho mốc/horizon không có dữ liệu đủ, không được xem đó là lợi nhuận 0%.

Kết quả bổ sung:
- \`btc_halving_event_study\`: thống kê trước và sau từng kỳ Halving đã hoàn tất.
- \`btc_halving_phase_performance\`: lợi nhuận 30 ngày theo giai đoạn chu kỳ, lấy mẫu cách nhau 30 ngày để giảm chồng lấn quan sát.
- \`quant_factors\`: momentum 20/60 bars, realized volatility, drawdown, trend alignment và volume z-score trên từng tài sản.

Các số liệu phụ thuộc chất lượng, nguồn gốc, múi giờ và phạm vi lịch sử của file CSV. Nên ghi nguồn dữ liệu cùng file để tái lập kết quả.

## Cấu hình

- \`OKX_BASE_URL\`: mặc định \`https://www.okx.com\`.
- \`OKX_INSTRUMENTS\`: mặc định \`BTC-USDT,ETH-USDT,SOL-USDT\`.
- \`OKX_BAR\`: \`1H\`, \`4H\`, \`1D\`.
- \`OKX_FEE_RATE\`: giả định phí mỗi chiều, mặc định 0.001; thay theo tier thực tế.
- \`INITIAL_CASH\`: vốn backtest USDT, mặc định 1000.
- \`RISK_PER_TRADE\`: mức rủi ro theo khoảng cách stop, mặc định 0.005.
- \`MAX_ALLOCATION\`: mức phân bổ tối đa một vị thế, mặc định 0.25.
- \`HALVING_BLOCK_HEIGHT_URL\`: endpoint chiều cao block hiện tại, mặc định mempool.space.

## Giới hạn an toàn

- Không cần API key để đọc dữ liệu công khai.
- Không có chức năng đặt/hủy lệnh thật, không Futures, không margin và không đòn bẩy.
- Backtest chưa mô phỏng đầy đủ order book, partial fills, market impact, latency và exchange lot-size filters.
- Trước khi sử dụng vốn thật phải thực hiện out-of-sample, walk-forward, kiểm tra phí/trượt giá và OKX Demo Trading.

## Tài liệu

- [OKX API V5](https://www.okx.com/docs-v5/en/)
- [Bitcoin Halving](https://bitcoin.org/en/halving)
- [Mempool.space API](https://mempool.space/docs/api/rest)
