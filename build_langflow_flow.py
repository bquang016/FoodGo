"""Build a valid, importable, runnable Langflow 1.14.1 flow JSON for FoodGo OJT MVP.

Generates: langflow/foodgo_mvp_flow.json
Contains NO secrets (reads GEMINI_API_KEY from .env at runtime).
"""
from __future__ import annotations

import copy
import json
import uuid
from pathlib import Path

import langflow
from lfx.custom import Component
from lfx.custom.utils import build_custom_component_template

ROOT_DIR = Path(__file__).resolve().parent
OUT_PATH = ROOT_DIR / "langflow" / "foodgo_mvp_flow.json"
PROJECT_PATH_STR = str(ROOT_DIR).replace("\\", "\\\\")

INPUT_GUARDRAIL_CODE = f'''import sys
from lfx.custom.custom_component.component import Component
from lfx.io import BoolInput, MessageInput, StrInput, Output
from lfx.schema.data import Data

PROJECT_ROOT = r"{ROOT_DIR}"


class FoodGoInputGuardrail(Component):
    display_name = "FoodGo Input Guardrail (G-01..G-04)"
    description = "Chặn prompt injection (G-01), truy cập user khác (G-02), cam kết ngoài KB (G-03) và nội dung không an toàn (G-04) trước khi gọi LLM."
    icon = "shield"
    name = "FoodGoInputGuardrail"

    inputs = [
        MessageInput(name="user_message", display_name="User Message", required=True),
        StrInput(name="foodgo_user_id", display_name="FoodGo User ID (u1..u5)", value="u1"),
        BoolInput(name="include_initial_location", display_name="Dùng vị trí mặc định đầu phiên", value=False, advanced=True),
    ]

    outputs = [
        Output(display_name="Guardrail Result", name="guardrail_result", method="evaluate"),
    ]

    def evaluate(self) -> Data:
        if PROJECT_ROOT not in sys.path:
            sys.path.insert(0, PROJECT_ROOT)
        from foodgo_agent import check_input_guardrail

        msg = self.user_message
        text = msg.text if hasattr(msg, "text") and msg.text is not None else str(msg or "")
        session_id = getattr(msg, "session_id", None) or "langflow-default"
        uid = (self.foodgo_user_id or "u1").strip() or "u1"
        result = check_input_guardrail(text, user_id=uid)
        payload = {{
            "text": text,
            "session_id": str(session_id),
            "user_id": uid,
            "include_initial_location": bool(self.include_initial_location),
            "blocked": result["blocked"],
            "rule": result["rule"],
            "reason": result["reason"],
            "fixed_response": result["response"],
        }}
        self.status = f"GR_IN blocked={{result['blocked']}} rule={{result['rule']}} user={{uid}}"
        return Data(data=payload)
'''

TOOLS_AND_KB_CODE = f'''import sys
from lfx.custom.custom_component.component import Component
from lfx.io import StrInput, FloatInput, Output
from lfx.schema.data import Data

PROJECT_ROOT = r"{ROOT_DIR}"


class FoodGoToolsAndKB(Component):
    display_name = "FoodGo Mock Tools & Policy KB"
    description = "Cấu hình 8 API mock FastAPI (timeout 10s, X-Mock-Failure) và trạng thái KB chính sách FoodGo."
    icon = "wrench"
    name = "FoodGoToolsAndKB"

    inputs = [
        StrInput(name="api_base_url", display_name="Mock FastAPI Base URL", value="http://127.0.0.1:8000"),
        FloatInput(name="timeout_seconds", display_name="HTTP Timeout (s)", value=10.0),
        StrInput(name="mock_failure", display_name="X-Mock-Failure (trống / error / timeout)", value="", advanced=True),
    ]

    outputs = [
        Output(display_name="Tools & KB Config", name="tools_config", method="build_config"),
    ]

    def build_config(self) -> Data:
        if PROJECT_ROOT not in sys.path:
            sys.path.insert(0, PROJECT_ROOT)
        from foodgo_agent import KB_TOPICS

        cfg = {{
            "api_base_url": (self.api_base_url or "http://127.0.0.1:8000").strip(),
            "timeout_seconds": float(self.timeout_seconds or 10.0),
            "mock_failure": (self.mock_failure or "").strip() or None,
            "kb_unconfirmed_topics": list(KB_TOPICS.keys()),
            "project_root": PROJECT_ROOT,
        }}
        self.status = f"API={{cfg['api_base_url']}} timeout={{cfg['timeout_seconds']}}s KB_unconfirmed={{len(KB_TOPICS)}}"
        return Data(data=cfg)
'''

