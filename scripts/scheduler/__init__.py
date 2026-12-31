"""生产定时调度命名空间（C1 分层）。

将原混置于 ``scripts/dev/`` 的生产调度基础设施（webhook 告警/内容通道、
定时业务脚本包装器、持仓盘中槽位快照）收口到独立包 ``scripts/scheduler/``；
``scripts/dev/`` 同名路径保留零破坏别名 shim（同模块对象），兼容既有 DSH
定时任务、CLI 调用与测试。
"""

from __future__ import annotations

from scheduler import position_slot, scheduled_job, webhook

__all__ = ["position_slot", "scheduled_job", "webhook"]
