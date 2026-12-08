"""P2（PEST-0002）跨入口一致性与接办协同场景测试。

覆盖任务叙述中的完整链路：
- 确认控制后防治列表=已控制、风险候选不得残留无新证据的已控制记录、
  古树全景仍凭有效回执可追溯；
- 控制先确认 + 风险员接办的在途竞争：原接办留痕但终止并写明原因；
- 巡护员同部位复查更正（新现患）后重开原接办：核对沿用原出工 / 重新受理；
- 同一部位最多一个可执行复核；出工历史可查；断线可查原接办与终止原因；
- 复核结果回写防治记录，原班办理下一轮检查；回执取消后所有入口同步。
"""
from __future__ import annotations

import os
import sys
import tempfile
import threading

import pytest
from fastapi.testclient import TestClient


@pytest.fixture(autouse=True)
def fresh_client():
    """每个测试使用独立临时数据库并重新加载 app，保证场景隔离。"""
    fd, path = tempfile.mkstemp(suffix=".sqlite3")
    os.close(fd)
    old_db = os.environ.get("WORKBENCH_DB")
    os.environ["WORKBENCH_DB"] = path

    for mod in list(sys.modules):
        if mod.startswith("app"):
            del sys.modules[mod]

    from app.main import app

    client = TestClient(app)
    yield client

    if old_db is not None:
        os.environ["WORKBENCH_DB"] = old_db
    else:
        os.environ.pop("WORKBENCH_DB", None)
    try:
        os.unlink(path)
    except OSError:
        pass


P2 = 2  # pest_control id=2 => PEST-0002 / TREE-0001 / 银杏大蚕蛾
LOCATION = "东南侧树冠·卵块集中枝"


def _candidates(client, **params):
    resp = client.get("/api/risk-candidates", params=params)
    assert resp.status_code == 200
    return resp.json()["items"]


def _p2_candidate(client):
    items = _candidates(client)
    return next((it for it in items if it["防治记录ID"] == P2), None)


def _control_p2(client):
    resp = client.post(f"/api/pest_control/{P2}/actions", json={"action": "确认控制"})
    assert resp.status_code == 200
    data = resp.json()
    assert data["ok"] is True, data
    assert data["entry"]["status"] == "已控制"
    return data["entry"]


def _correction(client, **overrides):
    body = {
        "pest_id": P2,
        "location": LOCATION,
        "reporter": "李巡护",
        "conclusion": "需要处理",
        "evidence": "复查发现同部位卵块已孵化，新出现幼虫排粪与叶片缺刻（新现患）",
        "correction_date": "2026-12-08",
    }
    body.update(overrides)
    resp = client.post("/api/pest-corrections", json=body)
    assert resp.status_code == 200
    data = resp.json()
    assert data["ok"] is True, data
    return data["correction"]


def _accept_p2(client, **overrides):
    body = {"pest_id": P2, "officer": "韩评估"}
    body.update(overrides)
    resp = client.post("/api/review-acceptances", json=body)
    assert resp.status_code == 200
    data = resp.json()
    assert data["ok"] is True, data
    return data


# ============================================================
# 1. 有效关联回执是三个入口的共同依据
# ============================================================