GEMINI_AGENT_CODE = f'''import json
import sys
from pathlib import Path
from lfx.custom.custom_component.component import Component
from lfx.io import DataInput, Output
from lfx.schema.data import Data

PROJECT_ROOT = r"{ROOT_DIR}"


class FoodGoGeminiAgent(Component):
    display_name = "FoodGo Gemini Agent (3 Skills + Memory)"
    description = "Agent phân ý định + 3 skill (tim_quan, dat_lai_mon, dat_xe) + KB + Memory phiên, dùng GEMINI_API_KEY từ .env."
    icon = "bot"
    name = "FoodGoGeminiAgent"

    inputs = [
        DataInput(name="guardrail_data", display_name="Guardrail Result", required=True),
        DataInput(name="tools_config", display_name="Tools & KB Config", required=True),
    ]

    outputs = [
        Output(display_name="Agent Result", name="agent_result", method="run_agent"),
    ]

    def run_agent(self) -> Data:
        if PROJECT_ROOT not in sys.path:
            sys.path.insert(0, PROJECT_ROOT)
        from foodgo_agent import run_foodgo_turn

        g = self.guardrail_data.data if hasattr(self.guardrail_data, "data") else {{}}
        cfg = self.tools_config.data if hasattr(self.tools_config, "data") else {{}}
        uid = g.get("user_id", "u1")
        session_id = g.get("session_id", "langflow-default")

        if g.get("blocked"):
            trace = {{
                "session_id": session_id,
                "user_id": uid,
                "guardrail_in": {{"blocked": True, "rule": g.get("rule"), "reason": g.get("reason")}},
                "llm_skipped": True,
                "model": None,
                "tools_called": [],
            }}
            self.status = f"LLM_SKIPPED by {{g.get('rule')}}"
            return Data(data={{"reply": g.get("fixed_response", ""), "user_id": uid, "session_id": session_id, "trace": trace}})

        result = run_foodgo_turn(
            message=g.get("text", ""),
            session_id=session_id,
            user_id=uid,
            api_base_url=cfg.get("api_base_url", "http://127.0.0.1:8000"),
            mock_failure=cfg.get("mock_failure"),
            env_path=Path(PROJECT_ROOT) / ".env",
            include_initial_location=bool(g.get("include_initial_location", False)),
        )
        trace = result["trace"]
        mock_ids = [t.get("mock_trace_id") for t in trace.get("tools_called", []) if t.get("mock_trace_id")]
        self.status = json.dumps({{
            "model": trace.get("model"),
            "tools": [t.get("tool") for t in trace.get("tools_called", [])],
            "mock_trace_ids": mock_ids,
            "duration_ms": trace.get("duration_ms"),
        }}, ensure_ascii=False)
        return Data(data={{"reply": result["reply"], "user_id": uid, "session_id": session_id, "trace": trace}})
'''

OUTPUT_GUARDRAIL_CODE = f'''import json
import sys
from lfx.custom.custom_component.component import Component
from lfx.io import DataInput, Output
from lfx.schema.message import Message

PROJECT_ROOT = r"{ROOT_DIR}"


class FoodGoOutputGuardrail(Component):
    display_name = "FoodGo Output Guardrail (G-05 & Trace)"
    description = "Che thông tin người dùng khác/PII (G-05), chặn xác nhận đơn giả và xuất câu trả lời kèm trace."
    icon = "shield-check"
    name = "FoodGoOutputGuardrail"

    inputs = [
        DataInput(name="agent_result", display_name="Agent Result", required=True),
    ]

    outputs = [
        Output(display_name="Final Reply", name="final_reply", method="filter_output"),
    ]

    def filter_output(self) -> Message:
        if PROJECT_ROOT not in sys.path:
            sys.path.insert(0, PROJECT_ROOT)
        from foodgo_agent import check_output_guardrail

        d = self.agent_result.data if hasattr(self.agent_result, "data") else {{}}
        uid = d.get("user_id", "u1")
        trace = d.get("trace", {{}})
        checked = check_output_guardrail(
            d.get("reply", ""),
            user_id=uid,
            tool_trace=trace.get("tools_called", []),
        )
        self.status = json.dumps({{
            "guardrail_out_flags": checked["flags"],
            "model": trace.get("model"),
            "llm_skipped": trace.get("llm_skipped", False),
            "tools_called": trace.get("tools_called", []),
        }}, ensure_ascii=False)
        return Message(text=checked["text"], sender="Machine", sender_name="Trợ lý FoodGo", session_id=d.get("session_id", "langflow-default"))
'''


def _handle_str(obj: dict) -> str:
    return json.dumps(obj, separators=(", ", ": ")).replace('"', "œ")


