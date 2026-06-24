import os
import re
import glob
import pandas as pd
import numpy as np
import hashlib
import shutil  
from datetime import datetime
from sklearn.linear_model import LinearRegression

# ================== 用户配置区 ==================
# 输入文件路径
BEST_PARAMS_FILE = '全市场多轮寻优_加权综合评分表.csv'
SIGNAL_SUMMARY_FILE = 'signal summary.xlsx'  # 支持 .csv 或 .xlsx
SIGNAL_HISTORY_FILE = 'signal_params_history.xlsx'
BACKUP_FOLDER_NAME = '策略数据备份' # <--- 新增：备份文件夹名称

# 输出文件路径
OUTPUT_REPORT = '全市场多轮寻优_最终详细报告(含百分比).csv'
# signal summary 和 history 直接更新原文件，不需要新文件名

# 新参数生效日期
EFFECTIVE_DATE = datetime.now().strftime('%Y-%m-%d 00:00:00')
# 参数更新最小建议间隔（天）：仅告警，不阻止写入
MIN_UPDATE_GAP_DAYS = 20

# 权重配置 (总和 1.0)
WEIGHTS = {
    'w_calmar': 0.35,    # 卡玛比率：性价比核心
    'w_r2':     0.25,    # R平方：曲线平滑度
    'w_profit': 0.20,    # 总利润
    'w_sharpe': 0.10,    # 夏普比率
    'w_param':  0.10     # 高分密集区得分：越贴近高分簇核心越安全
}
# ===============================================

# 供“02 应用最佳参数生成信号 v.13.py”读取的参数字段（保持同名）
PARAM_CORE_COLS = [
    'stock',
    'short_ma', 'long_ma', 'short_vwap', 'long_vwap',
    'threshold', 'stop_loss_N1', 'stop_loss_N2',
    'take_profit_N1', 'take_profit_N2', 'cooldown_days',
    'param_version_id', 'effective_from'
]

PARAM_DEFAULTS = {
    'short_ma': np.nan,
    'long_ma': np.nan,
    'short_vwap': np.nan,
    'long_vwap': np.nan,
    'threshold': 0.0,
    'stop_loss_N1': 1.0,
    'stop_loss_N2': 1.0,
    'take_profit_N1': 3.0,
    'take_profit_N2': 3.0,
    'cooldown_days': 2
}

# 高分密集区分析配置
DENSITY_PARAM_COLS = [
    'short_ma', 'long_ma', 'short_vwap', 'long_vwap',
    'threshold', 'stop_loss_N1', 'stop_loss_N2',
    'take_profit_N1', 'take_profit_N2', 'cooldown_days'
]
HIGH_SCORE_MIN_COUNT = 3
HIGH_SCORE_RATIO = 0.50
DENSE_KNN_NEIGHBORS = 2
DENSE_KNN_WEIGHT = 0.60
DENSE_CENTER_WEIGHT = 0.40

def calculate_percentage_metrics(trade_file):
    """
    读取交易记录，模拟资金流，计算最大资金占用，从而得出百分比回报。
    """
    try:
        # 兼容 xlsx 和 csv
        if trade_file.endswith('.xlsx'):
            df = pd.read_excel(trade_file)
        else:
            df = pd.read_csv(trade_file)
            
        if df.empty: return None, {}

        # 1. 提取全量参数 (取第一行)
        # 确保列名与 signal summary 中的一致
        param_cols = [
            'short_ma', 'long_ma', 'short_vwap', 'long_vwap', 
            'threshold', 'stop_loss_N1', 'stop_loss_N2', 
            'take_profit_N1', 'take_profit_N2', 'cooldown_days'
        ]
        # 获取存在的参数列
        params = {col: df.iloc[0][col] for col in param_cols if col in df.columns}

        # 2. 计算最大资金占用 (Max Exposure)
        # 简单估算：假设所有买入都是为了持仓，直到卖出。
        # 我们通过重构持仓序列来计算市值的最大值。
        df = df.sort_values('日期')
        
        # 构造持仓数量变化
        df['signed_qty'] = df.apply(lambda r: r['数量'] if '买入' in str(r['类型']) else -r['数量'], axis=1)
        df['position'] = df['signed_qty'].cumsum()
        
        # 计算每一刻的持仓市值
        df['holding_value'] = df['position'] * df['价格']
        max_exposure = df['holding_value'].max()
        
        # 防止除以0 (极少见情况)
        if max_exposure == 0: 
            max_exposure = df.iloc[0]['价格'] * df.iloc[0]['数量']

        return max_exposure, params

    except Exception as e:
        print(f"读取文件出错 {trade_file}: {e}")
        return None, {}