class TestReceiptFoundation:
    def test_p2_has_verified_valid_receipt_after_bootstrap(self, fresh_client):
        """种子 P2 自动补齐已核验的有效关联回执，旧关联可追溯。"""
        resp = fresh_client.get("/api/link-receipts", params={"pest_id": P2})
        assert resp.status_code == 200
        receipts = resp.json()["items"]
        assert len(receipts) == 1
        r = receipts[0]
        assert r["状态"] == "有效"
        assert r["核验状态"] == "已核验"
        assert r["来源编号"] == "PEST-0002"
        assert r["古树编号"] == "TREE-0001"
        assert "卵块" in r["虫害部位"]
        assert r["回执编号"].startswith("HL-")

    def test_candidate_alias_paths_all_work(self, fresh_client):
        for path in ("/api/risk-candidates", "/api/risk_candidates",
                     "/api/risk_assess/candidates", "/api/risk-assess/candidates"):
            resp = fresh_client.get(path)
            assert resp.status_code == 200, path
            assert any(it["防治记录ID"] == P2 for it in resp.json()["items"])

    def test_initial_p2_is_actionable_candidate(self, fresh_client):
        cand = _p2_candidate(fresh_client)
        assert cand is not None
        assert cand["候选状态"] == "可办理"
        assert cand["可办理"] is True
        assert cand["建议动作"] == "accept"
        assert cand["回执状态"] == "有效"

    def test_tree_panorama_shows_receipt_link_without_status_match(self, fresh_client):
        """P2 初始为已发现，全景凭回执展示病虫害→风险评估链路。"""
        resp = fresh_client.get("/api/tree-cross-view/TREE-0001")
        assert resp.status_code == 200
        links = resp.json()["cross_links"]
        pest_links = [l for l in links if l["source_module"] == "pest_control"]
        assert len(pest_links) == 1
        assert pest_links[0]["receipt_status"] == "有效"
        assert pest_links[0]["active"] is True
        assert pest_links[0]["receipt_no"]


# ============================================================
# 2. 确认控制后三个入口对齐：列表已控制、候选剔除、全景留痕
# ============================================================

class TestControlReconcilesEntries:
    def test_controlled_p2_without_new_evidence_not_candidate(self, fresh_client):
        _control_p2(fresh_client)
        # 默认候选（可办理）中不得再有 P2
        assert _p2_candidate(fresh_client) is None
        # 全量视图里仍能看到 P2 被排除及其原因
        all_items = _candidates(fresh_client, include_non_actionable="true")
        p2 = next(it for it in all_items if it["防治记录ID"] == P2)
        assert p2["可办理"] is False
        assert ("已控制" in p2["排除原因"] or "确认控制" in p2["排除原因"])
        assert "现患" in p2["排除原因"]

    def test_pest_list_shows_controlled(self, fresh_client):
        _control_p2(fresh_client)
        resp = fresh_client.get("/api/pest_control/2")
        assert resp.json()["status"] == "已控制"

    def test_tree_panorama_keeps_verified_old_association_after_control(self, fresh_client):
        _control_p2(fresh_client)
        resp = fresh_client.get("/api/tree-cross-view/TREE-0001")
        links = resp.json()["cross_links"]
        pest_links = [l for l in links if l["source_module"] == "pest_control"]
        # 不再因状态不匹配而让链路凭空消失
        assert len(pest_links) == 1
        assert pest_links[0]["receipt_status"] == "有效"
        assert pest_links[0]["active"] is True

    def test_cross_links_summary_carries_receipt_counts(self, fresh_client):
        resp = fresh_client.get("/api/cross-links")
        link = next(
            l for l in resp.json()
            if l["source_module"] == "pest_control" and l["target_module"] == "risk_assess"
        )
        assert link["valid_receipt_count"] >= 3
        assert link["association_basis"] == "有效关联回执"


# ============================================================
# 3. 控制先确认 + 在途接办：原接办留痕终止，不恢复旧资格
# ============================================================

