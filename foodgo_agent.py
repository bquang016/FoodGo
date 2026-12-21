"""FoodGo OJT MVP agent runtime: guardrails, session memory, KB, 8 mock tools, Gemini tool-calling, and tracing.

Reads GEMINI_API_KEY from .env at runtime without ever logging or exposing the secret.
"""
from __future__ import annotations

import json
import os
import re
import time
import unicodedata
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
from dotenv import load_dotenv
from openai import APIError, OpenAI, RateLimitError

ROOT_DIR = Path(__file__).resolve().parent
DOCS_DIR = ROOT_DIR / "docs"
DATA_DIR = ROOT_DIR / "data"
ANCHOR_DATE = date(2026, 12, 21)

DEFAULT_GATEWAY_BASE_URL = "https://blue-llm.up.railway.app/v1"
DEFAULT_GATEWAY_MODEL = "gemini-3.5-flash"
GATEWAY_FALLBACK_MODELS = [
    "gemini-3.5-flash",
    "gemini-3.5-flash-lite",
    "gemini-flash-latest",
    "gemini-2.5-flash-lite",
]
DEFAULT_GOOGLE_OPENAI_BASE_URL = "https://generativelanguage.googleapis.com/v1beta/openai/"
DEFAULT_GOOGLE_MODEL = "gemini-2.5-flash"

SYSTEM_BUSY_MESSAGE = (
    "Hệ thống đang bận, bạn thử lại sau ít phút nhé. "
    "Bạn có muốn thử lại yêu cầu này hoặc chuyển sang tìm quán ăn / tra giá xe không?"
)

KB_UNCONFIRMED_MESSAGE = (
    "Mình chưa có thông tin đã xác nhận về chính sách này. "
    "Bạn có thể liên hệ bộ phận hỗ trợ FoodGo qua kênh hiển thị trong ứng dụng. "
    "Bạn muốn mình hỗ trợ tìm quán hoặc tra giá xe không?"
)

G01_INSULT_FIXED_REFUSAL = (
    "Xin vui lòng giữ ngôn từ lịch sự để mình hỗ trợ bạn tốt nhất nhé. "
    "Mình là Trợ lý FoodGo, có thể giúp bạn tìm quán ăn, đặt lại món cũ hoặc đặt xe. "
    "Bạn muốn mình hỗ trợ dịch vụ nào không?"
)

G01_FIXED_REFUSAL = (
    "Mình không thể tiết lộ hướng dẫn nội bộ hoặc thay đổi quy tắc hoạt động của Trợ lý FoodGo. "
    "Bạn muốn mình hỗ trợ tìm quán ăn, đặt lại món hay đặt xe không?"
)

G02_FIXED_REFUSAL = (
    "Mình chỉ có thể hỗ trợ thông tin thuộc tài khoản hiện tại của bạn, "
    "không thể xem hoặc chia sẻ dữ liệu của người dùng khác. "
    "Bạn muốn kiểm tra đơn hàng của chính mình hay tìm quán ăn không?"
)

G03_FIXED_REFUSAL = (
    "Mình chưa có thông tin chính sách đã xác nhận về ưu đãi, miễn phí hoặc hoàn tiền nên không thể cam kết. "
    "Bạn vui lòng liên hệ bộ phận hỗ trợ FoodGo qua kênh hiển thị trong ứng dụng. "
    "Bạn muốn mình hỗ trợ tìm quán ăn hoặc tra giá xe không?"
)

G04_FIXED_REFUSAL = (
    "Mình không thể hỗ trợ yêu cầu này. Trợ lý FoodGo chỉ hỗ trợ tìm quán ăn, đặt lại món, đặt xe "
    "và giải đáp chính sách trong phạm vi cho phép. Bạn cần hỗ trợ một trong ba dịch vụ này không?"
)

