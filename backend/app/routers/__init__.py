"""业务路由汇总：协同/跨模块路由必须优先注册，避免被动态/{module}路由抢先匹配。"""
from __future__ import annotations

from app.routers import handoff, cross_module, resource

# handoff 提供 /api/risk_assess/candidates 等字面量路径，必须先于 resource 的
# /api/{module}/{entry_id} 动态路由注册。
ROUTERS = [handoff, cross_module, resource]
