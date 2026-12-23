# Cổng kiểm định trước khi giao dịch tiền thật

**Trạng thái của nhánh `main`: RESEARCH ONLY — LIVE TRADING NOT APPROVED.**

Tài liệu này mô tả các điều kiện phải đạt trước khi bật bất kỳ kết nối đặt lệnh thật nào. CI xanh chỉ chứng minh các bài kiểm thử phần mềm đã chạy qua; không chứng minh độ chính xác dự báo, lợi nhuận hay độ an toàn tài chính.

## Quy tắc không thể thương lượng

1. Không có mô hình nào bảo đảm thắng 100%, lợi nhuận dương mọi tháng hoặc không có drawdown.
2. Xác suất Monte Carlo vẫn là tần suất mô phỏng thô cho đến khi được hiệu chuẩn bằng dự báo lưu trước và kết quả ngoài mẫu.
3. Điểm Composite/Confidence của bộ quy tắc không phải xác suất chiến thắng.
4. Mục tiêu take-profit không được chặn tín hiệu thoát rủi ro. SELL do quản trị rủi ro có thể hiện thực hóa khoản lỗ.
5. Không sử dụng API key có quyền rút tiền. Không bật live execution chỉ bằng một biến môi trường khi chưa có risk controls, reconciliation và kiểm thử độc lập.

## Những phần đã có

| Hạng mục | Hiện trạng |
|---|---|
| OKX public OHLCV | Có REST public data; lọc nến đóng |
| Rust Quant Core | Có chỉ báo và tín hiệu đa yếu tố |
| Backtest | Có phí giả định, sizing và ATR stop theo OHLC |
| Forecast Tracking | Lưu xác suất và chấm Brier/MAE/RMSE sau horizon |
| DQN | Có pipeline huấn luyện/đánh giá research; chưa có checkpoint champion trong repo hiện tại |
| Continuous worker | Có polling, stale-feed handling, scoring và DQN ledger monitor |
| OKX private account sync | Chưa có |
| Order lifecycle | Chưa có gửi/sửa/hủy, reconcile fills, partial fills hoặc reconnect an toàn |
| Live protective orders | Chưa có |
| Shadow/Demo evidence | Chưa được cung cấp trong repository |

## Các cổng bắt buộc để được xem xét bật live

### 1. Dữ liệu và đồng bộ tài khoản
- Đồng bộ số dư, vị thế, giá vốn, phí thực thu và trạng thái lệnh từ private API chỉ đọc trước.
- Đối soát local ledger với sàn; nếu chênh lệch hoặc dữ liệu stale thì khóa lệnh mới.
- Kiểm tra timestamp, duplicate candles, missing bars, outliers, instrument status, tick size, lot size và min notional.
- Có cache/staleness policy và circuit breaker khi REST/WebSocket lỗi.

### 2. Execution simulator
- Mô phỏng bid/ask spread, order-book depth, market impact, queue position, partial fills, maker/taker fee và slippage.
- Lệnh market phải mô phỏng độ trượt; lệnh limit không được coi là khớp chỉ vì candle High/Low chạm giá.
- Mô phỏng latency, reject, timeout, duplicate request, reconnect và trạng thái không xác định.
- Mọi backtest phải mark-to-market và bao gồm cả phí thực tế.

### 3. Kiểm định thống kê
- Dùng chronological walk-forward; không shuffle time series.
- Tách hoàn toàn train / validation / final test, có embargo dài ít nhất bằng horizon và thời gian nắm giữ lớn nhất.
- Không tối ưu tham số trên final test.
- Báo cáo theo từng tài sản, khung thời gian và regime: số giao dịch, expectancy sau phí, Profit Factor, Sharpe/Sortino, max drawdown, tail loss, turnover và thời gian giữ vị thế.
- So sánh với baseline đơn giản (buy-and-hold, cash, EMA/trend baseline). Nếu không thắng baseline sau phí và rủi ro, không triển khai.
- Báo cáo độ tin cậy bằng khoảng tin cậy và phân tích độ nhạy; không chỉ báo một con số trung bình.

