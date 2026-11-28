# Nghiên cứu tiếp thu từ KiT cho Quant Trading System

Ngày rà soát: 2026-11-28

Nguồn tham khảo:
- Repository: https://github.com/Luciferbobo/KiT
- Evaluation note: https://github.com/Luciferbobo/KiT/blob/main/docs/EVALUATION.md
- Backtest: https://github.com/Luciferbobo/KiT/blob/main/eval/backtest.py
- Metrics: https://github.com/Luciferbobo/KiT/blob/main/eval/cal_metrics.py
- Feature representation: https://github.com/Luciferbobo/KiT/blob/main/kit_v1/data/features.py
- Robust normalization: https://github.com/Luciferbobo/KiT/blob/main/kit_v1/data/normalize.py
- Window preparation: https://github.com/Luciferbobo/KiT/blob/main/kit_v1/infer/window.py
- Rectified-flow sampler: https://github.com/Luciferbobo/KiT/blob/main/kit_v1/infer/sampler.py
- OHLC path reconstruction and path metrics: https://github.com/Luciferbobo/KiT/blob/main/kit_v1/infer/postprocess.py
- DiT backbone: https://github.com/Luciferbobo/KiT/blob/main/kit_v1/model/dit.py
- DiT block: https://github.com/Luciferbobo/KiT/blob/main/kit_v1/model/block.py
- Attention: https://github.com/Luciferbobo/KiT/blob/main/kit_v1/model/attention.py
- Embeddings / AdaLN: https://github.com/Luciferbobo/KiT/blob/main/kit_v1/model/embeddings.py and https://github.com/Luciferbobo/KiT/blob/main/kit_v1/model/adaln.py

## 1. KiT làm gì?

KiT mô tả một foundation model cho dự báo chuỗi nến OHLCV bằng Diffusion Transformer và Rectified Flow. Thay vì chỉ trả một giá tương lai duy nhất, mô hình lấy mẫu nhiều đường đi tương lai (K paths). Dữ liệu nến được biểu diễn bằng năm kênh log-ratio:

- gap: log(open hiện tại / close nến trước)
- body: log(close / open)
- upper wick: log(high / max(open, close))
- lower wick: log(min(open, close) / low)
- volume: log(volume tương đối với EMA volume)

KiT có mô-đun tái tạo các đặc trưng này thành OHLCV, tạo nhiều mẫu và tóm tắt chúng bằng các dải phân vị. Đây là cách nhìn phân phối thay vì xem dự báo trung bình như một kịch bản chắc chắn.

## 2. Những nguyên tắc đáng học

### A. Phân tách ba câu hỏi

Một mô hình dự báo phải trả lời riêng:

1. **Hướng:** lợi suất kỳ vọng nghiêng tăng hay giảm?
2. **Độ lớn:** thị trường có thể dịch chuyển mạnh đến đâu, bất kể tăng hay giảm?
3. **Độ bất định/rủi ro:** các kịch bản phân tán rộng đến mức nào và phần đuôi xấu ra sao?

KiT lưu ý không lấy trị tuyệt đối của đường đi trung bình để đo độ lớn, vì đường đi tăng/giảm có thể triệt tiêu nhau. Thay vào đó, tính trị tuyệt đối trên từng path rồi mới lấy trung bình; đồng thời đo độ phân tán giữa các path. Kiến thức này được áp dụng độc lập trong Rust probability engine qua hai trường mới:
- `expected_absolute_log_return_pct`
- `terminal_log_return_dispersion_pct`

Chúng được báo cáo cạnh `expected_return_pct`, quantile và ES 5%.

**Cách hiểu:** expected return chủ yếu mô tả hướng/kỳ vọng; expected absolute log-return mô tả mức dịch chuyển trung bình; dispersion mô tả độ bất đồng giữa các kịch bản. Không trường nào tự nó chứng minh xác suất thắng.

