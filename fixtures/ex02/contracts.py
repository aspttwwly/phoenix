"""Shared contracts: parameter rows, pool rows, orders/fills, account state.

Field names and enums come from FRAMEWORK §3/§4/§9. Validation lives here so the
optimizer, publisher and daily runner cannot drift apart.
"""
from __future__ import annotations

from dataclasses import dataclass, field, asdict
from datetime import datetime
from decimal import Decimal
from typing import Any

SCHEMA_VERSION = "mr_params_v1"
STRATEGY_VERSION = "vwap_mad_repair_v1"
STRUCTURE = dict(center="vwap", boundary="mad", filtered=True)

PARAM_COLUMNS = [
    "schema_version", "strategy_version", "package_id", "parameter_id", "symbol", "status",
    "target_month", "train_start", "train_end", "generated_at", "published_at",
    "effective_from", "effective_to",
    "center", "boundary", "filtered",
    "n", "m", "entry", "stop", "a", "b", "h", "u",
    "round_planned", "round_success", "seed_support", "history_closed",
    "history_entry_months", "neighbor_status",
]
NUMERIC = ("n", "m", "entry", "stop", "a", "b", "h", "u")
STATUS = {"SELECTED", "NO_QUALIFIED_PARAMETERS", "INSUFFICIENT_HISTORY",
          "SEARCH_FAILED", "NOT_EVALUATED", "REJECTED_NEIGHBOR", "REJECTED_HISTORY"}
BOUNDS = dict(n=(20, 120, 1), m=(10, 60, 1), entry=(0.5, 3.0, 0.1), stop=(1.0, 3.0, 0.1),
              a=(0.0, 0.5, 0.05), b=(0.5, 2.0, 0.1), h=(3, 10, 1), u=(0.0, 0.005, 0.0005))


class ContractError(ValueError):
    """Raised when a row breaks the frozen contract."""


def parse_time(value: str) -> datetime:
    try:
        stamp = datetime.fromisoformat(value)
    except ValueError as exc:
        raise ContractError(f"时间不是 RFC3339：{value}") from exc
    if stamp.tzinfo is None:
        raise ContractError(f"时间缺少时区：{value}")
    return stamp


def in_bounds(name: str, value: float) -> bool:
    low, high, step = BOUNDS[name]
    if not low <= value <= high:
        return False
    if name in {"n", "m", "h"}:
        return float(value).is_integer()
    return abs(round((value - low) / step) * step + low - value) < 1e-9


@dataclass(frozen=True)
class ParamRow:
    symbol: str
    status: str
    target_month: str
    effective_from: str
    effective_to: str
    generated_at: str
    published_at: str
    package_id: str
    parameter_id: str = ""
    train_start: str = ""
    train_end: str = ""
    n: float | None = None
    m: float | None = None
    entry: float | None = None
    stop: float | None = None
    a: float | None = None
    b: float | None = None
    h: float | None = None
    u: float | None = None
    round_planned: int = 30
    round_success: int = 0
    seed_support: int = 0
    history_closed: int = 0
    history_entry_months: int = 0
    neighbor_status: str = "NOT_CHECKED"
    reason: str = ""

    def validate(self) -> None:
        if self.status not in STATUS:
            raise ContractError(f"未知状态：{self.status}")
        if not self.symbol.endswith((".SZ", ".SH", ".BJ")):
            raise ContractError(f"股票代码须带交易所：{self.symbol}")
        parse_time(self.effective_from)
        parse_time(self.effective_to)
        parse_time(self.generated_at)
        parse_time(self.published_at)
        if parse_time(self.effective_from) >= parse_time(self.effective_to):
            raise ContractError("effective_from 必须早于 effective_to")
        if parse_time(self.generated_at) > parse_time(self.published_at):
            raise ContractError("generated_at 不能晚于 published_at")
        if self.status == "SELECTED":
            if any(getattr(self, name) is None for name in NUMERIC):
                raise ContractError(f"已选参数缺字段：{self.symbol}")
            for name in NUMERIC:
                if not in_bounds(name, float(getattr(self, name))):
                    raise ContractError(f"参数越界或步长不符：{self.symbol}.{name}={getattr(self, name)}")
            if self.round_success > self.round_planned:
                raise ContractError("round_success 不能超过 round_planned")
        elif any(getattr(self, name) is not None for name in NUMERIC):
            raise ContractError(f"未合格行不得携带参数：{self.symbol}")
        if self.status != "SELECTED" and not self.reason:
            raise ContractError(f"非 SELECTED 行必须有原因：{self.symbol}")

    def csv_row(self) -> dict[str, Any]:
        row = {k: "" if v is None else v for k, v in asdict(self).items() if k != "reason"}
        row.update(schema_version=SCHEMA_VERSION, strategy_version=STRATEGY_VERSION,
                   **STRUCTURE)
        return {k: row[k] for k in PARAM_COLUMNS}


