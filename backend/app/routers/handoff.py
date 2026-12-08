"""虫情跨入口协同接口：有效关联回执、风险候选、接办、复查更正、出工台账与重开核对。

所有业务判断都在 ``app.services.pest_handoff`` 中完成，路由层只做参数收纳与
信封返回。路径同时提供下划线/连字符与若干中文业务别名，方便不同入口接入。
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Body, HTTPException, Query

from app.services.pest_handoff import handoff

router = APIRouter(prefix="/api", tags=["虫情接办协同"])


def _envelope(result: dict[str, Any]) -> dict[str, Any]:
    """服务层统一返回 {ok, message, ...}；not_found 由路由转 404。"""
    return result


# ---------------------------------------------------------------------------
# 关联回执
# ---------------------------------------------------------------------------
@router.get("/link-receipts")
@router.get("/link_receipts")
@router.get("/link-receipt")
@router.get("/link_receipt")
@router.get("/pest-receipts")
@router.get("/pest_receipts")
def list_link_receipts(
    status: str | None = Query(default=None),
    pest_id: int | None = Query(default=None),
    tree_code: str | None = Query(default=None),
) -> dict[str, Any]:
    items = handoff.list_receipts(status=status, pest_id=pest_id, tree_code=tree_code)
    return {"ok": True, "items": items, "total": len(items)}


@router.post("/link-receipts")
@router.post("/link_receipts")
@router.post("/link-receipt")
@router.post("/link_receipt")
@router.post("/pest-receipts")
@router.post("/pest_receipts")
def create_link_receipt(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    return _envelope(handoff.issue_receipt(payload))


@router.get("/link-receipts/{receipt_id}")
@router.get("/link_receipts/{receipt_id}")
def get_link_receipt(receipt_id: int) -> dict[str, Any]:
    receipt = handoff.get_receipt(receipt_id)
    if receipt is None:
        raise HTTPException(status_code=404, detail=f"关联回执 {receipt_id} 不存在")
    return {"ok": True, "receipt": receipt}


@router.post("/link-receipts/{receipt_id}/cancel")
@router.post("/link_receipts/{receipt_id}/cancel")
def cancel_link_receipt(receipt_id: int, payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    result = handoff.cancel_receipt(receipt_id, payload)
    if result.get("not_found"):
        raise HTTPException(status_code=404, detail=result["message"])
    return _envelope(result)


@router.post("/link-receipts/{receipt_id}/verify")
@router.post("/link_receipts/{receipt_id}/verify")
def verify_link_receipt(receipt_id: int, payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    receipt = handoff.get_receipt(receipt_id)
    if receipt is None:
        raise HTTPException(status_code=404, detail=f"关联回执 {receipt_id} 不存在")

    def mutate(row: dict[str, Any]) -> None:
        from app.services.pest_handoff import now_text

        row["核验状态"] = "已核验"
        row["verified"] = True
        row["核验人"] = payload.get("actor") or payload.get("核验人") or "风险员"
        row["verified_by"] = row["核验人"]
        row["核验时间"] = now_text()
        row["verified_at"] = row["核验时间"]

    from app.store import store
    with store.edit("handoff_receipt"):
        rows = store.rows("handoff_receipt")
        for row in rows:
            if int(row["id"]) == receipt_id:
                mutate(row)
    handoff._log_event(  # noqa: SLF001 - 同域台账记录
        "回执核验", actor=payload.get("actor") or "风险员", role="风险员",
        detail=f"回执 {receipt.get('回执编号')} 复核核验通过，旧关联持续可追溯",
        receipt_id=receipt_id,
        pest_id=int(receipt.get("来源记录ID", 0)),
        location_key=receipt.get("部位键", ""),
    )
    return {"ok": True, "message": f"回执 {receipt.get('回执编号')} 已核验", "receipt": handoff.get_receipt(receipt_id)}


# ---------------------------------------------------------------------------
# 风险候选（风险评估页面“可办理候选”）
# ---------------------------------------------------------------------------
@router.get("/risk-candidates")
@router.get("/risk_candidates")
@router.get("/risk-candidate")
@router.get("/risk_candidate")
@router.get("/risk-assess/candidates")
@router.get("/risk_assess/candidates")
@router.get("/risk-assess/candidate")
@router.get("/risk_assess/candidate")
def risk_candidates(
    tree_code: str | None = Query(default=None),
    include_non_actionable: bool = Query(default=False),
) -> dict[str, Any]:
    return handoff.list_candidates(
        tree_code=tree_code, include_non_actionable=include_non_actionable
    )


# 风险评估命名空间下的接办入口：POST /api/risk_assess/accept
@router.post("/risk-assess/accept")
@router.post("/risk_assess/accept")
def risk_assess_accept(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    return _envelope(handoff.accept(payload))


# ---------------------------------------------------------------------------
# 复查更正（巡护员）
# ---------------------------------------------------------------------------
@router.post("/pest-corrections")
@router.post("/pest_corrections")
@router.post("/recheck-corrections")
def create_correction(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    return _envelope(handoff.add_correction(payload))


@router.get("/pest-corrections")
@router.get("/pest_corrections")
def list_corrections(
    pest_id: int | None = Query(default=None),
    tree_code: str | None = Query(default=None),
) -> dict[str, Any]:
    items = handoff.list_corrections(pest_id=pest_id, tree_code=tree_code)
    return {"ok": True, "items": items, "total": len(items)}


@router.get("/pest-corrections/{correction_id}")
@router.get("/pest_corrections/{correction_id}")
def get_correction(correction_id: int) -> dict[str, Any]:
    corr = handoff.get_correction(correction_id)
    if corr is None:
        raise HTTPException(status_code=404, detail=f"复查更正 {correction_id} 不存在")
    return {"ok": True, "correction": corr}


# 嵌套在防治记录下的更正入口：POST /api/pest_control/2/corrections
@router.post("/pest_control/{pest_id}/corrections")
@router.post("/pest-control/{pest_id}/corrections")
@router.post("/pest_control/{pest_id}/correction")
@router.post("/pest-control/{pest_id}/correction")
@router.post("/pest_control/{pest_id}/recheck")
@router.post("/pest-control/{pest_id}/recheck")
def create_correction_for_pest(pest_id: int, payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    payload = {**payload, "pest_id": pest_id}
    return _envelope(handoff.add_correction(payload))


# 嵌套在防治记录下的接办入口：POST /api/pest_control/2/accept
@router.post("/pest_control/{pest_id}/accept")
@router.post("/pest-control/{pest_id}/accept")
def accept_for_pest(pest_id: int, payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    return _envelope(handoff.accept({**payload, "pest_id": pest_id}))


# 嵌套在防治记录下的回执/接办/历史读取
@router.get("/pest_control/{pest_id}/receipts")
@router.get("/pest-control/{pest_id}/receipts")
def receipts_for_pest(pest_id: int) -> dict[str, Any]:
    items = handoff.list_receipts(pest_id=pest_id)
    return {"ok": True, "items": items, "total": len(items)}


@router.get("/pest_control/{pest_id}/acceptances")
@router.get("/pest-control/{pest_id}/acceptances")
def acceptances_for_pest(pest_id: int) -> dict[str, Any]:
    items = handoff.list_acceptances(pest_id=pest_id)
    return {"ok": True, "items": items, "total": len(items)}


@router.get("/pest_control/{pest_id}/history")
@router.get("/pest-control/{pest_id}/history")
def pest_history_alias(pest_id: int) -> dict[str, Any]:
    trace = handoff.pest_trace(pest_id)
    if trace.get("pest") is None:
        raise HTTPException(status_code=404, detail=f"防治记录 {pest_id} 不存在")
    return trace


# ---------------------------------------------------------------------------
# 接办记录（风险员接单 / 断线续办 / 重开核对 / 复核完成）
# ---------------------------------------------------------------------------
@router.post("/review-acceptances")
@router.post("/review_acceptances")
@router.post("/acceptances")
def create_acceptance(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    return _envelope(handoff.accept(payload))


@router.get("/review-acceptances")
@router.get("/review_acceptances")
@router.get("/acceptances")
def list_acceptances(
    status: str | None = Query(default=None),
    pest_id: int | None = Query(default=None),
    receipt_id: int | None = Query(default=None),
    tree_code: str | None = Query(default=None),
) -> dict[str, Any]:
    items = handoff.list_acceptances(
        status=status, pest_id=pest_id, receipt_id=receipt_id, tree_code=tree_code
    )
    return {"ok": True, "items": items, "total": len(items)}


@router.get("/review-acceptances/{acceptance_id}")
@router.get("/review_acceptances/{acceptance_id}")
@router.get("/acceptances/{acceptance_id}")
def get_acceptance(acceptance_id: int) -> dict[str, Any]:
    detail = handoff.acceptance_detail(acceptance_id)
    if detail is None:
        raise HTTPException(status_code=404, detail=f"接办记录 {acceptance_id} 不存在")
    return {"ok": True, "acceptance": detail}


@router.post("/review-acceptances/{acceptance_id}/dispatch")
@router.post("/review_acceptances/{acceptance_id}/dispatch")
@router.post("/acceptances/{acceptance_id}/dispatch")
def dispatch_acceptance(acceptance_id: int, payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    result = handoff.dispatch(acceptance_id, payload)
    if result.get("not_found"):
        raise HTTPException(status_code=404, detail=result["message"])
    return _envelope(result)


@router.post("/review-acceptances/{acceptance_id}/reopen")
@router.post("/review_acceptances/{acceptance_id}/reopen")
@router.post("/acceptances/{acceptance_id}/reopen")
def reopen_acceptance(acceptance_id: int, payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    result = handoff.reopen(acceptance_id, payload)
    if result.get("not_found"):
        raise HTTPException(status_code=404, detail=result["message"])
    return _envelope(result)


@router.post("/review-acceptances/{acceptance_id}/complete")
@router.post("/review_acceptances/{acceptance_id}/complete")
@router.post("/acceptances/{acceptance_id}/complete")
@router.post("/review-acceptances/{acceptance_id}/submit-review")
def complete_acceptance(acceptance_id: int, payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    result = handoff.complete_review(acceptance_id, payload)
    if result.get("not_found"):
        raise HTTPException(status_code=404, detail=result["message"])
    return _envelope(result)


# 统一动作入口：POST /api/review-acceptances/{id}/actions  {"action": "出工|重新打开|提交复核|终止"}
@router.post("/review-acceptances/{acceptance_id}/actions")
@router.post("/review_acceptances/{acceptance_id}/actions")
@router.post("/acceptances/{acceptance_id}/actions")
def acceptance_actions(acceptance_id: int, payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    action = str(payload.get("action") or "").strip()
    if action in ("出工", "派工", "出工派工"):
        return _envelope(handoff.dispatch(acceptance_id, payload))
    if action in ("重新打开", "重开", "重新打开原接办", "reopen"):
        return _envelope(handoff.reopen(acceptance_id, payload))
    if action in ("提交复核", "完成复核", "复核完成", "complete"):
        return _envelope(handoff.complete_review(acceptance_id, payload))
    if action in ("终止", "终止接办"):
        acc = handoff.get_acceptance(acceptance_id)
        if acc is None:
            raise HTTPException(status_code=404, detail=f"接办记录 {acceptance_id} 不存在")
        reason = payload.get("reason") or payload.get("remark") or "人工终止"

        def terminate(row: dict[str, Any]) -> None:
            row["状态"] = "已终止"
            row["status"] = "已终止"
            row["终止原因"] = reason
            row["termination_reason"] = reason
            from app.services.pest_handoff import now_text

            row["终止时间"] = now_text()
            row["terminated_at"] = row["终止时间"]

        from app.store import store
        with store.edit("handoff_acceptance"):
            rows = store.rows("handoff_acceptance")
            for row in rows:
                if int(row["id"]) == acceptance_id:
                    terminate(row)
        handoff._log_event(  # noqa: SLF001
            "接办人工终止", actor=payload.get("actor") or "风险员", role="风险员",
            detail=f"接办 {acc.get('接办编号')} 人工终止：{reason}",
            pest_id=int(acc.get("防治记录ID", 0)), acceptance_id=acceptance_id,
            receipt_id=int(acc.get("回执ID", 0)) if acc.get("回执ID") else None,
            location_key=acc.get("部位键", ""),
        )
        return {"ok": True, "message": f"接办 {acc.get('接办编号')} 已终止", "acceptance": handoff.get_acceptance(acceptance_id)}
    return {"ok": False, "message": f"接办动作「{action}」不在可执行范围（出工/重新打开/提交复核/终止）"}


# ---------------------------------------------------------------------------
# 台账与追溯
# ---------------------------------------------------------------------------
@router.get("/work-events")
@router.get("/work_events")
@router.get("/handoff-events")
def list_work_events(
    pest_id: int | None = Query(default=None),
    receipt_id: int | None = Query(default=None),
    acceptance_id: int | None = Query(default=None),
    correction_id: int | None = Query(default=None),
    location_key: str | None = Query(default=None),
    actor: str | None = Query(default=None),
) -> dict[str, Any]:
    items = handoff.list_events(
        pest_id=pest_id, receipt_id=receipt_id, acceptance_id=acceptance_id,
        correction_id=correction_id, location_key=location_key, actor=actor,
    )
    return {"ok": True, "items": items, "total": len(items)}


@router.get("/work-dispatch-history")
@router.get("/dispatch-history")
def dispatch_history(
    pest_id: int | None = Query(default=None),
    location_key: str | None = Query(default=None),
) -> dict[str, Any]:
    items = handoff.dispatch_history(pest_id=pest_id, location_key=location_key)
    return {"ok": True, "items": items, "total": len(items)}


@router.get("/pest_control/{pest_id}/handoff-trace")
@router.get("/pest-control/{pest_id}/handoff-trace")
@router.get("/pest-control/{pest_id}/trace")
def pest_handoff_trace(pest_id: int) -> dict[str, Any]:
    trace = handoff.pest_trace(pest_id)
    if trace.get("pest") is None:
        raise HTTPException(status_code=404, detail=f"防治记录 {pest_id} 不存在")
    return trace


# ---------------------------------------------------------------------------
# 兼容别名：单数 /acceptance 命名空间与 /risk-assess/acceptances 命名空间
# （业务逻辑全部复用上面的同一组服务方法，不产生第二套状态机）
# ---------------------------------------------------------------------------
@router.get("/acceptance/{acceptance_id}")
@router.get("/acceptances/{acceptance_id}/detail")
def get_acceptance_alias(acceptance_id: int) -> dict[str, Any]:
    detail = handoff.acceptance_detail(acceptance_id)
    if detail is None:
        raise HTTPException(status_code=404, detail=f"接办记录 {acceptance_id} 不存在")
    return {"ok": True, "acceptance": detail}


@router.post("/acceptance/{acceptance_id}/dispatch")
def dispatch_acceptance_alias(acceptance_id: int, payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    result = handoff.dispatch(acceptance_id, payload)
    if result.get("not_found"):
        raise HTTPException(status_code=404, detail=result["message"])
    return result


@router.post("/acceptance/{acceptance_id}/reopen")
def reopen_acceptance_alias(acceptance_id: int, payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    result = handoff.reopen(acceptance_id, payload)
    if result.get("not_found"):
        raise HTTPException(status_code=404, detail=result["message"])
    return result


@router.post("/acceptance/{acceptance_id}/complete")
@router.post("/acceptance/{acceptance_id}/submit-review")
def complete_acceptance_alias(acceptance_id: int, payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    result = handoff.complete_review(acceptance_id, payload)
    if result.get("not_found"):
        raise HTTPException(status_code=404, detail=result["message"])
    return result


@router.post("/acceptance/{acceptance_id}/actions")
def acceptance_actions_alias(acceptance_id: int, payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    return acceptance_actions(acceptance_id, payload)


@router.get("/risk-assess/acceptances")
@router.get("/risk_assess/acceptances")
def risk_list_acceptances(
    status: str | None = Query(default=None),
    pest_id: int | None = Query(default=None),
    receipt_id: int | None = Query(default=None),
    tree_code: str | None = Query(default=None),
) -> dict[str, Any]:
    items = handoff.list_acceptances(
        status=status, pest_id=pest_id, receipt_id=receipt_id, tree_code=tree_code
    )
    return {"ok": True, "items": items, "total": len(items)}


@router.post("/risk-assess/acceptances")
@router.post("/risk_assess/acceptances")
def risk_create_acceptance(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    return _envelope(handoff.accept(payload))


@router.get("/risk-assess/acceptances/{acceptance_id}")
@router.get("/risk_assess/acceptances/{acceptance_id}")
def risk_get_acceptance(acceptance_id: int) -> dict[str, Any]:
    detail = handoff.acceptance_detail(acceptance_id)
    if detail is None:
        raise HTTPException(status_code=404, detail=f"接办记录 {acceptance_id} 不存在")
    return {"ok": True, "acceptance": detail}


@router.get("/pest-correction/{correction_id}")
@router.get("/pest_correction/{correction_id}")
def get_correction_alias(correction_id: int) -> dict[str, Any]:
    corr = handoff.get_correction(correction_id)
    if corr is None:
        raise HTTPException(status_code=404, detail=f"复查更正 {correction_id} 不存在")
    return {"ok": True, "correction": corr}
