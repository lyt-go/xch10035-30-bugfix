"""风险评估领域服务：字段、状态和动作来自业务配置，数据处理骨架由基类复用。

风险员在风险评估记录上执行「接办」时，不直接改评估状态，而是凭该古树名下
**有效关联回执**向虫情协同域创建接办记录，并把最近接办摘要回挂到评估记录，
使风险评估页面的候选与接办都以回执为依据。
"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.services.pest_handoff import handoff
from app.store import store


class RiskAssessService(BaseModuleService):
    MODULE = "risk_assess"
    ENTITY = "评估记录"
    OPERATION_TERM = "确认可控"
    ACTION_HOLD = None
    LIST_FIELDS = ["评估编号", "古树编号", "倒伏风险", "折枝风险", "雷击风险", "风灾风险", "评估人", "评估日期"]
    REQUIRED_FIELDS = ["评估编号", "古树编号", "倒伏风险"]
    STATUS_ORDER = ["已评估", "风险可控", "风险较高", "已处置"]
    ACTION_RULES = {"确认可控": "风险可控", "标记风险": "风险较高", "处置完成": "已处置"}
    NEGATIVE_ACTIONS = []

    def run_action(self, entry_id: int, action: str, remark: str | None = None) -> tuple[dict[str, Any] | None, str]:
        if action == "接办":
            return self._accept_from_risk_entry(entry_id, remark or "")
        return super().run_action(entry_id, action, remark)

    def _accept_from_risk_entry(self, entry_id: int, remark: str) -> tuple[dict[str, Any] | None, str]:
        risk = store.find(self.MODULE, entry_id)
        if risk is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        tree_code = risk.get("古树编号", "")
        receipts = handoff.list_receipts(tree_code=tree_code)
        valid = [r for r in receipts if r.get("状态") == "有效"]
        if not valid:
            return None, f"风险评估 {risk.get('评估编号')} 所在古树 {tree_code} 没有有效关联回执，不能接办虫情"
        # 优先接办当前仍可办理的回执（候选读模型会过滤已控制无新证据的部位）。
        candidates = handoff.list_candidates(tree_code=tree_code)["items"]
        candidate_receipt_ids = {c["回执ID"] for c in candidates if c.get("可办理")}
        target = next((r for r in reversed(valid) if r["id"] in candidate_receipt_ids), valid[-1])
        payload: dict[str, Any] = {"receipt_id": target["id"], "officer": risk.get("评估人") or "风险员"}
        if remark:
            payload["remark"] = remark
        result = handoff.accept(payload)
        if not result.get("ok"):
            return None, result.get("message", "接办失败")
        acc = result["acceptance"]
        # 把接办摘要回挂到评估记录（只增字段，不改评估状态机）。
        with store.edit(self.MODULE):
            rows = store.rows(self.MODULE)
            for row in rows:
                if int(row["id"]) == int(entry_id):
                    row["最近接办编号"] = acc.get("接办编号")
                    row["last_acceptance_no"] = acc.get("接办编号")
                    row["最近接办状态"] = acc.get("状态")
                    row["last_acceptance_status"] = acc.get("状态")
                    row["最近接办范围"] = acc.get("接办范围")
                    row["last_acceptance_scope"] = acc.get("接办范围")
                    break
        augmented = dict(store.find(self.MODULE, entry_id) or risk)
        augmented["接办记录"] = acc
        message = f"风险评估已凭有效回执 {target.get('回执编号')} 接办：{result.get('message')}"
        return augmented, message
