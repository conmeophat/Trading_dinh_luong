# Continuous Quant Engine — dự báo tự động 24/7

## Mục tiêu

**quant-okx-engine** là tiến trình nền riêng. Nó không cần người dùng gửi lệnh Telegram hoặc bấm nút. Khi được triển khai trên máy chủ luôn hoạt động, nó liên tục kiểm tra dữ liệu OKX, phát hiện nến mới đã đóng và tự chạy probability forecast cho BTC/ETH/SOL trên các khung 1H, 4H, 1D.

Các khung xác nhận 30S/5M/15M tiếp tục do mô-đun multi-timeframe hiện có xử lý khi tạo forecast.

## Chu trình vận hành

1. Mỗi 30 giây, worker kiểm tra nến OKX đã đóng gần nhất cho từng cặp và timeframe.
2. Nếu chưa xuất hiện nến mới, worker chỉ cập nhật heartbeat rồi chờ; không lặp lại hàng nghìn mô phỏng trên cùng một nến.
3. Khi phát hiện nến mới, worker tải lịch sử đã đóng, xác thực OHLCV và chạy probability engine.
4. Worker tóm tắt hướng kịch bản, xác suất tăng thô, lợi suất mô phỏng sau phí, Expected Shortfall, drawdown P95, regime và risk gate.
5. Kết quả được ghi vào data/continuous_engine_state.json (trạng thái mới nhất) và data/continuous_engine_history.jsonl (lịch sử). Mỗi dự báo cũng lưu phiên bản thuật toán, xác suất và các quantile giá để chấm điểm sau hạn.
6. Mỗi 15 phút (mặc định), worker tự gọi bộ chấm dự báo đã đáo hạn; không cần chạy /forecast-score. Kết quả Brier, calibration, MAE/RMSE giá trung vị và độ phủ dải P05–P95 được ghi trong state snapshot.
7. Feed freshness được kiểm tra kể cả khi cursor không đổi. Nếu nến mới nhất quá cũ, worker đánh dấu STALE_DATA_RETRY_SCHEDULED, không tiếp tục báo chờ nến mới.
8. Lỗi API/dữ liệu/model được ghi lại; cursor không tiến lên khi forecast thất bại. Worker thử lại với exponential backoff tối đa 5 phút.
9. Mỗi 5 phút (mặc định), worker kiểm tra sổ danh mục đã đối soát và chạy DQN position supervision độc lập với Telegram. Vị thế có PnL ròng <= -10% có thể kích hoạt huấn luyện/kiểm định challenger; khi hồi phục trên -8%, trigger được đặt lại. Không có sổ danh mục hoặc chưa nhập đúng giá vốn/số lượng thì không thể phát hiện vị thế thực.
10. Khi worker khởi động lại, cursor đã lưu ngăn forecast lại các nến cũ. Process lock ngăn hai worker cùng ghi một state.

## Chạy thử

~~~powershell
quant-okx-engine --once
~~~

Hoặc:

~~~powershell
python -m quant_okx.continuous_engine --once
~~~

Để chạy liên tục trên máy phát triển:

~~~powershell
quant-okx-engine
~~~

Dừng bằng Ctrl+C. Trên Windows, cần chạy trong tiến trình PowerShell riêng và máy phải bật; cách này không đáp ứng mục tiêu 24/7 khi tắt máy.

## Biến môi trường

| Biến | Mặc định | Ý nghĩa |
|---|---:|---|
| CONTINUOUS_ENGINE_POLL_SECONDS | 30 | Khoảng cách kiểm tra nến mới |
| CONTINUOUS_ENGINE_BARS | 1H,4H,1D | Các khung dự báo |
| CONTINUOUS_ENGINE_INSTRUMENTS | BTC-USDT,ETH-USDT,SOL-USDT | Tài sản |
| CONTINUOUS_ENGINE_SIMULATIONS | 6000 | Số đường mô phỏng cho mỗi horizon |
| CONTINUOUS_ENGINE_HISTORY_LIMIT | 3000 | Số nến lịch sử tối đa mỗi forecast |
| CONTINUOUS_ENGINE_STATE_PATH | data/continuous_engine_state.json | Cursor/heartbeat/latest forecast |
| CONTINUOUS_ENGINE_HISTORY_PATH | data/continuous_engine_history.jsonl | Lịch sử forecast |
| CONTINUOUS_ENGINE_SCORE_INTERVAL_SECONDS | 900 | Khoảng cách tối thiểu giữa các lần chấm forecast đáo hạn |
| CONTINUOUS_ENGINE_DQN_MONITOR_INTERVAL_SECONDS | 300 | Khoảng cách tối thiểu giữa các lần kiểm tra vị thế/kích hoạt DQN |
| CONTINUOUS_ENGINE_TELEGRAM_NOTIFY | true | Tự gửi nhận định nếu có token và ID được phép |
| TELEGRAM_BOT_TOKEN | — | Token Telegram khi bật notification |
| TELEGRAM_ALLOWED_USER_IDS | — | Danh sách chat/user ID được gửi báo cáo |

