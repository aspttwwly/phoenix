import os
import pandas as pd
import numpy as np
from tqdm import tqdm
from pathlib import Path  # ← 新增：用 Path 统一管理路径
import logging
import re
import zipfile
import xml.etree.ElementTree as ET
import shutil

# 配置日志输出
logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')

# 以脚本所在目录为锚点
BASE = Path(__file__).resolve().parent
LEDGER_PATH = BASE / '右侧仓位_positions_ledger.csv'
MANUAL_HOLDINGS_PATH = BASE / '人工实际持仓右侧.csv'
ANNUAL_META_COLS = [
    '策略持仓', '实际持仓', '持仓校准', '策略成本', '实际成本',
    '策略建仓日', '实际建仓日', '辅助状态', '辅助分数', 'AQI', 'EFR', 'RFR', '辅助备注'
]
LEDGER_REFRESH_COLS = [
    'position_id', 'stock', '名称', '策略', 'side', 'signal_date', 'entry_date', 'entry_price', 'qty',
    'param_version_id', 'param_snapshot_json', 'partial1_done', 'status', 'notes', 'floating_pnl',
    'floating_pnl_pct', 'updated_at', 'highest_close',
    '策略持仓', '实际持仓', '实际持仓手数', '策略成本价', '实际成本价',
    '策略建仓日期', '实际建仓日期', '实际持仓备注', '持仓校准状态', '持仓差值',
    'aux_permission_state', 'aux_permission_score', 'aux_permission_comment',
    'aux_aqi_state', 'aux_efr_state', 'aux_rfr_state',
    '持仓校准', '策略成本', '实际成本', '策略建仓日', '实际建仓日',
    '辅助状态', '辅助分数', 'AQI', 'EFR', 'RFR', '辅助备注'
]
LEDGER_TEXT_COLS = {
    'position_id', 'stock', '名称', '策略', 'side', 'signal_date', 'entry_date',
    'param_version_id', 'param_snapshot_json', 'status', 'notes', 'updated_at',
    '策略建仓日期', '实际建仓日期', '实际持仓备注', '持仓校准状态',
    'aux_permission_state', 'aux_permission_comment', 'aux_aqi_state', 'aux_efr_state', 'aux_rfr_state',
    '持仓校准', '策略建仓日', '实际建仓日', '辅助状态', 'AQI', 'EFR', 'RFR', '辅助备注'
}
SHORT_DATE_FORMAT = 'yyyy-mm-dd'

