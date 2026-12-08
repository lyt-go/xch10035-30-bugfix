"""P2 虫情跨入口协同领域服务。

三个入口（病虫害防治列表、风险评估候选、运营概览古树全景）曾经各自按
“古树编号 + 状态匹配”猜测关联，导致 P2 确认控制后风险候选仍残留、全景链路
又凭空消失。本服务引入**有效关联回执**作为跨模块接续处置的唯一凭据，并把
接办、复查更正、出工、复核结果、重开核对全部落到可追溯的台账上。

业务不变量：

1. 风险候选只收录“有效回执 + 当前仍有现患依据”的部位；已控制且没有同部位
   新现患复查更正的记录，不得作为未处置虫情重新进入候选。
2. 从有效回执接办时，接办记录必须写明实际会复核的虫情范围；复核结果回写
   防治记录，供原防治班查看并办理下一轮检查。
3. 同一虫害部位同时至多一个“可执行”接办（已接办/已出工/复核中）。
4. 控制先确认会把尚未出工的原接办置为“已终止”并写明终止原因；断线重开
   原接办时，只有凭同部位新现患更正才能核对“沿用原出工 / 重新受理”，
   不会把控制后的旧资格直接恢复。
5. 谁接单、谁出工、谁确认控制、谁送达更正，全部写入事件台账，历史可查。
"""
from __future__ import annotations

import threading
import unicodedata
from datetime import datetime
from typing import Any

from app.store import store

# 工作流独立集合（不进入 SEED_ROWS，因此 /api/health 与 /api/overview 的 20 模块契约不变）。
RECEIPT_COL = "handoff_receipt"
ACCEPT_COL = "handoff_acceptance"
CORRECTION_COL = "handoff_correction"
EVENT_COL = "handoff_event"

RECEIPT_VALID = "有效"
RECEIPT_CANCELLED = "已取消"

ACC_ACCEPTED = "已接办"
ACC_DISPATCHED = "已出工"
ACC_REVIEWING = "复核中"
ACC_DONE = "已完成"
ACC_TERMINATED = "已终止"
EXECUTABLE_STATUSES = (ACC_ACCEPTED, ACC_DISPATCHED, ACC_REVIEWING)

CORR_SUBMITTED = "已提交"
CORR_VERIFIED = "已核验"
NEED_HANDLE = "需要处理"
NO_NEED = "无需处理"

# 进程内串行化所有协同写操作；SQLite BEGIN IMMEDIATE 再保证跨连接落库顺序。
_LOCK = threading.RLock()


def now_text() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def today_text() -> str:
    return datetime.now().strftime("%Y-%m-%d")


def normalize_location(text: Any) -> str:
    """部位键归一：NFKC 后去掉所有空白，便于“同一虫害部位”比对。"""
    if text is None:
        return ""
    value = unicodedata.normalize("NFKC", str(text))
    return "".join(value.split())


def pick(payload: dict[str, Any], *keys: str, default: Any = None) -> Any:
    """按多种可能的字段名取参数，兼容中文契约与英文别名。"""
    for key in keys:
        if key in payload and payload[key] not in (None, ""):
            return payload[key]
    return default


