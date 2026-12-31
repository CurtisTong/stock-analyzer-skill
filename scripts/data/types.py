"""统一数据类型定义。"""

from dataclasses import dataclass, asdict, field
from typing import List, Optional

# P2-1 残余（docs/code-review-2026-11-30.md §15.5-1，2026-12-01 第四轮）：
# Quote 中"估值/换手"类字段。数据源不提供时属性仍保留 float 0.0 占位（最小侵入，
# 兼容全仓既有的 `> 0` 比较），缺失语义由 ``Quote.missing_fields`` 显式承载：
#   - 属性缺失（或最小源 0 占位）时字段名进入 ``missing_fields``；
#   - ``to_dict()`` 对缺失字段输出 ``None``（与 ``KlineBar.amount_missing`` 同口径），
#     报告/LLM/因子消费方不会再看到伪 0；
#   - 直接读属性（``quote.pe``）的路径可用 ``quote.is_missing("pe")`` 判缺失。
QUOTE_VALUATION_FIELDS: tuple[str, ...] = ("pe", "pb", "total_cap", "circulating_cap", "turnover")


@dataclass(frozen=True)
class QuoteEvidence:
    """本次报价证据。空链表示直连，None 表示旧缓存没有记录链。"""

    source: str
    fallback_chain: list[dict] | None
    cache_hit: bool = False


class QuoteRow(dict):
    """进程内随行传递证据，保持裸行情 JSON 的字段不变。"""

    def __init__(self, row: dict, evidence: QuoteEvidence):
        super().__init__(row)
        self.evidence = evidence

    def copy(self):
        return QuoteRow(self, self.evidence)


class QuoteBatch(list):
    """列表只含已返回的报价，另保留本批失败标的的事件。"""

    def __init__(self, rows, failures: dict[str, list[dict]]):
        super().__init__(rows)
        self.failures = failures


@dataclass
class Quote:
    """统一行情数据结构。"""

    code: str = ""
    name: str = ""
    price: float = 0.0
    prev_close: float = 0.0
    open: float = 0.0
    high: float = 0.0
    low: float = 0.0
    change_pct: float = 0.0
    change_amt: float = 0.0
    volume: int = 0  # 股（统一单位：腾讯手×100，新浪/东财原值）
    amount: float = 0.0  # 元（统一单位：腾讯万×10000，东财万×10000，新浪原值）
    turnover: float = 0.0  # %
    pe: float = 0.0
    pe_type: str = ""  # PE 口径："dynamic"(动态) / "ttm"(滚动) / ""(未知/无PE)
    pb: float = 0.0
    total_cap: float = 0.0  # 亿
    circulating_cap: float = 0.0
    source: str = ""
    fetch_time: str = ""  # 数据获取时间 ISO 格式
    quote_time: str = ""  # 行情源自身成交/快照时间 ISO 格式（如腾讯 f[30]/新浪 f[30..31]）
    volume_ratio: Optional[float] = None  # 量比（可选，数据源未提供时为 None）
    # T23: 停牌/涨跌停标识（fetcher 可选填充，默认 False/0 表示未知或未停牌）
    is_suspended: bool = False  # 是否停牌
    limit_up: float = 0.0  # 涨停价（0 表示未知）
    limit_down: float = 0.0  # 跌停价（0 表示未知）
    # 数据源返回的行业（fetcher 可选填充，默认空走 keyword 推断）
    industry: str = ""
    # P1-7 (2026-11-21 review §3.1 #7)：最小数据源标记。
    # THS 走 K 线端点，PE/PB/市值/换手用 0 占位且非实时，必须显式标记，
    # 让 data_quality 判降级、下游不再把 0 当真实估值。
    is_minimal: bool = False
    is_realtime: bool = True  # 默认实时；THS 等 K 线端点源置 False
    # P2-1 残余（§15.5-1，第四轮）：缺失字段名（见模块级 QUOTE_VALUATION_FIELDS）。
    # 修复前：新浪最小源的 PE/PB/市值/换手率在信封层被置 None，但 Quote 对象内仍是
    # 0.0，内部直接读 quote.pe / quote.total_cap 的路径继续把 0 当未知/最优。
    # 这里按"最小侵入"保留 float 字段（改 Optional 会波及全仓 `> 0` 比较与
    # 序列化契约），用本字段承载缺失语义；缺省空元组 = 无缺失，旧构造方不受影响。
    # 消费方：`quote.is_missing("pe")` 或 `quote.to_dict()`（缺失字段→None）。
    missing_fields: tuple[str, ...] = ()
    evidence: QuoteEvidence | None = field(default=None, repr=False, compare=False)

    def has_basic_data(self) -> bool:
        return self.price > 0

    def is_missing(self, field_name: str) -> bool:
        """字段是否为"缺失/未知"（区别于真实值 0）。"""
        return field_name in self.missing_fields

    def to_dict(self) -> dict:
        data = asdict(self)
        # 缺失语义透出到 dict/JSON：字段置 None + missing_fields 列表，
        # 避免"0 占位"被报告、因子或 LLM 当成真实估值/流动性。
        data["missing_fields"] = list(self.missing_fields)
        for name in self.missing_fields:
            if name in data:
                data[name] = None
        evidence = data.pop("evidence")
        return QuoteRow(data, QuoteEvidence(**evidence)) if evidence else data