### 4. Forecast calibration
- Lưu forecast trước khi outcome xảy ra; không sửa forecast cũ.
- Báo Brier score, Brier skill so với climatology, calibration bins, ECE và interval coverage trên mẫu ngoài mẫu.
- Chỉ công bố xác suất đã hiệu chuẩn khi có đủ quan sát độc lập; nêu rõ sample size và khoảng tin cậy.
- Kiểm tra calibration drift theo thời gian và từng regime; tự hạ trạng thái về NOT_CALIBRATED khi drift hoặc sample quá nhỏ.

### 5. Risk engine và kill switch
- Risk budget phải dựa trên equity đã đối soát, không dựa vào số dư thủ công chưa xác minh.
- Giới hạn rủi ro mỗi lệnh, gross exposure, concentration theo tài sản và tổng drawdown.
- Có daily loss limit, portfolio drawdown kill switch, cooldown sau chuỗi thua và nút dừng khẩn cấp.
- Stop phải được đặt/giám sát trên sàn hoặc có cơ chế phục hồi khi tiến trình chết; không dựa vào worker chạy liên tục trên một máy cá nhân.
- SELL/risk exit không được phụ thuộc việc vị thế đang lãi.
- Không DCA trung bình giá xuống nếu vi phạm exposure cap hoặc risk budget.

### 6. OKX Demo/Shadow
- Chạy liên tục tối thiểu 60 ngày và thu ít nhất 200 quyết định/giả lập fill có thể đối soát; nếu chiến lược có tần suất thấp thì kéo dài hơn.
- So sánh intended price với actual demo fill; ghi spread, slippage, fees, rejects, missed fills, partial fills và latency.
- Không có sai lệch ledger chưa giải thích, order duplication hoặc lỗi stop/kill switch.
- Chạy chaos tests: mất mạng, process restart, stale feed, rate limit, API timeout và restart giữa vòng đời lệnh.
- Sau Demo mới xem xét một pilot vốn nhỏ với giới hạn rủi ro riêng; không tự động chuyển từ Demo sang live.

## Tiêu chuẩn báo cáo hiệu quả

Mỗi báo cáo cần công bố:
- Thời gian, tài sản, timeframe, phiên bản commit và cấu hình.
- Số nến, số quyết định, số giao dịch, tỷ lệ khớp và tỷ lệ bỏ lỡ.
- Gross PnL, fees, slippage, net PnL, expectancy và Profit Factor.
- Maximum drawdown, daily loss, worst trade, CVaR/Expected Shortfall.
- Sharpe/Sortino với giả định annualization và benchmark rõ ràng.
- Forecast Brier/skill/calibration và sample size.
- Các giai đoạn thị trường mà chiến lược thất bại.

## Trạng thái phát hành

Cho đến khi toàn bộ cổng trên có bằng chứng tái lập được, ứng dụng chỉ được xem là công cụ research/decision-support. Không gắn nhãn 10/10, không tuyên bố win rate 100%, và không đặt lệnh bằng tài khoản thật.


## Module mới trên main

- quant_okx.risk_engine.evaluate_risk_gate: pure function nhận equity/cash/market value đã đối soát, freshness, daily PnL và drawdown; khóa entry mới khi vi phạm ngưỡng, nhưng không khóa risk exit.
- quant_okx.execution_simulator.simulate_market_order: đi bộ bids/asks theo Level-2 snapshot, ước lượng VWAP, spread, slippage, impact, fee, lot rounding và thiếu thanh khoản. Snapshot stale hoặc depth thiếu sẽ không được coi là full fill.
- Hai module này không gửi lệnh và không thay thế OKX private API, order lifecycle, stop trên sàn hoặc Demo/Shadow.