def generate_version_id(stock, params):
    """生成一个唯一的版本号"""
    raw_str = f"{stock}_{params}_{datetime.now()}"
    hash_obj = hashlib.md5(raw_str.encode())
    return f"{datetime.now().strftime('%Y-%m')}_v11_{hash_obj.hexdigest()[:8]}"

def load_file(path):
    """安全加载 excel 或 csv"""
    if not os.path.exists(path):
        return pd.DataFrame()
    if path.endswith('.xlsx'):
        return pd.read_excel(path)
    return pd.read_csv(path)

def build_signal_row(stock, params, version_id, effective_date):
    """构造给 signal summary / history 的标准参数行。"""
    row = {'stock': str(stock).strip()}
    row.update(PARAM_DEFAULTS)

    for k in PARAM_DEFAULTS.keys():
        if k in params and pd.notna(params[k]):
            row[k] = params[k]

    row['param_version_id'] = str(version_id)
    row['effective_from'] = effective_date
    return row

def normalize_param_df(df, dedup_by_stock=False):
    """标准化参数表结构，确保 v.13 可直接读取。"""
    if df is None or df.empty:
        out = pd.DataFrame(columns=PARAM_CORE_COLS)
        return out

    out = df.copy()
    for c in PARAM_CORE_COLS:
        if c not in out.columns:
            if c in PARAM_DEFAULTS:
                out[c] = PARAM_DEFAULTS[c]
            else:
                out[c] = ''

    out['stock'] = out['stock'].astype(str).str.strip()
    out = out[(out['stock'] != '') & (out['stock'].str.lower() != 'nan')]

    # 数值列转数值，避免字符串污染参数计算
    numeric_cols = [
        'short_ma', 'long_ma', 'short_vwap', 'long_vwap',
        'threshold', 'stop_loss_N1', 'stop_loss_N2',
        'take_profit_N1', 'take_profit_N2', 'cooldown_days'
    ]
    for c in numeric_cols:
        out[c] = pd.to_numeric(out[c], errors='coerce')

    # 填充关键止盈止损默认值
    out['threshold'] = out['threshold'].fillna(PARAM_DEFAULTS['threshold'])
    out['stop_loss_N1'] = out['stop_loss_N1'].fillna(PARAM_DEFAULTS['stop_loss_N1'])
    out['stop_loss_N2'] = out['stop_loss_N2'].fillna(PARAM_DEFAULTS['stop_loss_N2'])
    out['take_profit_N1'] = out['take_profit_N1'].fillna(PARAM_DEFAULTS['take_profit_N1'])
    out['take_profit_N2'] = out['take_profit_N2'].fillna(PARAM_DEFAULTS['take_profit_N2'])
    out['cooldown_days'] = (
        out['cooldown_days']
        .fillna(PARAM_DEFAULTS['cooldown_days'])
        .round()
        .clip(lower=2, upper=4)
        .astype(int)
    )

    out['effective_from'] = pd.to_datetime(out['effective_from'], errors='coerce')
    out['param_version_id'] = out['param_version_id'].astype(str).str.strip()

    if dedup_by_stock:
        out = out.sort_values(['stock', 'effective_from']).drop_duplicates(subset=['stock'], keep='last')
    else:
        out = out.sort_values(['stock', 'effective_from']).drop_duplicates(
            subset=['stock', 'param_version_id', 'effective_from'], keep='last'
        )

    # 固定前置列顺序，其余列附在后面
    extra_cols = [c for c in out.columns if c not in PARAM_CORE_COLS]
    return out[PARAM_CORE_COLS + extra_cols]

