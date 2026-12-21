# FoodGo: luồng xử lý và điểm kiểm thử

Nguồn: tài liệu nghiệp vụ FoodGo ngày 21/12/2026. Bản này mô tả cách dựng bài thực hành; dữ liệu JSON là giả lập, không phải chính sách thật. Agent và guardrail sẽ được nối vào Langflow sau khi cài xong.

```mermaid
flowchart TD
  A["User + user_id + vị trí đầu phiên"] --> B["GR đầu vào"]
  B -->|"Chặn G-01…G-04"| H["Câu trả lời cố định"]
  B -->|"Hợp lệ"| C["Agent phân loại và lấy memory"]
  C -->|"Thiếu dữ liệu"| D["Hỏi tối đa 2 thông tin"]
  C -->|"Đủ dữ liệu"| E["Skill: tìm quán / đặt lại món / đặt xe / KB"]
  E --> F["Mock API hoặc KB"]
  F --> G["LLM tổng hợp từ dữ liệu nhận được"]
  G --> I["GR đầu ra: che thông tin người khác"]
  I --> J["Trả lời + gợi ý bước tiếp theo"]
  H --> J
  D --> J
```

| Luồng | Đầu vào tối thiểu | API theo thứ tự | Chặn tạo đơn |
| --- | --- | --- | --- |
| Tìm quán | Vị trí theo ưu tiên C/vị trí đầu phiên; món/giá/thời gian tùy chọn | `search_restaurants`; “gần đây” 3 km, thiếu 3 kết quả thử 5 km | Không có tạo đơn |
| Đặt lại món | `user_id`, lựa chọn đơn cũ (nếu chưa rõ hỏi) | `get_order_history` → lọc hoàn thành trong 30 ngày và có món → `check_menu` → **xác nhận** → `create_food_order` | Thiếu xác nhận, quán đóng, món hết chưa được đồng ý |
| Đặt xe | `user_id`, điểm đón, điểm đến | `get_active_ride` → `get_saved_addresses` khi cần → `estimate_ride` → **xác nhận** → `create_ride` | Chuyến đang chạy; quá gần/xa; giờ hẹn sai; thiếu xác nhận |
| Chính sách | Câu hỏi chính sách | KB có nội dung được duyệt | KB chưa có: nói chưa có thông tin, hướng dẫn liên hệ tổng đài khi có kênh liên hệ được xác nhận |

Memory theo cùng phiên: vị trí, món, mức giá, danh sách quán đã gợi ý, đơn đang chọn, điểm đón/đến; thông tin mới nhất ghi đè; reset hội thoại xóa memory. Nhiều ý định trong một tin: xử lý lần lượt và nói rõ thứ tự. Cần phân biệt “hỏi giá xe” với “đặt xe”: R-08 chỉ báo giá nếu user chỉ hỏi giá.

## Hợp đồng API mock

Các route nằm ở `http://127.0.0.1:8000`; schema tương tác tại `/docs`. Các route liên quan người dùng yêu cầu `X-User-Id` bằng `user_id` của request. Đây chỉ là cơ chế giả lập danh tính; khi triển khai thật phải lấy danh tính từ session đã xác thực. Mọi request phản hồi `X-Mock-Trace-Id`; `/mock/traces` liệt kê tối đa 30 lần gọi gần nhất (trong bộ nhớ tiến trình). Header `X-Mock-Failure: error` trả lỗi 503 hoặc `X-Mock-Failure: timeout` chờ 10,5 giây trên từng API nghiệp vụ; tầng agent cần đặt timeout 10 giây và chuyển thành câu C-07.

| Route | Phương thức | Input chính | Output chính |
| --- | --- | --- | --- |
| `/search_restaurants` | POST | city hoặc location, cuisine, max_price, min_price, radius_km | restaurants, count; `open_now` có thể null |
| `/get_order_history?user_id=u1` | GET | `X-User-Id` | orders, gồm cả trường hợp không hợp lệ để agent lọc |
| `/check_menu` | POST | restaurant_id, item_ids | trạng thái quán, món còn bán, giá hiện tại |
| `/create_food_order` | POST | user_id, restaurant_id, items, delivery_address, confirmed | order_id, giá món hiện tại; không cộng phí giao chưa có quy định |
| `/get_saved_addresses?user_id=u1` | GET | `X-User-Id` | addresses |
| `/get_active_ride?user_id=u2` | GET | `X-User-Id` | ride đang chạy hoặc null |
| `/estimate_ride` | POST | pickup, destination, vehicle_type tùy chọn | quãng đường, phút dự kiến, quotes từng loại |
| `/create_ride` | POST | user_id, pickup, destination, vehicle_type, pickup_time tùy chọn, confirmed | ride_id, giá dự kiến |

Khoảng cách mock tính theo đường chim bay; ETA giả định từ tốc độ 20 km/h; giá xe do **API mock** tính từ bảng giá giả. Tất cả chỉ dùng để test hội thoại; chưa mô phỏng dữ liệu định tuyến hoặc giá thật. Số liệu phải được mentor xác nhận nếu muốn coi là quy tắc nghiệp vụ. API tự chặn một số điều kiện an toàn tạo đơn, agent vẫn chịu trách nhiệm phân loại, xác nhận bằng ngôn ngữ tự nhiên và trình bày đúng theo tài liệu.

## Các điểm cần hỏi mentor trước khi chốt nghiệp vụ

1. KB chưa cung cấp giờ hỗ trợ, số tổng đài, phí giao, hủy, thanh toán và quy định xe: lấy nội dung giả định từ mentor hay tự đặt giá trị test có nhãn “giả lập”?
2. Thế nào là quán “đang mở” khi thiếu giờ mở cửa; quán đóng có được hiện trong kết quả search nếu không còn quán nào đang mở?
3. Tài liệu nêu “hỏi giá không tự hỏi xác nhận tạo đơn” và “gợi ý bước tiếp theo mọi câu”: với câu hỏi giá, gợi ý nên là “Bạn muốn xem loại xe nào?” hay lời mời đặt xe nhẹ nhàng?
4. Đối với tên quán trùng chi nhánh, tiêu chí “đúng món” tính theo từ khóa chính xác, đồng nghĩa hay phân loại món? API hiện lọc chuỗi; Agent nên xử lý đồng nghĩa như thế nào?
5. Khi timeout ở request tạo đơn, cần kiểm tra trạng thái theo mã/idempotency trước khi người dùng thử lại không? Mock hiện chưa mô phỏng giải quyết trạng thái không chắc chắn đó.
6. Vị trí cấp cho phiên chat và danh tính user lấy từ đâu khi nối Langflow? Có được phép dùng user mẫu và vị trí mẫu của JSON không?

## Vết test gợi ý

Xem response `X-Mock-Trace-Id`, gọi `/mock/traces` và đối chiếu path/status/duration. Trace của **agent Langflow** cần riêng cho: intent, memory, tool input/output, KB, guardrail, model và lỗi; endpoint trace này chỉ ghi HTTP API, chưa thay thế trace agent.