class TestRaceControlBeforeAccept:
    def test_accept_after_control_born_terminated_with_reason(self, fresh_client):
        _control_p2(fresh_client)
        data = _accept_p2(fresh_client)
        acc = data["acceptance"]
        assert data["decision"] == "terminated_by_control"
        assert acc["状态"] == "已终止"
        assert acc["终止原因"]
        assert "确认控制" in acc["终止原因"]
        assert acc["接办范围"] and "复核虫情范围" in acc["接办范围"]

        # 接办详情（断线重开入口）能查到终止原因与事件台账
        detail = fresh_client.get(f"/api/review-acceptances/{acc['id']}").json()["acceptance"]
        assert detail["终止原因"] == acc["终止原因"]
        assert len(detail["事件台账"]) >= 1

    def test_reopen_without_correction_refuses_restore(self, fresh_client):
        _control_p2(fresh_client)
        acc = _accept_p2(fresh_client)["acceptance"]
        resp = fresh_client.post(f"/api/review-acceptances/{acc['id']}/reopen", json={})
        data = resp.json()
        assert data["ok"] is False
        assert data["decision"] == "no_new_evidence"
        # 旧资格没有被直接恢复
        again = fresh_client.get(f"/api/review-acceptances/{acc['id']}").json()["acceptance"]
        assert again["状态"] == "已终止"

    def test_no_duplicate_executable_review_on_retry(self, fresh_client):
        """接办已生效时重复点击（断线重试）返回同一接办，不产生第二个可执行复核。"""
        first = _accept_p2(fresh_client)["acceptance"]
        second = _accept_p2(fresh_client)
        assert second["duplicated"] is True
        assert second["acceptance"]["id"] == first["id"]
        actives = [
            a for a in fresh_client.get("/api/review-acceptances").json()["items"]
            if a["防治记录ID"] == P2 and a["状态"] in ("已接办", "已出工", "复核中")
        ]
        assert len(actives) == 1


# ============================================================
# 4. 复查更正 + 重开原接办：重新受理分支（原接办未出工）
# ============================================================

class TestCorrectionReopenReaccept:
    def test_full_choreography_reaccept_branch(self, fresh_client):
        _control_p2(fresh_client)
        old = _accept_p2(fresh_client)["acceptance"]
        corr = _correction(fresh_client)

        # 更正后候选重新出现，状态为“复查更正待重开”，并指向原接办
        cand = _p2_candidate(fresh_client)
        assert cand is not None
        assert cand["候选状态"] == "复查更正待重开"
        assert cand["可办理"] is True
        assert cand["最新复查更正"]["更正编号"] == corr["更正编号"]
        assert cand["可重开接办"]["接办ID"] == old["id"]

        # 重开原接办 -> 核对：原接办无出工 -> 重新受理
        resp = fresh_client.post(f"/api/review-acceptances/{old['id']}/reopen", json={})
        data = resp.json()
        assert data["ok"] is True, data
        assert data["decision"] == "reaccept"
        new_acc = data["acceptance"]
        assert new_acc["状态"] == "已接办"
        assert new_acc["原接办ID"] == old["id"]
        assert new_acc["依据更正ID"] == corr["id"]
        assert "新现患" in new_acc["接办范围"] or corr["新现患证据"][:6] in new_acc["接办范围"]

        old_after = data["original"]
        assert old_after["状态"] == "已终止"
        assert "重新受理" in old_after["终止原因"]

        # 同一部位仍只有一个可执行复核（新接办）
        actives = [
            a for a in fresh_client.get("/api/review-acceptances").json()["items"]
            if a["部位键"] == new_acc["部位键"] and a["状态"] in ("已接办", "已出工", "复核中")
        ]
        assert len(actives) == 1
        assert actives[0]["id"] == new_acc["id"]

        # 再次重开旧接办是幂等的：返回已生成的子接办，不重复建单
        again = fresh_client.post(f"/api/acceptances/{old['id']}/reopen", json={}).json()
        assert again["decision"] == "already_reaccepted"
        assert again["acceptance"]["id"] == new_acc["id"]

    def test_correction_without_evidence_does_not_revive(self, fresh_client):
        _control_p2(fresh_client)
        old = _accept_p2(fresh_client)["acceptance"]
        _correction(fresh_client, evidence="", has_new_evidence=False)
        # 无新现患证据：候选仍剔除，重开被拒
        assert _p2_candidate(fresh_client) is None
        data = fresh_client.post(f"/api/review-acceptances/{old['id']}/reopen", json={}).json()
        assert data["ok"] is False
        assert data["decision"] == "no_new_evidence"