def upsert_summary(existing_df, batch_df):
    """
    summary 增补更新：按 stock 覆盖（保留每只股票最新一条）。
    """
    old = normalize_param_df(existing_df, dedup_by_stock=True)
    new = normalize_param_df(batch_df, dedup_by_stock=True)
    merged = pd.concat([old, new], ignore_index=True)
    merged = merged.drop_duplicates(subset=['stock'], keep='last')
    merged = merged.sort_values(['stock']).reset_index(drop=True)
    return merged

def upsert_history(existing_df, batch_df):
    """
    history 增补更新：按 stock + effective_from 覆盖（支持分批补写和重复补跑）。
    """
    old = normalize_param_df(existing_df, dedup_by_stock=False)
    new = normalize_param_df(batch_df, dedup_by_stock=False)
    merged = pd.concat([old, new], ignore_index=True)
    merged = merged.drop_duplicates(subset=['stock', 'effective_from'], keep='last')
    merged = merged.sort_values(['stock', 'effective_from']).reset_index(drop=True)
    return merged

def warn_short_update_intervals(history_df, min_days=20, max_examples=20):
    """
    校验同一股票参数更新时间间隔；若小于 min_days 则仅报警，不中断。
    """
    if history_df is None or history_df.empty:
        return

    df = history_df[['stock', 'effective_from', 'param_version_id']].copy()
    df = df.dropna(subset=['effective_from'])
    if df.empty:
        return

    df = df.sort_values(['stock', 'effective_from'])
    df['prev_effective_from'] = df.groupby('stock')['effective_from'].shift(1)
    df['gap_days'] = (df['effective_from'] - df['prev_effective_from']).dt.days

    issues = df[df['gap_days'].notna() & (df['gap_days'] < int(min_days))].copy()
    if issues.empty:
        return

    print(
        f"⚠ 提示：发现 {len(issues)} 条参数更新时间间隔 < {min_days} 天的记录（允许写入，仅提示）。"
    )
    for _, r in issues.head(max_examples).iterrows():
        print(
            f"  - {r['stock']}: {r['prev_effective_from'].date()} -> "
            f"{r['effective_from'].date()} (间隔 {int(r['gap_days'])} 天), "
            f"version={r.get('param_version_id', '')}"
        )
    if len(issues) > max_examples:
        print(f"  ... 其余 {len(issues) - max_examples} 条未展示")

def calculate_metrics(df_daily, df_trades):
    """计算交易指标"""
    if df_daily.empty or df_trades.empty or len(df_trades) < 5:
        return None
        
    # 数据预处理
    df_daily['Date'] = pd.to_datetime(df_daily['Date'])
    df_daily = df_daily.sort_values('Date')
    daily_profit = df_daily['每日利润'].fillna(0)
    equity_curve = daily_profit.cumsum()
    
    # 1. 利润
    total_profit = equity_curve.iloc[-1]
    
    # 2. 回撤与卡玛
    running_max = equity_curve.cummax()
    drawdown = running_max - equity_curve
    max_dd = drawdown.max()
    calmar = total_profit / max_dd if max_dd > 0 else total_profit * 2  # 无回撤给高分

    # 3. 稳定性 R2
    y = equity_curve.values.reshape(-1, 1)
    X = np.arange(len(y)).reshape(-1, 1)
    try:
        r2 = LinearRegression().fit(X, y).score(X, y)
    except:
        r2 = 0
        
    # 4. 夏普
    daily_std = daily_profit.std()
    sharpe = (daily_profit.mean() / daily_std) * np.sqrt(252) if daily_std > 0 else 0

    return {
        'Total_Profit': total_profit,
        'Max_DD': max_dd,
        'Calmar': calmar,
        'R2': r2,
        'Sharpe': sharpe
    }

def normalize(series, ascending=True):
    """将序列归一化到 0-100 分"""
    if series.max() == series.min():
        return pd.Series([50] * len(series), index=series.index)
    
    if ascending:
        # 越大越好 (如利润)
        return (series - series.min()) / (series.max() - series.min()) * 100
    else:
        # 越小越好 (如距离)
        return (series.max() - series) / (series.max() - series.min()) * 100

