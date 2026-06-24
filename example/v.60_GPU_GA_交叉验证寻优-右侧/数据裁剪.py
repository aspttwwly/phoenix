# trim_xlsx_by_date.py
# 功能：对“目标目录”内所有 .xlsx 文件做“日期以后的数据裁剪”（保留 <= 截止日）
# 使用：
#   1) 直接运行：处理脚本所在目录；
#   2) 指定目录：python trim_xlsx_by_date.py D:\data\reports
#   3) 拖拽文件/文件夹到命令行窗口后回车：会处理其“所在目录”
# 依赖：pip install pandas openpyxl

import pandas as pd
from pathlib import Path
import shutil
import time
import sys

def parse_cutoff_date(s: str) -> pd.Timestamp:
    s = s.strip()
    dt = pd.to_datetime(s, errors="raise")
    return pd.Timestamp(dt.date())

# 放在原位置，覆盖旧的 find_date_column
def find_date_column(df: pd.DataFrame):
    """
    更稳健的日期列识别：
    - 优先列名匹配（交易日/日期/date等，忽略大小写与空格）
    - 同时支持 Excel 序列号（1899-12-30 起算）
    - 归一化到“纯日期”（去掉时分秒）再做比较
    返回：(列名, 归一化后的datetime序列) 或 (None, None)
    """
    if df.empty:
        return None, None

    # 1) 列名白名单（按优先级）
    name_priority = [
        "交易日", "交易日期", "日期",
        "date", "Date", "trade_date", "TradeDate"
    ]

    # 工具：常规解析
    def try_parse_datetime(series):
        s = pd.to_datetime(series, errors="coerce")
        ok = s.notna().sum()
        return s, ok / max(len(series), 1)

    # 工具：Excel 序列号解析（常见范围：30000~60000 ≈ 1982~2064）
    def try_parse_excel_serial(series):
        num = pd.to_numeric(series, errors="coerce")
        ratio_numeric = num.notna().sum() / max(len(series), 1)
        if ratio_numeric < 0.5:
            return None, 0.0
        # 转为日期（Excel 以 1899-12-30 为 origin）
        s = pd.to_datetime(num, unit="D", origin="1899-12-30", errors="coerce")
        ok = s.notna().sum() / max(len(series), 1)
        return s, ok

    candidates = []

    # 2) 先走白名单列
    cols_lower_map = {str(c).strip().lower(): c for c in df.columns}
    for want in name_priority:
        key = want.strip().lower()
        # 宽松匹配：完全相等 或 去空格相等
        match = None
        for c in df.columns:
            c_norm = str(c).strip().lower()
            if c_norm == key or key in c_norm:
                match = c
                break
        if match is not None:
            s1, r1 = try_parse_datetime(df[match])
            s2, r2 = try_parse_excel_serial(df[match])
            # 取成功率高的方案
            if r2 > r1:
                ser = s2
                score = 3 + r2  # 白名单 + Excel 识别加权
            else:
                ser = s1
                score = 3 + r1  # 白名单 + 常规解析加权
            if ser.notna().sum() > 0:
                candidates.append((match, ser.dt.normalize(), score))

    # 3) 若白名单失败，再全表扫描（含 datetime dtype、常规解析、Excel 序列号）
    if not candidates:
        for col in df.columns:
            # 3.1 本身就是 datetime dtype
            if pd.api.types.is_datetime64_any_dtype(df[col]):
                ser = pd.to_datetime(df[col], errors="coerce").dt.normalize()
                if ser.notna().sum() > 0:
                    candidates.append((col, ser, 2.0 + ser.notna().mean()))
                continue

            # 3.2 常规解析
            s1, r1 = try_parse_datetime(df[col])
            # 3.3 Excel 序列
            s2, r2 = try_parse_excel_serial(df[col])

            # 选择更靠谱的一个
            if r1 >= r2 and r1 >= 0.5:
                candidates.append((col, s1.dt.normalize(), 1.0 + r1))
            elif r2 > r1 and r2 >= 0.5:
                candidates.append((col, s2.dt.normalize(), 1.0 + r2))

    if not candidates:
        return None, None

    # 4) 在候选里选“分数高、且最大日期更靠后的”
    candidates.sort(key=lambda x: (x[2], x[1].max()), reverse=True)
    best_col, best_ser, _ = candidates[0]
    return best_col, best_ser


def trim_dataframe_by_cutoff(df: pd.DataFrame, cutoff: pd.Timestamp):
    col, ser_dt = find_date_column(df)
    if col is None:
        return df, None, len(df), 0

    mask = ser_dt <= cutoff
    trimmed = df.loc[mask].copy()
    removed = len(df) - len(trimmed)
    return trimmed, col, len(df), removed