### B. Dùng quantile và tail risk, không chỉ dùng mean

Nên xem cùng nhau P05/P10/P50/P90/P95, Expected Shortfall và worst simulated outcome. Trung vị bền vững hơn khi đuôi phân phối lệch; ES cho biết trung bình kết quả ở phần đuôi xấu. Một kịch bản có lợi suất kỳ vọng dương nhưng ES âm sâu vẫn cần được coi là rủi ro cao.

Quantile/ES hiện đã có trong probability engine của dự án. Hai số đo mới không thay thế chúng.

### C. Đánh giá hướng và độ lớn bằng thước đo khác nhau

KiT dùng IC/RankIC cho tín hiệu xếp hạng và thống kê magnitude/volatility riêng. Với hệ thống hiện chỉ theo dõi ba tài sản BTC, ETH, SOL, cross-section có ba điểm tại mỗi thời điểm là quá nhỏ để coi RankIC đa tài sản là bằng chứng mạnh. Vì vậy ưu tiên:
- Brier score và calibration theo từng asset/horizon;
- walk-forward theo thời gian, tách riêng các regime;
- block bootstrap hoặc khoảng tin cậy theo block để giảm giả định độc lập giả tạo;
- baseline đơn giản như trailing realized volatility và buy/hold sau phí.

### D. Chuẩn hóa dữ liệu chỉ bằng tập train

KiT dùng robust scale dựa trên MAD và tanh soft-clipping; thống kê fit chỉ đến mốc kết thúc tập train. Bài học có thể áp dụng cho những mô hình học mới: không fit normalizer trên toàn bộ lịch sử rồi mới chia train/test, vì như vậy dữ liệu tương lai lọt vào bước tiền xử lý. Feature hiện tại của DQN vẫn giữ nguyên trong thay đổi này; nếu bổ sung normalizer phải tăng schema version và kiểm định lại checkpoint.

### E. Backtest phải mô phỏng khả năng giao dịch và chi phí

KiT có commission, transfer fee, stamp duty, slippage và kiểm tra giới hạn giao dịch theo thị trường cổ phiếu Trung Quốc. Quy tắc A-share không áp dụng cho crypto. Dự án OKX cần tiếp tục mô phỏng riêng fee tier, spread, slippage, lot/tick size, liquidity, latency và nến khớp tiếp theo; không được lấy lợi nhuận gross thay cho net PnL.

## 3. Điều đã tích hợp trong nhánh này

Đã thêm vào Monte Carlo summary hai thống kê terminal-distribution:
- `expected_absolute_log_return_pct`: trung bình |log-return cuối kỳ| trên các kịch bản.
- `terminal_log_return_dispersion_pct`: độ lệch chuẩn mẫu của log-return cuối kỳ qua các kịch bản.

Telegram/CLI forecast in thêm hai trường này. Có test Rust cho trường hợp hai path đối nghịch để chứng minh hướng có thể triệt tiêu trong mean nhưng magnitude và dispersion vẫn dương; Python integration test kiểm tra schema có trường mới.

**Giới hạn của hai trường terminal:** chúng chỉ tóm tắt phân phối lợi suất cuối kỳ, không thay thế thống kê của toàn bộ đường đi. Probability engine v3 bổ sung OHLC paths mô phỏng ở mục 6 bên dưới; đây là mô phỏng dựa trên candle-shape lịch sử, chưa phải forecast path từ một foundation model đã huấn luyện. Cả hai nhóm chỉ số vẫn là nghiên cứu, chưa được dùng để tăng/giảm phân bổ hoặc sửa risk gate.

## 4. Vì sao chưa nhúng trực tiếp mô hình KiT?

Theo README của KiT tại thời điểm rà soát:
- mô hình công bố có quy mô KiT-L khoảng 284M tham số;
- inference yêu cầu PyTorch và GPU CUDA, khuyến nghị VRAM từ 6GB;
- training code và data preparation scripts vẫn được đánh dấu chưa hoàn tất;
- checkpoint được phát hành ngoài repo qua Hugging Face; bản được mô tả train đến 2026-04-10.