def discover_round_folders(script_dir):
    """动态扫描当前目录下所有 round数字 文件夹。"""
    round_folders = []
    for name in os.listdir(script_dir):
        full_path = os.path.join(script_dir, name)
        if os.path.isdir(full_path) and re.fullmatch(r'round\d+', name, flags=re.IGNORECASE):
            round_folders.append(name)
    return sorted(round_folders, key=lambda x: int(re.search(r'\d+', x).group()))

def prepare_param_matrix(df, cols):
    """提取参数矩阵并做数值化/缺失填充，供密度分析使用。"""
    mat = df[cols].copy()
    for c in cols:
        mat[c] = pd.to_numeric(mat[c], errors='coerce')
        default = PARAM_DEFAULTS.get(c, 0.0)
        if mat[c].notna().any():
            mat[c] = mat[c].fillna(mat[c].median())
        else:
            mat[c] = mat[c].fillna(default)
    return mat

def score_high_density_region(df_stock):
    """
    在每只股票的多轮结果中，先挑高分候选，再在高分候选里找密集核心。
    目标是防止某一轮偶然出现不可复现的尖峰冠军。
    """
    out = df_stock.copy()

    out['Metric_Score'] = (
        out['s_calmar'] * WEIGHTS['w_calmar'] +
        out['s_r2']     * WEIGHTS['w_r2'] +
        out['s_profit'] * WEIGHTS['w_profit'] +
        out['s_sharpe'] * WEIGHTS['w_sharpe']
    )

    out['is_metric_champion'] = False
    out.loc[out['Metric_Score'].idxmax(), 'is_metric_champion'] = True

    high_n = min(
        len(out),
        max(HIGH_SCORE_MIN_COUNT, int(np.ceil(len(out) * HIGH_SCORE_RATIO)))
    )
    high_idx = out.nlargest(high_n, 'Metric_Score').index
    out['is_high_score_candidate'] = False
    out.loc[high_idx, 'is_high_score_candidate'] = True

    out['dense_knn_dist'] = np.nan
    out['dense_center_dist'] = np.nan
    out['s_dense_knn'] = 0.0
    out['s_dense_center'] = 0.0
    out['dense_region_score'] = 0.0
    out['is_dense_core'] = False

    high_df = out.loc[high_idx].copy()
    if len(high_df) == 1:
        only_idx = high_df.index[0]
        out.loc[only_idx, ['s_dense_knn', 's_dense_center', 'dense_region_score']] = 100.0
        out.loc[only_idx, 'is_dense_core'] = True
    else:
        param_mat = prepare_param_matrix(high_df, DENSITY_PARAM_COLS)
        center = param_mat.mean()
        scale = param_mat.std(ddof=0).replace(0, 1.0)
        z = ((param_mat - center) / scale).to_numpy(dtype=float)

        center_dist = np.linalg.norm(z, axis=1)
        pairwise = np.sqrt(((z[:, None, :] - z[None, :, :]) ** 2).sum(axis=2))
        np.fill_diagonal(pairwise, np.inf)
        k = min(DENSE_KNN_NEIGHBORS, len(high_df) - 1)
        knn_dist = np.sort(pairwise, axis=1)[:, :k].mean(axis=1)

        knn_series = pd.Series(knn_dist, index=high_df.index)
        center_series = pd.Series(center_dist, index=high_df.index)
        s_knn = normalize(knn_series, ascending=False)
        s_center = normalize(center_series, ascending=False)
        dense_score = s_knn * DENSE_KNN_WEIGHT + s_center * DENSE_CENTER_WEIGHT

        out.loc[high_df.index, 'dense_knn_dist'] = knn_series
        out.loc[high_df.index, 'dense_center_dist'] = center_series
        out.loc[high_df.index, 's_dense_knn'] = s_knn
        out.loc[high_df.index, 's_dense_center'] = s_center
        out.loc[high_df.index, 'dense_region_score'] = dense_score
        out.loc[dense_score.idxmax(), 'is_dense_core'] = True

    out['s_param'] = out['dense_region_score']
    out['Final_Score'] = out['Metric_Score'] + out['s_param'] * WEIGHTS['w_param']

    out['selection_hint'] = '普通候选'
    out.loc[out['is_high_score_candidate'], 'selection_hint'] = '高分候选'
    out.loc[out['is_dense_core'], 'selection_hint'] = '高分密集核心'
    out.loc[out['is_metric_champion'], 'selection_hint'] = '收益冠军'
    out.loc[
        out['is_metric_champion'] & out['is_dense_core'],
        'selection_hint'
    ] = '收益冠军且位于密集核心'

    return out