# ============================================================
# 5. 重开核对：沿用原出工分支
# ============================================================

class TestCorrectionReopenContinueOriginal:
    def test_dispatched_original_is_continued(self, fresh_client):
        # 风险员先接单并出工
        acc = _accept_p2(fresh_client)["acceptance"]
        disp = fresh_client.post(f"/api/review-acceptances/{acc['id']}/dispatch",
                                 json={"worker": "韩评估", "note": "携虫情调查表到场"})
        assert disp.json()["ok"] is True
        acc = fresh_client.get(f"/api/review-acceptances/{acc['id']}").json()["acceptance"]
        assert acc["状态"] == "已出工"
        assert acc["出工人"] == "韩评估"

        # 防治员随后确认控制：接办资格终止，但出工事实保留
        _control_p2(fresh_client)
        acc = fresh_client.get(f"/api/review-acceptances/{acc['id']}").json()["acceptance"]
        assert acc["状态"] == "已终止"
        assert acc.get("出工事实保留") is True
        assert acc["出工人"] == "韩评估"

        # 巡护更正同部位仍需处理
        corr = _correction(fresh_client)

        # 重开原接办 -> 核对到已有出工 -> 沿用原出工，同一记录回到复核中
        data = fresh_client.post(f"/api/review-acceptances/{acc['id']}/reopen",
                                 json={"correction_id": corr["id"]}).json()
        assert data["ok"] is True, data
        assert data["decision"] == "continue_original"
        reopened = data["acceptance"]
        assert reopened["id"] == acc["id"]
        assert reopened["状态"] == "复核中"
        assert reopened["出工人"] == "韩评估"
        assert reopened["重开次数"] == 1

        # 出工历史可查清是谁已出工
        history = fresh_client.get("/api/work-dispatch-history", params={"pest_id": P2}).json()["items"]
        workers = {e["操作人"] for e in history if e["类型"] == "出工派工"}
        assert "韩评估" in workers

    def test_work_event_ledger_tells_who_did_what(self, fresh_client):
        acc = _accept_p2(fresh_client, officer="韩评估")["acceptance"]
        fresh_client.post(f"/api/review-acceptances/{acc['id']}/dispatch", json={"worker": "韩评估"})
        _control_p2(fresh_client)
        _correction(fresh_client, reporter="李巡护")
        trace = fresh_client.get(f"/api/pest_control/{P2}/handoff-trace").json()
        actors_types = {(e["操作人"], e["类型"]) for e in trace["events"]}
        assert ("吴防治", "防治员确认控制") in actors_types
        assert ("李巡护", "复查更正送达") in actors_types
        assert ("韩评估", "出工派工") in actors_types
        assert trace["receipts"] and trace["corrections"] and trace["acceptances"]


# ============================================================
# 6. 复核结果回写防治记录 + 原班办理下一轮检查
# ============================================================

class TestReviewResultWriteback:
    def test_complete_review_writes_back_and_next_round(self, fresh_client):
        _control_p2(fresh_client)
        old = _accept_p2(fresh_client)["acceptance"]
        _correction(fresh_client)
        new_acc = fresh_client.post(f"/api/acceptances/{old['id']}/reopen", json={}).json()["acceptance"]

        resp = fresh_client.post(
            f"/api/review-acceptances/{new_acc['id']}/complete",
            json={
                "conclusion": "复查确认同处仍有轻度银杏大蚕蛾幼虫危害，控制不彻底",
                "findings": "东南侧树冠卵块孵化率约三成，见新排粪；建议补防并两周后复查",
                "reviewer": "韩评估",
                "next_check_date": "2026-12-22",
            },
        )
        assert resp.json()["ok"] is True
        done = resp.json()["acceptance"]
        assert done["状态"] == "已完成"
        assert done["复核结论"]

        pest = fresh_client.get(f"/api/pest_control/{P2}").json()
        assert pest["最近复核编号"] == done["接办编号"]
        assert "控制不彻底" in pest["最近复核结论"]
        assert pest["最近复核人"] == "韩评估"
        assert pest["下一轮检查日期"] == "2026-12-22"
        assert pest["复核轨迹"] and pest["复核轨迹"][-1]["接办编号"] == done["接办编号"]

        # 原防治班在防治记录上办理下一轮检查（通用动作入口）
        action = fresh_client.post(
            f"/api/pest_control/{P2}/actions",
            json={"action": "办理下轮检查", "remark": "按复核建议补防后安排 12-22 复查"},
        )
        assert action.json()["ok"] is True, action.json()
        pest2 = fresh_client.get(f"/api/pest_control/{P2}").json()
        assert pest2["下一轮检查状态"] == "已安排"
        assert pest2["下一轮安排人"] == "吴防治"

        # 已完成接办不能再重开
        reopen = fresh_client.post(f"/api/review-acceptances/{new_acc['id']}/reopen", json={}).json()
        assert reopen["ok"] is False
        assert reopen["decision"] == "completed"