Điều này không phù hợp để tự động đưa vào native Rust engine hiện nay hoặc triển khai CPU/Cloudflare nhẹ. Cần kiểm tra checkpoint, dữ liệu, GPU, latency, license và out-of-sample performance độc lập trước khi tích hợp.

Repository KiT ghi license AGPL-3.0. Nhánh này **không sao chép mã nguồn, trọng số hay checkpoint của KiT**; chỉ triển khai độc lập các định nghĩa thống kê được mô tả trong tài liệu nghiên cứu. Mọi kế hoạch dùng trực tiếp code/checkpoint KiT trong dịch vụ phân phối cần rà soát điều kiện license và quyền sử dụng checkpoint trước.

## 5. Lộ trình nghiên cứu tiếp theo

1. Thu thập chuỗi dự báo và kết quả đã hết hạn cho BTC/ETH/SOL; hiệu chuẩn từng asset × horizon, không gộp mọi cặp.
2. So sánh ensemble hiện tại với baseline trailing volatility, bootstrap-only và Student-t-only trên các cửa sổ walk-forward.
3. Benchmark path-wise OHLC simulator v3 với dữ liệu ngoài mẫu và baseline; kiểm tra sai số first-touch, max drawdown, adverse excursion và độ bền theo regime.
4. Chỉ thêm risk budget dựa trên quantile/ES khi đạt số mẫu tối thiểu và kiểm định ngoài mẫu; giữ nguyên hard risk gates nếu dữ liệu không đủ.
5. Chỉ thử nghiệm KiT checkpoint trong một adapter tùy chọn, cô lập, không phải dependency mặc định. Bắt đầu bằng inference/paper-trading trên cùng dữ liệu OKX và cùng chi phí, sau đó mới so sánh với champion.

Không có thay đổi nào trong nhánh này bật giao dịch thật hoặc khẳng định lợi nhuận. Mọi mô hình mới phải vượt baseline và kiểm định ngoài mẫu trước khi được phép tác động tới khuyến nghị.


## 6. Nâng cấp path-wise trong probability engine

Đã đọc trực tiếp `kit_v1/data/features.py`, `kit_v1/data/normalize.py`, `kit_v1/infer/sampler.py`, `kit_v1/infer/postprocess.py`, `kit_v1/model/dit.py`, `kit_v1/model/block.py` và phần cấu hình KiT.

Nhánh nghiên cứu bổ sung một mô phỏng độc lập theo nguyên tắc biểu diễn nến 5 chiều:
- Python tạo gap/body/upper wick/lower wick/relative volume từ OHLCV đã đóng. Relative-volume EMA tại mỗi nến chỉ dùng volume quá khứ.
- Rust block-bootstrap lấy mẫu vector nến 5 chiều theo block, giữ mối quan hệ giữa gap, body, râu nến và volume tương đối.
- Hai nhánh Student-t/Gaussian sinh close-to-close return theo phân phối riêng, sau đó gắn cấu trúc gap/wick/volume shape từ nến lịch sử.
- Tái dựng OHLC theo công thức log-ratio cho từng bước; tính path statistics từ toàn bộ chuỗi, không suy diễn drawdown từ lợi suất cuối kỳ.

Các chỉ số path-wise bao gồm realized volatility theo mỗi nến, max drawdown, expected shortfall 5% của drawdown, MAE/MFE, và tỷ lệ volume/EMA mô phỏng.

Bộ first-touch nghiên cứu so sánh:
- ngưỡng mục tiêu lợi nhuận ròng +1,5% sau phí hai chiều;
- ngưỡng bất lợi -5% gross so với giá đầu vào.
Tần suất chạm hai ngưỡng được phân loại theo đường OHLC từng nến. Khi cả high và low trong cùng một nến chạm hai phía, engine ghi nhận tình trạng mơ hồ; không suy diễn thứ tự trong nến.