def process_excel_file(path: Path, cutoff: pd.Timestamp):
    """
    处理单个 .xlsx：对每个工作表做裁剪，并打印用到的日期列与范围
    """
    xls = pd.ExcelFile(path)
    out_sheets = {}
    summary = []

    for sheet in xls.sheet_names:
        df = xls.parse(sheet_name=sheet)
        orig_rows = len(df)

        if df.empty:
            out_sheets[sheet] = df
            summary.append((sheet, "EMPTY", 0, 0, "empty"))
            continue

        # 先识别日期列 + 归一化后的日期序列
        date_col, ser_dt = find_date_column(df)

        if date_col is None:
            # 未识别到日期列：不动
            out_sheets[sheet] = df
            summary.append((sheet, None, orig_rows, 0, "no_date_column"))
            continue

        # 裁剪：保留 <= 截止日
        mask = ser_dt <= cutoff
        trimmed = df.loc[mask].copy()
        removed = orig_rows - len(trimmed)

        # 保存结果
        out_sheets[sheet] = trimmed

        # 调试信息：展示识别列与日期范围
        try:
            min_d = ser_dt.min().date()
            max_d = ser_dt.max().date()
        except Exception:
            min_d = max_d = "N/A"

        print(f"  ·[{sheet}] 用列《{date_col}》, 范围: {min_d} → {max_d}, 删除 {removed}/{orig_rows} 行")

        summary.append((sheet, date_col, orig_rows, removed, "trimmed"))

    return out_sheets, summary


def write_excel(path: Path, sheets_dict: dict):
    with pd.ExcelWriter(path, engine="openpyxl", mode="w") as writer:
        for sheet, df in sheets_dict.items():
            df.to_excel(writer, sheet_name=sheet, index=False)

def resolve_target_dir() -> Path:
    """
    目标目录判定优先级：
    1) 命令行参数（支持传入目录；若传入文件，则取其父目录）
    2) 打包场景：sys.executable 所在目录（PyInstaller 等）
    3) 常规脚本：脚本文件所在目录 __file__.parent
    4) 兜底：当前工作目录 Path.cwd()
    """
    # 1) CLI 参数（含拖拽）
    if len(sys.argv) >= 2:
        p = Path(sys.argv[1]).expanduser()
        try:
            p = p.resolve()
        except Exception:
            pass
        if p.is_file():
            return p.parent
        if p.is_dir():
            return p

    # 2) 打包为 EXE 的情况
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent

    # 3) 脚本文件目录
    if "__file__" in globals():
        return Path(__file__).resolve().parent

    # 4) 兜底
    return Path.cwd()

def main():
    print("请输入截止日期（保留该日期及之前，删除之后的数据）：")
    print("示例：2025-09-01 / 2025/9/1 / 20250901")
    date_str = input("> ").strip()
    try:
        cutoff = parse_cutoff_date(date_str)
    except Exception as e:
        print(f"❌ 日期解析失败：{e}")
        sys.exit(1)

    target_dir = resolve_target_dir()
    print(f"\n目标目录：{target_dir}")

    files = [p for p in target_dir.glob("*.xlsx") if not p.name.startswith("~$")]
    if not files:
        print("未在目标目录找到 .xlsx 文件。")
        return

    ts = time.strftime("%Y%m%d_%H%M%S")
    backup_dir = target_dir / f"backup_before_trim_{ts}"
    backup_dir.mkdir(exist_ok=True)

    total_files = 0
    total_removed = 0

    print(f"\n开始处理，截止日期：{cutoff.date()}")
    print(f"原文件备份到：{backup_dir}\n")

    for f in files:
        try:
            sheets_dict, summ = process_excel_file(f, cutoff)
        except Exception as e:
            print(f"[失败] {f.name}: 读取/处理出错 -> {e}")
            continue

        try:
            shutil.copy2(f, backup_dir / f.name)
            write_excel(f, sheets_dict)
        except Exception as e:
            print(f"[失败] {f.name}: 写回出错 -> {e}")
            continue

        print(f"文件：{f.name}")
        for sheet, date_col, orig_rows, removed, status in summ:
            if status == "empty":
                print(f"  - 工作表[{sheet}]：空表，未修改。")
            elif status == "no_date_column":
                print(f"  - 工作表[{sheet}]：未识别到日期列，未修改。")
            else:
                print(f"  - 工作表[{sheet}]：日期列《{date_col}》，删除 {removed}/{orig_rows} 行。")
        print("")

        total_files += 1
        total_removed += sum(r for (_, _, _, r, _) in summ)

    print("—— 完成 ——")
    print(f"共处理文件：{total_files} 个，合计删除行：{total_removed} 行。")
    print(f"备份位置：{backup_dir}")

if __name__ == "__main__":
    main()