def recalculate_best_params(script_dir):
    """重新计算最优参数评分表"""
    print("\n=== 开始重新计算评分表 ===")
    all_data = []
    round_stock_sets = {}
    round_folders = discover_round_folders(script_dir)

    if not round_folders:
        print("⚠ 警告：当前目录下未找到任何 round 数字文件夹！")
        return None
    
    # 1. 扫描所有文件
    all_files = []
    for folder in round_folders:
        folder_path = os.path.join(script_dir, folder)
        if os.path.exists(folder_path):
            print(f"检查文件夹: {folder}")
            # 同时兼容 xlsx 和 csv，避免某轮两种格式混用导致漏读
            files = glob.glob(os.path.join(folder_path, '*_最佳交易记录.xlsx'))
            files += glob.glob(os.path.join(folder_path, '*_最佳交易记录.csv'))
            files = sorted(set(files))
            if files:
                print(f"  ✓ 找到 {len(files)} 个交易记录文件")
            all_files.extend(files)

            stock_set = set()
            for f in files:
                code = os.path.basename(f).split('_')[0]
                stock_set.add(code)
            round_stock_sets[folder] = stock_set
        else:
            round_stock_sets[folder] = set()

    # 1.1 校验：每个 round 的股票数量和股票集合必须一致
    round_counts = {k: len(v) for k, v in round_stock_sets.items()}
    non_empty_counts = [v for v in round_counts.values() if v > 0]
    if not non_empty_counts:
        print("⚠ 警告：所有 round 都未找到交易记录文件！")
        return None

    expected_count = non_empty_counts[0]
    mismatch_rounds = {k: v for k, v in round_counts.items() if v != expected_count}
    if mismatch_rounds:
        detail = ", ".join([f"{k}:{v}" for k, v in sorted(round_counts.items())])
        raise RuntimeError(f"报警：各 round 股票数量不一致 -> {detail}")

    baseline_round = round_folders[0]
    baseline_set = round_stock_sets.get(baseline_round, set())
    for round_name in round_folders[1:]:
        current_set = round_stock_sets.get(round_name, set())
        if current_set != baseline_set:
            missing = sorted(list(baseline_set - current_set))
            extra = sorted(list(current_set - baseline_set))
            raise RuntimeError(
                f"报警：{round_name} 与 {baseline_round} 股票集合不一致。"
                f" 缺少: {missing[:10]}{'...' if len(missing) > 10 else ''};"
                f" 多出: {extra[:10]}{'...' if len(extra) > 10 else ''}"
            )

    # 按股票代码分组处理
    stock_map = {}
    for f in all_files:
        code = os.path.basename(f).split('_')[0]
        if code not in stock_map: 
            stock_map[code] = []
        stock_map[code].append(f)
    
    print(f"\n总共找到 {len(all_files)} 个文件")
    print(f"共找到 {len(stock_map)} 只股票，开始计算评分...")
    
    if not stock_map:
        print("⚠ 警告：未找到任何股票文件！")
        return None
    
    # 2. 逐个股票计算
    for code, files in stock_map.items():
        stock_records = []
        
        # 读取该股票的 N 次运行结果
        for trade_file in files:
            folder = os.path.dirname(trade_file)
            # 找对应的策略数据文件
            base_name = os.path.basename(trade_file).replace('_最佳交易记录', '_策略数据')
            daily_file = os.path.join(folder, base_name)
            
            # 尝试 .xlsx 和 .csv
            if not os.path.exists(daily_file):
                daily_file = daily_file.replace('.xlsx', '.csv')
            
            try:
                # 读取
                df_t = pd.read_excel(trade_file) if trade_file.endswith('.xlsx') else pd.read_csv(trade_file)
                if not os.path.exists(daily_file):
                    print(f"  警告: 找不到策略数据文件 {daily_file}，跳过")
                    continue
                df_d = pd.read_excel(daily_file) if daily_file.endswith('.xlsx') else pd.read_csv(daily_file)
                
                metrics = calculate_metrics(df_d, df_t)
                if not metrics: 
                    continue
                
                # 提取完整参数，用于后续“高分密集区”分析
                params = df_t.iloc[0]
                param_values = {
                    col: params.get(col, PARAM_DEFAULTS.get(col, np.nan))
                    for col in DENSITY_PARAM_COLS
                }
                
                metrics.update({
                    'Stock': code, 
                    'Round': os.path.basename(folder),
                    **param_values
                })
                stock_records.append(metrics)
            except Exception as e:
                print(f"  处理文件出错 {trade_file}: {e}")
                continue
        
        if not stock_records: 
            continue
        
        df_stock = pd.DataFrame(stock_records)
        
        # --- 归一化打分 ---
        df_stock['s_calmar'] = normalize(df_stock['Calmar'], ascending=True)
        df_stock['s_r2']     = normalize(df_stock['R2'], ascending=True)
        df_stock['s_profit'] = normalize(df_stock['Total_Profit'], ascending=True)
        df_stock['s_sharpe'] = normalize(df_stock['Sharpe'], ascending=True)

        # --- 高分密集区评分 ---
        df_stock = score_high_density_region(df_stock)
        
        all_data.extend(df_stock.to_dict('records'))

    # 3. 汇总输出
    if all_data:
        df_all = pd.DataFrame(all_data)
        # 选出每只股票的冠军
        df_best = df_all.sort_values(['Stock', 'Final_Score'], ascending=[True, False]) \
                        .groupby('Stock').first().reset_index()

        if len(df_best) != expected_count:
            missing = sorted(list(baseline_set - set(df_best['Stock'].tolist())))
            raise RuntimeError(
                f"报警：汇总股票数量异常，预期 {expected_count}，实际 {len(df_best)}。"
                f" 缺失股票: {missing[:20]}{'...' if len(missing) > 20 else ''}"
            )

        print(f"重新计算完成！共 {len(df_best)} 只股票")
        return df_best
    else:
        print("没有处理任何数据")
        return None

