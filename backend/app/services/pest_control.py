"""病虫害防治领域服务：字段、状态和动作来自业务配置，数据处理骨架由基类复用。

P2（PEST-0002）确认控制后，跨入口一致性由 ``pest_handoff`` 协同服务保证：
确认控制会对账同部位在途接办；原防治班可在本记录上办理下一轮检查，
风险侧回写的复核结果也挂在防治记录上供原班查看。
"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.services.pest_handoff import handoff


class PestControlService(BaseModuleService):
    MODULE = "pest_control"
    ENTITY = "防治记录"
    OPERATION_TERM = "开始防治"
    ACTION_HOLD = None
    LIST_FIELDS = ["防治编号", "古树编号", "害虫种类", "危害程度", "防治方法", "用药记录", "防治人", "防治日期"]
    REQUIRED_FIELDS = ["防治编号", "古树编号", "害虫种类"]
    STATUS_ORDER = ["已发现", "防治中", "已控制", "反复发生"]
    ACTION_RULES = {"开始防治": "防治中", "确认控制": "已控制", "标记反复": "反复发生"}
    NEGATIVE_ACTIONS = []

    # 不走通用状态机、由协同域处理的动作。
    HANDOFF_ACTIONS = {"办理下轮检查"}
    CORRECTION_ACTIONS = {"复查更正", "送达复查更正", "提交复查更正", "复查更正送达"}

    def run_action(self, entry_id: int, action: str, remark: str | None = None) -> tuple[dict[str, Any] | None, str]:
        if action in self.HANDOFF_ACTIONS:
            if action == "办理下轮检查":
                return handoff.arrange_next_round(entry_id, remark=remark or "")
            return None, f"动作「{action}」不属于{self.MODULE}可执行范围"

        if action in self.CORRECTION_ACTIONS:
            result = handoff.add_correction({
                "pest_id": entry_id,
                "conclusion": "需要处理",
                "evidence": remark or "",
                "reporter": "巡护员",
            })
            if not result.get("ok"):
                return None, result.get("message", "复查更正登记失败")
            return result["correction"], result.get("message", "复查更正已送达")

        result = super().run_action(entry_id, action, remark)
        entry, _message = result
        if entry is None:
            return result
        if action == "确认控制":
            handoff.on_pest_controlled(entry)
        elif action == "开始防治":
            handoff.on_pest_started(entry)
        return result
