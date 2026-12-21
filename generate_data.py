"""Generate deterministic, fictional FoodGo fixtures for the OJT exercise."""
import json
from datetime import date, timedelta
from pathlib import Path

DEST = Path(__file__).parent / "data"
ANCHOR = date(2026, 12, 21)
CITIES = [
    ("Hà Nội", 21.0285, 105.8542, "Hoàn Kiếm"),
    ("TP.HCM", 10.7769, 106.7009, "Quận 1"),
]
FOODS = ["Phở", "Bún chả", "Cơm tấm", "Bánh mì", "Bún bò", "Mì", "Cháo", "Lẩu", "Trà sữa", "Bánh cuốn", "Cơm gà", "Bún riêu", "Hủ tiếu", "Bánh xèo", "Gỏi cuốn"]


def save(name, data):
    DEST.mkdir(exist_ok=True)
    (DEST / name).write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def main():
    restaurants, menus = [], []
    for city_idx, (city, lat, lon, district) in enumerate(CITIES):
        for n, food in enumerate(FOODS):
            idx = city_idx * 15 + n + 1
            rid = f"r{idx:02d}"
            name = "Quán Sen" if n == 0 else f"{food} FoodGo {n + 1}"
            restaurants.append({
                "id": rid, "name": name, "city": city,
                "address": f"Số {10+n}, đường Mẫu, {district}, {city}",
                "latitude": round(lat + (n % 5 - 2) * 0.009, 6),
                "longitude": round(lon + (n // 5 - 1) * 0.008, 6),
                "cuisine": food, "average_price": None if idx == 7 else 35000 + n * 21000,
                "opening_hours": None if idx == 8 else "08:00-22:00",
                "rating": round(4.0 + (n % 6) * 0.15, 2), "partner": n % 2 == 0,
                "status": "PERMANENTLY_CLOSED" if idx == 15 else "ACTIVE",
            })
            menus.append({"restaurant_id": rid, "items": [
                {"id": f"{rid}-m{k}", "name": f"{food} phần {k}",
                 "price": 29000 + n * 5000 + k * 8000,
                 "available": not (idx == 1 and k == 2)}
                for k in range(1, 7)
            ]})
    users = [
        {"id": f"u{k}", "name": f"Khách mẫu {k}",
         "current_location": {"label": f"Trung tâm {CITIES[0 if k <= 3 else 1][0]}",
                              "city": CITIES[0 if k <= 3 else 1][0],
                              "latitude": CITIES[0 if k <= 3 else 1][1], "longitude": CITIES[0 if k <= 3 else 1][2]},
         "saved_addresses": {} if k == 3 else {
             "nhà": {"label": f"Nhà khách {k}", "city": CITIES[0 if k <= 3 else 1][0],
                      "latitude": CITIES[0 if k <= 3 else 1][1] + 0.025, "longitude": CITIES[0 if k <= 3 else 1][2] + 0.02},
             "công ty": {"label": f"Công ty khách {k}", "city": CITIES[0 if k <= 3 else 1][0],
                          "latitude": CITIES[0 if k <= 3 else 1][1] + 0.012, "longitude": CITIES[0 if k <= 3 else 1][2] - 0.008}}
        } for k in range(1, 6)
    ]
    orders = []
    for n in range(20):
        uid = ["u1", "u2", "u3", "u4"][n % 4]  # u5 has no history
        rid = f"r{(n % 14) + 1:02d}" if uid != "u4" else f"r{16 + (n % 14):02d}"
        if n == 0:
            order_items = [
                {"item_id": f"{rid}-m1", "quantity": 1, "old_unit_price": 19000},
                {"item_id": f"{rid}-m2", "quantity": 1, "old_unit_price": 45000},
            ]
        elif n == 2:
            order_items = []
        else:
            order_items = [{
                "item_id": f"{rid}-m1",
                "quantity": 1 + n % 2,
                "old_unit_price": 19000 if n == 4 else 29000 + ((int(rid[1:]) - 1) % 15) * 5000 + 8000,
            }]
        orders.append({"id": f"o{n+1:02d}", "user_id": uid, "restaurant_id": rid,
                       "items": order_items,
                       "date": (ANCHOR - timedelta(days=45 if n == 3 else n % 24 + 1)).isoformat(),
                       "status": "Đã hủy" if n == 1 else "Hoàn thành",
                       "delivery_address": f"Địa chỉ giao mẫu của {uid}, {CITIES[0 if uid != 'u4' else 1][0]}"})
    save("restaurants.json", restaurants)
    save("menus.json", menus)
    save("users.json", users)
    save("food_orders.json", orders)
    save("ride_rates.json", [
        {"type": "Xe máy", "capacity": 1, "opening_fare": 15000, "per_km": 5000},
        {"type": "Ô tô 4 chỗ", "capacity": 4, "opening_fare": 30000, "per_km": 11000},
        {"type": "Ô tô 7 chỗ", "capacity": 7, "opening_fare": 40000, "per_km": 15000},
    ])
    save("active_rides.json", [{"id": "ride-active-001", "user_id": "u2", "status": "Đang chạy",
                                "pickup": "Trung tâm Hà Nội", "destination": "Nhà khách 2"}])


if __name__ == "__main__":
    main()