@dataclass
class KlineBar:
    """统一 K 线数据结构。"""

    day: str = ""
    open: float = 0.0
    high: float = 0.0
    low: float = 0.0
    close: float = 0.0
    volume: int = 0  # 股（统一单位）
    amount: float = 0.0
    pct_chg: float = 0.0
    source: str = ""
    fetch_time: str = ""  # 数据获取时间 ISO 格式
    # P0-2 (2026-11-21 review §2)：复权口径元信息。
    #   "qfq"  = 前复权（eastmoney/tencent 等）
    #   "none" = 不复权（sina，唯一不支持复权的源，已降为最后兜底）
    #   ""     = 未知/未标注（其它源，默认空串保持向后兼容）
    # 下游计算 MA/MACD/回测收益前应检查该字段，避免跨口径混用。
    adjust: str = ""
    # P2-1 (2026-11-30 review §14.5-1)：成交额缺失的**显式标记**。
    # 新浪/akshare 等源不返回成交额，修复前统一落 0，被下游当成"真实成交额 0"：
    # `_calc_amihud` 得 0（= 流动性最好，不触发动量因子的流动性惩罚）、regime
    # 20 日均额 = 0（伪装成极端缩量）、hot_rank 多日榜 recent_amount 全 0 排序失效。
    #
    # 取舍（为什么不用 Optional[float]）：全仓仍有多处 `bar.amount > 0` 的既有
    # 比较（如 `strategies/regime/classifier.py` 的回测路径、`technical/pipeline`
    # 的金额过滤），改 Optional 会在 None 上抛 TypeError 并波及本轮不可改文件；
    # 按"最小侵入"保留 float 0.0 作为占位，缺失语义由本字段承载：
    #   True  = 该 bar 的 amount 不可用（0.0 只是占位，禁止当真实成交额消费）
    #   False = amount 可用（0.0 也可能是真实值，如停牌日成交额）
    # 序列化（to_dict）在缺失时把 amount 置 None，JSON 消费方不会看到伪 0。
    amount_missing: bool = False

    def to_dict(self) -> dict:
        data = asdict(self)
        if self.amount_missing:
            # 缺失语义透出到 JSON：amount=null + amount_missing=true，
            # 避免"amount=0.0"被报告/LLM 当成真实成交额。
            data["amount"] = None
        return data

    def get(self, key: str, default=None):
        """#9: dict 兼容方法，支持 b.get('close') 语法访问 dataclass 字段。

        同时支持 day -> date 别名（部分代码用 'date' 键名）。
        """
        if key == "date":
            return self.day
        return getattr(self, key, default)

    def __getitem__(self, key: str):
        """#9: dict 兼容方法，支持 b['close'] 语法。"""
        if key == "date":
            return self.day
        return getattr(self, key)