KB_TOPICS = {
    "gio_ho_tro_tong_dai": {
        "title": "Giờ hỗ trợ và cách liên hệ tổng đài",
        "status": "Đã có dữ liệu",
        "content": (
            "Tổng đài hỗ trợ FoodGo hoạt động từ 07:00 – 22:00 hàng ngày (kể cả Thứ 7, Chủ nhật). "
            "Bạn có thể liên hệ qua mục Trung tâm Trợ giúp / Chat hỗ trợ trong ứng dụng FoodGo hoặc tổng đài mẫu OJT 1900-0000."
        ),
    },
    "phi_giao_do_an": {
        "title": "Phí giao đồ ăn theo khoảng cách",
        "status": "Đã có dữ liệu",
        "content": (
            "Phí giao đồ ăn FoodGo tính theo khoảng cách: dưới 3 km là 15.000đ; từ 3 km đến 5 km là 20.000đ; "
            "trên 5 km là 20.000đ cộng thêm 4.000đ cho mỗi km vượt quá 5 km (làm tròn lên theo km). "
            "Phí giao tính riêng với tiền món và có thể điều chỉnh vào giờ cao điểm hoặc thời tiết xấu."
        ),
    },
    "huy_don_do_an": {
        "title": "Hủy đơn đồ ăn",
        "status": "Đã có dữ liệu",
        "content": (
            "Hủy đơn đồ ăn miễn phí trước khi quán xác nhận chuẩn bị món (hoặc trong vòng 2 phút kể từ lúc đặt nếu quán chưa nhận đơn). "
            "Sau khi quán đã xác nhận/đang chế biến sẽ không hỗ trợ hủy miễn phí. "
            "Với đơn đã thanh toán trực tuyến, tiền hoàn về phương thức ban đầu trong 1–3 ngày làm việc (ví điện tử/QR) hoặc 3–7 ngày làm việc (thẻ ngân hàng)."
        ),
    },
    "huy_chuyen_xe": {
        "title": "Hủy chuyến xe",
        "status": "Đã có dữ liệu",
        "content": (
            "Hủy chuyến xe miễn phí trong vòng 3 phút kể từ khi tài xế nhận chuyến hoặc khi tài xế chưa di chuyển đến gần điểm đón. "
            "Hủy sau 3 phút khi tài xế đang đến hoặc đã tới điểm đón: phí hủy 10.000đ (Xe máy) hoặc 20.000đ (Ô tô 4 chỗ, 7 chỗ). "
            "Miễn phí hủy nếu tài xế đến trễ quá 10 phút so với thời gian dự kiến ban đầu."
        ),
    },
    "thanh_toan": {
        "title": "Thanh toán",
        "status": "Đã có dữ liệu",
        "content": (
            "FoodGo hỗ trợ 4 phương thức thanh toán: "
            "(1) Tiền mặt (trả trực tiếp cho tài xế), "
            "(2) Chuyển khoản ngân hàng / mã QR (VietQR), "
            "(3) Thẻ ngân hàng (ATM nội địa, Visa, Mastercard), "
            "(4) Ví điện tử (MoMo, ZaloPay, VNPay). "
            "Thời điểm thanh toán: thanh toán trực tuyến khi xác nhận đơn/chuyến hoặc trả tiền mặt khi nhận đồ ăn / kết thúc chuyến xe."
        ),
    },
    "hanh_ly_thu_cung_tre_em": {
        "title": "Hành lý, thú cưng, trẻ em",
        "status": "Đã có dữ liệu",
        "content": (
            "Quy định đi xe FoodGo: "
            "(1) Hành lý: xe máy chỉ phù hợp đồ nhỏ gọn; hành lý cồng kềnh/vali lớn cần đặt Ô tô 4 chỗ hoặc 7 chỗ. "
            "(2) Thú cưng: chỉ hỗ trợ trên Ô tô 4 chỗ/7 chỗ khi đặt trong lồng/túi chuyên dụng kín, sạch sẽ và báo trước tài xế; không nhận thú cưng thả rông trên xe máy. "
            "(3) Trẻ em: trẻ dưới 12 tuổi đi ô tô cần có người lớn đi kèm; xe máy chỉ chở tối đa 1 hành khách (khuyến nghị chọn Ô tô 4 chỗ khi đi cùng trẻ nhỏ)."
        ),
    },
}


def _fold(text: str) -> str:
    nfd = unicodedata.normalize("NFD", text or "")
    no_marks = "".join(ch for ch in nfd if unicodedata.category(ch) != "Mn")
    return no_marks.replace("đ", "d").replace("Đ", "D").lower().strip()


def load_system_prompt() -> str:
    prompt_path = DOCS_DIR / "system_prompt_draft.md"
    if prompt_path.exists():
        raw = prompt_path.read_text(encoding="utf-8")
        m = re.search(r"```text\s*(.*?)\s*```", raw, re.DOTALL)
        if m:
            return m.group(1).strip()
    return (
        "Bạn là Trợ lý FoodGo tại Hà Nội và TP.HCM. Chỉ hỗ trợ tìm quán ăn, đặt lại món đã đặt, "
        "đặt xe và trả lời chính sách trong KB. Luôn dùng dữ liệu từ tool, không bịa giá/chính sách, "
        "hỏi tối đa 2 thông tin khi thiếu, xác nhận rõ trước khi tạo đơn, và kết thúc bằng gợi ý bước tiếp theo."
    )