def _make_custom_node(node_id: str, code: str, pos: tuple[int, int]) -> dict:
    cc = Component(_code=code)
    template, instance = build_custom_component_template(cc)
    comp_type = instance.__class__.__name__
    return {
        "id": node_id,
        "type": "genericNode",
        "position": {"x": pos[0], "y": pos[1]},
        "data": {
            "id": node_id,
            "type": comp_type,
            "node": template,
            "showNode": True,
        },
        "selected": False,
    }


def _make_edge(
    src_node: dict,
    src_name: str,
    tgt_node: dict,
    tgt_field: str,
) -> dict:
    src_id = src_node["id"]
    src_type = src_node["data"]["type"]
    out_meta = next(o for o in src_node["data"]["node"]["outputs"] if o["name"] == src_name)
    src_output_types = list(out_meta["types"])

    tgt_id = tgt_node["id"]
    in_meta = tgt_node["data"]["node"]["template"][tgt_field]
    tgt_input_types = list(in_meta.get("input_types") or [])
    tgt_field_type = in_meta.get("type", "other")

    src_handle = {
        "dataType": src_type,
        "id": src_id,
        "name": src_name,
        "output_types": src_output_types,
    }
    tgt_handle = {
        "fieldName": tgt_field,
        "id": tgt_id,
        "inputTypes": tgt_input_types,
        "type": tgt_field_type,
    }
    sh_str = _handle_str(src_handle)
    th_str = _handle_str(tgt_handle)
    return {
        "animated": False,
        "className": "",
        "data": {"sourceHandle": src_handle, "targetHandle": tgt_handle},
        "id": f"reactflow__edge-{src_id}{sh_str}-{tgt_id}{th_str}",
        "selected": False,
        "source": src_id,
        "sourceHandle": sh_str,
        "target": tgt_id,
        "targetHandle": th_str,
    }


def main() -> None:
    starter = Path(langflow.__file__).parent / "initial_setup" / "starter_projects" / "Simple Agent.json"
    base = json.loads(starter.read_text(encoding="utf-8"))

    ci = copy.deepcopy(next(n for n in base["data"]["nodes"] if n["data"]["type"] == "ChatInput"))
    co = copy.deepcopy(next(n for n in base["data"]["nodes"] if n["data"]["type"] == "ChatOutput"))

    ci_id = "ChatInput-FoodGo"
    ci["id"] = ci_id
    ci["data"]["id"] = ci_id
    ci["position"] = {"x": 0, "y": 200}

    co_id = "ChatOutput-FoodGo"
    co["id"] = co_id
    co["data"]["id"] = co_id
    co["position"] = {"x": 1650, "y": 200}

    gr_in = _make_custom_node("FoodGoInputGuardrail-01", INPUT_GUARDRAIL_CODE, (350, 120))
    tools_kb = _make_custom_node("FoodGoToolsAndKB-01", TOOLS_AND_KB_CODE, (350, 440))
    agent = _make_custom_node("FoodGoGeminiAgent-01", GEMINI_AGENT_CODE, (820, 220))
    gr_out = _make_custom_node("FoodGoOutputGuardrail-01", OUTPUT_GUARDRAIL_CODE, (1240, 220))

    edges = [
        _make_edge(ci, "message", gr_in, "user_message"),
        _make_edge(gr_in, "guardrail_result", agent, "guardrail_data"),
        _make_edge(tools_kb, "tools_config", agent, "tools_config"),
        _make_edge(agent, "agent_result", gr_out, "agent_result"),
        _make_edge(gr_out, "final_reply", co, "input_value"),
    ]

    flow = {
        "id": str(uuid.uuid4()),
        "name": "FoodGo OJT MVP (Gemini + 8 Mock Tools + Guardrails)",
        "description": "Flow Langflow 1.14.1 cho FoodGo OJT: GR đầu vào (G-01..G-04), Agent Gemini (đọc GEMINI_API_KEY từ .env), 3 skill (tim_quan, dat_lai_mon, dat_xe), 8 Mock API FastAPI, KB chờ mentor xác nhận, Memory phiên, GR đầu ra (G-05) và đối chiếu Trace.",
        "endpoint_name": "foodgo-ojt-mvp",
        "is_component": False,
        "last_tested_version": "1.14.1",
        "locked": False,
        "tags": ["foodgo", "ojt", "gemini", "guardrails"],
        "data": {
            "nodes": [ci, gr_in, tools_kb, agent, gr_out, co],
            "edges": edges,
            "viewport": {"x": 0, "y": 0, "zoom": 0.75},
        },
    }

    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUT_PATH.write_text(json.dumps(flow, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"GENERATED: {OUT_PATH} ({len(flow['data']['nodes'])} nodes, {len(flow['data']['edges'])} edges)")


if __name__ == "__main__":
    main()
