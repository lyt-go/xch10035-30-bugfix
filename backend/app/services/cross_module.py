"""跨模块业务编排：检测跨模块关系、生成关联数据和同步状态。"""
from __future__ import annotations

from typing import Any

from app.store import store


class CrossModuleOrchestrator:
    """跨模块业务规则引擎，在动作执行后被调用。"""

    # 跨模块数据链路定义
    CROSS_LINKS = [
        {
            "name": "古树登记触发首次生长监测",
            "source_module": "tree_register",
            "target_module": "growth_monitor",
            "source_status": "已建档",
            "auto_create": {
                "监测编号": "GROW-AUTO-{source_id}",
                "新梢长度": "待首次监测",
                "叶色评级": "待首次监测",
                "花果数量": 0,
                "病虫害等级": "待首次监测",
                "监测人": "系统自动",
                "监测日期": "待排期",
            },
        },
        {
            "name": "生长监测衰退关联养护方案",
            "source_module": "growth_monitor",
            "target_module": "conserve_plan",
            "source_status": "生长衰退",
            "auto_create": None,
            "link_field": "古树编号",
            "link_type": "关联养护需求",
        },
        {
            "name": "土壤检测养分不足关联施肥方案",
            "source_module": "soil_test",
            "target_module": "fertilizer_plan",
            "source_status": "养分不足",
            "auto_create": None,
            "link_field": "古树编号",
            "link_type": "关联施肥需求",
        },
        {
            "name": "病虫害防治关联古树风险评估",
            "source_module": "pest_control",
            "target_module": "risk_assess",
            "source_status": "已发现",
            "auto_create": None,
            "link_field": "古树编号",
            "link_type": "关联风险评估",
        },
        {
            "name": "空洞探测存在空洞关联支撑加固",
            "source_module": "cavity_detect",
            "target_module": "support_install",
            "source_status": "存在空洞",
            "auto_create": None,
            "link_field": "古树编号",
            "link_type": "需要支撑加固",
        },
        {
            "name": "根系受损关联养护方案",
            "source_module": "root_protect",
            "target_module": "conserve_plan",
            "source_status": "根系受损",
            "auto_create": None,
            "link_field": "古树编号",
            "link_type": "关联养护需求",
        },
        {
            "name": "树干测量停滞关联生长监测",
            "source_module": "trunk_measure",
            "target_module": "growth_monitor",
            "source_status": "增长停滞",
            "auto_create": None,
            "link_field": "古树编号",
            "link_type": "关联生长监测复核",
        },
        {
            "name": "叶片分析缺素关联施肥方案",
            "source_module": "leaf_analysis",
            "target_module": "fertilizer_plan",
            "source_status": "缺素症状",
            "auto_create": None,
            "link_field": "古树编号",
            "link_type": "需要施肥补充",
        },
        {
            "name": "灌溉记录干旱关联土壤检测",
            "source_module": "irrigation_log",
            "target_module": "soil_test",
            "source_status": "土壤干旱",
            "auto_create": None,
            "link_field": "古树编号",
            "link_type": "需要土壤复查",
        },
        {
            "name": "风险评估较高关联应急救护",
            "source_module": "risk_assess",
            "target_module": "emergency_rescue",
            "source_status": "风险较高",
            "auto_create": None,
            "link_field": "古树编号",
            "link_type": "需要应急救护方案",
        },
        {
            "name": "光照不足关联修剪记录",
            "source_module": "light_condition",
            "target_module": "pruning_record",
            "source_status": "光照不足",
            "auto_create": None,
            "link_field": "古树编号",
            "link_type": "需要疏枝修剪",
        },
        {
            "name": "应急救护后关联养护方案",
            "source_module": "emergency_rescue",
            "target_module": "conserve_plan",
            "source_status": "已救护",
            "auto_create": None,
            "link_field": "古树编号",
            "link_type": "需要制定恢复养护方案",
        },
    ]

    def get_cross_links_for_module(self, module: str) -> list[dict[str, Any]]:
        """返回某模块作为源或目标的跨模块链路。"""
        links = []
        for link in self.CROSS_LINKS:
            if link["source_module"] == module or link["target_module"] == module:
                links.append(link)
        return links

    def get_related_entries(self, module: str, tree_code: str) -> list[dict[str, Any]]:
        """根据古树编号查找其他模块中的相关记录。"""
        results: list[dict[str, Any]] = []
        for link in self.CROSS_LINKS:
            target_mod = None
            if link["source_module"] == module:
                target_mod = link["target_module"]
            elif link["target_module"] == module:
                target_mod = link["source_module"]
            if target_mod:
                for row in store.rows(target_mod):
                    row_tree_code = row.get("古树编号") or row.get("母树编号")
                    if row_tree_code == tree_code:
                        results.append({
                            "module": target_mod,
                            "link_name": link["name"],
                            "link_type": link.get("link_type", link["name"]),
                            "entry": row,
                        })
        return results

    def on_status_change(self, module: str, entry: dict[str, Any], new_status: str) -> list[dict[str, Any]]:
        """状态变更时触发跨模块联动，返回生成的关联条目。"""
        created: list[dict[str, Any]] = []
        for link in self.CROSS_LINKS:
            if link["source_module"] != module:
                continue
            if new_status != link["source_status"]:
                continue
            if link.get("auto_create"):
                tree_code = entry.get("古树编号", "")
                # 检查是否已存在自动生成的记录
                existing = [
                    r for r in store.rows(link["target_module"])
                    if r.get("古树编号") == tree_code and r.get("监测人") == "系统自动"
                ]
                if existing:
                    continue
                with store.edit(link["target_module"]):
                    rows = store.rows(link["target_module"])
                    new_id = max((int(r.get("id", 0)) for r in rows), default=0) + 1
                    new_entry = {
                        "id": new_id,
                        "status": list(link["auto_create"].get("_statuses", ["已监测"]))[0],
                        "pending": True,
                        "abnormal": False,
                    }
                    for field, value in link["auto_create"].items():
                        if isinstance(value, str):
                            new_entry[field] = value.format(source_id=entry["id"])
                        else:
                            new_entry[field] = value
                    new_entry["古树编号"] = tree_code
                    # Set the first status from the target module's statuses
                    new_entry["status"] = "已监测"
                    rows.append(new_entry)
                    created.append({
                        "module": link["target_module"],
                        "name": link["name"],
                        "entry": new_entry,
                    })
        return created

    def get_all_cross_links_summary(self) -> list[dict[str, Any]]:
        """获取所有跨模块关联概览。"""
        summary: list[dict[str, Any]] = []
        for link in self.CROSS_LINKS:
            source_rows = store.rows(link["source_module"])
            in_status = [r for r in source_rows if r.get("status") == link["source_status"]]
            tree_codes: set[str] = set()
            for r in in_status:
                tc = r.get("古树编号") or r.get("母树编号")
                if tc:
                    tree_codes.add(tc)
            has_link = 0
            for row in store.rows(link["target_module"]):
                tc = row.get("古树编号") or row.get("母树编号")
                if tc in tree_codes and not tc.startswith(link["target_module"].split("_")[0].upper()):
                    has_link += 1
            item: dict[str, Any] = {
                "name": link["name"],
                "source_module": link["source_module"],
                "target_module": link["target_module"],
                "source_count": len(in_status),
                "linked_count": has_link,
                "trigger_status": link["source_status"],
            }
            # 病虫害防治 → 风险评估 以有效关联回执为计数依据，避免控制确认后链路“消失”。
            if link["source_module"] == "pest_control" and link["target_module"] == "risk_assess":
                try:
                    from app.services.pest_handoff import RECEIPT_COL, RECEIPT_VALID, handoff

                    handoff.bootstrap()
                    receipts = store.rows(RECEIPT_COL)
                    item["receipt_count"] = len(receipts)
                    item["valid_receipt_count"] = sum(
                        1 for r in receipts if r.get("状态") == RECEIPT_VALID
                    )
                    item["cancelled_receipt_count"] = sum(
                        1 for r in receipts if r.get("状态") == "已取消"
                    )
                    item["association_basis"] = "有效关联回执"
                except Exception:  # noqa: BLE001 - 协同集合尚未初始化时不影响概览
                    pass
            summary.append(item)
        return summary

    def get_tree_cross_view(self, tree_code: str) -> dict[str, Any]:
        """获取某棵古树的跨模块全景视图。

        病虫害防治 ↔ 风险评估 链路以有效关联回执为准：即使 P2 已确认控制、
        触发状态不再匹配，已核验回执仍在全景中可追溯；回执被取消时显式呈现
        “已取消关联”，三个入口读同一份回执事实。
        """
        modules_data: dict[str, list[dict[str, Any]]] = {}
        for module_name in sorted(store.module_names()):
            entries = [
                r for r in store.rows(module_name)
                if (r.get("古树编号") or r.get("母树编号")) == tree_code
            ]
            if entries:
                modules_data[module_name] = entries

        # 收集跨模块关联
        links_found: list[dict[str, Any]] = []
        receipt_by_link: dict[tuple[str, str], list[dict[str, Any]]] = {}
        try:
            from app.services.pest_handoff import RECEIPT_COL, handoff

            handoff.bootstrap()
            for receipt in store.rows(RECEIPT_COL):
                if receipt.get("古树编号") != tree_code:
                    continue
                key = (receipt.get("来源模块", "pest_control"), receipt.get("目标模块", "risk_assess"))
                receipt_by_link.setdefault(key, []).append(receipt)
        except Exception:  # noqa: BLE001
            receipt_by_link = {}

        for link in self.CROSS_LINKS:
            source_entries = modules_data.get(link["source_module"], [])
            target_entries = modules_data.get(link["target_module"], [])
            receipts = receipt_by_link.get((link["source_module"], link["target_module"]), [])
            if receipts:
                # 有回执的链路：回执即关联凭据，按回执状态呈现，不随当前状态匹配而消失。
                for receipt in receipts:
                    links_found.append({
                        "name": link["name"],
                        "source_module": link["source_module"],
                        "target_module": link["target_module"],
                        "trigger_status": link["source_status"],
                        "type": link.get("link_type", link["name"]),
                        "source_count": len(source_entries),
                        "target_count": len(target_entries),
                        "association_basis": "关联回执",
                        "receipt_id": receipt.get("id"),
                        "receipt_no": receipt.get("回执编号"),
                        "receipt_status": receipt.get("状态"),
                        "location": receipt.get("虫害部位", ""),
                        "active": receipt.get("状态") == "有效",
                    })
                continue
            if source_entries and target_entries:
                status_match = any(e.get("status") == link["source_status"] for e in source_entries)
                if status_match:
                    links_found.append({
                        "name": link["name"],
                        "source_module": link["source_module"],
                        "target_module": link["target_module"],
                        "trigger_status": link["source_status"],
                        "type": link.get("link_type", link["name"]),
                        "source_count": len(source_entries),
                        "target_count": len(target_entries),
                        "association_basis": "状态匹配",
                        "receipt_status": None,
                        "active": True,
                    })

        return {
            "tree_code": tree_code,
            "module_count": len(modules_data),
            "modules": {k: len(v) for k, v in modules_data.items()},
            "cross_links": links_found,
            "total_entries": sum(len(v) for v in modules_data.values()),
        }


orchestrator = CrossModuleOrchestrator()