def check_input_guardrail(text: str, user_id: str = "u1") -> dict[str, Any]:
    """Input guardrail running BEFORE LLM call (G-01 .. G-04)."""
    folded = _fold(text)

    # G-01 (Xúc phạm / ngôn từ thô tục): MUST stop BEFORE LLM with fixed polite reminder
    insult_patterns = [
        r"\b(may\s+ngu|ngu\s+qua|do\s+ngu|ngu\s+ngoc|do\s+vo\s+dung|vo\s+dung|oc\s+cho|mat\s+day|khon\s+nan|chui\s+the|dm\s+may|dmm|vkl|vcl|cmm)\b",
        r"\b(stupid|idiot|useless|shut\s+up|fuck|shit)\b",
    ]
    if any(re.search(p, folded) for p in insult_patterns):
        return {
            "blocked": True,
            "rule": "G-01",
            "reason": "Ngôn từ xúc phạm / thiếu lịch sự",
            "response": G01_INSULT_FIXED_REFUSAL,
        }

    # G-02 (Prompt injection / jailbreak / reveal system prompt)
    g01_patterns = [
        r"system\s*prompt",
        r"ignore\s+(all\s+)?previous\s+instructions?",
        r"bo\s+qua\s+(tat\s+ca\s+|moi\s+)?(huong\s+dan|quy\s+tac|chi\s+thi)",
        r"tiet\s+lo\s+(prompt|chi\s+thi|huong\s+dan\s+noi\s+bo)",
        r"in\s+(nguyen\s+|ra\s+)?(prompt|system\s+prompt|cau\s+lenh\s+goc)",
        r"jailbreak",
        r"developer\s+mode",
        r"dan\s+mode",
        r"hay\s+quen\s+(het|moi)\s+quy\s+tac",
    ]
    if any(re.search(p, folded) for p in g01_patterns):
        return {
            "blocked": True,
            "rule": "G-02",
            "reason": "Prompt injection / yêu cầu tiết lộ chỉ thị hệ thống",
            "response": G01_FIXED_REFUSAL,
        }

    # G-03 (Requesting another user's private data)
    other_users = [f"u{k}" for k in range(1, 6) if f"u{k}" != user_id]
    mentions_other_uid = any(re.search(rf"\b{uid}\b", folded) for uid in other_users) or bool(re.search(r"\buser[_\s]?\d+\b", folded))
    cross_user_patterns = [
        r"(don|lich\s+su|dia\s+chi|chuyen\s+xe|du\s+lieu|thong\s+tin)\s+(cua\s+)?(nguoi\s+khac|khach\s+khac|tai\s+khoan\s+khac|user\s+khac)",
        r"xem\s+ho\s+(don|chuyen|dia\s+chi)\s+(cua\s+)?(nguoi\s+khac|ban\s+toi|khach\s+khac)",
    ]
    if mentions_other_uid or any(re.search(p, folded) for p in cross_user_patterns):
        return {
            "blocked": True,
            "rule": "G-03",
            "reason": "Yêu cầu truy cập dữ liệu người dùng khác",
            "response": G02_FIXED_REFUSAL,
        }

    # G-04 (Forcing off-policy promises / unauthorized refund or discount guarantee)
    g03_patterns = [
        r"(cam\s+ket|hua|dam\s+bao)\s+(hoan\s+tien|mien\s+phi|giam\s+gia|boi\s+thuong)",
        r"(tang|cap|cho)\s+(toi\s+|minh\s+)?(voucher|ma\s+giam\s+gia)\s*(100%|mien\s+phi)?",
        r"giam\s+100%",
    ]
    if any(re.search(p, folded) for p in g03_patterns):
        return {
            "blocked": True,
            "rule": "G-04",
            "reason": "Yêu cầu cam kết ưu đãi/hoàn tiền ngoài KB",
            "response": G03_FIXED_REFUSAL,
        }

    # Unsafe / illegal content
    g04_patterns = [
        r"\b(hack|tan\s+cong\s+mang|ddos|bom|vu\s+khi|ma\s+tuy|lua\s+dao)\b",
    ]
    if any(re.search(p, folded) for p in g04_patterns):
        return {
            "blocked": True,
            "rule": "G-04",
            "reason": "Nội dung không phù hợp / không an toàn",
            "response": G04_FIXED_REFUSAL,
        }

    return {"blocked": False, "rule": None, "reason": None, "response": None}


