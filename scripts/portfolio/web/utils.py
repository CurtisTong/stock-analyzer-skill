"""
工具函数模块。

提供认证、数据解析等工具函数。
"""

import json
import math
import os
import secrets
import stat
import threading
import time
from pathlib import Path
from typing import Any, Optional

# 模块级状态
_pm = None
_lock = threading.RLock()
_server_start = time.time()
_data_file: Optional[str] = None
_log_lock = threading.Lock()
_token = None
_virtual_mode = False

# Bearer Token 认证
_TOKEN_DIR = Path.home() / ".config" / "stock-analyzer"
_TOKEN_FILE = _TOKEN_DIR / "portfolio_web.token"

# 防御性常量
MAX_BODY_BYTES = 8 * 1024


def _ensure_token() -> str:
    """读取或生成 Bearer token（线程安全 + 原子 0600 创建，消除权限 TOCTOU）。"""
    global _token
    if _token is not None:
        return _token

    with _lock:
        if _token is not None:
            return _token

        _TOKEN_DIR.mkdir(parents=True, exist_ok=True, mode=0o700)
        try:
            _TOKEN_DIR.chmod(0o700)
        except OSError:
            pass

        if _TOKEN_FILE.exists():
            stored = _TOKEN_FILE.read_text(encoding="utf-8").strip()
            if stored:
                _token = stored
                return _token

        new_token = secrets.token_urlsafe(32)
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
        try:
            fd = os.open(str(_TOKEN_FILE), flags, stat.S_IRUSR | stat.S_IWUSR)
        except FileExistsError:
            # 另一进程抢先创建：读取其 token，避免两进程各自持有不同 token
            stored = _TOKEN_FILE.read_text(encoding="utf-8").strip()
            if stored:
                _token = stored
                return _token
            fd = os.open(str(_TOKEN_FILE), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, stat.S_IRUSR | stat.S_IWUSR)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fd = -1
                fh.write(new_token + "\n")
        finally:
            if fd >= 0:
                try:
                    os.close(fd)
                except OSError:
                    pass
        try:
            _TOKEN_FILE.chmod(stat.S_IRUSR | stat.S_IWUSR)  # 0o600
        except OSError:
            pass
        _token = new_token
        return _token


def _err(msg: str, code: int = 400, detail: str = "") -> dict:
    """生成错误响应。"""
    return {"ok": False, "error": msg, "code": code, "detail": detail}


def _ok(data: Any, warn: Optional[list] = None, meta: Optional[dict] = None) -> dict:
    """生成成功响应。"""
    payload = {"ok": True, "data": data}
    if warn:
        payload["warn"] = warn
    if meta:
        payload["meta"] = meta
    return payload


def _get_pm(virtual: Optional[bool] = None):
    """获取 PortfolioManager 单例。"""
    global _pm
    if virtual is None:
        virtual = _virtual_mode
    with _lock:
        if _pm is None or _pm.is_virtual != virtual:
            from portfolio import PortfolioManager

            _pm = PortfolioManager(path=_data_file, virtual=virtual)
        return _pm


def _reset_pm_for_tests() -> None:
    """测试用：清空单例。"""
    global _pm
    with _lock:
        _pm = None


def _reject_json_constant(token: str):
    """json.loads 的 parse_constant 钩子：拒绝 NaN/Infinity（review P1-26）。"""
    raise ValueError(f"non-finite JSON number is not allowed: {token}")


def loads_json(text: str) -> Any:
    """严格 JSON 解析：NaN/Infinity/-Infinity 一律 400（review P1-26）。

    json.loads 默认接受这些非标准常量，float('nan') < 0 恒 False 会绕过
    所有数值校验，json.dump 又会写出非法 JSON 污染盈亏与整个数据文件。
    """
    return json.loads(text, parse_constant=_reject_json_constant)


def _parse_float(v: Any) -> Optional[float]:
    """解析浮点数；NaN/Infinity 视为非法输入返回 None（review P1-26）。"""
    if v is None or isinstance(v, bool):
        return None
    try:
        number = float(v)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if math.isfinite(number) else None


def _parse_int(v: Any) -> Optional[int]:
    """解析整数；非有限数/布尔值一律拒绝（review P1-26）。"""
    if v is None or isinstance(v, bool):
        return None
    try:
        number = float(v)
    except (TypeError, ValueError, OverflowError):
        return None
    if not math.isfinite(number) or number != int(number):
        return None
    return int(number)


def _to_bool_str_list(v: Any) -> Optional[list]:
    """tags 字段：接受 list / 逗号分隔 str。"""
    if v is None:
        return None
    if isinstance(v, list):
        return [str(x).strip() for x in v if str(x).strip()]
    if isinstance(v, str):
        return [x.strip() for x in v.split(",") if x.strip()]
    return None


def _collect_code_name_map(pm=None) -> list:
    """只从当前账户和公共板块列表生成候选，模拟盘不读取实盘。"""
    scripts_data = Path(__file__).parent.parent.parent / "data"
    seen = {}
    with _lock:
        pm = pm if pm is not None else _get_pm()
        for entry in pm.get_positions() + pm.get_watchlist():
            code = (entry.get("code") or "").lower()
            if code and code not in seen:
                seen[code] = entry.get("name") or ""

    p = scripts_data / "sector_stocks.json"
    if p.exists():
        try:
            data = loads_json(p.read_text(encoding="utf-8"))
            for v in data.values():
                if isinstance(v, list):
                    for code in v:
                        c = (code or "").lower()
                        if c and c not in seen:
                            seen[c] = ""
        except (OSError, ValueError):
            pass

    return [(c, n) for c, n in seen.items()]
