"""校验技术快评的真实文本输出，区分正常评分、正确降级和命令失败。"""

import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def check_output(output: str, code: str) -> str:
    header, _, body = output.partition("\n")
    if f"({code})" not in body or "不构成投资建议" not in body:
        raise ValueError("缺少请求标的或免责声明")
    if header.startswith("> 数据完整性：ok "):
        score = re.search(r"^评分: (\d+(?:\.\d+)?)/100", body, re.MULTILINE)
        if not score or float(score[1]) > 100 or "\nMACD: " not in body or "暂停技术判断" in body:
            raise ValueError("正常快评缺少有效评分或 MACD，或混入暂停判断提示")
        return "评分与 MACD 正常"
    if header.startswith("> ⚠️ 数据完整性：degraded "):
        if "暂停方向与仓位判断" not in header or "暂停技术判断" not in body or "K线日期" not in body:
            raise ValueError("降级时缺少时点或暂停判断提示")
        if re.search(r"评分|(?:买入|卖出|MACD|趋势|支撑)[：:]", body):
            raise ValueError("降级后仍输出评分或方向信号")
        return f"降级保护正常，未验证实时指标。{header}"
    raise ValueError("数据不可用或完整性首行缺失")


def main(args: list[str]) -> int:
    result = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "technical.py"), *args],
        stdout=subprocess.PIPE,
        text=True,
        timeout=180,
    )
    if result.returncode:
        print(f"技术命令退出码 {result.returncode}", file=sys.stderr)
        return 1
    try:
        print(check_output(result.stdout, args[0]))
    except ValueError as exc:
        print(f"{exc}，输出前 400 字为 {result.stdout[:400]}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