# ============================================================
# 7. 回执取消：入口同步为取消关联，接办失去依据
# ============================================================

class TestReceiptCancellation:
    def test_cancel_receipt_syncs_all_entries(self, fresh_client):
        receipt = fresh_client.get("/api/link-receipts", params={"pest_id": P2}).json()["items"][0]
        # 先建一个活动接办
        acc = _accept_p2(fresh_client)["acceptance"]
        assert acc["状态"] == "已接办"

        resp = fresh_client.post(f"/api/link-receipts/{receipt['id']}/cancel",
                                 json={"reason": "关联核验有误，取消", "actor": "王主任"})
        assert resp.json()["ok"] is True
        # 活动接办随回执取消终止
        acc_after = fresh_client.get(f"/api/review-acceptances/{acc['id']}").json()["acceptance"]
        assert acc_after["状态"] == "已终止"
        assert "回执" in acc_after["终止原因"]

        # 候选不再包含 P2
        assert _p2_candidate(fresh_client) is None
        # 全景明确呈现已取消关联
        view = fresh_client.get("/api/tree-cross-view/TREE-0001").json()
        link = next(l for l in view["cross_links"] if l.get("receipt_id") == receipt["id"])
        assert link["receipt_status"] == "已取消"
        assert link["active"] is False

        # 不能再凭取消回执接办
        blocked = fresh_client.post("/api/review-acceptances",
                                    json={"receipt_id": receipt["id"]}).json()
        assert blocked["ok"] is False
        assert "已取消" in blocked["message"]


# ============================================================
# 8. 风险评估通用动作「接办」入口
# ============================================================

class TestRiskAssessActionEntry:
    def test_risk_assess_2_jieban_creates_acceptance(self, fresh_client):
        # RISK-0002 是 TREE-0001 的风险评估记录，与 P2 同树
        resp = fresh_client.post("/api/risk_assess/2/actions", json={"action": "接办"})
        assert resp.status_code == 200
        data = resp.json()
        assert data["ok"] is True, data
        assert data["entry"]["最近接办编号"]
        assert data["entry"]["接办记录"]["防治编号"] == "PEST-0002"
        assert data["entry"]["status"] == "风险可控"  # 接办不改评估状态机

        accs = fresh_client.get("/api/review-acceptances", params={"pest_id": P2}).json()["items"]
        assert any(a["接办编号"] == data["entry"]["最近接办编号"] for a in accs)


# ============================================================
# 9. 并发重叠：同部位最多一个可执行复核
# ============================================================