def fix_excel_filter_issue(file_path):
    """
    修复Excel文件中的筛选器问题
    通过直接修改XML来移除有问题的筛选器设置
    返回修复后的临时文件路径，如果失败返回None
    """
    temp_path = None
    try:
        # 创建临时文件
        temp_path = file_path.parent / f"_temp_fix_{file_path.name}"
        
        # 打开zip文件（Excel文件本质上是zip）
        with zipfile.ZipFile(file_path, 'r') as zin:
            with zipfile.ZipFile(temp_path, 'w', zipfile.ZIP_DEFLATED) as zout:
                for item in zin.infolist():
                    data = zin.read(item.filename)
                    # 如果是worksheet文件，尝试修复筛选器
                    if item.filename.startswith('xl/worksheets/sheet') and item.filename.endswith('.xml'):
                        try:
                            root = ET.fromstring(data)
                            # 查找并移除autoFilter元素
                            namespace = {'main': 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'}
                            for auto_filter in root.findall('.//main:autoFilter', namespace):
                                root.remove(auto_filter)
                            # 重新序列化
                            data = ET.tostring(root, encoding='utf-8', xml_declaration=True)
                        except Exception:
                            # 如果解析失败，使用原始数据
                            pass
                    zout.writestr(item, data)
        
        return temp_path
    except Exception as e:
        logging.warning(f"修复Excel文件失败: {e}")
        # 如果修复失败，尝试删除临时文件
        if temp_path and temp_path.exists():
            try:
                temp_path.unlink()
            except:
                pass
        return None

def normalize_code(s: str) -> str:
    """将各种形态的代码归一为 sh###### / sz###### 或 6位数字。
    """
    if s is None:
        return ""
    s = str(s).strip()
    # 1) 纯数字或形如 600000.0 这样的“数字.0...”
    m = re.fullmatch(r'(\d+)(?:\.0+)?', s)
    if m:
        return m.group(1).zfill(6)
    s2 = s.lower().replace('-', '').replace(' ', '')
    # 2) 形如 603893.sh / 000001.sz / 603893.ss
    if '.' in s2:
        num, suf = s2.split('.', 1)
        if num.isdigit():
            suf_up = suf.upper()
            if suf_up in ('SH', 'SS'):
                return f"sh{num.zfill(6)}"
            if suf_up == 'SZ':
                return f"sz{num.zfill(6)}"
    # 3) 形如 sh600000 / sz000001
    if s2.startswith(('sh', 'sz')) and s2[2:].isdigit():
        return s2[:2] + s2[2:].zfill(6)
    # 4) 形如 600000sh / 000001sz
    m2 = re.fullmatch(r'(\d{1,6})(sh|sz)', s2)
    if m2:
        return f"{m2.group(2)}{m2.group(1).zfill(6)}"
    # 5) 兜底：如果主体是数字，返回6位数字；否则原样返回
    num_only = re.sub(r'\D', '', s2)
    if num_only.isdigit() and 1 <= len(num_only) <= 6:
        return num_only.zfill(6)
    return s2

# 把年表的日期列做“旧名→新名”的映射，避免长度不等报错
def build_date_rename_map(cols):
    mapping = {}
    for c in cols:
        sc = str(c)
        if 'Price' in sc:
            continue
        try:
            clean = pd.to_datetime(sc.split('.')[0]).strftime('%Y-%m-%d')
            mapping[c] = clean
        except Exception:
            # 不是日期列就不动
            pass
    return mapping


def normalize_pool_time_column(df: pd.DataFrame) -> pd.DataFrame:
    if '入池时间' not in df.columns:
        return df
    converted = pd.to_datetime(df['入池时间'], errors='coerce')
    mask = converted.notna()
    if mask.any():
        df.loc[mask, '入池时间'] = converted.loc[mask].dt.normalize()
    return df


def apply_short_date_format(path: Path, column_name: str = '入池时间'):
    try:
        from openpyxl import load_workbook

        wb = load_workbook(path)
        ws = wb.worksheets[0]
        target_col = None
        for cell in ws[1]:
            if cell.value == column_name:
                target_col = cell.column
                break
        if target_col is None:
            wb.close()
            return
        for row in range(2, ws.max_row + 1):
            ws.cell(row=row, column=target_col).number_format = SHORT_DATE_FORMAT
        wb.save(path)
        wb.close()
    except Exception as e:
        logging.warning(f"设置{column_name}短日期格式失败: {e}")


def load_manual_actual_holdings(path: Path) -> dict[str, dict]:
    if not path.exists():
        return {}
    try:
        df = pd.read_csv(path, dtype={'代码': str})
    except Exception as e:
        logging.warning(f"读取人工实际持仓失败: {e}")
        return {}
    if df.empty or '代码' not in df.columns:
        return {}
    df = df.copy()
    df['代码'] = df['代码'].map(normalize_code)
    df['实际持仓'] = pd.to_numeric(df.get('实际持仓'), errors='coerce').fillna(0.0)
    df['成本价'] = pd.to_numeric(df.get('成本价'), errors='coerce')
    df['建仓日期'] = pd.to_datetime(df.get('建仓日期'), errors='coerce')
    out = {}
    for _, row in df.iterrows():
        code = str(row.get('代码', '') or '').strip()
        if not code:
            continue
        out[code] = {
            '名称': row.get('名称'),
            '实际持仓': float(row.get('实际持仓', 0.0) or 0.0),
            '实际成本': None if pd.isna(row.get('成本价')) else float(row.get('成本价')),
            '实际建仓日': None if pd.isna(row.get('建仓日期')) else pd.to_datetime(row.get('建仓日期')).strftime('%Y-%m-%d'),
            '实际备注': None if pd.isna(row.get('备注')) else str(row.get('备注')),
        }
    return out


def load_ledger_map(path: Path) -> dict[str, dict]:
    if not path.exists():
        return {}
    try:
        df = pd.read_csv(path, dtype={'stock': str})
    except Exception as e:
        logging.warning(f"读取ledger失败: {e}")
        return {}
    if df.empty or 'stock' not in df.columns:
        return {}
    if 'status' in df.columns:
        open_df = df[df['status'].astype(str).str.upper() == 'OPEN'].copy()
        if not open_df.empty:
            df = open_df
    if 'updated_at' in df.columns:
        df = df.sort_values('updated_at')
    out = {}
    for _, row in df.iterrows():
        code = normalize_code(row.get('stock'))
        if not code:
            continue
        out[code] = row.to_dict()
    return out


def extract_latest_strategy_snapshot(strategy_df: pd.DataFrame) -> dict:
    if strategy_df is None or strategy_df.empty:
        return {}
    df = strategy_df.copy()
    if 'Date' not in df.columns:
        df = df.rename(columns={df.columns[0]: 'Date'})
    df['Date'] = pd.to_datetime(df['Date'], errors='coerce')
    df = df[df['Date'].notna()].sort_values('Date')
    if df.empty:
        return {}
    row = df.iloc[-1]
    latest_qty = to_int_or_none(first_valid(row.get('qty'), row.get('仓位')))
    strategy_holding = to_ratio_or_none(first_valid(row.get('策略持仓'), row.get('strategy_holding_ratio'), latest_qty))
    strategy_cost = to_float_or_none(first_valid(row.get('策略成本价'), row.get('strategy_cost_price'), row.get('持仓成本')))
    actual_holding = to_ratio_or_none(first_valid(row.get('实际持仓'), row.get('actual_holding_ratio')))
    aux_score = to_float_or_none(first_valid(row.get('辅助分数'), row.get('aux_permission_score')))
    strategy_entry_date = first_valid(row.get('策略建仓日期'), row.get('strategy_entry_date_ref'), infer_latest_open_entry_date(df))
    return {
        'latest_date': to_date_str(row.get('Date')),
        '名称': first_valid(row.get('名称'), row.get('actual_name')),
        'qty': latest_qty if latest_qty is not None else (int(round(strategy_holding * 100)) if strategy_holding else None),
        '策略持仓': strategy_holding,
        'strategy_holding_ratio': strategy_holding,
        '实际持仓': actual_holding,
        'actual_holding_ratio': actual_holding,
        '实际持仓手数': to_int_or_none(first_valid(row.get('实际持仓手数'), row.get('actual_holding_lots'))),
        '实际持仓备注': first_valid(row.get('实际持仓备注'), row.get('actual_holding_note')),
        '策略成本': strategy_cost,
        'entry_price': strategy_cost,
        '实际成本': to_float_or_none(first_valid(row.get('实际成本价'), row.get('actual_cost_price'))),
        '策略建仓日': to_date_str(strategy_entry_date),
        'entry_date': to_date_str(strategy_entry_date),
        'signal_date': to_date_str(first_valid(row.get('signal_date'), strategy_entry_date)),
        '实际建仓日': to_date_str(first_valid(row.get('实际建仓日期'), row.get('actual_entry_date_ref'))),
        '持仓校准': first_valid(row.get('持仓校准'), row.get('持仓校准状态'), row.get('holding_calibration_status')),
        '持仓差值': to_float_or_none(first_valid(row.get('持仓差值'), row.get('holding_calibration_diff'))),
        '辅助状态': first_valid(row.get('辅助状态'), row.get('aux_permission_state')),
        '辅助分数': aux_score,
        'AQI': first_valid(row.get('AQI'), row.get('aux_aqi_state')),
        'EFR': first_valid(row.get('EFR'), row.get('aux_efr_state')),
        'RFR': first_valid(row.get('RFR'), row.get('aux_rfr_state')),
        '辅助备注': first_valid(row.get('辅助备注'), row.get('aux_permission_comment')),
        'status': 'OPEN' if (strategy_holding is not None and strategy_holding > 0) else None,
    }


def first_valid(*values):
    for val in values:
        if val is None:
            continue
        if isinstance(val, str) and val.strip() == '':
            continue
        if pd.isna(val):
            continue
        return val
    return None


def to_float_or_none(value):
    num = pd.to_numeric(value, errors='coerce')
    if pd.isna(num):
        return None
    return float(num)


def to_ratio_or_none(value):
    num = to_float_or_none(value)
    if num is None:
        return None
    if abs(num) > 1.5:
        num = num / 100.0
    return float(num)


def to_int_or_none(value):
    num = pd.to_numeric(value, errors='coerce')
    if pd.isna(num):
        return None
    return int(round(float(num)))


def to_date_str(value):
    dt = pd.to_datetime(value, errors='coerce')
    if pd.isna(dt):
        return None
    return dt.strftime('%Y-%m-%d')


def infer_latest_open_entry_date(df: pd.DataFrame) -> str | None:
    if df is None or df.empty or 'Date' not in df.columns or '仓位' not in df.columns:
        return None
    work = df[['Date', '仓位']].copy()
    work['Date'] = pd.to_datetime(work['Date'], errors='coerce')
    work['仓位'] = pd.to_numeric(work['仓位'], errors='coerce').fillna(0.0)
    work = work[work['Date'].notna()].sort_values('Date')
    if work.empty or float(work['仓位'].iloc[-1]) <= 0:
        return None
    start_idx = len(work) - 1
    while start_idx > 0 and float(work['仓位'].iloc[start_idx - 1]) > 0:
        start_idx -= 1
    return work['Date'].iloc[start_idx].strftime('%Y-%m-%d')


def build_stock_meta(code_key: str, manual_map: dict[str, dict], ledger_map: dict[str, dict], strategy_snapshots: dict[str, dict]) -> dict:
    manual = manual_map.get(code_key, {})
    ledger = ledger_map.get(code_key, {})
    snap = strategy_snapshots.get(code_key, {})

    strategy_holding = to_ratio_or_none(first_valid(
        ledger.get('策略持仓'),
        ledger.get('strategy_holding_ratio'),
        snap.get('策略持仓'),
        snap.get('strategy_holding_ratio'),
        ledger.get('qty'),
        snap.get('qty'),
    ))
    actual_holding = to_ratio_or_none(first_valid(
        ledger.get('实际持仓'),
        ledger.get('actual_holding_ratio'),
        snap.get('实际持仓'),
        snap.get('actual_holding_ratio'),
        manual.get('实际持仓'),
    ))
    actual_lots = to_int_or_none(first_valid(
        ledger.get('实际持仓手数'),
        ledger.get('actual_holding_lots'),
        snap.get('实际持仓手数'),
        manual.get('实际持仓') * 100 if manual.get('实际持仓') is not None else None,
    ))
    strategy_cost = to_float_or_none(first_valid(
        ledger.get('策略成本'),
        ledger.get('策略成本价'),
        ledger.get('strategy_cost_price'),
        snap.get('策略成本'),
        snap.get('entry_price'),
        ledger.get('entry_price'),
    ))
    actual_cost = to_float_or_none(first_valid(
        ledger.get('实际成本'),
        ledger.get('实际成本价'),
        ledger.get('actual_cost_price'),
        snap.get('实际成本'),
        manual.get('实际成本'),
    ))
    strategy_entry_date = first_valid(
        ledger.get('策略建仓日'),
        ledger.get('策略建仓日期'),
        snap.get('策略建仓日'),
        snap.get('entry_date'),
        ledger.get('entry_date') if pd.notna(pd.to_datetime(ledger.get('entry_date'), errors='coerce')) else None,
    )
    actual_entry_date = first_valid(
        ledger.get('实际建仓日'),
        ledger.get('实际建仓日期'),
        snap.get('实际建仓日'),
        manual.get('实际建仓日'),
    )
    aux_state = first_valid(ledger.get('aux_permission_state'), ledger.get('辅助状态'), snap.get('辅助状态'))
    aux_score = to_float_or_none(first_valid(ledger.get('aux_permission_score'), ledger.get('辅助分数'), snap.get('辅助分数')))
    aqi_state = first_valid(ledger.get('aux_aqi_state'), ledger.get('AQI'), snap.get('AQI'))
    efr_state = first_valid(ledger.get('aux_efr_state'), ledger.get('EFR'), snap.get('EFR'))
    rfr_state = first_valid(ledger.get('aux_rfr_state'), ledger.get('RFR'), snap.get('RFR'))
    aux_comment = first_valid(
        ledger.get('aux_permission_comment'),
        ledger.get('辅助备注'),
        snap.get('辅助备注'),
        manual.get('实际备注'),
    )

    s = 0.0 if strategy_holding is None else float(strategy_holding)
    a = 0.0 if actual_holding is None else float(actual_holding)
    if s == 0 and a == 0:
        calibration = '空仓一致'
    elif abs(s - a) < 1e-9:
        calibration = '一致'
    elif s > a:
        calibration = '策略多于实际'
    else:
        calibration = '实际多于策略'

    return {
        '名称': first_valid(ledger.get('名称'), snap.get('名称'), manual.get('名称')),
        '策略持仓': strategy_holding,
        '实际持仓': actual_holding,
        '实际持仓手数': actual_lots,
        '实际持仓备注': first_valid(ledger.get('实际持仓备注'), snap.get('实际持仓备注'), manual.get('实际备注')),
        '持仓校准': calibration,
        '持仓校准状态': calibration,
        '持仓差值': round(s - a, 4),
        '策略成本': strategy_cost,
        '实际成本': actual_cost,
        '策略建仓日': to_date_str(strategy_entry_date),
        '实际建仓日': to_date_str(actual_entry_date),
        '辅助状态': aux_state,
        '辅助分数': aux_score,
        'AQI': aqi_state,
        'EFR': efr_state,
        'RFR': rfr_state,
        '辅助备注': aux_comment,
        'qty': to_int_or_none(first_valid(ledger.get('qty'), snap.get('qty'), s * 100 if s > 0 else None)),
        'entry_price': strategy_cost,
        'entry_date': to_date_str(first_valid(ledger.get('entry_date'), snap.get('entry_date'), strategy_entry_date)),
        'signal_date': to_date_str(first_valid(ledger.get('signal_date'), snap.get('signal_date'), strategy_entry_date)),
        'status': first_valid(ledger.get('status'), 'OPEN' if s > 0 else None),
        'latest_date': to_date_str(first_valid(snap.get('latest_date'), ledger.get('updated_at'))),
    }


def apply_meta_to_ledger_row(df: pd.DataFrame, idx, meta: dict, now_str: str):
    def setv(col, value):
        if col not in df.columns:
            df[col] = None
        elif col in LEDGER_TEXT_COLS and df[col].dtype != 'object':
            df[col] = df[col].astype('object')
        df.at[idx, col] = value

    setv('名称', meta.get('名称'))
    setv('策略持仓', meta.get('策略持仓'))
    setv('实际持仓', meta.get('实际持仓'))
    setv('实际持仓手数', meta.get('实际持仓手数'))
    setv('策略成本价', meta.get('策略成本'))
    setv('实际成本价', meta.get('实际成本'))
    setv('策略建仓日期', meta.get('策略建仓日'))
    setv('实际建仓日期', meta.get('实际建仓日'))
    setv('实际持仓备注', meta.get('实际持仓备注'))
    setv('持仓校准状态', meta.get('持仓校准状态'))
    setv('持仓差值', meta.get('持仓差值'))
    setv('aux_permission_state', meta.get('辅助状态'))
    setv('aux_permission_score', meta.get('辅助分数'))
    setv('aux_permission_comment', meta.get('辅助备注'))
    setv('aux_aqi_state', meta.get('AQI'))
    setv('aux_efr_state', meta.get('EFR'))
    setv('aux_rfr_state', meta.get('RFR'))
    setv('持仓校准', meta.get('持仓校准'))
    setv('策略成本', meta.get('策略成本'))
    setv('实际成本', meta.get('实际成本'))
    setv('策略建仓日', meta.get('策略建仓日'))
    setv('实际建仓日', meta.get('实际建仓日'))
    setv('辅助状态', meta.get('辅助状态'))
    setv('辅助分数', meta.get('辅助分数'))
    setv('AQI', meta.get('AQI'))
    setv('EFR', meta.get('EFR'))
    setv('RFR', meta.get('RFR'))
    setv('辅助备注', meta.get('辅助备注'))
    entry_date_now = df.at[idx, 'entry_date'] if 'entry_date' in df.columns else None
    signal_date_now = df.at[idx, 'signal_date'] if 'signal_date' in df.columns else None
    status_now = df.at[idx, 'status'] if 'status' in df.columns else None
    if pd.isna(pd.to_numeric(df.at[idx, 'qty'], errors='coerce')) and meta.get('qty') is not None:
        setv('qty', meta.get('qty'))
    if pd.isna(pd.to_numeric(df.at[idx, 'entry_price'], errors='coerce')) and meta.get('entry_price') is not None:
        setv('entry_price', meta.get('entry_price'))
    if (pd.isna(entry_date_now) or str(entry_date_now).strip() == '') and meta.get('entry_date'):
        setv('entry_date', meta.get('entry_date'))
    if (pd.isna(signal_date_now) or str(signal_date_now).strip() == '') and meta.get('signal_date'):
        setv('signal_date', meta.get('signal_date'))
    if (pd.isna(status_now) or str(status_now).strip() == '') and meta.get('status'):
        setv('status', meta.get('status'))
    setv('updated_at', now_str)


def refresh_positions_ledger(path: Path, manual_map: dict[str, dict], strategy_snapshots: dict[str, dict]):
    if path.exists():
        try:
            df = pd.read_csv(path, dtype={'stock': str})
        except Exception as e:
            logging.warning(f"刷新ledger时读取失败，将重建展示列: {e}")
            df = pd.DataFrame()
    else:
        df = pd.DataFrame()

    for col in LEDGER_REFRESH_COLS:
        if col not in df.columns:
            df[col] = None
    if 'stock' not in df.columns:
        df['stock'] = None

    now_str = pd.Timestamp.now().strftime('%Y-%m-%d %H:%M:%S')
    existing_open_codes = set()

    for idx, row in df.iterrows():
        code_key = normalize_code(row.get('stock'))
        if not code_key:
            continue
        meta = build_stock_meta(code_key, manual_map, {code_key: row.to_dict()}, strategy_snapshots)
        apply_meta_to_ledger_row(df, idx, meta, now_str)
        status = str(first_valid(row.get('status'), meta.get('status'), '') or '').upper()
        if status == 'OPEN':
            existing_open_codes.add(code_key)

    new_rows = []
    for code_key, snap in strategy_snapshots.items():
        meta = build_stock_meta(code_key, manual_map, {}, strategy_snapshots)
        strategy_holding = to_ratio_or_none(meta.get('策略持仓'))
        if strategy_holding is None or strategy_holding <= 0:
            continue
        if code_key in existing_open_codes:
            continue

        row = {col: None for col in LEDGER_REFRESH_COLS}
        row.update({
            'position_id': f"summary_{code_key}",
            'stock': code_key,
            'side': 'LONG',
            'signal_date': meta.get('signal_date'),
            'entry_date': meta.get('entry_date'),
            'entry_price': meta.get('entry_price'),
            'qty': meta.get('qty'),
            'partial1_done': False,
            'status': 'OPEN',
            'notes': 'from_03_strategy_summary',
            'updated_at': now_str,
        })
        new_rows.append(row)

    if new_rows:
        df = pd.concat([df, pd.DataFrame(new_rows)], ignore_index=True)
        for idx in range(len(df) - len(new_rows), len(df)):
            code_key = normalize_code(df.at[idx, 'stock'])
            meta = build_stock_meta(code_key, manual_map, {}, strategy_snapshots)
            apply_meta_to_ledger_row(df, idx, meta, now_str)

    if not df.empty:
        df.to_csv(path, index=False, encoding='utf-8-sig')
        logging.info(f"已刷新ledger展示列并补齐缺失持仓: {path}")


def reorder_annual_columns(df: pd.DataFrame, cleaned_date_columns: list[str]) -> pd.DataFrame:
    first_date = None
    for c in df.columns:
        if c in cleaned_date_columns:
            first_date = c
            break
    if first_date is None:
        return df
    cols = list(df.columns)
    meta_existing = [c for c in ANNUAL_META_COLS if c in cols]
    remain = [c for c in cols if c not in meta_existing]
    insert_at = remain.index(first_date)
    new_cols = remain[:insert_at] + meta_existing + remain[insert_at:]
    return df.reindex(columns=new_cols)


def update_annual_returns(dir_path=None, strategies_root=None):
    """
    仅修复路径&日期/空白逻辑：
    - 有行情数据但无交易信号 → 写空白(None)
    - 进度日期用“见到的数据日期”而不是“出现信号的日期”
    其它逻辑保持不变
    """
    base_dir = Path(dir_path) if dir_path else BASE
    base_dir = base_dir.resolve()

    # annual returns 文件路径
    annual_file_path = base_dir / '右侧策略趋势确认交易记录.xlsx'
    if not annual_file_path.exists():
        raise FileNotFoundError(f"未找到年表文件：{annual_file_path}")

    # 读首个工作表更鲁棒
    # 修复：处理openpyxl读取Excel时的筛选器错误
    temp_fixed_file = None
    try:
        annual_df = pd.read_excel(annual_file_path, sheet_name=0, engine='openpyxl')
    except (ValueError, Exception) as e:
        error_str = str(e)
        if "wildcard" in error_str or "Value must be" in error_str or "Unable to read workbook" in error_str:
            # 如果遇到筛选器错误，尝试修复文件
            logging.warning(f"读取Excel文件时遇到筛选器错误，尝试修复...")
            temp_fixed_file = fix_excel_filter_issue(annual_file_path)
            if temp_fixed_file and temp_fixed_file.exists():
                try:
                    annual_df = pd.read_excel(temp_fixed_file, sheet_name=0, engine='openpyxl')
                    logging.info("已成功修复并读取Excel文件")
                except Exception as e2:
                    logging.error(f"修复后仍无法读取Excel文件: {e2}")
                    # 清理临时文件
                    try:
                        temp_fixed_file.unlink()
                    except:
                        pass
                    raise ValueError(f"无法读取Excel文件，请检查文件是否损坏: {annual_file_path}")
            else:
                # 如果修复失败，尝试使用pandas的默认引擎
                try:
                    annual_df = pd.read_excel(annual_file_path, sheet_name=0)
                except:
                    raise ValueError(f"无法读取Excel文件，请检查文件是否损坏: {annual_file_path}")
        else:
            raise
    finally:
        # 清理临时文件
        if temp_fixed_file and temp_fixed_file.exists():
            try:
                temp_fixed_file.unlink()
            except:
                pass

    # 丢弃包含 'Price' 的列
    keep_cols = [c for c in annual_df.columns if 'Price' not in str(c)]
    annual_df = annual_df.loc[:, keep_cols]
    annual_df = normalize_pool_time_column(annual_df)

    # 从第5列开始视为日期列候选（前4列是元数据）
    date_candidate_cols = annual_df.columns[4:]
    rename_map = build_date_rename_map(date_candidate_cols)

    # 重命名（旧→新），然后收集清洗后的日期列名
    annual_df = annual_df.rename(columns=rename_map)
    cleaned_date_columns = [rename_map[c] for c in date_candidate_cols if c in rename_map]

    if not cleaned_date_columns:
        logging.warning("未识别到任何日期列，后续将不会更新信号。")
        return

    # 将所有“日期列”统一为 object，便于写入字符串/None
    for dc in cleaned_date_columns:
        if dc in annual_df.columns:
            annual_df[dc] = annual_df[dc].astype('object')

    # 初始化
    trade_signals = {}     # {(code, date): '交易信号文本'}
    touched_dates = set()  # 出现过“信号”的日期（保留用于日志）
    seen_dates_all = set() # 策略表中见到的所有日期（含无信号）
    strategy_snapshots = {}

    # 扫描策略数据文件（不递归）
    strategies_dir = Path(strategies_root).resolve() if strategies_root else base_dir
    patt1 = list(strategies_dir.glob('*_策略数据.xlsx'))
    patt2 = list(strategies_dir.glob('*策略数据*.xlsx'))
    strategy_files = sorted({p.resolve() for p in (patt1 + patt2) if p.is_file()})
    logging.info(f"策略目录（不递归子目录）：{strategies_dir}；发现策略数据文件 {len(strategy_files)} 个")
    if not strategy_files:
        logging.warning("未在当前目录发现任何 *策略数据*.xlsx 文件。")

    import re as _re  # 局部使用，避免与上面 normalize_code 的 re 冲突
    for file_path in tqdm(strategy_files, desc="Processing strategy files"):
        if file_path.suffix.lower() != '.xlsx':
            continue
        try:
            # 修复：处理openpyxl读取Excel时的筛选器错误
            temp_fixed_file = None
            try:
                strategy_df = pd.read_excel(file_path, sheet_name=0, engine='openpyxl')
            except (ValueError, Exception) as e:
                error_str = str(e)
                if "wildcard" in error_str or "Value must be" in error_str or "Unable to read workbook" in error_str:
                    # 如果遇到筛选器错误，尝试修复文件
                    temp_fixed_file = fix_excel_filter_issue(file_path)
                    if temp_fixed_file and temp_fixed_file.exists():
                        try:
                            strategy_df = pd.read_excel(temp_fixed_file, sheet_name=0, engine='openpyxl')
                        except Exception as e2:
                            # 如果修复后仍无法读取，跳过这个文件
                            logging.warning(f"修复后仍无法读取文件 {file_path.name}: {e2}，跳过此文件")
                            continue
                    else:
                        # 如果修复失败，跳过这个文件
                        logging.warning(f"无法修复文件 {file_path.name}，跳过此文件")
                        continue
                else:
                    raise
            finally:
                # 清理临时文件
                if temp_fixed_file and temp_fixed_file.exists():
                    try:
                        temp_fixed_file.unlink()
                    except:
                        pass

            # 标准化日期列
            if 'Date' not in strategy_df.columns:
                strategy_df.rename(columns={strategy_df.columns[0]:'Date'}, inplace=True)
            strategy_df['Date'] = pd.to_datetime(strategy_df['Date'], errors='coerce').dt.strftime('%Y-%m-%d')

            # 统一代码（来自文件名前缀）
            stock_prefix = file_path.stem.split('_')[0]
            code_key = normalize_code(stock_prefix)
            strategy_snapshots[code_key] = extract_latest_strategy_snapshot(strategy_df)

            # 汇总“见到的日期”
            seen_dates_all.update(strategy_df['Date'].dropna().unique().tolist())

            if '交易信号' not in strategy_df.columns:
                # 没有交易信号列：虽然不能记录信号，但这些日期“有数据”，仍应进入 seen_dates_all
                continue

            # 只取“目标日期集合”的行；并过滤空信号与 'nan' 文本（用于 trade_signals）
            sub = (
                strategy_df[strategy_df['Date'].isin(cleaned_date_columns)][['Date','交易信号']]
                .dropna(subset=['Date','交易信号'])
            )
            sub = sub[~sub['交易信号'].astype(str).str.fullmatch(r'\s*(nan|NaN|NAN)?\s*')]

            # 记录“出现过信号”的日期（仅用于日志展示）
            touched_dates.update(sub['Date'].dropna().unique().tolist())

            # 保存有信号的键值对
            for _, r in sub.iterrows():
                trade_signals[(code_key, r['Date'])] = str(r['交易信号'])

            logging.info(f"[{file_path.name}] 信号条数 {len(sub)}；例：{sub['Date'].head(3).tolist()}")

        except Exception as e:
            print(f"Error processing file {file_path.name}: {e}")
            continue

    # === 关键变更1：本次“应处理的日期集合”= 有数据的日期 ===
    data_dates = sorted(list(set(cleaned_date_columns).intersection(seen_dates_all)))
    if not data_dates:
        logging.warning("策略文件与年表日期不相交，未发现任何“有数据的日期”。")
        # 仍按原逻辑尽量标记未来列（下方会根据 progress_date 判断）
    else:
        logging.info(f"本次见到有行情数据的日期共 {len(data_dates)} 个，末尾样例：{data_dates[-3:]}")

    manual_map = load_manual_actual_holdings(MANUAL_HOLDINGS_PATH)
    ledger_map = load_ledger_map(LEDGER_PATH)
    refresh_positions_ledger(LEDGER_PATH, manual_map, strategy_snapshots)
    ledger_map = load_ledger_map(LEDGER_PATH)

    # 将“有数据的日期列”统一为 object，便于写入字符串/None
    for dc in data_dates:
        if dc in annual_df.columns:
            annual_df[dc] = annual_df[dc].astype('object')

    # 清理：把"有数据的日期列"里 'nan' 字符串与真实 NaN 都清成空白
    for dc in data_dates:
        if dc in annual_df.columns:
            col_data = annual_df[dc].astype('object')
            nan_like_mask = col_data.astype(str).str.fullmatch(r'\s*(nan|NaN|NAN)\s*', na=False)
            col_data = col_data.mask(nan_like_mask, None)
            annual_df[dc] = col_data.where(pd.notna(col_data), None)

    # 逐行更新：有信号→写信号；无信号→写 None（空白）
    if 'stock' not in annual_df.columns:
        raise KeyError("annual returns 文件缺少 'stock' 列。")

    for col in ANNUAL_META_COLS:
        if col not in annual_df.columns:
            annual_df[col] = None
        if annual_df[col].dtype != 'O':
            annual_df[col] = annual_df[col].astype('object')

    for index, row in tqdm(annual_df.iterrows(), desc="Updating annual returns", total=annual_df.shape[0]):
        stock_key = normalize_code(row['stock'])
        meta = build_stock_meta(stock_key, manual_map, ledger_map, strategy_snapshots)
        for col in ANNUAL_META_COLS:
            annual_df.at[index, col] = meta.get(col)
        for dc in data_dates:
            if dc not in annual_df.columns:
                continue
            if annual_df[dc].dtype != 'O':
                annual_df[dc] = annual_df[dc].astype('object')
            key = (stock_key, dc)
            if key in trade_signals:
                annual_df.at[index, dc] = str(trade_signals[key]).strip()
            else:
                annual_df.at[index, dc] = None  # 有数据但无信号 → 空白

    # === 关键变更2：进度日期用“有数据的最大日期”，避免把已更新到的无信号日误标为 'nan' ===
    progress_date = None
    if data_dates:
        progress_date = max(data_dates)
    elif seen_dates_all:
        # 兜底：与年表列求交
        cols_set = set([c for c in cleaned_date_columns if c in annual_df.columns])
        candidates = sorted(list(cols_set.intersection(seen_dates_all)))
        if candidates:
            progress_date = candidates[-1]

    if progress_date:
        for dc in cleaned_date_columns:
            if (dc in annual_df.columns) and (dc > progress_date):
                if annual_df[dc].dtype != 'O':
                    annual_df[dc] = annual_df[dc].astype('object')
                annual_df[dc] = 'nan'  # 仅对“进度之后”的未来列做占位
        logging.info(f"进度日期：{progress_date}；其后的列已标记为 'nan'")
    else:
        logging.warning("未能确定进度日期，跳过“未来列标记”。")

    annual_df = reorder_annual_columns(annual_df, cleaned_date_columns)

    # 保存
    annual_df.to_excel(annual_file_path, index=False, engine='openpyxl')
    apply_short_date_format(annual_file_path, '入池时间')
    logging.info(f"已更新写回：{annual_file_path}")
    logging.info(f"出现过信号的日期个数：{len(touched_dates)}；有行情数据的日期个数：{len(data_dates)}")

    
if __name__ == '__main__':
    # 不传参数则默认使用脚本所在目录
    update_annual_returns(BASE)