@dataclass(frozen=True)
class PackageMeta:
    package_id: str
    strategy_version: str
    target_month: str
    generated_at: str
    published_at: str
    effective_from: str
    effective_to: str
    publication_seq: int
    csv_name: str
    csv_sha256: str
    rows: int
    selected: int
    data_hash: str = ""
    code_hash: str = ""
    config_hash: str = ""
    pool_hash: str = ""
    algorithm: str = "bounded_random_coarse_fine_global_x30"
    budget: dict = field(default_factory=dict)
    evidence: dict = field(default_factory=dict)
    status: str = "PUBLISHED"

    def validate(self) -> None:
        if self.status not in {"PUBLISHED", "REJECTED"}:
            raise ContractError(f"未知发布状态：{self.status}")
        if parse_time(self.generated_at) > parse_time(self.published_at):
            raise ContractError("generated_at 不能晚于 published_at")
        if parse_time(self.effective_from) >= parse_time(self.effective_to):
            raise ContractError("生效区间非法")
        if self.publication_seq < 1:
            raise ContractError("publication_seq 必须从 1 递增")
        if self.rows < 0 or self.selected < 0 or self.selected > self.rows:
            raise ContractError("行数统计非法")


@dataclass(frozen=True)
class PoolRow:
    symbol: str
    board: str
    pool_status: str
    as_of: str
    effective_from: str
    can_open: bool
    score: float | None = None
    rank: int | None = None
    reason: str = ""
    pool_policy_id: str = ""
    source_hash: str = ""


OPEN_STATUS = {"ACTIVE"}


def can_open_new(row: PoolRow) -> bool:
    """Only ACTIVE rows may open; unknown/other states never do."""
    return row.can_open and row.pool_status in OPEN_STATUS


@dataclass
class Signal:
    signal_at: str
    decision_at: str
    earliest_execute_at: str
    symbol: str
    action: str
    reason: str
    parameter_id: str | None = None
    package_id: str | None = None
    plan_id: str | None = None
    revision: int | None = None
    reference_price: float | None = None
    entry_upper: float | None = None
    entry_lower: float | None = None
    levels: dict | None = None
    quantity: int | None = None

    def validate(self) -> None:
        if self.action not in {"BUY", "SELL", "HOLD", "NO_ENTRY"}:
            raise ContractError(f"未知信号动作：{self.action}")
        if parse_time(self.earliest_execute_at) < parse_time(self.decision_at):
            raise ContractError("成交时点不得早于决策时点")


@dataclass
class Order:
    order_id: str
    signal_at: str
    earliest_execute_at: str
    symbol: str
    side: str
    quantity: int
    status: str
    reason: str
    limit_price: float | None = None
    plan_id: str | None = None
    revision: int | None = None
    package_id: str | None = None


@dataclass
class Fill:
    fill_id: str
    order_id: str
    day: str
    symbol: str
    side: str
    quantity: int
    price: float
    fee: float
    cash_delta: float
    reason: str
    plan_id: str | None = None


@dataclass
class PlanState:
    plan_id: str
    symbol: str
    entry_day: str
    entry_price: float
    quantity: int
    remaining: int
    leg1: int
    sold1: int = 0
    stop: float = 0.0
    tp1: float = 0.0
    tp2: float = 0.0
    revision: int = 0
    parameter_id: str = ""
    package_id: str = ""
    entry_factor: float = 1.0
    pending_stop: str | None = None
    last_mark: float = 0.0


@dataclass
class AccountState:
    account_id: str
    cash: float = 0.0
    initial_cash: float = 0.0
    reserved_cash: float = 0.0
    positions: dict[str, PlanState] = field(default_factory=dict)
    applied_orders: list[str] = field(default_factory=list)
    intents: dict[str, dict] = field(default_factory=dict)
    last_processed_day: str = ""
    last_package_id: str = ""
    equity: float = 0.0

    def position_of(self, symbol: str) -> PlanState | None:
        return self.positions.get(symbol)

    def sellable(self, symbol: str, day: str) -> int:
        position = self.positions.get(symbol)
        if position is None or position.entry_day >= day:
            return 0
        return position.remaining


def money(value: float) -> Decimal:
    return Decimal(str(value)).quantize(Decimal("0.01"))