class TestConcurrencyUniqueness:
    def test_concurrent_accepts_yield_single_executable_review(self, fresh_client):
        from app.services.pest_handoff import handoff

        results: list[dict] = []
        errors: list[Exception] = []

        def worker(i: int) -> None:
            try:
                results.append(handoff.accept({"pest_id": P2, "officer": f"风险员{i}"}))
            except Exception as exc:  # noqa: BLE001
                errors.append(exc)

        threads = [threading.Thread(target=worker, args=(i,)) for i in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        assert not errors, errors
        assert all(r["ok"] for r in results)
        accs = handoff.list_acceptances(pest_id=P2)
        active = [a for a in accs if a["状态"] in ("已接办", "已出工", "复核中")]
        assert len(active) == 1, f"同一部位出现 {len(active)} 个可执行复核"


# ============================================================
# 10. 看板契约与回执核验
# ============================================================

class TestBoardContracts:
    def test_overview_keeps_20_business_modules_after_handoff_writes(self, fresh_client):
        """协同集合落库后，运营概览仍是 20 个业务模块、4 张卡片。"""
        _accept_p2(fresh_client)
        _correction(fresh_client)
        resp = fresh_client.get("/api/overview")
        assert resp.status_code == 200
        data = resp.json()
        assert len(data["modules"]) == 20
        assert len(data["cards"]) == 4
        assert all(not m["name"].startswith("handoff_") for m in data["modules"])

    def test_receipt_verify_endpoint(self, fresh_client):
        receipt = fresh_client.get("/api/link-receipts", params={"pest_id": P2}).json()["items"][0]
        resp = fresh_client.post(f"/api/link-receipts/{receipt['id']}/verify", json={"actor": "韩评估"})
        assert resp.status_code == 200
        data = resp.json()
        assert data["ok"] is True
        assert data["receipt"]["核验状态"] == "已核验"
        events = fresh_client.get("/api/work-events", params={"receipt_id": receipt["id"]}).json()["items"]
        assert any(e["类型"] == "回执核验" for e in events)

    def test_alias_risk_assess_accept_namespace(self, fresh_client):
        resp = fresh_client.post("/api/risk_assess/accept", json={"pest_id": P2, "officer": "韩评估"})
        assert resp.status_code == 200
        data = resp.json()
        assert data["ok"] is True
        assert data["acceptance"]["防治编号"] == "PEST-0002"

    def test_accept_first_then_control_then_correction_reopen_reaccept(self, fresh_client):
        """接单先落库（未出工）-> 控制确认在途中对账终止 -> 更正 -> 重开核对为重新受理。"""
        acc = _accept_p2(fresh_client)["acceptance"]
        assert acc["状态"] == "已接办"
        assert acc["status"] == "已接办"  # 中文/英文状态双写
        _control_p2(fresh_client)
        terminated = fresh_client.get(f"/api/review-acceptances/{acc['id']}").json()["acceptance"]
        assert terminated["状态"] == "已终止"
        assert terminated["status"] == "已终止"  # 顶层英文 status 同步
        _correction(fresh_client)
        data = fresh_client.post(f"/api/review-acceptances/{acc['id']}/reopen", json={}).json()
        assert data["decision"] == "reaccept"
        assert data["acceptance"]["原接办ID"] == acc["id"]
        assert data["acceptance"]["status"] == "已接办"

    def test_entities_carry_english_alias_keys(self, fresh_client):
        receipt = fresh_client.get("/api/link-receipts", params={"pest_id": P2}).json()["items"][0]
        assert receipt["receipt_no"] == receipt["回执编号"]
        assert receipt["status"] == receipt["状态"] == "有效"
        assert receipt["source_id"] == P2
        assert receipt["tree_code"] == "TREE-0001"
        assert receipt["location"] == receipt["虫害部位"]

        corr = _correction(fresh_client)
        assert corr["correction_no"] == corr["更正编号"]
        assert corr["conclusion"] == "需要处理"
        assert corr["has_new_evidence"] is True
        assert corr["pest_id"] == P2

        acc = _accept_p2(fresh_client)["acceptance"]
        assert acc["acceptance_no"] == acc["接办编号"]
        assert acc["receipt_id"] == acc["回执ID"]
        assert acc["officer"] == "韩评估"
        assert "实际复核虫情范围" in acc["scope"]