@dataclass
class FinanceRecord:
    """统一财务数据结构。

    (2026-07-21): 数值字段从 ``float = 0.0`` 改为 ``Optional[float] = None``，
    区分"未披露"（None）与"披露了但确实为 0"（0.0）。
    业务层读取前必须 None-aware：None 时走"未知"分支（中性分/跳过判断/不显示）。
    """

    report_date: str = ""
    # 报告期类型（2026-07-23 宝丰能源 PE 口径修正）：
    #   annual     = 年报（report_date -12-31）
    #   cumulative = 累计（中报 -06-30 / 三季报 -09-30）
    #   quarterly  = 单季（一季报 -03-31）
    #   ""         = 未标注（akshare 不返回 REPORT_TYPE / 旧数据）
    # 下游算 PE 前必须先看本字段：单季 EPS 不可直接做 price/eps。
    period_type: str = ""
    # 核心指标（None = 未披露/字段映射失败/数据源不返回）
    eps: Optional[float] = None  # 每股收益
    roe: Optional[float] = None  # ROE(%)
    revenue_yoy: Optional[float] = None  # 营收同比(%)
    net_profit_yoy: Optional[float] = None  # 净利同比(%)
    gross_margin: Optional[float] = None  # 毛利率(%)
    net_margin: Optional[float] = None  # 净利率(%)
    debt_ratio: Optional[float] = None  # 负债率(%)
    bps: Optional[float] = None  # 每股净资产
    ocf_per_share: Optional[float] = None  # 每股经营现金流
    goodwill: Optional[float] = None  # 商誉（亿元）
    pledge_ratio: Optional[float] = None  # 质押比例(%)
    source: str = ""
    fetch_time: str = ""  # 数据获取时间 ISO 格式
    goodwill_ratio: Optional[float] = None  # 商誉/总资产(%)
    consecutive_dividend_years: Optional[int] = None  # 连续分红年数（None=未披露，0=确认未分红）
    dividend_yield: Optional[float] = None  # 股息率(%)，None=未采集
    dps: Optional[float] = None  # 每股现金分红（元）
    major_shareholder_reduction: Optional[float] = None  # 大股东减持比例(%)
    violation_penalty: Optional[float] = None  # 违规处罚金额
    audit_opinion: str = ""  # 审计意见类型
    # 绝对值字段（亿元；东财返回"元"，mappers 层 /1e8 转亿元）
    total_revenue: Optional[float] = None  # 营业总收入(亿)
    accounts_receivable: Optional[float] = None  # 应收账款(亿)
    cash_and_equivalents: Optional[float] = None  # 货币资金(亿)
    short_term_borrowing: Optional[float] = None  # 短期借款(亿)
    related_party_revenue: Optional[float] = None  # 关联交易收入(亿)
    parent_net_profit: Optional[float] = None  # 归母净利润(亿)
    deducted_net_profit: Optional[float] = None  # 扣非净利润(亿)
    total_liability: Optional[float] = None  # 负债总额(亿)
    total_assets: Optional[float] = None  # 总资产(亿，计算字段=负债/负债率)
    net_assets: Optional[float] = None  # 净资产(亿，计算字段=bps×股本)
    # 偿债能力 + 季度环比维度（东财主要指标已返回，原被丢弃）
    quick_ratio: Optional[float] = None  # 速动比率
    current_ratio: Optional[float] = None  # 流动比率
    deducted_np_yoy: Optional[float] = None  # 扣非净利同比(%)——累计口径（年初至报告期末）
    deducted_np_q_yoy: Optional[float] = None  # 扣非净利单季同比(%)——仅部分报告期有单季拆分
    revenue_qoq: Optional[float] = None  # 营收季度环比(%)
    profit_qoq: Optional[float] = None  # 净利季度环比(%)
    # 存货/营运能力（东财主要指标已返回 CHZZL/CHZZTS，原被丢弃）
    inventory_turnover: Optional[float] = None  # 存货周转率(次)
    inventory_days: Optional[float] = None  # 存货周转天数(天)
    # 存货绝对额（akshare 资产负债表 fetcher 提供，亿元）
    inventory: Optional[float] = None  # 存货(亿)
    disclosure_date: str = ""  # 实际披露日，源未提供时留空

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class FinanceMeta:
    """财务数据获取元信息（2026-07-21 新增）。

    与 FinanceRecord 列表一起返回，记录：
    - 数据来源（主源 / 降级源）
    - 期数完整性（实际 vs 请求）
    - 字段缺失降级列表
    - 是否缓存命中

    注：`is_stale` / `stale_reason` 字段为预留位，当前 `get_finance()` 尚未自动填充；
    调用方请使用 `scripts.business.finance_freshness.check_finance_freshness()`
    单独判定（见 board_overrides 板块差异化披露）。
    """

    source: str = ""  # 主源名（"eastmoney"）
    fallback_source: str = ""  # 降级源名（如 "akshare_finance"）
    requested_periods: int = 0  # 请求期数
    actual_periods: int = 0  # 实际返回期数
    is_periods_truncated: bool = False  # 实际 < 请求 → 触发降级告警
    is_degraded: bool = False  # 任一字段缺失/降级
    degraded_fields: List[str] = field(default_factory=list)  # 缺失字段名列表
    fetch_time: str = ""  # ISO 时间戳
    cache_hit: bool = False  # 缓存命中
    is_stale: bool = False  # 预留位：财报过期；当前由 check_finance_freshness() 单独判定
    stale_reason: str = ""  # 预留位：过期原因
    last_error: str = ""  # 最后一次异常描述

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class MarginData:
    """融资融券数据结构。"""

    date: str = ""  # 日期
    code: str = ""  # 股票代码
    rzye: float = 0.0  # 融资余额（元）
    rqye: float = 0.0  # 融券余额（元）
    rzmre: float = 0.0  # 融资买入额
    rzche: float = 0.0  # 融资偿还额
    rzjme: float = 0.0  # 融资净买入额
    rqmcl: float = 0.0  # 融券卖出量
    rqchl: float = 0.0  # 融券偿还量
    rqjmg: float = 0.0  # 融券净卖出量
    rqyl: float = 0.0  # 融券余量

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class HolderData:
    """股东户数数据结构。"""

    end_date: str = ""  # 截止日期
    code: str = ""  # 股票代码
    holder_num: int = 0  # 股东户数
    avg_amount: float = 0.0  # 户均持股（股）
    holder_num_change: float = 0.0  # 股东户数变化率(%)
    prev_holder_num: int = 0  # 上期股东户数
    concentration: str = ""  # 集中度评级（持续集中/提升/分散）

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class TopHolderRecord:
    """十大流通股东数据结构。"""

    end_date: str = ""  # 截止日期
    rank: int = 0  # 排名
    holder_name: str = ""  # 股东名称
    holder_type: str = ""  # 股东类型（基金/QFII/社保/券商/一般法人/个人）
    hold_num: float = 0.0  # 持股数量（万股）
    hold_ratio: float = 0.0  # 持股比例(%)
    change: float = 0.0  # 变动（万股，正=增持）
    change_type: str = ""  # 变动类型（新进/增持/减持/不变）
    is_institution: bool = False  # 是否为机构

    def to_dict(self) -> dict:
        return asdict(self)