class PestHandoffService:
    """关联回执 + 风险接办 + 复查更正 + 出工台账的编排器。"""

    def __init__(self) -> None:
        self._bootstrapped = False

    # ------------------------------------------------------------------
    # 基础持久化辅助
    # ------------------------------------------------------------------
    def _next_id(self, col: str) -> int:
        rows = store.rows(col)
        return max((int(r.get("id", 0)) for r in rows), default=0) + 1

    def _insert(self, col: str, row: dict[str, Any]) -> dict[str, Any]:
        with store.edit(col):
            rows = store.rows(col)
            row["id"] = max((int(r.get("id", 0)) for r in rows), default=0) + 1
            rows.append(row)
        return row

    def _update(self, col: str, row_id: int, mutate) -> dict[str, Any] | None:
        with store.edit(col):
            rows = store.rows(col)
            for row in rows:
                if int(row.get("id", 0)) == int(row_id):
                    mutate(row)
                    return row
        return None

    def _log_event(
        self,
        event_type: str,
        *,
        actor: str = "系统",
        role: str = "",
        detail: str = "",
        pest_id: int | None = None,
        receipt_id: int | None = None,
        acceptance_id: int | None = None,
        correction_id: int | None = None,
        location_key: str = "",
    ) -> dict[str, Any]:
        at = now_text()
        event = {
            "时间": at,
            "类型": event_type,
            "角色": role,
            "操作人": actor or "系统",
            "详情": detail,
            "防治记录ID": pest_id,
            "回执ID": receipt_id,
            "接办ID": acceptance_id,
            "更正ID": correction_id,
            "部位键": location_key,
            # 英文别名，与全系统行契约保持一致
            "at": at,
            "type": event_type,
            "actor": actor or "系统",
            "role_en": role,
            "detail": detail,
            "pest_id": pest_id,
            "receipt_id": receipt_id,
            "acceptance_id": acceptance_id,
            "correction_id": correction_id,
            "location_key": location_key,
        }
        return self._insert(EVENT_COL, event)

    @staticmethod
    def _sync_status(row: dict[str, Any], status: str) -> None:
        """状态双写：中文 ``状态`` 与全系统通用的顶层 ``status`` 保持同步。"""
        row["状态"] = status
        row["status"] = status

    # ------------------------------------------------------------------
    # 引导：为存量/种子防治记录补齐已核验的有效关联回执（幂等、可追溯）
    # ------------------------------------------------------------------
    def bootstrap(self) -> None:
        with _LOCK:
            if self._bootstrapped:
                return
            receipts = store.rows(RECEIPT_COL)
            existing = {int(r.get("来源记录ID", 0)) for r in receipts}
            for pest in store.rows("pest_control"):
                pest_id = int(pest["id"])
                if pest_id in existing:
                    continue
                location = pest.get("虫害部位") or f"{pest.get('防治编号', f'PEST-{pest_id}')} 登记虫害部位"
                receipt = self._build_receipt(
                    pest,
                    location,
                    status=RECEIPT_VALID,
                    verified=True,
                    actor="系统核验",
                    remark="存量防治记录经核验后建立的有效关联回执，旧关联保留可追溯",
                )
                self._insert(RECEIPT_COL, receipt)
                self._log_event(
                    "回执核验签发",
                    actor="系统核验",
                    role="系统",
                    detail=f"为防治记录 {pest.get('防治编号')} 建立有效关联回执 {receipt['回执编号']}",
                    pest_id=pest_id,
                    receipt_id=receipt["id"],
                    location_key=receipt["部位键"],
                )
            self._bootstrapped = True

    def _build_receipt(
        self,
        pest: dict[str, Any],
        location: str,
        *,
        status: str = RECEIPT_VALID,
        verified: bool = False,
        actor: str = "风险员",
        remark: str = "",
        replaced_by: int | None = None,
    ) -> dict[str, Any]:
        tree_code = pest.get("古树编号", "")
        tree = self._find_tree(tree_code)
        risk = self._find_risk_for_tree(tree_code)
        location_key = self.make_location_key(pest["id"], tree_code, location)
        seq = self._next_id(RECEIPT_COL)
        receipt_no = f"HL-{seq:04d}"
        issued_at = now_text()
        return {
            "回执编号": receipt_no,
            "状态": status,
            "status": status,
            "核验状态": "已核验" if verified else "待核验",
            "来源模块": "pest_control",
            "source_module": "pest_control",
            "来源记录ID": int(pest["id"]),
            "source_id": int(pest["id"]),
            "来源编号": pest.get("防治编号", ""),
            "source_code": pest.get("防治编号", ""),
            "目标模块": "risk_assess",
            "target_module": "risk_assess",
            "目标评估ID": int(risk["id"]) if risk else None,
            "target_risk_id": int(risk["id"]) if risk else None,
            "目标评估编号": risk.get("评估编号", "") if risk else "",
            "古树编号": tree_code,
            "tree_code": tree_code,
            "古树名称": (tree or {}).get("树种名称", ""),
            "tree_name": (tree or {}).get("树种名称", ""),
            "害虫种类": pest.get("害虫种类", ""),
            "pest_species": pest.get("害虫种类", ""),
            "虫害部位": str(location or ""),
            "location": str(location or ""),
            "部位键": location_key,
            "location_key": location_key,
            "核验人": actor if verified else "",
            "verified_by": actor if verified else "",
            "签发人": actor,
            "issued_by": actor,
            "签发时间": issued_at,
            "issued_at": issued_at,
            "核验时间": issued_at if verified else "",
            "verified_at": issued_at if verified else "",
            "取消原因": "",
            "cancelled_reason": "",
            "取消时间": "",
            "cancelled_at": "",
            "替代回执ID": replaced_by,
            "replaced_by": replaced_by,
            "备注": remark,
            "remark": remark,
            "receipt_no": receipt_no,
            "verified": bool(verified),
        }

    # ------------------------------------------------------------------
    # 解析辅助
    # ------------------------------------------------------------------
    @staticmethod
    def make_location_key(pest_id: Any, tree_code: str, location: Any) -> str:
        loc = normalize_location(location) or "__primary__"
        return f"{tree_code or 'TREE-?'}|PEST-{int(pest_id) if str(pest_id).isdigit() else pest_id}|{loc}"

    def _find_tree(self, tree_code: str) -> dict[str, Any] | None:
        return next(
            (r for r in store.rows("tree_register") if r.get("古树编号") == tree_code),
            None,
        )

    def _find_risk_for_tree(self, tree_code: str) -> dict[str, Any] | None:
        rows = [r for r in store.rows("risk_assess") if r.get("古树编号") == tree_code]
        return rows[-1] if rows else None

    def resolve_pest(
        self,
        *,
        pest_id: Any = None,
        pest_code: str | None = None,
        tree_code: str | None = None,
    ) -> dict[str, Any] | None:
        rows = store.rows("pest_control")
        if pest_id is not None and str(pest_id) != "":
            if str(pest_id).isdigit():
                found = next((r for r in rows if int(r["id"]) == int(pest_id)), None)
                if found:
                    return found
            found = next(
                (r for r in rows if str(r.get("防治编号")) == str(pest_id)), None
            )
            if found:
                return found
        if pest_code:
            found = next((r for r in rows if r.get("防治编号") == pest_code), None)
            if found:
                return found
        if tree_code:
            same = [r for r in rows if r.get("古树编号") == tree_code]
            if same:
                # P2 场景默认取编号最小的同一棵树防治记录
                return sorted(same, key=lambda r: int(r.get("id", 0)))[0]
        return None

    def get_receipt(self, receipt_id: int) -> dict[str, Any] | None:
        return next(
            (r for r in store.rows(RECEIPT_COL) if int(r["id"]) == int(receipt_id)),
            None,
        )

    def get_acceptance(self, acc_id: int) -> dict[str, Any] | None:
        return next(
            (r for r in store.rows(ACCEPT_COL) if int(r["id"]) == int(acc_id)),
            None,
        )

    def get_correction(self, corr_id: int) -> dict[str, Any] | None:
        return next(
            (r for r in store.rows(CORRECTION_COL) if int(r["id"]) == int(corr_id)),
            None,
        )

    def _receipts_for_pest(self, pest_id: int) -> list[dict[str, Any]]:
        return [
            r for r in store.rows(RECEIPT_COL)
            if int(r.get("来源记录ID", -1)) == int(pest_id)
        ]

    def _corrections_for_location(
        self, pest_id: int, location: str | None = None, location_key: str | None = None
    ) -> list[dict[str, Any]]:
        out = []
        for c in store.rows(CORRECTION_COL):
            if int(c.get("防治记录ID", -1)) != int(pest_id):
                continue
            if location_key and c.get("部位键") == location_key:
                out.append(c)
                continue
            if location is not None and normalize_location(c.get("虫害部位")) == normalize_location(location):
                out.append(c)
        return sorted(out, key=lambda c: int(c.get("id", 0)))

    def _latest_effective_correction(
        self, pest_id: int, location: str | None = None, location_key: str | None = None
    ) -> dict[str, Any] | None:
        """同部位最新一条“需要处理且带新现患证据”的复查更正。"""
        candidates = self._corrections_for_location(pest_id, location, location_key)
        for corr in reversed(candidates):
            if corr.get("更正结论") == NEED_HANDLE and corr.get("有新现患证据"):
                return corr
        return None

    def _acceptances_for_key(self, location_key: str) -> list[dict[str, Any]]:
        return [
            a for a in store.rows(ACCEPT_COL)
            if a.get("部位键") == location_key
        ]

    def _executable_acceptance(self, location_key: str) -> dict[str, Any] | None:
        actives = [
            a for a in self._acceptances_for_key(location_key)
            if a.get("状态") in EXECUTABLE_STATUSES
        ]
        return sorted(actives, key=lambda a: int(a.get("id", 0)))[-1] if actives else None

    def _has_dispatch(self, acc: dict[str, Any]) -> bool:
        if str(acc.get("出工人") or "").strip():
            return True
        return any(
            int(e.get("接办ID") or 0) == int(acc["id"]) and e.get("类型") == "出工派工"
            for e in store.rows(EVENT_COL)
        )

    # ------------------------------------------------------------------
    # 关联回执
    # ------------------------------------------------------------------
    def issue_receipt(self, payload: dict[str, Any]) -> dict[str, Any]:
        with _LOCK:
            self.bootstrap()
            pest = self.resolve_pest(
                pest_id=pick(payload, "pest_id", "防治记录ID", "source_id"),
                pest_code=pick(payload, "pest_code", "防治编号"),
                tree_code=pick(payload, "tree_code", "古树编号"),
            )
            if pest is None:
                return {"ok": False, "message": "未找到对应的病虫害防治记录，无法签发关联回执"}
            location = pick(payload, "location", "虫害部位", "部位") or pest.get("虫害部位") or ""
            actor = pick(payload, "actor", "operator", "签发人") or "风险员"
            location_key = self.make_location_key(pest["id"], pest.get("古树编号", ""), location)

            # 幂等：同防治记录 + 同部位已有有效回执则直接返回。
            for receipt in self._receipts_for_pest(int(pest["id"])):
                if receipt.get("状态") == RECEIPT_VALID and receipt.get("部位键") == location_key:
                    return {
                        "ok": True,
                        "message": f"有效关联回执 {receipt['回执编号']} 已存在，接续处置以该回执为依据",
                        "receipt": receipt,
                        "duplicated": True,
                    }

            receipt = self._build_receipt(
                pest, location, verified=False, actor=actor,
                remark=pick(payload, "remark", "备注") or "风险侧申请签发关联回执",
            )
            self._insert(RECEIPT_COL, receipt)
            self._log_event(
                "回执签发", actor=actor, role="风险员",
                detail=f"签发有效关联回执 {receipt['回执编号']}（{pest.get('防治编号')} / {location or '默认部位'}）",
                pest_id=int(pest["id"]), receipt_id=receipt["id"],
                location_key=location_key,
            )
            return {"ok": True, "message": f"已签发有效关联回执 {receipt['回执编号']}", "receipt": receipt}

    def list_receipts(
        self,
        *,
        status: str | None = None,
        pest_id: int | None = None,
        tree_code: str | None = None,
    ) -> list[dict[str, Any]]:
        self.bootstrap()
        rows = list(store.rows(RECEIPT_COL))
        if status:
            rows = [r for r in rows if r.get("状态") == status]
        if pest_id is not None:
            rows = [r for r in rows if int(r.get("来源记录ID", -1)) == int(pest_id)]
        if tree_code:
            rows = [r for r in rows if r.get("古树编号") == tree_code]
        return sorted(rows, key=lambda r: int(r.get("id", 0)))

    def cancel_receipt(self, receipt_id: int, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        with _LOCK:
            self.bootstrap()
            receipt = self.get_receipt(receipt_id)
            if receipt is None:
                return {"ok": False, "message": f"关联回执 {receipt_id} 不存在", "not_found": True}
            if receipt.get("状态") == RECEIPT_CANCELLED:
                return {"ok": False, "message": f"回执 {receipt['回执编号']} 已是取消状态"}
            payload = payload or {}
            reason = pick(payload, "reason", "取消原因", "remark") or "关联取消"
            actor = pick(payload, "actor", "operator") or "运营管理员"

            def mutate(row: dict[str, Any]) -> None:
                self._sync_status(row, RECEIPT_CANCELLED)
                row["取消原因"] = reason
                row["cancelled_reason"] = reason
                row["取消时间"] = now_text()
                row["cancelled_at"] = row["取消时间"]
                row["取消人"] = actor

            updated = self._update(RECEIPT_COL, receipt_id, mutate)
            self._log_event(
                "回执取消", actor=actor, role="运营",
                detail=f"关联回执 {updated['回执编号']} 取消：{reason}",
                pest_id=int(updated["来源记录ID"]), receipt_id=receipt_id,
                location_key=updated.get("部位键", ""),
            )
            # 回执失效后，其名下仍可执行的接办失去依据，一并终止（旧记录保留可查）。
            terminated: list[dict[str, Any]] = []
            for acc in store.rows(ACCEPT_COL):
                if int(acc.get("回执ID", 0)) != int(receipt_id):
                    continue
                if acc.get("状态") not in EXECUTABLE_STATUSES:
                    continue
                reason_text = f"关联回执 {updated['回执编号']} 已取消（{reason}），接办失去有效依据"

                def terminate(row: dict[str, Any], _reason: str = reason_text) -> None:
                    self._sync_status(row, ACC_TERMINATED)
                    row["终止原因"] = _reason
                    row["termination_reason"] = _reason
                    row["终止时间"] = now_text()
                    row["terminated_at"] = row["终止时间"]

                self._update(ACCEPT_COL, int(acc["id"]), terminate)
                self._log_event(
                    "接办因回执取消终止", actor=actor, role="系统",
                    detail=f"接办 {acc.get('接办编号')} 终止：{reason_text}",
                    pest_id=int(acc.get("防治记录ID", 0)), receipt_id=receipt_id,
                    acceptance_id=int(acc["id"]), location_key=acc.get("部位键", ""),
                )
                terminated.append(acc)
            return {
                "ok": True,
                "message": f"关联回执 {updated['回执编号']} 已取消，相关入口将同步显示取消关联",
                "receipt": updated,
                "terminated_acceptances": terminated,
            }

    # ------------------------------------------------------------------
    # 风险候选读模型（风险评估页面“可办理候选”的唯一来源）
    # ------------------------------------------------------------------
    def list_candidates(
        self, *, tree_code: str | None = None, include_non_actionable: bool = False
    ) -> dict[str, Any]:
        with _LOCK:
            self.bootstrap()
            items: list[dict[str, Any]] = []
            for receipt in sorted(store.rows(RECEIPT_COL), key=lambda r: int(r.get("id", 0))):
                if tree_code and receipt.get("古树编号") != tree_code:
                    continue
                pest = store.find("pest_control", int(receipt["来源记录ID"]))
                corr = self._latest_effective_correction(
                    int(receipt["来源记录ID"]),
                    location=receipt.get("虫害部位"),
                    location_key=receipt.get("部位键"),
                )
                active_acc = self._executable_acceptance(receipt["部位键"])
                latest_acc = self._latest_acceptance_for_key(receipt["部位键"])

                controlled = bool(pest and pest.get("status") == "已控制")
                has_new_evidence = corr is not None
                excluded_reason = ""
                if receipt.get("状态") != RECEIPT_VALID:
                    excluded_reason = f"关联回执状态为「{receipt.get('状态')}」"
                elif controlled and not has_new_evidence:
                    excluded_reason = "防治记录已确认控制，且无同部位新的现患复查更正，不得作为未处置虫情"

                if excluded_reason and not include_non_actionable:
                    continue

                if active_acc is not None:
                    candidate_state = active_acc.get("状态", ACC_ACCEPTED)
                    next_action = "continue"
                elif controlled and has_new_evidence:
                    candidate_state = "复查更正待重开"
                    next_action = "reopen_original"
                elif pest and pest.get("status") in ("已发现", "防治中", "反复发生"):
                    candidate_state = "可办理"
                    next_action = "accept"
                elif controlled:
                    candidate_state = "已控制无新现患"
                    next_action = "none"
                else:
                    candidate_state = pest.get("status", "未知") if pest else "防治记录缺失"
                    next_action = "none"

                item = {
                    # 中文业务字段（与全系统行风格一致，便于页面/测试直接断言）
                    "候选ID": receipt["id"],
                    "候选状态": candidate_state,
                    "可办理": not excluded_reason and next_action in ("accept", "reopen_original", "continue"),
                    "建议动作": next_action,
                    "排除原因": excluded_reason,
                    "回执编号": receipt.get("回执编号"),
                    "回执状态": receipt.get("状态"),
                    "回执ID": receipt["id"],
                    "古树编号": receipt.get("古树编号"),
                    "古树名称": receipt.get("古树名称"),
                    "防治记录ID": receipt.get("来源记录ID"),
                    "防治编号": receipt.get("来源编号"),
                    "害虫种类": receipt.get("害虫种类"),
                    "虫害部位": receipt.get("虫害部位"),
                    "部位键": receipt.get("部位键"),
                    "当前防治状态": pest.get("status") if pest else "",
                    "防治人": (pest or {}).get("防治人", ""),
                    "最新复查更正": self._correction_summary(corr) if corr else None,
                    "当前接办": self._acceptance_summary(active_acc) if active_acc else (
                        self._acceptance_summary(latest_acc) if latest_acc else None
                    ),
                    "可重开接办": self._reopenable_acceptance(receipt["部位键"], corr),
                    # 英文别名，方便不同调用方
                    "receipt_id": receipt["id"],
                    "pest_id": receipt.get("来源记录ID"),
                    "tree_code": receipt.get("古树编号"),
                    "location": receipt.get("虫害部位"),
                    "candidate_state": candidate_state,
                    "actionable": not excluded_reason,
                }
                items.append(item)
            return {"ok": True, "items": items, "total": len(items)}

    def _latest_acceptance_for_key(self, location_key: str) -> dict[str, Any] | None:
        rows = self._acceptances_for_key(location_key)
        return sorted(rows, key=lambda a: int(a.get("id", 0)))[-1] if rows else None

    def _reopenable_acceptance(
        self, location_key: str, corr: dict[str, Any] | None
    ) -> dict[str, Any] | None:
        """更正带来新现患时，找到应核对的原接办（最近一条已终止且由控制导致）。"""
        if corr is None:
            return None
        rows = [
            a for a in self._acceptances_for_key(location_key)
            if a.get("状态") == ACC_TERMINATED
        ]
        rows = sorted(rows, key=lambda a: int(a.get("id", 0)))
        return self._acceptance_summary(rows[-1]) if rows else None

    @staticmethod
    def _correction_summary(corr: dict[str, Any]) -> dict[str, Any]:
        return {
            "更正ID": corr["id"],
            "更正编号": corr.get("更正编号"),
            "更正结论": corr.get("更正结论"),
            "新现患证据": corr.get("新现患证据"),
            "有新现患证据": bool(corr.get("有新现患证据")),
            "巡护员": corr.get("巡护员"),
            "更正日期": corr.get("更正日期"),
        }

    @staticmethod
    def _acceptance_summary(acc: dict[str, Any]) -> dict[str, Any]:
        return {
            "接办ID": acc["id"],
            "接办编号": acc.get("接办编号"),
            "状态": acc.get("状态"),
            "风险员": acc.get("风险员"),
            "出工人": acc.get("出工人", ""),
            "终止原因": acc.get("终止原因", ""),
            "重开次数": int(acc.get("重开次数", 0)),
        }

    # ------------------------------------------------------------------
    # 复查更正（巡护员）
    # ------------------------------------------------------------------
    def add_correction(self, payload: dict[str, Any]) -> dict[str, Any]:
        with _LOCK:
            self.bootstrap()
            pest = self.resolve_pest(
                pest_id=pick(payload, "pest_id", "防治记录ID", "source_id"),
                pest_code=pick(payload, "pest_code", "防治编号"),
                tree_code=pick(payload, "tree_code", "古树编号"),
            )
            if pest is None:
                return {"ok": False, "message": "复查更正必须关联到有效的病虫害防治记录（如 PEST-0002 / P2）"}

            receipt = self._latest_receipt_for_pest(int(pest["id"]))
            location = (
                pick(payload, "location", "虫害部位", "部位")
                or (receipt.get("虫害部位") if receipt else None)
                or pest.get("虫害部位")
                or ""
            )
            location_key = pick(payload, "location_key", "部位键") or self.make_location_key(
                pest["id"], pest.get("古树编号", ""), location
            )
            raw_conclusion = str(pick(payload, "conclusion", "更正结论", "结论") or NEED_HANDLE).strip()
            conclusion = NEED_HANDLE if ("需要" in raw_conclusion and "无需" not in raw_conclusion) or raw_conclusion in ("需处理", "继续处置", "仍需处理") else (
                NO_NEED if ("无需" in raw_conclusion or "不需" in raw_conclusion or raw_conclusion == "无") else NEED_HANDLE
            )
            evidence = str(pick(payload, "evidence", "新现患证据", "现患证据", "证据") or "").strip()
            explicit_flag = pick(payload, "has_new_evidence", "有新现患证据")
            if explicit_flag is None:
                has_evidence = bool(evidence) and conclusion == NEED_HANDLE
            else:
                has_evidence = bool(explicit_flag)
            reporter = pick(payload, "reporter", "巡护员", "报告人", "operator", "actor") or "李巡护"
            corr_date = pick(payload, "correction_date", "更正日期") or today_text()

            seq = self._next_id(CORRECTION_COL)
            correction_no = f"GZ-{seq:04d}"
            correction_status = CORR_VERIFIED if pick(payload, "verified", "已核验", default=True) else CORR_SUBMITTED
            correction = {
                "更正编号": correction_no,
                "correction_no": correction_no,
                "状态": correction_status,
                "status": correction_status,
                "防治记录ID": int(pest["id"]),
                "pest_id": int(pest["id"]),
                "防治编号": pest.get("防治编号", ""),
                "pest_code": pest.get("防治编号", ""),
                "古树编号": pest.get("古树编号", ""),
                "tree_code": pest.get("古树编号", ""),
                "虫害部位": str(location or ""),
                "location": str(location or ""),
                "部位键": location_key,
                "location_key": location_key,
                "巡护员": reporter,
                "reporter": reporter,
                "更正结论": conclusion,
                "conclusion": conclusion,
                "新现患证据": evidence,
                "evidence": evidence,
                "有新现患证据": has_evidence,
                "has_new_evidence": has_evidence,
                "更正日期": corr_date,
                "correction_date": corr_date,
                "备注": str(pick(payload, "remark", "备注") or ""),
                "remark": str(pick(payload, "remark", "备注") or ""),
                "送达时间": now_text(),
                "submitted_at": now_text(),
            }
            self._insert(CORRECTION_COL, correction)
            self._log_event(
                "复查更正送达", actor=reporter, role="巡护员",
                detail=(
                    f"巡护员 {reporter} 送达 {pest.get('防治编号')} 同部位复查更正 {correction['更正编号']}："
                    f"{conclusion}；新现患证据：{evidence or '（未填写）'}"
                ),
                pest_id=int(pest["id"]),
                receipt_id=receipt["id"] if receipt else None,
                correction_id=correction["id"],
                location_key=location_key,
            )
            # 回执上留最新更正指针（不改变回执有效性）。
            if receipt is not None:
                self._update(RECEIPT_COL, receipt["id"], lambda r: r.update({"最新更正ID": correction["id"]}))
            message = (
                f"复查更正 {correction['更正编号']} 已登记：同部位{conclusion}"
                + ("，构成新的现患依据" if has_evidence else "，但缺少新现患证据")
            )
            return {"ok": True, "message": message, "correction": correction}

    def list_corrections(
        self, *, pest_id: int | None = None, tree_code: str | None = None
    ) -> list[dict[str, Any]]:
        self.bootstrap()
        rows = list(store.rows(CORRECTION_COL))
        if pest_id is not None:
            rows = [c for c in rows if int(c.get("防治记录ID", -1)) == int(pest_id)]
        if tree_code:
            rows = [c for c in rows if c.get("古树编号") == tree_code]
        return sorted(rows, key=lambda c: int(c.get("id", 0)))

    # ------------------------------------------------------------------
    # 接办（风险员从有效关联回执接单）
    # ------------------------------------------------------------------
    def accept(self, payload: dict[str, Any]) -> dict[str, Any]:
        with _LOCK:
            self.bootstrap()
            receipt = self._resolve_receipt_for_accept(payload)
            if isinstance(receipt, dict) and receipt.get("_error"):
                return {"ok": False, "message": receipt["_error"]}
            if receipt is None:
                # 没有回执时按 pest 信息补签一张，保证“凭有效回执接办”。
                issued = self.issue_receipt(payload)
                if not issued["ok"]:
                    return issued
                receipt = issued["receipt"]
            if receipt.get("状态") != RECEIPT_VALID:
                return {
                    "ok": False,
                    "message": f"关联回执 {receipt.get('回执编号')} 已{receipt.get('状态')}，不能据此接办；请先重新核验有效关联",
                }

            pest = store.find("pest_control", int(receipt["来源记录ID"]))
            if pest is None:
                return {"ok": False, "message": "回执指向的防治记录不存在，无法接办"}

            location = pick(payload, "location", "虫害部位", "部位") or receipt.get("虫害部位") or ""
            location_key = self.make_location_key(pest["id"], receipt.get("古树编号", ""), location)
            # 以回执部位键为准做并发去重，避免客户端传入不同写法造成两个复核。
            location_key = receipt.get("部位键") or location_key

            existing = self._executable_acceptance(location_key)
            if existing is not None:
                return {
                    "ok": True,
                    "message": f"同一虫害部位已有可执行复核接办 {existing['接办编号']}（{existing['状态']}），不重复受理",
                    "acceptance": existing,
                    "duplicated": True,
                    "decision": "existing_active",
                }

            officer = (
                pick(payload, "officer", "风险员", "assignee", "actor", "operator")
                or (self._find_risk_for_tree(receipt.get("古树编号", "")) or {}).get("评估人")
                or "风险员"
            )
            scope_override = pick(payload, "scope", "review_scope", "复核范围", "接办范围", "虫情范围")
            corr = self._latest_effective_correction(
                int(pest["id"]), location=receipt.get("虫害部位"), location_key=location_key
            )

            controlled = pest.get("status") == "已控制"
            new_evidence = corr is not None

            seq = self._next_id(ACCEPT_COL)
            acceptance_no = f"ACC-{seq:04d}"
            default_scope = (
                f"实际复核虫情范围：{receipt.get('古树编号')} {receipt.get('古树名称','')}，"
                f"{receipt.get('害虫种类')}，部位「{receipt.get('虫害部位')}」；"
                f"核对卵块/虫态残留与新发生危害范围，并与防治记录 {pest.get('防治编号')} 比对。"
            )
            scope_text = str(scope_override).strip() if scope_override else default_scope
            if corr is not None and not scope_override:
                scope_text += f" 本次含巡护更正 {corr['更正编号']} 的新现患线索：{corr.get('新现患证据','')}"

            created_at = now_text()
            next_check_date = str(pick(payload, "next_check_date", "下一轮检查日期") or "")
            acc: dict[str, Any] = {
                "接办编号": acceptance_no,
                "acceptance_no": acceptance_no,
                "状态": ACC_ACCEPTED,
                "status": ACC_ACCEPTED,
                "回执ID": receipt["id"],
                "receipt_id": receipt["id"],
                "回执编号": receipt.get("回执编号"),
                "receipt_no": receipt.get("回执编号"),
                "来源模块": "pest_control",
                "source_module": "pest_control",
                "防治记录ID": int(pest["id"]),
                "pest_id": int(pest["id"]),
                "防治编号": pest.get("防治编号", ""),
                "pest_code": pest.get("防治编号", ""),
                "古树编号": receipt.get("古树编号", ""),
                "tree_code": receipt.get("古树编号", ""),
                "害虫种类": receipt.get("害虫种类", ""),
                "pest_species": receipt.get("害虫种类", ""),
                "虫害部位": receipt.get("虫害部位", ""),
                "location": receipt.get("虫害部位", ""),
                "部位键": location_key,
                "location_key": location_key,
                "风险员": officer,
                "officer": officer,
                "assignee": officer,
                "接办范围": scope_text,
                "scope": scope_text,
                "review_scope": scope_text,
                "范围来源": "回执+接办时确认" if scope_override else "有效关联回执默认范围",
                "scope_source": "receipt+accept" if scope_override else "receipt_default",
                "出工人": "",
                "worker": "",
                "出工时间": "",
                "dispatched_at": "",
                "终止原因": "",
                "termination_reason": "",
                "终止时间": "",
                "terminated_at": "",
                "重开次数": 0,
                "reopen_count": 0,
                "原接办ID": None,
                "reopened_from": None,
                "依据更正ID": corr["id"] if corr else None,
                "correction_id": corr["id"] if corr else None,
                "复核结论": "",
                "review_conclusion": "",
                "复核情况": "",
                "review_findings": "",
                "复核人": "",
                "reviewer": "",
                "复核日期": "",
                "review_date": "",
                "完成时间": "",
                "completed_at": "",
                "下一轮检查日期": next_check_date,
                "next_check_date": next_check_date,
                "下一轮检查状态": "",
                "next_check_status": "",
                "创建时间": created_at,
                "created_at": created_at,
                "更新时间": created_at,
                "updated_at": created_at,
                "备注": str(pick(payload, "remark", "备注") or ""),
                "remark": str(pick(payload, "remark", "备注") or ""),
            }

            decision = "accepted"
            message = f"风险员 {officer} 已凭有效回执 {receipt['回执编号']} 接办 {pest.get('防治编号')}，复核范围已记录"

            # 顺序竞争对账：控制确认已经先落库、且暂无新现患更正时，接办单仍要留痕，
            # 但直接进入“已终止”，绝不能把控制后的旧资格当成有效待办。
            if controlled and not new_evidence:
                self._sync_status(acc, ACC_TERMINATED)
                reason = (
                    f"接办与防治员「{pest.get('防治人','防治员')}」确认控制重叠且控制先生效："
                    f"{pest.get('防治编号')} 状态已为「已控制」，尚无同部位新现患复查更正；"
                    "本次接办资格不生效，可凭后续复查更正重新打开本接办核对。"
                )
                acc["终止原因"] = reason
                acc["termination_reason"] = reason
                acc["终止时间"] = now_text()
                acc["terminated_at"] = acc["终止时间"]
                decision = "terminated_by_control"
                message = (
                    f"接办记录 {acc['接办编号']} 已创建，但 {pest.get('防治编号')} 已确认控制且无新现患证据，"
                    "接办按冲突处理为已终止并写明原因；待复查更正认定需要处理后可重新打开"
                )

            self._insert(ACCEPT_COL, acc)
            self._log_event(
                "风险员接办" if acc["状态"] == ACC_ACCEPTED else "接办创建即终止（控制在先）",
                actor=officer, role="风险员",
                detail=message,
                pest_id=int(pest["id"]), receipt_id=receipt["id"],
                acceptance_id=acc["id"], correction_id=corr["id"] if corr else None,
                location_key=location_key,
            )
            return {"ok": True, "message": message, "acceptance": acc, "decision": decision}

    def _resolve_receipt_for_accept(self, payload: dict[str, Any]) -> dict[str, Any] | None:
        receipt_id = pick(payload, "receipt_id", "回执ID", "link_receipt_id")
        if receipt_id is not None and str(receipt_id) != "":
            return self.get_receipt(int(receipt_id))
        receipt_no = pick(payload, "receipt_no", "回执编号")
        if receipt_no:
            found = next((r for r in store.rows(RECEIPT_COL) if r.get("回执编号") == receipt_no), None)
            if found:
                return found
        pest = self.resolve_pest(
            pest_id=pick(payload, "pest_id", "防治记录ID", "source_id"),
            pest_code=pick(payload, "pest_code", "防治编号"),
            tree_code=pick(payload, "tree_code", "古树编号"),
        )
        if pest is None:
            return {"_error": "接办必须指定有效关联回执，或指定 P2 等防治记录"}
        return self._latest_receipt_for_pest(int(pest["id"]))

    def _latest_receipt_for_pest(self, pest_id: int) -> dict[str, Any] | None:
        receipts = self._receipts_for_pest(pest_id)
        valid = [r for r in receipts if r.get("状态") == RECEIPT_VALID]
        pool = valid or receipts
        return sorted(pool, key=lambda r: int(r.get("id", 0)))[-1] if pool else None

    def list_acceptances(
        self,
        *,
        status: str | None = None,
        pest_id: int | None = None,
        receipt_id: int | None = None,
        tree_code: str | None = None,
        location_key: str | None = None,
    ) -> list[dict[str, Any]]:
        self.bootstrap()
        rows = list(store.rows(ACCEPT_COL))
        if status:
            rows = [a for a in rows if a.get("状态") == status]
        if pest_id is not None:
            rows = [a for a in rows if int(a.get("防治记录ID", -1)) == int(pest_id)]
        if receipt_id is not None:
            rows = [a for a in rows if int(a.get("回执ID", -1)) == int(receipt_id)]
        if tree_code:
            rows = [a for a in rows if a.get("古树编号") == tree_code]
        if location_key:
            rows = [a for a in rows if a.get("部位键") == location_key]
        return sorted(rows, key=lambda a: int(a.get("id", 0)))

    def acceptance_detail(self, acc_id: int) -> dict[str, Any] | None:
        acc = self.get_acceptance(acc_id)
        if acc is None:
            return None
        events = [
            e for e in store.rows(EVENT_COL)
            if int(e.get("接办ID") or 0) == int(acc_id)
            or (int(e.get("防治记录ID") or 0) == int(acc.get("防治记录ID", -1))
                and e.get("部位键") == acc.get("部位键"))
        ]
        detail = dict(acc)
        detail["事件台账"] = sorted(events, key=lambda e: int(e.get("id", 0)))
        return detail

    # ------------------------------------------------------------------
    # 出工派工（谁已出工的持久事实）
    # ------------------------------------------------------------------
    def dispatch(self, acc_id: int, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        with _LOCK:
            self.bootstrap()
            acc = self.get_acceptance(acc_id)
            if acc is None:
                return {"ok": False, "message": f"接办记录 {acc_id} 不存在", "not_found": True}
            payload = payload or {}
            if acc.get("状态") not in EXECUTABLE_STATUSES:
                return {
                    "ok": False,
                    "message": f"接办 {acc.get('接办编号')} 当前为「{acc.get('状态')}」，不能出工派工；如需继续请先重开",
                }
            worker = pick(payload, "worker", "出工人", "派工人", "operator", "actor") or acc.get("风险员")
            note = str(pick(payload, "note", "备注", "说明") or "")
            if not acc.get("出工人"):
                def mutate(row: dict[str, Any]) -> None:
                    row["出工人"] = worker
                    row["worker"] = worker
                    row["出工时间"] = now_text()
                    row["dispatched_at"] = row["出工时间"]
                    if row["状态"] == ACC_ACCEPTED:
                        self._sync_status(row, ACC_DISPATCHED)
                    row["更新时间"] = now_text()
                    row["updated_at"] = row["更新时间"]
                self._update(ACCEPT_COL, acc_id, mutate)
                self._log_event(
                    "出工派工", actor=worker, role="风险员",
                    detail=f"接办 {acc['接办编号']} 出工：{worker} 前往「{acc.get('虫害部位')}」复核。{note}",
                    pest_id=int(acc.get("防治记录ID", 0)), receipt_id=int(acc.get("回执ID", 0)),
                    acceptance_id=acc_id, location_key=acc.get("部位键", ""),
                )
            else:
                self._log_event(
                    "出工追加记录", actor=worker, role="风险员",
                    detail=f"出工补充：{note or '原出工事实不变'}",
                    pest_id=int(acc.get("防治记录ID", 0)), acceptance_id=acc_id,
                    location_key=acc.get("部位键", ""),
                )
            return {"ok": True, "message": f"已记录出工：{worker}", "acceptance": self.get_acceptance(acc_id)}

    # ------------------------------------------------------------------
    # 断线重开原接办：核对“沿用原出工”还是“重新受理”
    # ------------------------------------------------------------------
    def reopen(self, acc_id: int, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        with _LOCK:
            self.bootstrap()
            acc = self.get_acceptance(acc_id)
            if acc is None:
                return {"ok": False, "message": f"原接办记录 {acc_id} 不存在", "not_found": True}
            payload = payload or {}

            if acc.get("状态") in EXECUTABLE_STATUSES:
                return {
                    "ok": True,
                    "message": f"原接办 {acc['接办编号']} 仍在「{acc['状态']}」，可直接接着办，无需重开",
                    "decision": "active",
                    "acceptance": acc,
                }
            if acc.get("状态") == ACC_DONE:
                return {
                    "ok": False,
                    "message": f"接办 {acc['接办编号']} 的复核已完成；下一轮检查请在防治记录中办理，不能重开旧资格",
                    "decision": "completed",
                    "acceptance": acc,
                }

            # 找依据更正：显式指定优先，否则取同部位最新有效更正。
            corr = None
            corr_id = pick(payload, "correction_id", "更正ID")
            if corr_id is not None and str(corr_id) != "":
                corr = self.get_correction(int(corr_id))
                if corr is None:
                    return {"ok": False, "message": f"指定的复查更正 {corr_id} 不存在"}
            if corr is None:
                corr = self._latest_effective_correction(
                    int(acc.get("防治记录ID", -1)),
                    location=acc.get("虫害部位"),
                    location_key=acc.get("部位键"),
                )
            if corr is None:
                return {
                    "ok": False,
                    "message": (
                        "没有同部位带新现患证据的复查更正，不能重新打开控制后的原接办；"
                        "旧接办资格不自动恢复"
                    ),
                    "decision": "no_new_evidence",
                    "acceptance": acc,
                }

            receipt = self.get_receipt(int(acc["回执ID"])) if acc.get("回执ID") else None
            if receipt is not None and receipt.get("状态") != RECEIPT_VALID:
                return {
                    "ok": False,
                    "message": f"原接办依据的回执 {receipt.get('回执编号')} 已取消，不能重开；请重新核验关联",
                    "decision": "receipt_cancelled",
                    "acceptance": acc,
                }

            # 幂等：原接办已经通过“重新受理”产生了可执行子接办，则直接返回子接办。
            child = next(
                (
                    a for a in store.rows(ACCEPT_COL)
                    if int(a.get("原接办ID") or 0) == int(acc_id)
                    and a.get("状态") in EXECUTABLE_STATUSES
                ),
                None,
            )
            if child is not None:
                return {
                    "ok": True,
                    "message": f"原接办已重开并重新受理为 {child['接办编号']}，直接继续该接办即可",
                    "decision": "already_reaccepted",
                    "original": acc,
                    "acceptance": child,
                }

            actor = pick(payload, "actor", "operator") or acc.get("风险员") or "风险员"
            has_dispatch = self._has_dispatch(acc)

            if has_dispatch:
                # 沿用原出工：出工是已发生的持久事实，同部位唯一可执行复核回到原接办。
                history = list(acc.get("终止历史", []))
                if acc.get("终止原因"):
                    history.append({"原因": acc["终止原因"], "时间": acc.get("终止时间", "")})

                def reopen_original(row: dict[str, Any]) -> None:
                    self._sync_status(row, ACC_REVIEWING)
                    row["重开次数"] = int(row.get("重开次数", 0)) + 1
                    row["reopen_count"] = row["重开次数"]
                    row["终止原因"] = ""
                    row["termination_reason"] = ""
                    row["终止时间"] = ""
                    row["terminated_at"] = ""
                    row["终止历史"] = history
                    row["依据更正ID"] = corr["id"]
                    row["correction_id"] = corr["id"]
                    row["更新时间"] = now_text()
                    row["updated_at"] = row["更新时间"]

                self._update(ACCEPT_COL, acc_id, reopen_original)
                reopened = self.get_acceptance(acc_id)
                self._log_event(
                    "重新打开原接办-沿用原出工", actor=actor, role="风险员",
                    detail=(
                        f"依据复查更正 {corr['更正编号']}（{corr.get('更正结论')}）重开 {acc['接办编号']}；"
                        f"原出工人 {reopened.get('出工人')} 已出工，核对后沿用原出工继续复核，不另立接办"
                    ),
                    pest_id=int(acc.get("防治记录ID", 0)), receipt_id=int(acc.get("回执ID", 0)),
                    acceptance_id=acc_id, correction_id=corr["id"],
                    location_key=acc.get("部位键", ""),
                )
                return {
                    "ok": True,
                    "message": f"已重新打开 {acc['接办编号']} 并沿用原出工（{reopened.get('出工人')}）继续同一复核",
                    "decision": "continue_original",
                    "acceptance": reopened,
                    "correction": corr,
                }

            # 重新受理：原接办从未出工且已因控制终止，旧资格不恢复；凭更正+有效回执立新接办。
            new_payload: dict[str, Any] = {
                "receipt_id": int(acc["回执ID"]),
                "officer": acc.get("风险员"),
                "location": acc.get("虫害部位"),
                "scope": (
                    f"重开核对后重新受理，实际复核范围：{acc.get('接办范围')} "
                    f"；本次以复查更正 {corr['更正编号']} 的新现患证据为准：{corr.get('新现患证据','')}"
                ),
                "remark": f"由原接办 {acc['接办编号']} 重开核对后重新受理",
                "actor": actor,
            }
            created = self.accept(new_payload)
            if not created["ok"]:
                return created
            new_acc = created["acceptance"]
            # accept 的同部位去重可能返回别的活动接办；正常流程下原接办已终止，会新建。
            new_acc["原接办ID"] = int(acc_id)
            new_acc["reopened_from"] = int(acc_id)
            new_acc["依据更正ID"] = corr["id"]
            new_acc["correction_id"] = corr["id"]
            self._update(ACCEPT_COL, int(new_acc["id"]), lambda r: r.update({
                "原接办ID": int(acc_id), "reopened_from": int(acc_id),
                "依据更正ID": corr["id"], "correction_id": corr["id"],
            }))

            old_reason = (
                f"{acc.get('终止原因', '')} "
                f"重开核对：原接办未记录出工，不沿用原出工；依复查更正 {corr['更正编号']} "
                f"重新受理为 {new_acc['接办编号']}，旧资格不恢复。"
            ).strip()

            def mark_old(row: dict[str, Any], _reason: str = old_reason) -> None:
                self._sync_status(row, ACC_TERMINATED)
                row["终止原因"] = _reason
                row["termination_reason"] = _reason
                row["终止时间"] = now_text()
                row["terminated_at"] = row["终止时间"]
                row["更新时间"] = now_text()
                row["updated_at"] = row["更新时间"]

            self._update(ACCEPT_COL, acc_id, mark_old)
            self._log_event(
                "重新打开原接办-核对为重新受理", actor=actor, role="风险员",
                detail=(
                    f"重开 {acc['接办编号']}：原接办无出工事实，不能沿用；"
                    f"凭更正 {corr['更正编号']} 重新受理 {new_acc['接办编号']}"
                ),
                pest_id=int(acc.get("防治记录ID", 0)), receipt_id=int(acc.get("回执ID", 0)),
                acceptance_id=acc_id, correction_id=corr["id"], location_key=acc.get("部位键", ""),
            )
            self._log_event(
                "重新受理建单", actor=actor, role="风险员",
                detail=f"新接办 {new_acc['接办编号']} 建立，原接办 {acc['接办编号']} 保留可追溯",
                pest_id=int(acc.get("防治记录ID", 0)), receipt_id=int(acc.get("回执ID", 0)),
                acceptance_id=int(new_acc["id"]), correction_id=corr["id"],
                location_key=acc.get("部位键", ""),
            )
            return {
                "ok": True,
                "message": (
                    f"已重新打开 {acc['接办编号']} 并核对：原接办无出工记录，"
                    f"按复查更正重新受理为 {new_acc['接办编号']}"
                ),
                "decision": "reaccept",
                "original": self.get_acceptance(acc_id),
                "acceptance": self.get_acceptance(int(new_acc["id"])),
                "correction": corr,
            }

    # ------------------------------------------------------------------
    # 提交复核结果：回写防治记录，供原班查看并办理下一轮检查
    # ------------------------------------------------------------------
    def complete_review(self, acc_id: int, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        with _LOCK:
            self.bootstrap()
            acc = self.get_acceptance(acc_id)
            if acc is None:
                return {"ok": False, "message": f"接办记录 {acc_id} 不存在", "not_found": True}
            payload = payload or {}
            if acc.get("状态") not in EXECUTABLE_STATUSES:
                return {"ok": False, "message": f"接办 {acc.get('接办编号')} 当前为「{acc.get('状态')}」，不能提交复核结果"}

            conclusion = str(pick(payload, "conclusion", "复核结论", "结论") or "复核完成").strip()
            findings = str(pick(payload, "findings", "result", "复核情况", "复核结果", "情况说明") or "").strip()
            reviewer = pick(payload, "reviewer", "复核人", "operator", "actor") or acc.get("复核人") or acc.get("出工人") or acc.get("风险员")
            next_date = str(pick(payload, "next_check_date", "下一轮检查日期") or "").strip()
            scope = pick(payload, "scope", "review_scope", "复核范围")

            def finish(row: dict[str, Any]) -> None:
                self._sync_status(row, ACC_DONE)
                row["复核结论"] = conclusion
                row["review_conclusion"] = conclusion
                row["复核情况"] = findings
                row["review_findings"] = findings
                if scope:
                    row["接办范围"] = str(scope)
                    row["scope"] = str(scope)
                row["复核人"] = reviewer
                row["reviewer"] = reviewer
                row["复核日期"] = today_text()
                row["review_date"] = row["复核日期"]
                row["完成时间"] = now_text()
                row["completed_at"] = row["完成时间"]
                if next_date:
                    row["下一轮检查日期"] = next_date
                    row["next_check_date"] = next_date
                    row["下一轮检查状态"] = "待原班安排"
                    row["next_check_status"] = "待原班安排"
                else:
                    row["下一轮检查状态"] = "待原班办理下一轮检查"
                    row["next_check_status"] = "待原班办理下一轮检查"
                row["更新时间"] = now_text()
                row["updated_at"] = row["更新时间"]

            self._update(ACCEPT_COL, acc_id, finish)
            updated_acc = self.get_acceptance(acc_id)

            # 回写防治记录：原防治班在病虫害防治列表/详情中即可看到复核结果。
            pest_id = int(acc.get("防治记录ID", 0))
            pest = store.find("pest_control", pest_id)
            if pest is not None:
                writeback = {
                    "最近复核编号": updated_acc["接办编号"],
                    "last_review_no": updated_acc["接办编号"],
                    "最近复核结论": conclusion,
                    "last_review_conclusion": conclusion,
                    "最近复核范围": updated_acc.get("接办范围", ""),
                    "last_review_scope": updated_acc.get("接办范围", ""),
                    "最近复核情况": findings,
                    "last_review_findings": findings,
                    "最近复核人": reviewer,
                    "last_reviewer": reviewer,
                    "最近复核日期": updated_acc["复核日期"],
                    "last_review_date": updated_acc["复核日期"],
                    "下一轮检查日期": next_date or pest.get("下一轮检查日期", ""),
                    "next_check_date": next_date or pest.get("next_check_date", ""),
                    "下一轮检查状态": updated_acc["下一轮检查状态"],
                    "next_check_status": updated_acc["next_check_status"],
                }

                def write_pest(row: dict[str, Any]) -> None:
                    row.update(writeback)
                    trail = list(row.get("复核轨迹", []))
                    trail.append({
                        "接办编号": updated_acc["接办编号"],
                        "复核结论": conclusion,
                        "复核人": reviewer,
                        "复核日期": updated_acc["复核日期"],
                        "复核情况": findings,
                        "回写时间": now_text(),
                    })
                    row["复核轨迹"] = trail

                self._update("pest_control", pest_id, write_pest)

            self._log_event(
                "复核结果提交", actor=reviewer, role="风险员",
                detail=f"接办 {updated_acc['接办编号']} 完成复核：{conclusion}；结果已回写防治记录，供原班办理下一轮检查",
                pest_id=pest_id, receipt_id=int(acc.get("回执ID", 0)),
                acceptance_id=acc_id, location_key=acc.get("部位键", ""),
            )
            return {
                "ok": True,
                "message": f"复核结果已提交并回写防治记录 {acc.get('防治编号')}，原防治班可据此办理下一轮检查",
                "acceptance": updated_acc,
                "pest": store.find("pest_control", pest_id),
            }

    def arrange_next_round(self, pest_id: int, *, remark: str = "", actor: str = "防治员") -> tuple[dict[str, Any] | None, str]:
        """原防治班在防治记录上办理下一轮检查。"""
        with _LOCK:
            self.bootstrap()
            pest = store.find("pest_control", int(pest_id))
            if pest is None:
                return None, f"防治记录 {pest_id} 不存在或已归档"
            reviewer = pest.get("防治人") or actor

            def mutate(row: dict[str, Any]) -> None:
                note = remark or "原防治班已安排下一轮检查"
                row["下一轮检查状态"] = "已安排"
                row["next_check_status"] = "已安排"
                row["下一轮安排说明"] = note
                row["next_round_note"] = note
                row["下一轮安排人"] = reviewer
                row["next_round_owner"] = reviewer
                arranged_at = now_text()
                row["下一轮安排时间"] = arranged_at
                row["next_round_arranged_at"] = arranged_at

            updated = self._update("pest_control", int(pest_id), mutate)
            self._log_event(
                "办理下一轮检查", actor=reviewer, role="防治员",
                detail=f"防治记录 {pest.get('防治编号')} 原班办理下一轮检查。{remark}",
                pest_id=int(pest_id), location_key=self.make_location_key(
                    pest_id, pest.get("古树编号", ""), pest.get("虫害部位", "")
                ),
            )
            return updated, f"防治记录 {pest.get('防治编号')} 的下一轮检查已安排，可在防治记录中跟进"

    # ------------------------------------------------------------------
    # 防治动作钩子：确认控制 / 开始防治
    # ------------------------------------------------------------------
    def on_pest_controlled(self, pest: dict[str, Any]) -> dict[str, Any]:
        with _LOCK:
            self.bootstrap()
            pest_id = int(pest["id"])
            self._log_event(
                "防治员确认控制", actor=pest.get("防治人", "防治员"), role="防治员",
                detail=f"防治记录 {pest.get('防治编号')}（{pest.get('古树编号')} / {pest.get('虫害部位','')}）确认控制，状态=已控制",
                pest_id=pest_id,
                location_key=self.make_location_key(pest_id, pest.get("古树编号", ""), pest.get("虫害部位", "")),
            )
            reconciled: list[dict[str, Any]] = []
            for acc in store.rows(ACCEPT_COL):
                if int(acc.get("防治记录ID", -1)) != pest_id:
                    continue
                if acc.get("状态") not in EXECUTABLE_STATUSES:
                    continue
                had_dispatch = self._has_dispatch(acc)
                if had_dispatch:
                    # 已出工是持久事实：接办资格仍随控制确认终止（旧资格不直接恢复），
                    # 但出工人/出工时间与台账保留；后续更正重开时可核对为“沿用原出工”。
                    reason = (
                        f"防治员 {pest.get('防治人','防治员')} 已对 {pest.get('防治编号')} 同部位确认控制；"
                        f"接办 {acc.get('接办编号')} 的复核资格随控制确认终止"
                        f"（原出工人 {acc.get('出工人') or '已记录'} 的出工事实保留）。"
                        "若巡护复查更正认定同处仍需处理，重开本接办时可核对沿用原出工。"
                    )
                    action = "terminated_keep_dispatch"
                else:
                    reason = (
                        f"防治员 {pest.get('防治人','防治员')} 已对 {pest.get('防治编号')} "
                        f"同部位确认控制；接办 {acc.get('接办编号')} 尚未出工，现患依据消失而终止。"
                        "如需继续处置，须由巡护员送达同部位新现患复查更正后重新打开本接办核对。"
                    )
                    action = "terminated"

                def terminate(row: dict[str, Any], _reason: str = reason, _flag: bool = had_dispatch) -> None:
                    self._sync_status(row, ACC_TERMINATED)
                    row["终止原因"] = _reason
                    row["termination_reason"] = _reason
                    row["终止时间"] = now_text()
                    row["terminated_at"] = row["终止时间"]
                    row["控制已确认"] = True
                    row["control_confirmed"] = True
                    row["控制确认时间"] = now_text()
                    row["control_confirmed_at"] = row["控制确认时间"]
                    row["出工事实保留"] = _flag
                    row["dispatch_fact_retained"] = _flag

                self._update(ACCEPT_COL, int(acc["id"]), terminate)
                self._log_event(
                    "在途接办因控制确认终止" if not had_dispatch else "控制确认终止接办-保留出工事实",
                    actor=pest.get("防治人", "防治员"), role="防治员",
                    detail=reason, pest_id=pest_id, acceptance_id=int(acc["id"]),
                    receipt_id=int(acc.get("回执ID", 0)) if acc.get("回执ID") else None,
                    location_key=acc.get("部位键", ""),
                )
                reconciled.append({"acceptance_id": acc["id"], "action": action})
            return {"pest_id": pest_id, "reconciled": reconciled}

    def on_pest_started(self, pest: dict[str, Any]) -> None:
        with _LOCK:
            self.bootstrap()
            self._log_event(
                "开始防治", actor=pest.get("防治人", "防治员"), role="防治员",
                detail=f"防治记录 {pest.get('防治编号')} 开始防治，状态=防治中",
                pest_id=int(pest["id"]),
                location_key=self.make_location_key(pest["id"], pest.get("古树编号", ""), pest.get("虫害部位", "")),
            )

    # ------------------------------------------------------------------
    # 追溯与台账查询
    # ------------------------------------------------------------------
    def pest_trace(self, pest_id: int) -> dict[str, Any]:
        self.bootstrap()
        pest = store.find("pest_control", int(pest_id))
        receipts = self._receipts_for_pest(int(pest_id))
        corrections = self.list_corrections(pest_id=int(pest_id))
        acceptances = self.list_acceptances(pest_id=int(pest_id))
        events = [e for e in store.rows(EVENT_COL) if int(e.get("防治记录ID") or 0) == int(pest_id)]
        return {
            "ok": True,
            "pest": pest,
            "receipts": sorted(receipts, key=lambda r: int(r["id"])),
            "corrections": corrections,
            "acceptances": acceptances,
            "events": sorted(events, key=lambda e: int(e.get("id", 0))),
        }

    def list_events(
        self,
        *,
        pest_id: int | None = None,
        receipt_id: int | None = None,
        acceptance_id: int | None = None,
        correction_id: int | None = None,
        location_key: str | None = None,
        actor: str | None = None,
    ) -> list[dict[str, Any]]:
        self.bootstrap()
        rows = list(store.rows(EVENT_COL))
        if pest_id is not None:
            rows = [e for e in rows if int(e.get("防治记录ID") or -1) == int(pest_id)]
        if receipt_id is not None:
            rows = [e for e in rows if int(e.get("回执ID") or -1) == int(receipt_id)]
        if acceptance_id is not None:
            rows = [e for e in rows if int(e.get("接办ID") or -1) == int(acceptance_id)]
        if correction_id is not None:
            rows = [e for e in rows if int(e.get("更正ID") or -1) == int(correction_id)]
        if location_key:
            rows = [e for e in rows if e.get("部位键") == location_key]
        if actor:
            rows = [e for e in rows if actor in str(e.get("操作人", ""))]
        return sorted(rows, key=lambda e: int(e.get("id", 0)))

    def dispatch_history(self, *, pest_id: int | None = None, location_key: str | None = None) -> list[dict[str, Any]]:
        """谁已出工：只返回出工派工/追加事件，按时间顺序。"""
        events = self.list_events(pest_id=pest_id, location_key=location_key)
        return [e for e in events if e.get("类型") in ("出工派工", "出工追加记录")]


handoff = PestHandoffService()