Telegram notification tự bật khi có token và danh sách ID được phép; có thể tắt bằng CONTINUOUS_ENGINE_TELEGRAM_NOTIFY=false. Nếu thiếu token/ID, forecast vẫn chạy và chỉ lưu state/history. Mỗi forecast mới được gửi cho các ID đã cho phép.

## Triển khai thật trên máy chủ

Trên Railway hoặc máy chủ tương đương, tạo **một service worker riêng** trỏ cùng repository và cấu hình start command:

~~~text
quant-okx-engine
~~~

Thiết lập:
- Always-on / không bật sleep cho worker.
- Restart policy Always.
- Persistent volume được mount tại thư mục data của ứng dụng, để giữ cursor và lịch sử qua lần redeploy/restart.
- CONTINUOUS_ENGINE_POLL_SECONDS=30.
- CONTINUOUS_ENGINE_SCORE_INTERVAL_SECONDS=900 để chấm forecast đáo hạn tự động.
- CONTINUOUS_ENGINE_DQN_MONITOR_INTERVAL_SECONDS=300 để giám sát DQN độc lập với Telegram.
- Gắn persistent volume tại thư mục data và cấu hình PORTFOLIO_STORE_PATH trỏ vào ledger đã đối soát. Nếu volume/ledger không tồn tại hoặc chưa được cập nhật đúng số dư, vị thế thật không được nhận diện.
- Thêm TELEGRAM_BOT_TOKEN và TELEGRAM_ALLOWED_USER_IDS để nhận thông báo; biến CONTINUOUS_ENGINE_TELEGRAM_NOTIFY=true là mặc định.
- Giữ Telegram polling bot ở service riêng nếu đang sử dụng; không thay start command của bot bằng engine.

Nếu host không có persistent volume, state có thể mất khi redeploy; worker sẽ bootstrap lại và có thể chạy forecast trùng. Nếu host ngừng hoạt động, hết quota hoặc mất kết nối OKX thì không hệ thống nào bảo đảm chạy liên tục tuyệt đối. Restart policy, heartbeat, logs và persistent volume giúp tự phục hồi nhưng không thay thế giám sát hạ tầng.

## Cách đọc nhận định tự động

- NGHIÊNG TĂNG: xác suất mô phỏng P(up) của horizon 1D từ 55% trở lên.
- NGHIÊNG GIẢM: P(up) từ 45% trở xuống.
- TRUNG TÍNH: ở giữa hai mức trên.
- Nếu risk gate bị chặn, regime là high_volatility hoặc bear_trend, kết quả tổng quát bị hạ thành RỦI RO CAO / CHƯA ĐỦ ĐIỀU KIỆN.

Các mức 45%/55% chỉ là ngưỡng phân loại mô tả, chưa được hiệu chuẩn hoặc chứng minh sinh lời. Đây không phải xác suất thực tế được bảo đảm, cũng không phải lệnh BUY/SELL. Không được sử dụng riêng nhận định này để tăng vốn, tự động DCA hoặc giao dịch.

## Giới hạn

- Đây là continuous scheduler cho probability engine hiện có, không phải foundation model mới được huấn luyện.
- Forecast được chạy khi có nến mới, không phải chạy vô hạn cùng một dữ liệu. Điều này giúp tránh tạo dự báo trùng và giới hạn chi phí.
- Dữ liệu OHLCV vẫn có thể trễ, thiếu hoặc sai; stale feed được phát hiện ngay cả khi cursor chưa đổi.
- Bộ chấm tự động đánh giá dự báo đã đáo hạn, nhưng kết quả mẫu nhỏ vẫn chỉ mang tính sơ bộ; không tự hiệu chuẩn hoặc thay đổi trọng số mô hình.
- Dự báo chưa hiệu chuẩn ngoài mẫu (NOT_CALIBRATED). Mọi đầu ra vẫn là research-only.
- Bộ chấm giá dùng close của nến hoàn tất đầu tiên có close-time bằng hoặc sau horizon mục tiêu; điều này cần được hiểu là đánh giá trên dữ liệu OHLCV theo timeframe, không phải tick-price chính xác tại từng mili giây.
- Worker sử dụng sổ danh mục cục bộ đã được người dùng nhập/đối soát cho DQN monitor; nó không xác minh số dư/giá vốn/fill qua OKX private API.
- Worker không sử dụng OKX private API, không có API key giao dịch, không đặt/sửa/hủy lệnh.