Nếu high và low mô phỏng của cùng một nến cùng chạm hai ngưỡng, kết quả được đưa vào nhóm `ambiguous`, không tự phỏng đoán thứ tự. Ngưỡng -5% chỉ là mốc bất lợi để phân loại kịch bản nghiên cứu, **không phải lệnh stop-loss** và không thay đổi chính sách không bán lỗ/cổng SELL của engine. Đây chỉ là first-touch theo OHLC nến mô phỏng; không phải xác suất khớp lệnh hoặc đường đi tick thực tế.

Không có thay đổi nào để DQN tự cập nhật trọng số hoặc tự tăng phân bổ theo các số liệu path mới. Cần hiệu chuẩn, benchmark và paper trading riêng trước khi cho phép số liệu mới ảnh hưởng đến risk budget.


## 7. Những gì học được từ mã nguồn DiT và sampler

Đọc trực tiếp implementation cho thấy KiT không phải chỉ là một Transformer thông thường:

1. **Single-stream tokens:** `KlineDiT` nối register tokens, context tokens và target tokens vào cùng một chuỗi. Role embedding phân biệt context/target; calendar embedding thêm thời gian, phiên, thứ, tháng và event.
2. **Shared AdaLN có hai trạng thái:** context dùng timestep 0, target dùng timestep flow hiện tại. Hai nhánh dùng chung trọng số AdaLN nhưng tạo modulation riêng. Mỗi DiT block chọn modulation theo role.
3. **Attention ổn định và linh hoạt:** q/k được chuẩn hóa QK-RMSNorm, positional information dùng RoPE; backend có math, PyTorch SDPA và FlashAttention 2 khi phần cứng hỗ trợ.
4. **MLP và residual gates:** block dùng SwiGLU, RMSNorm, shift/scale/gate theo role và khởi tạo zero-gate để bắt đầu gần identity.
5. **Chỉ target được làm nhiễu:** sampler khởi tạo noise cho đoạn tương lai; context lịch sử giữ sạch. Rectified Flow tích phân từ t=1 về t=0 bằng Euler hoặc Heun, có classifier-free guidance riêng cho identity và history, cùng chunked inference để khống chế VRAM.
6. **Hậu xử lý mới tạo ra giá có nghĩa:** model sinh năm kênh chuẩn hóa; hậu xử lý inverse normalization, tái dựng OHLCV từng bước và sau đó tính quantile bands, realized volatility, maximum drawdown.

Mã cấu hình mặc định ví dụ dùng 32 bước lấy mẫu; lookback/horizon là quy định theo từng khung, không được tự tiện thay đổi so với checkpoint. Normalizer sử dụng MAD scale fit tới `train_end` và tanh soft clipping, tránh fit thông tin từ giai đoạn test vào thống kê train.

### Tại sao chưa thay DQN bằng DiT?

KiT-L dùng quy mô hàng trăm triệu tham số, inference phụ thuộc PyTorch/CUDA và checkpoint tương ứng với bộ feature, calendar, instrument IDs, normalization statistics, lookback/horizon cụ thể. Không thể nạp checkpoint KiT trực tiếp vào DQN Rust hiện tại: cấu trúc mạng, đầu vào, đầu ra và mục tiêu học hoàn toàn khác nhau.

README KiT cũng đánh dấu training code và data-preparation scripts chưa hoàn tất tại thời điểm kiểm tra. Vì vậy, một kiến trúc DiT tự viết nhưng chưa được train trên tập OHLCV đủ lớn sẽ không tạo ra năng lực dự báo chỉ nhờ có nhiều layer. Hướng đúng là giữ DiT làm adapter research riêng, có checkpoint/data/normalizer tương thích, rồi so sánh out-of-sample với baseline trước khi cân nhắc vận hành.