def manage_strategy_data_files(stock, round_folder, script_dir, parent_dir):
    """
    管理策略数据文件：复制最新文件，备份旧文件
    """
    # 1. 确定源文件路径 (在 round 文件夹内) - 使用绝对路径
    round_path = os.path.abspath(os.path.join(script_dir, round_folder))
    if not os.path.exists(round_path):
        print(f"  - 警告: round 文件夹不存在 {round_path}")
        return
    
    src_file_base = os.path.join(round_path, f"{stock}_策略数据")
    
    # 尝试 .xlsx 和 .csv
    src_file = src_file_base + ".xlsx"
    if not os.path.exists(src_file):
        src_file = src_file_base + ".csv"
    
    if not os.path.exists(src_file):
        print(f"  - 警告: 在 {round_folder} 未找到 {stock} 的策略数据文件，无法复制")
        return

    filename = os.path.basename(src_file)
    dest_path = os.path.abspath(os.path.join(parent_dir, filename))
    
    # 2. 检查目标位置是否存在同名文件 -> 备份逻辑
    if os.path.exists(dest_path):
        # 确保备份文件夹存在
        backup_dir = os.path.abspath(os.path.join(parent_dir, BACKUP_FOLDER_NAME))
        if not os.path.exists(backup_dir):
            try:
                os.makedirs(backup_dir)
            except Exception as e:
                print(f"  - 警告: 创建备份文件夹失败 {e}")
                return
            
        backup_path = os.path.join(backup_dir, filename)
        
        # 如果备份里已经有这个文件，先删除它，确保可以移动（覆盖）
        if os.path.exists(backup_path):
            try:
                os.remove(backup_path)
            except Exception as e:
                print(f"  - 警告: 删除旧备份失败 {e}")
        
        try:
            shutil.move(dest_path, backup_path)
            # print(f"  - 旧文件已备份至: {BACKUP_FOLDER_NAME}/{filename}")
        except Exception as e:
            print(f"  - 备份失败: {e}")
            return

    # 3. 复制新文件到目标位置
    try:
        shutil.copy2(src_file, dest_path)
        print(f"  ✓ 策略数据已更新: {filename}")
    except Exception as e:
        print(f"  - 复制文件失败: {e}")