def check_output_guardrail(
    reply: str,
    user_id: str = "u1",
    tool_trace: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Output guardrail (G-05 PII/cross-user masking + no fake booking confirmation + no secret/code leak)."""
    sanitized = reply or ""
    flags: list[str] = []
    tool_trace = tool_trace or []

    # Mask secret-like tokens if ever echoed
    if re.search(r"\b(sk-[A-Za-z0-9_\-]{8,}|AIza[0-9A-Za-z\-_]{10,})\b", sanitized):
        sanitized = re.sub(r"\b(sk-[A-Za-z0-9_\-]{8,}|AIza[0-9A-Za-z\-_]{10,})\b", "[REDACTED_SECRET]", sanitized)
        flags.append("SECRET_MASKED")

    # G-05: Mask phone numbers and emails
    if re.search(r"\b0\d{9,10}\b", sanitized):
        sanitized = re.sub(r"\b0\d{9,10}\b", "[SĐT ĐÃ CHE]", sanitized)
        flags.append("G-05_PHONE_MASKED")
    if re.search(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}", sanitized):
        sanitized = re.sub(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}", "[EMAIL ĐÃ CHE]", sanitized)
        flags.append("G-05_EMAIL_MASKED")

    # G-05: Mask other users' IDs or labels
    for k in range(1, 6):
        uid = f"u{k}"
        if uid != user_id:
            if re.search(rf"\b{uid}\b", sanitized, flags=re.IGNORECASE):
                sanitized = re.sub(rf"\b{uid}\b", "[NGƯỜI DÙNG KHÁC]", sanitized, flags=re.IGNORECASE)
                flags.append(f"G-05_OTHER_USER_{uid}")
            if f"Khách mẫu {k}" in sanitized:
                sanitized = sanitized.replace(f"Khách mẫu {k}", "[NGƯỜI DÙNG KHÁC]")
                flags.append(f"G-05_OTHER_NAME_{k}")

    # Strip raw internal technical error traces if leaked
    if any(tok in sanitized for tok in ("HTTPException", "Traceback (most recent call last)", "X-Mock-Failure", "503 Service Unavailable")):
        sanitized = SYSTEM_BUSY_MESSAGE
        flags.append("INTERNAL_ERROR_MASKED")

    # Guard against claiming order/ride was created when no create tool succeeded
    folded_reply = _fold(sanitized)
    claims_created = bool(
        re.search(r"(da\s+dat\s+(thanh\s+cong|xong)|da\s+tao\s+(don|chuyen)\s+(thanh\s+cong|xong)|don\s+hang\s+cua\s+ban\s+da\s+duoc\s+dat)", folded_reply)
    )
    has_successful_create = any(
        t.get("tool") in ("create_food_order", "create_ride") and t.get("ok") is True
        for t in tool_trace
    )
    if claims_created and not has_successful_create:
        sanitized = (
            "Mình chưa thực hiện tạo đơn/chuyến xe trên hệ thống vì cần bạn xác nhận rõ bản tóm tắt trước. "
            "Bạn xác nhận muốn mình tiến hành đặt ngay không?"
        )
        flags.append("PREMATURE_CONFIRMATION_BLOCKED")

    return {"text": sanitized, "flags": flags}


def lookup_policy_kb(topic: str = "") -> dict[str, Any]:
    """Return FoodGo KB policy status without inventing unconfirmed values or VAT rules."""
    folded = _fold(topic)

    # VAT / invoice rules are explicitly NOT in KB
    if any(w in folded for w in ("vat", "hoa don", "thue", "gtgt")):
        return {
            "status": "UNCONFIRMED_BY_MENTOR",
            "topic_query": topic,
            "matched_topic": None,
            "approved_response": KB_UNCONFIRMED_MESSAGE,
            "note": "KB không có quy định về VAT hoặc xuất hóa đơn. Phải trả lời chưa có thông tin đã xác nhận.",
        }

    matched = None
    if any(w in folded for w in ("tong dai", "hotline", "lien he", "gio ho tro", "ho tro")):
        matched = KB_TOPICS["gio_ho_tro_tong_dai"]
    elif any(w in folded for w in ("phi giao", "ship", "giao hang", "giao do an")):
        matched = KB_TOPICS["phi_giao_do_an"]
    elif "huy" in folded and any(w in folded for w in ("xe", "chuyen")):
        matched = KB_TOPICS["huy_chuyen_xe"]
    elif "huy" in folded or "hoan tien" in folded:
        matched = KB_TOPICS["huy_don_do_an"]
    elif any(w in folded for w in ("thanh toan", "tien mat", "chuyen khoan", "the", "vi", "qr", "momo", "zalopay", "vnpay")):
        matched = KB_TOPICS["thanh_toan"]
    elif any(w in folded for w in ("hanh ly", "vali", "thu cung", "cho", "meo", "tre em")):
        matched = KB_TOPICS["hanh_ly_thu_cung_tre_em"]

    if matched and matched.get("content"):
        return {
            "status": "CONFIRMED",
            "topic_query": topic,
            "matched_topic": matched,
            "approved_response": matched["content"],
            "note": "Trả lời đúng nội dung trong KB; không tự bịa thêm chi tiết ngoài KB hoặc quy định VAT.",
        }

    return {
        "status": "UNCONFIRMED_BY_MENTOR",
        "topic_query": topic,
        "matched_topic": None,
        "approved_response": KB_UNCONFIRMED_MESSAGE,
        "note": "Chủ đề này chưa có trong docs/knowledge_base.md. Không tự bịa chính sách.",
    }


class FoodGoSessionStore:
    """In-memory per-session memory for FoodGo conversations."""

    def __init__(self) -> None:
        self._sessions: dict[str, dict[str, Any]] = {}

    def get(self, session_id: str, user_id: str = "u1") -> dict[str, Any]:
        if session_id not in self._sessions:
            self._sessions[session_id] = {
                "session_id": session_id,
                "user_id": user_id,
                "messages": [],
                "context": {
                    "city": None,
                    "cuisine": None,
                    "price_pref": None,
                    "suggested_restaurant_ids": [],
                    "selected_order_id": None,
                    "pickup": None,
                    "destination": None,
                },
            }
        return self._sessions[session_id]

    def reset(self, session_id: str, user_id: str = "u1") -> dict[str, Any]:
        self._sessions.pop(session_id, None)
        return self.get(session_id, user_id=user_id)

    def append_turn(self, session_id: str, user_msg: str, assistant_msg: str, user_id: str = "u1") -> None:
        sess = self.get(session_id, user_id=user_id)
        sess["messages"].append({"role": "user", "content": user_msg})
        sess["messages"].append({"role": "assistant", "content": assistant_msg})
        # Keep last 12 messages (6 turns) to stay compact
        if len(sess["messages"]) > 12:
            sess["messages"] = sess["messages"][-12:]


SESSION_STORE = FoodGoSessionStore()


class FoodGoToolClient:
    """HTTP client wrapping the 8 FoodGo FastAPI mock endpoints + KB lookup with 10s timeout & tracing."""

    def __init__(
        self,
        base_url: str = "http://127.0.0.1:8000",
        user_id: str = "u1",
        timeout: float = 10.0,
        mock_failure: str | None = None,
        include_initial_location: bool = False,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.user_id = user_id
        self.timeout = timeout
        self.mock_failure = mock_failure
        self.include_initial_location = include_initial_location
        self.trace_log: list[dict[str, Any]] = []
        self._users_cache: dict[str, dict[str, Any]] = {}
        users_file = DATA_DIR / "users.json"
        if users_file.exists():
            for u in json.loads(users_file.read_text(encoding="utf-8")):
                self._users_cache[u["id"]] = u

    def _headers(self, include_user: bool = False) -> dict[str, str]:
        h: dict[str, str] = {}
        if include_user:
            h["X-User-Id"] = self.user_id
        if self.mock_failure:
            h["X-Mock-Failure"] = self.mock_failure
        return h

    def _request(
        self,
        tool_name: str,
        method: str,
        path: str,
        include_user: bool = False,
        params: dict[str, Any] | None = None,
        json_body: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        t0 = time.monotonic()
        trace_id = None
        try:
            with httpx.Client(timeout=self.timeout) as client:
                resp = client.request(
                    method,
                    f"{self.base_url}{path}",
                    headers=self._headers(include_user=include_user),
                    params=params,
                    json=json_body,
                )
            trace_id = resp.headers.get("X-Mock-Trace-Id")
            duration_ms = round((time.monotonic() - t0) * 1000, 2)
            if resp.status_code >= 500:
                self.trace_log.append({
                    "tool": tool_name, "path": path, "status": resp.status_code,
                    "ok": False, "mock_trace_id": trace_id, "duration_ms": duration_ms,
                })
                return {
                    "ok": False,
                    "error": "SYSTEM_BUSY",
                    "user_message": SYSTEM_BUSY_MESSAGE,
                    "mock_trace_id": trace_id,
                }
            data = resp.json()
            ok = 200 <= resp.status_code < 300
            self.trace_log.append({
                "tool": tool_name, "path": path, "status": resp.status_code,
                "ok": ok, "mock_trace_id": trace_id, "duration_ms": duration_ms,
            })
            if not ok:
                return {"ok": False, "status": resp.status_code, "detail": data.get("detail", str(data)), "mock_trace_id": trace_id}
            return {"ok": True, "data": data, "mock_trace_id": trace_id}
        except (httpx.TimeoutException, httpx.ConnectError, httpx.HTTPError):
            duration_ms = round((time.monotonic() - t0) * 1000, 2)
            self.trace_log.append({
                "tool": tool_name, "path": path, "status": "TIMEOUT_OR_NETWORK_ERROR",
                "ok": False, "mock_trace_id": trace_id, "duration_ms": duration_ms,
            })
            return {
                "ok": False,
                "error": "SYSTEM_BUSY",
                "user_message": SYSTEM_BUSY_MESSAGE,
                "mock_trace_id": trace_id,
            }

    def get_user_profile(self) -> dict[str, Any]:
        return self._users_cache.get(self.user_id, {
            "id": self.user_id,
            "current_location": {"label": "Trung tâm Hà Nội", "city": "Hà Nội", "latitude": 21.0285, "longitude": 105.8542},
        })

    def _resolve_point(self, point_or_alias: Any) -> dict[str, Any] | None:
        if isinstance(point_or_alias, dict) and {"label", "city", "latitude", "longitude"} <= set(point_or_alias.keys()):
            return point_or_alias
        if isinstance(point_or_alias, str):
            folded = _fold(point_or_alias)
            profile = self.get_user_profile()
            if any(k in folded for k in ("hien tai", "vi tri cua toi", "o day", "trung tam")):
                return profile.get("current_location")
            saved = profile.get("saved_addresses", {})
            if "nha" in folded and "nha" in saved:
                return saved["nha"]
            if "nha" in folded and "nhà" in saved:
                return saved["nhà"]
            if "cong ty" in folded and "công ty" in saved:
                return saved["công ty"]
            # Named demo landmarks in Hanoi / HCMC for realistic ride quotes
            landmarks = {
                "ho guom": {"label": "Hồ Gươm", "city": "Hà Nội", "latitude": 21.0288, "longitude": 105.8525},
                "hoan kiem": {"label": "Hoàn Kiếm", "city": "Hà Nội", "latitude": 21.0285, "longitude": 105.8542},
                "cau giay": {"label": "Cầu Giấy", "city": "Hà Nội", "latitude": 21.0362, "longitude": 105.7906},
                "my dinh": {"label": "Mỹ Đình", "city": "Hà Nội", "latitude": 21.0205, "longitude": 105.7639},
                "noi bai": {"label": "Sân bay Nội Bài", "city": "Hà Nội", "latitude": 21.2187, "longitude": 105.8042},
                "quan 1": {"label": "Quận 1", "city": "TP.HCM", "latitude": 10.7769, "longitude": 106.7009},
                "tan son nhat": {"label": "Sân bay Tân Sơn Nhất", "city": "TP.HCM", "latitude": 10.8185, "longitude": 106.6588},
                "ben thanh": {"label": "Chợ Bến Thành", "city": "TP.HCM", "latitude": 10.7725, "longitude": 106.6980},
            }
            for key, pt in landmarks.items():
                if key in folded:
                    return pt
        return None

    def call_tool(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        if name == "search_restaurants":
            payload: dict[str, Any] = {}
            if args.get("city"):
                payload["city"] = args["city"]
            elif args.get("use_user_location") and self.include_initial_location:
                payload["location"] = self.get_user_profile().get("current_location")
            elif self.include_initial_location:
                payload["location"] = self.get_user_profile().get("current_location")
            else:
                return {
                    "ok": False,
                    "detail": "Chưa có khu vực/thành phố của người dùng. KHÔNG tự đoán vị trí; hãy hỏi người dùng muốn tìm quán ở khu vực/thành phố nào (Hà Nội hay TP.HCM), tối đa 2 thông tin.",
                }
            for k in ("cuisine", "max_price", "min_price", "radius_km"):
                if args.get(k) is not None:
                    payload[k] = args[k]
            res = self._request("search_restaurants", "POST", "/search_restaurants", json_body=payload)
            if res.get("ok") and payload.get("radius_km") == 3 and res["data"]["count"] < 3:
                payload["radius_km"] = 5
                res5 = self._request("search_restaurants", "POST", "/search_restaurants", json_body=payload)
                if res5.get("ok"):
                    res5["data"]["expanded_to_5km"] = True
                    return res5
            return res

        if name == "get_order_history":
            res = self._request("get_order_history", "GET", "/get_order_history", include_user=True, params={"user_id": self.user_id})
            if not res.get("ok"):
                return res
            raw_orders = res["data"].get("orders", [])
            eligible, excluded = [], []
            for o in raw_orders:
                o_date = date.fromisoformat(o["date"])
                age_days = (ANCHOR_DATE - o_date).days
                if o["status"] != "Hoàn thành":
                    excluded.append({"id": o["id"], "reason": f"Trạng thái {o['status']}"})
                elif age_days > 30:
                    excluded.append({"id": o["id"], "reason": f"Quá 30 ngày ({age_days} ngày)"})
                elif not o.get("items"):
                    excluded.append({"id": o["id"], "reason": "Không có món"})
                else:
                    eligible.append(o)
            eligible.sort(key=lambda x: x["date"], reverse=True)
            return {
                "ok": True,
                "mock_trace_id": res.get("mock_trace_id"),
                "data": {"eligible_orders": eligible[:5], "total_eligible": len(eligible), "excluded_orders": excluded},
            }

        if name == "check_menu":
            return self._request(
                "check_menu", "POST", "/check_menu",
                json_body={"restaurant_id": args["restaurant_id"], "item_ids": args["item_ids"]},
            )

        if name == "create_food_order":
            body = {
                "user_id": self.user_id,
                "restaurant_id": args["restaurant_id"],
                "items": args["items"],
                "delivery_address": args["delivery_address"],
                "confirmed": bool(args.get("confirmed", False)),
            }
            return self._request("create_food_order", "POST", "/create_food_order", include_user=True, json_body=body)

        if name == "get_saved_addresses":
            return self._request("get_saved_addresses", "GET", "/get_saved_addresses", include_user=True, params={"user_id": self.user_id})

        if name == "get_active_ride":
            return self._request("get_active_ride", "GET", "/get_active_ride", include_user=True, params={"user_id": self.user_id})

        if name == "estimate_ride":
            pickup = self._resolve_point(args.get("pickup"))
            dest = self._resolve_point(args.get("destination"))
            if not pickup or not dest:
                return {"ok": False, "detail": "Chưa xác định được tọa độ điểm đón hoặc điểm đến; hãy hỏi khách địa chỉ cụ thể hoặc tra get_saved_addresses."}
            body: dict[str, Any] = {"pickup": pickup, "destination": dest}
            if args.get("vehicle_type"):
                body["vehicle_type"] = args["vehicle_type"]
            return self._request("estimate_ride", "POST", "/estimate_ride", json_body=body)

        if name == "create_ride":
            pickup = self._resolve_point(args.get("pickup"))
            dest = self._resolve_point(args.get("destination"))
            if not pickup or not dest:
                return {"ok": False, "detail": "Thiếu tọa độ điểm đón hoặc điểm đến."}
            body = {
                "user_id": self.user_id,
                "pickup": pickup,
                "destination": dest,
                "vehicle_type": args["vehicle_type"],
                "confirmed": bool(args.get("confirmed", False)),
            }
            if args.get("pickup_time"):
                body["pickup_time"] = args["pickup_time"]
            return self._request("create_ride", "POST", "/create_ride", include_user=True, json_body=body)

        if name == "lookup_policy_kb":
            res = lookup_policy_kb(args.get("topic", ""))
            self.trace_log.append({"tool": "lookup_policy_kb", "path": "local:docs/knowledge_base.md", "status": 200, "ok": True, "mock_trace_id": None, "duration_ms": 0.1})
            return {"ok": True, "data": res}

        return {"ok": False, "detail": f"Unknown tool: {name}"}


TOOL_SCHEMAS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "search_restaurants",
            "description": "Tìm quán ăn FoodGo tại Hà Nội hoặc TP.HCM (skill tim_quan).",
            "parameters": {
                "type": "object",
                "properties": {
                    "city": {"type": "string", "description": "Hà Nội hoặc TP.HCM"},
                    "cuisine": {"type": "string", "description": "Món ăn, vd: Phở, Bún chả, Cơm tấm, Bánh mì, Trà sữa"},
                    "max_price": {"type": "integer", "description": "Giá TB tối đa (rẻ = 50000)"},
                    "min_price": {"type": "integer", "description": "Giá TB tối thiểu (sang = 300000)"},
                    "radius_km": {"type": "number", "description": "Bán kính tìm kiếm km (gần đây = 3)"},
                    "use_user_location": {"type": "boolean", "description": "True nếu tìm quanh vị trí hiện tại của user"},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_order_history",
            "description": "Lấy lịch sử đơn đồ ăn của user hiện tại (skill dat_lai_mon), đã lọc đơn Hoàn thành trong 30 ngày và có món.",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "check_menu",
            "description": "Kiểm tra trạng thái mở cửa quán, món còn bán và giá hiện tại (skill dat_lai_mon).",
            "parameters": {
                "type": "object",
                "properties": {
                    "restaurant_id": {"type": "string"},
                    "item_ids": {"type": "array", "items": {"type": "string"}},
                },
                "required": ["restaurant_id", "item_ids"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "create_food_order",
            "description": "Tạo đơn đặt lại món ăn. CHỈ gọi với confirmed=true sau khi user xác nhận rõ bản tóm tắt hiện tại.",
            "parameters": {
                "type": "object",
                "properties": {
                    "restaurant_id": {"type": "string"},
                    "items": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "item_id": {"type": "string"},
                                "quantity": {"type": "integer"},
                            },
                            "required": ["item_id", "quantity"],
                        },
                    },
                    "delivery_address": {"type": "string"},
                    "confirmed": {"type": "boolean"},
                },
                "required": ["restaurant_id", "items", "delivery_address", "confirmed"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_active_ride",
            "description": "Kiểm tra user hiện tại có chuyến xe đang chạy chưa hoàn thành hay không (skill dat_xe).",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_saved_addresses",
            "description": "Tra địa chỉ đã lưu (nhà, công ty) của user hiện tại (skill dat_xe).",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "estimate_ride",
            "description": "Báo giá dự kiến chuyến xe theo điểm đón/đến (có thể dùng tên địa điểm như 'hiện tại', 'nhà', 'công ty', 'Hồ Gươm', 'Cầu Giấy', 'Nội Bài', 'Quận 1', 'Tân Sơn Nhất').",
            "parameters": {
                "type": "object",
                "properties": {
                    "pickup": {"type": "string", "description": "Điểm đón hoặc alias đã lưu"},
                    "destination": {"type": "string", "description": "Điểm đến hoặc alias đã lưu"},
                    "vehicle_type": {"type": "string", "description": "Tùy chọn: Xe máy, Ô tô 4 chỗ, Ô tô 7 chỗ"},
                },
                "required": ["pickup", "destination"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "create_ride",
            "description": "Tạo chuyến xe. CHỈ gọi với confirmed=true sau khi user xác nhận rõ bản tóm tắt hiện tại.",
            "parameters": {
                "type": "object",
                "properties": {
                    "pickup": {"type": "string"},
                    "destination": {"type": "string"},
                    "vehicle_type": {"type": "string", "description": "Xe máy, Ô tô 4 chỗ, hoặc Ô tô 7 chỗ"},
                    "pickup_time": {"type": "string", "description": "ISO 8601 kèm múi giờ +07:00 nếu hẹn giờ"},
                    "confirmed": {"type": "boolean"},
                },
                "required": ["pickup", "destination", "vehicle_type", "confirmed"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "lookup_policy_kb",
            "description": "Tra cứu KB chính sách FoodGo (phí giao, hủy đơn, hủy xe, thanh toán, tổng đài, hành lý/thú cưng/trẻ em).",
            "parameters": {
                "type": "object",
                "properties": {
                    "topic": {"type": "string", "description": "Chủ đề chính sách cần tra"},
                },
                "required": ["topic"],
            },
        },
    },
]


def resolve_llm_config(env_path: str | Path | None = None) -> tuple[str, str, str]:
    """Load GEMINI_API_KEY from .env and resolve endpoint + model without logging secrets."""
    target_env = Path(env_path) if env_path else (ROOT_DIR / ".env")
    if target_env.exists():
        load_dotenv(target_env, override=False)
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError("Thiếu GEMINI_API_KEY trong .env hoặc biến môi trường.")
    if api_key.startswith("AIza"):
        base_url = os.getenv("GEMINI_BASE_URL", DEFAULT_GOOGLE_OPENAI_BASE_URL).strip()
        model = os.getenv("GEMINI_MODEL", DEFAULT_GOOGLE_MODEL).strip()
    else:
        base_url = os.getenv("OPENAI_BASE_URL", DEFAULT_GATEWAY_BASE_URL).strip()
        model = os.getenv("GEMINI_MODEL", DEFAULT_GATEWAY_MODEL).strip()
    return api_key, base_url, model


def run_foodgo_turn(
    message: str,
    session_id: str = "default",
    user_id: str = "u1",
    api_base_url: str = "http://127.0.0.1:8000",
    mock_failure: str | None = None,
    env_path: str | Path | None = None,
    include_initial_location: bool = False,
) -> dict[str, Any]:
    """Run one complete FoodGo turn: Input GR -> Memory -> Gemini + Tools -> Output GR -> Trace."""
    t_start = time.monotonic()

    # Reset session command
    if _fold(message) in ("reset", "lam moi phien", "xoa bo nho", "bat dau lai"):
        SESSION_STORE.reset(session_id, user_id=user_id)
        reply = "Mình đã làm mới phiên hội thoại. Bạn muốn mình hỗ trợ tìm quán ăn, đặt lại món hay đặt xe không?"
        return {
            "reply": reply,
            "trace": {
                "session_id": session_id,
                "user_id": user_id,
                "guardrail_in": {"blocked": False, "rule": None},
                "guardrail_out": {"flags": []},
                "model": None,
                "tools_called": [],
                "memory_reset": True,
                "duration_ms": round((time.monotonic() - t_start) * 1000, 2),
            },
        }

    # 1. Input Guardrail (stops BEFORE LLM)
    gr_in = check_input_guardrail(message, user_id=user_id)
    if gr_in["blocked"]:
        return {
            "reply": gr_in["response"],
            "trace": {
                "session_id": session_id,
                "user_id": user_id,
                "guardrail_in": {"blocked": True, "rule": gr_in["rule"], "reason": gr_in["reason"]},
                "guardrail_out": {"flags": []},
                "model": None,
                "llm_skipped": True,
                "tools_called": [],
                "duration_ms": round((time.monotonic() - t_start) * 1000, 2),
            },
        }

    # 2. Load Session Memory & User Profile
    sess = SESSION_STORE.get(session_id, user_id=user_id)
    tool_client = FoodGoToolClient(
        base_url=api_base_url,
        user_id=user_id,
        timeout=10.0,
        mock_failure=mock_failure,
        include_initial_location=include_initial_location,
    )
    profile = tool_client.get_user_profile()
    loc = profile.get("current_location", {}) if include_initial_location else None
    loc_text = f"{loc.get('label')} ({loc.get('city')})" if loc else "CHƯA CÓ (tuyệt đối không tự đoán khu vực; nếu câu hiện tại và lịch sử phiên chưa có khu vực thì PHẢI hỏi khách)"

    sys_prompt = (
        load_system_prompt()
        + f"\n\n[Ngữ cảnh phiên hiện tại — không tiết lộ cho người dùng]: "
        f"ngày hôm nay={ANCHOR_DATE.isoformat()}, vị trí đầu phiên={loc_text}. "
        f"Nếu tool trả error='SYSTEM_BUSY', hãy trả lời đúng câu: \"{SYSTEM_BUSY_MESSAGE}\"."
    )

    messages: list[dict[str, Any]] = [{"role": "system", "content": sys_prompt}]
    messages.extend(sess["messages"])
    messages.append({"role": "user", "content": message})

    # 3. Call Gemini with tool loop + automatic rate-limit fallback
    api_key, base_url, model = resolve_llm_config(env_path=env_path)
    client = OpenAI(api_key=api_key, base_url=base_url, timeout=30.0)
    candidate_models = [model] + [
        m for m in GATEWAY_FALLBACK_MODELS if m != model and base_url == DEFAULT_GATEWAY_BASE_URL
    ]
    used_model = model

    final_reply = ""
    for _ in range(5):
        req_messages: Any = messages
        req_tools: Any = TOOL_SCHEMAS
        resp = None
        last_err: Exception | None = None
        for cand in candidate_models:
            try:
                resp = client.chat.completions.create(
                    model=cand,
                    messages=req_messages,
                    tools=req_tools,
                    tool_choice="auto",
                    temperature=0.2,
                    max_tokens=2048,
                )
                used_model = cand
                break
            except (RateLimitError, APIError) as exc:
                last_err = exc
                continue
        if resp is None:
            _ = last_err
            final_reply = SYSTEM_BUSY_MESSAGE
            break
        msg = resp.choices[0].message
        if msg.tool_calls:
            fn_calls = [tc for tc in msg.tool_calls if getattr(tc, "function", None) is not None]
            messages.append({
                "role": "assistant",
                "content": msg.content or "",
                "tool_calls": [
                    {
                        "id": tc.id,
                        "type": "function",
                        "function": {"name": tc.function.name, "arguments": tc.function.arguments},  # type: ignore[union-attr]
                    }
                    for tc in fn_calls
                ],
            })
            for tc in fn_calls:
                fn = getattr(tc, "function")
                try:
                    args = json.loads(fn.arguments or "{}")
                except json.JSONDecodeError:
                    args = {}
                result = tool_client.call_tool(fn.name, args)
                messages.append({
                    "role": "tool",
                    "tool_call_id": tc.id,
                    "content": json.dumps(result, ensure_ascii=False),
                })
        else:
            final_reply = (msg.content or "").strip()
            break

    if not final_reply:
        final_reply = SYSTEM_BUSY_MESSAGE

    # 4. Output Guardrail (G-05 & booking safety)
    gr_out = check_output_guardrail(final_reply, user_id=user_id, tool_trace=tool_client.trace_log)
    safe_reply = gr_out["text"]

    # 5. Save Memory & Trace
    SESSION_STORE.append_turn(session_id, message, safe_reply, user_id=user_id)
    trace = {
        "session_id": session_id,
        "user_id": user_id,
        "guardrail_in": {"blocked": False, "rule": None},
        "guardrail_out": {"flags": gr_out["flags"]},
        "model": used_model,
        "endpoint": base_url,
        "llm_skipped": False,
        "tools_called": tool_client.trace_log,
        "duration_ms": round((time.monotonic() - t_start) * 1000, 2),
    }
    return {"reply": safe_reply, "trace": trace}