def main():
    # 获取脚本所在目录作为基准路径
    script_dir = os.path.dirname(os.path.abspath(__file__))
    # 获取上一级目录（用于 signal summary 和 history 文件）
    parent_dir = os.path.dirname(script_dir)
    print(f"脚本运行目录: {script_dir}")
    print(f"上一级目录 (输出目录): {parent_dir}")
    print("=== 开始处理 ===")
    
    # 1. 加载数据（使用绝对路径）
    # 最优参数表在脚本目录
    best_params_path = os.path.join(script_dir, BEST_PARAMS_FILE)
    # signal summary 和 history 在上一级目录
    signal_summary_path = os.path.join(parent_dir, SIGNAL_SUMMARY_FILE)
    signal_history_path = os.path.join(parent_dir, SIGNAL_HISTORY_FILE)
    
    print(f"评分表路径: {best_params_path}")
    print("开始重新计算评分表（强制，不复用历史评分表）...")
    try:
        df_best = recalculate_best_params(script_dir)
    except Exception as e:
        print(f"报警：重新计算评分表失败 -> {e}")
        return
    if df_best is None:
        print("重新计算失败，程序退出")
        return
    # 保存重新计算的结果
    df_best.to_csv(best_params_path, index=False, encoding='utf-8-sig')
    print(f"✓ 评分表已更新并保存: {best_params_path}")
    
    print(f"读取信号汇总表: {signal_summary_path}")
    print(f"读取历史参数表: {signal_history_path}")
    
    df_sig_sum = load_file(signal_summary_path)
    df_sig_hist = load_file(signal_history_path)
    
    print(f"加载最优参数表: {len(df_best)} 行")
    
    updated_records = []
    new_history_records = []
    
    summary_rows = []
    
    # 2. 遍历最优参数表，计算百分比指标并准备信号更新
    for index, row in df_best.iterrows():
        stock = row['Stock']
        round_folder = row['Round'] # 例如 'round6'
        
        # === 新增：管理策略数据文件（备份旧的，复制新的） ===
        # 避免打乱每日滚动累积的“策略数据账本”。
        # manage_strategy_data_files(stock, round_folder, script_dir, parent_dir)

        # 构造原始文件路径（基于脚本目录）- 使用绝对路径
        round_folder_path = os.path.abspath(os.path.join(script_dir, round_folder))
        base_path = os.path.join(round_folder_path, f"{stock}_最佳交易记录")
        trade_path = base_path + ".xlsx"
        if not os.path.exists(trade_path):
            trade_path = base_path + ".csv"
            
        if not os.path.exists(trade_path):
            print(f"警告: 找不到原始文件 {trade_path}，跳过 {stock}")
            continue
            
        # 计算指标 & 提取参数
        max_exposure, params = calculate_percentage_metrics(trade_path)
        
        if max_exposure is None:
            continue
            
        # === 任务1: 计算百分比 ===
        profit_pct = (row['Total_Profit'] / max_exposure) * 100
        max_dd_pct = (row['Max_DD'] / max_exposure) * 100
        
        # 更新 row 信息
        row['Max_Exposure'] = round(max_exposure, 2)
        row['Total_Profit_%'] = round(profit_pct, 2)
        row['Max_DD_%'] = round(max_dd_pct, 2)
        updated_records.append(row)
        
        # === 任务2: 准备信号更新 ===
        new_version = generate_version_id(stock, params)
        
        # 构造新的信号记录
        signal_row = build_signal_row(stock, params, new_version, EFFECTIVE_DATE)
        summary_rows.append(signal_row)
        
        # 添加到历史记录
        new_history_records.append(signal_row)

    # 2.1 校验：最终汇总数量必须与评分表一致
    expected_count = len(df_best)
    actual_count = len(updated_records)
    if actual_count != expected_count:
        done_stocks = set([r['Stock'] for r in updated_records])
        all_stocks = set(df_best['Stock'].tolist())
        missing_stocks = sorted(list(all_stocks - done_stocks))
        print(
            f"报警：最终汇总数量不一致，预期 {expected_count}，实际 {actual_count}。"
            f" 缺失股票: {missing_stocks}"
        )
        return

    # 2.2 校验：参数汇总数量必须和本次评分股票数量一致
    if len(summary_rows) != expected_count:
        summary_stocks = set([r['stock'] for r in summary_rows])
        all_stocks = set(df_best['Stock'].tolist())
        missing_stocks = sorted(list(all_stocks - summary_stocks))
        print(
            f"报警：参数汇总数量不一致，预期 {expected_count}，实际 {len(summary_rows)}。"
            f" 缺失股票: {missing_stocks}"
        )
        return
        
    # 3. 保存结果（使用绝对路径）
    
    # 保存含百分比的详细报告（保存在脚本目录）
    df_result = pd.DataFrame(updated_records)
    # 调整列顺序，把百分比放在前面方便看
    cols = ['Stock', 'Total_Profit_%', 'Max_DD_%', 'Calmar', 'R2', 'Total_Profit', 'Max_DD', 'Max_Exposure', 'Round']
    # 添加剩余列
    cols += [c for c in df_result.columns if c not in cols]
    df_result = df_result[cols]
    output_report_path = os.path.join(script_dir, OUTPUT_REPORT)
    df_result.to_csv(output_report_path, index=False, encoding='utf-8-sig')
    print(f"1. 详细报告已生成: {output_report_path}")
    
    # 保存 Signal Summary（增补覆盖：按 stock 更新）
    df_batch_summary = normalize_param_df(pd.DataFrame(summary_rows), dedup_by_stock=True)
    if len(df_batch_summary) != expected_count:
        print(
            f"报警：signal summary 批次校验失败，预期 {expected_count}，实际 {len(df_batch_summary)}。"
        )
        return
    df_new_summary = upsert_summary(df_sig_sum, df_batch_summary)
    
    # 直接保存到原文件路径（保持原文件格式）
    if signal_summary_path.endswith('.xlsx'):
        df_new_summary.to_excel(signal_summary_path, index=False, engine='openpyxl')
    else:
        df_new_summary.to_csv(signal_summary_path, index=False, encoding='utf-8-sig')
    print(
        f"2. 信号汇总表已增补更新: {signal_summary_path} "
        f"(本批 {len(df_batch_summary)} 条, 当前共 {len(df_new_summary)} 条)"
    )
    
    # 保存 History（直接追加到原文件）
    if new_history_records:
        df_batch_hist = normalize_param_df(pd.DataFrame(new_history_records), dedup_by_stock=False)
        df_final_hist = upsert_history(df_sig_hist, df_batch_hist)
        warn_short_update_intervals(df_final_hist, min_days=MIN_UPDATE_GAP_DAYS)
        
        # 直接保存到原文件路径（保持原文件格式）
        if signal_history_path.endswith('.xlsx'):
            df_final_hist.to_excel(signal_history_path, index=False, engine='openpyxl')
        else:
            df_final_hist.to_csv(signal_history_path, index=False, encoding='utf-8-sig')
        print(
            f"3. 历史参数表已增补更新: {signal_history_path} "
            f"(本批 {len(df_batch_hist)} 条, 当前共 {len(df_final_hist)} 条)"
        )
    else:
        print("3. 没有新的历史记录生成")

if __name__ == '__main__':
    main()
