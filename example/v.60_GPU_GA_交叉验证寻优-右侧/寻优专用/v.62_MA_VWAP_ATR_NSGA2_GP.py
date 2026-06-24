# -*- coding: utf-8 -*-
"""
GPU 预筛 + GPU真实批量回测核 + NSGA-II（CuPy RawKernel / CV 批量评估）
"""

import os
import sys
import csv
import json
import math
import time
import heapq
import random
import logging
import traceback
import multiprocessing
from multiprocessing import Pool, Manager
import argparse
import threading
from datetime import datetime
from functools import partial
from pathlib import Path
from typing import List, Dict, Tuple, Optional
import hashlib

# ===== 全局随机种子：管线级 & 每只股票派生 =====

# 管线级随机种子，来源：命令行参数 / 环境变量 / 自动生成
PIPE_SEED: Optional[int] = None

def set_global_seed(seed: int, deterministic: bool = False) -> None:
    """
    统一设置 Python / NumPy / Torch / CuPy 的随机种子。
    deterministic=True 时会尽量使用确定性算法（略慢）。
    """
    import random
    import numpy as np

    random.seed(seed)
    np.random.seed(seed)

    try:
        import torch
        torch.manual_seed(seed)
        if torch.cuda.is_available():
            torch.cuda.manual_seed_all(seed)
        if deterministic:
            torch.backends.cudnn.deterministic = True
            torch.backends.cudnn.benchmark = False
    except ImportError:
        pass

    try:
        import cupy as cp
        cp.random.seed(seed)
    except ImportError:
        pass
    except Exception as e:
        logging.warning(f"CuPy 设置随机种子失败: {e}")

def resolve_pipe_seed(arg_seed: Optional[int]) -> int:
    """
    最终 PIPE_SEED 的来源优先级：
    1) 命令行 --pipe-seed
    2) 环境变量 PIPE_SEED
    3) 自动生成（os.urandom）
    """
    env_val = os.getenv("PIPE_SEED")

    if arg_seed is not None:
        seed = int(arg_seed)
        src = "cmd"
    elif env_val is not None:
        seed = int(env_val)
        src = "env"
    else:
        seed = int.from_bytes(os.urandom(4), "big")
        src = "auto"

    logging.info(f"PIPE_SEED={seed} (source={src})")
    return seed

def seed_for_symbol(symbol: str) -> int:
    """
    基于全局 PIPE_SEED 和股票代码派生子种子：
    - 同一 PIPE_SEED 下，同一股票多次运行可复现；
    - 不同股票之间保持随机差异。
    """
    assert PIPE_SEED is not None, "PIPE_SEED 尚未初始化，请在 main 中先调用 resolve_pipe_seed"
    h = hashlib.md5(f"{PIPE_SEED}_{symbol}".encode("utf-8")).hexdigest()
    sub_seed = int(h[:8], 16)  # 取前 8 位作为 32bit 整数
    logging.info(f"[{symbol}] 使用派生随机种子 {sub_seed} (来自 PIPE_SEED={PIPE_SEED})")
    set_global_seed(sub_seed, deterministic=False)
    return sub_seed

# 设置环境变量（必须在导入其他库之前）
os.environ.setdefault("OMP_NUM_THREADS", "1")
os.environ.setdefault("MKL_NUM_THREADS", "1")

# === 兼容性导入处理 ===
try:
    import psutil
    PSUTIL_AVAILABLE = True
except ImportError:
    PSUTIL_AVAILABLE = False
    logging.info("psutil 未安装，将使用基础系统监控（精度有限）")

try:
    from deap import base, creator, tools, algorithms
    DEAP_AVAILABLE = True
except ImportError:
    DEAP_AVAILABLE = False
    logging.error("deap 库未安装（必需）。请执行: pip install deap")

try:
    import numpy as np
    import pandas as pd
    import shutil
    import warnings

    # —— 全局静音器：尽量只过滤「噪音级」告警，保留真正的报错（Exception 仍会抛出）——
    def _silence_warnings():
        try:
            # 未来弃用/语义变动类
            warnings.filterwarnings("ignore", category=FutureWarning)
            # 数值运算中的溢出/无效告警（我们用 np.seterr 接管）
            warnings.filterwarnings("ignore", category=RuntimeWarning)
            # Pandas 经典链式赋值告警
            try:
                from pandas.errors import SettingWithCopyWarning
                warnings.filterwarnings("ignore", category=SettingWithCopyWarning)
            except Exception:
                pass
            # 第三方库的常见“信息性”UserWarning
            warnings.filterwarnings("ignore", category=UserWarning, module=r"torch(\.|$)")
            warnings.filterwarnings("ignore", category=UserWarning, module=r"pyarrow(\.|$)")
            warnings.filterwarnings("ignore", category=UserWarning, module=r"openpyxl(\.|$)")
            warnings.filterwarnings("ignore", category=UserWarning, module=r"xlsxwriter(\.|$)")
            warnings.filterwarnings("ignore", category=UserWarning, module=r"tqdm(\.|$)")
            warnings.filterwarnings("ignore", message=r".*Workbook contains no default style.*")
        finally:
            # 数值告警由 NumPy 接管（遇到 NaN/inf 由我们的逻辑判定）
            try:
                import numpy as _np
                _np.seterr(all="ignore")
            except Exception:
                pass

except ImportError as e:
    print(f"错误: 基础库导入失败: {e}")
    print("请确保已安装 numpy, pandas, shutil")

# === Windows 无 Triton：禁用 Dynamo/Inductor（必须在 import torch 之前）===
from platform import system as _platform_system
ALLOW_COMPILE = os.environ.get("PIPE_ALLOW_COMPILE", "0") == "1"
if _platform_system() == "Windows" and not ALLOW_COMPILE:
    os.environ.pop("TORCH_COMPILE", None)
    os.environ["TORCHINDUCTOR_DISABLE"] = "1"
    os.environ["TORCHDYNAMO_DISABLE"] = "1"

# === Torch / GPU 相关 ===
try:
    import torch
    TORCH_AVAILABLE = True
    try:
        import torch._dynamo as _dynamo
        _dynamo.config.suppress_errors = True  # 有则用；无则忽略
    except Exception:
        pass
except ImportError:
    TORCH_AVAILABLE = False
    print("错误: PyTorch 库未安装，这是必需的深度学习库")
    print("请运行: pip install torch")

try:
    import cupy as cp
    CUPY_AVAILABLE = True
except ImportError:
    cp = None
    CUPY_AVAILABLE = False
    logging.warning("CuPy 未安装，GPU真实批量回测核将自动禁用；可执行: pip install cupy-cuda12x")
except Exception as e:
    cp = None
    CUPY_AVAILABLE = False
    logging.warning(f"CuPy 初始化失败，GPU真实批量回测核将自动禁用: {e}")

# --- AMP 兼容辅助（优先使用 torch.amp；无则退化为 no-op） ---
try:
    from torch import amp
    _autocast = amp.autocast
    _GradScaler = amp.GradScaler
except Exception:
    _autocast = None
    _GradScaler = None

# +++ FIX: 兼容 torch>=2.x 的 autocast 需要 device_type +++
def amp_autocast(enabled=True, dtype=None):
    class _Noop:
        def __enter__(self): return None
        def __exit__(self, *a): return False

    if _autocast is None:
        return _Noop()

    try:
        if torch.cuda.is_available():
            # torch.amp.autocast(device_type="cuda", dtype=..., enabled=...)
            return _autocast(device_type="cuda", enabled=bool(enabled), dtype=dtype)
        else:
            # CPU 上统一禁用 autocast（避免意外精度问题）
            return _autocast(device_type="cpu", enabled=False)
    except TypeError:
        # 兜底：极旧/极新的签名出错时，直接 no-op
        return _Noop()

GradScaler = _GradScaler if _GradScaler is not None else None

try:
    from torch.utils.data import TensorDataset, DataLoader
except ImportError:
    pass

# tab-transformer-pytorch: https://github.com/lucidrains/tab-transformer-pytorch
try:
    from tab_transformer_pytorch import TabTransformer
    TAB_TRANSFORMER_AVAILABLE = True
except ImportError:
    TAB_TRANSFORMER_AVAILABLE = False
    print("错误: tab-transformer-pytorch 库未安装")
    print("请运行: pip install tab-transformer-pytorch")

# 自定义快速评估核（CPU 金标准回测的近似标签生成用）
try:
    from fast_eval import fast_eval
    FAST_EVAL_AVAILABLE = True
except ImportError:
    FAST_EVAL_AVAILABLE = False
    logging.info("fast_eval 模块未找到，将使用备用评估函数")

# feather 存取（跨进程传 DataFrame 路径）
try:
    import pyarrow.feather as feather
    FEATHER_AVAILABLE = True
except ImportError:
    FEATHER_AVAILABLE = False
    logging.error("pyarrow 未安装（feather 必需）。请执行: pip install pyarrow")

try:
    from tqdm import tqdm
    TQDM_AVAILABLE = True
except ImportError:
    TQDM_AVAILABLE = False
    logging.info("tqdm 未安装，将使用简易进度显示")
    
    # 简易版 tqdm
    class SimpleTqdm:
        def __init__(self, iterable=None, total=None, desc=""):
            self.iterable = iterable if iterable is not None else range(int(total or 0))
            try:
                self.total = int(total if total is not None else len(self.iterable))
            except TypeError:
                # 某些可迭代无 __len__
                self.total = 0
            self.cur = 0
            self.desc = desc
            print(f"{desc}: 开始处理…")

        def __iter__(self):
            for x in self.iterable:
                self.cur += 1
                if self.total and (self.cur % 1000 == 0 or self.cur == self.total):
                    pct = (self.cur / self.total * 100) if self.total else 0
                    print(f"{self.desc}: {self.cur}/{self.total} ({pct:.1f}%)")
                yield x
            print(f"{self.desc}: 完成")

        # 兼容少量 .update() 用法
        def update(self, n=1):
            self.cur += n

        def close(self): ...
    tqdm = SimpleTqdm


# === 检查必需库 ===
if not all([DEAP_AVAILABLE, TORCH_AVAILABLE, TAB_TRANSFORMER_AVAILABLE, FEATHER_AVAILABLE]):
    print("\n=== 缺少必需库，程序无法运行 ===")
    print("请安装以下库：")
    print("pip install deap torch tab-transformer-pytorch pyarrow")
    if not FAST_EVAL_AVAILABLE:
        print("\n注意: fast_eval 模块缺失，需要创建该文件或获取该模块")
    sys.exit(1)

# 继续校验 numpy / pandas 是否导入成功
if ("np" not in globals()) or ("pd" not in globals()):
    print("\n=== 缺少 numpy 或 pandas，程序无法运行 ===")
    print("请安装：pip install numpy pandas")
    sys.exit(1)

# —— 执行静音器（屏蔽常见 warning）——
_silence_warnings()
# —— Pandas 额外关闭链式赋值提示（冗余保险）——
try:
    pd.options.mode.chained_assignment = None  # type: ignore[attr-defined]
except Exception:
    pass

# ============================ 基础设置 ============================
SCRIPT_DIR = Path(__file__).resolve().parent

LOG_LEVEL = os.environ.get("PIPE_LOG_LEVEL", "INFO").upper()
logging.basicConfig(
    level=getattr(logging, LOG_LEVEL, logging.INFO),
    format="%(asctime)s - %(levelname)s - %(message)s"
)

# === 过期产物清理（仅 run_artifacts；永不触碰 history_logs）===
try:
    LOG_RETENTION_DAYS = int(os.environ.get("PIPE_LOG_RETENTION_DAYS", "30"))
except Exception:
    LOG_RETENTION_DAYS = 30

def prune_old_runs(base_dir: Path, *, retention_days: int = LOG_RETENTION_DAYS, dryrun: bool = False):
    """
    仅清理 base_dir/run_artifacts 下的过期产物；永不触碰 history_logs。
    兼容在 HISTORY_DIR/ARTI_DIR 尚未定义之前被调用的场景。
    """
    if os.environ.get("PIPE_DISABLE_CLEANUP", "0") == "1":
        logging.info("清理已禁用（PIPE_DISABLE_CLEANUP=1）")
        return
    root = (base_dir / "run_artifacts").resolve()
    if not root.exists():
        return
    # 本地导入，避免全局 _shutil 尚未替换/定义时报错
    try:
        import shutil as _local_shutil
    except Exception:
        _local_shutil = None
    # 容错拿到受保护目录
    hist = (globals().get("HISTORY_DIR") or (base_dir / "history_logs")).resolve()
    # 当前 run 目录（若 PIPE_RUN_ID/ARTI_DIR 还未设，给不会命中的占位）
    arti_current = (globals().get("ARTI_DIR") or (base_dir / "run_artifacts" / (os.environ.get("PIPE_RUN_ID") or "_no_run"))).resolve()

    for p in root.iterdir():
        try:
            rp = p.resolve()
            # 永不清理当前 run 目录
            if rp == arti_current:
                continue
            # 双保险：任何与 history_logs 有关的路径，一律跳过
            if rp == hist or (hist in rp.parents) or ("history_logs" in str(rp).replace("\\", "/")):
                logging.warning(f"跳过受保护路径: {rp}")
                continue

            # 仅按保留期清理 run_artifacts 下的旧目录/文件
            if (time.time() - p.stat().st_mtime) > retention_days * 86400:
                if dryrun:
                    logging.info(f"[DRYRUN] 将清理: {rp}")
                else:
                    if p.is_dir():
                        if _local_shutil:
                            _local_shutil.rmtree(rp, ignore_errors=True)
                        else:
                            # 极端兜底：逐文件删除
                            for sub in rp.glob("**/*"):
                                try: sub.unlink()
                                except Exception: pass
                            try: rp.rmdir()
                            except Exception: pass
                    else:
                        try:
                            p.unlink()
                        except Exception:
                            pass
                    logging.info(f"已清理过期: {rp}")
        except Exception as e:
            logging.warning(f"清理 {p} 失败：{e}")

# —— 调用（保留期与干跑可由环境变量控制）——
prune_old_runs(
    SCRIPT_DIR,
    retention_days=LOG_RETENTION_DAYS,
    dryrun=(os.environ.get("PIPE_CLEANUP_DRYRUN", "0") == "1")
)

# ============================ 通用 I/O 工具 ============================
def maybe_seed():
    """仅当设置 PIPE_SEED 环境变量时，启用可复现随机性。默认不设种子。"""
    s = os.environ.get("PIPE_SEED")
    if not s:
        logging.info("PIPE_SEED 未设置，保持随机搜索（不可复现）")
        return
    global PIPE_SEED
    try:
        PIPE_SEED = int(s)
        # 统一调用上面定义的 set_global_seed，确保 random / NumPy / Torch / CuPy 一致
        set_global_seed(PIPE_SEED, deterministic=False)
        logging.info(f"启用可复现随机种子 PIPE_SEED={PIPE_SEED}")
    except Exception as e:
        logging.warning(f"设置随机种子失败（PIPE_SEED=%r）: %s", s, e)


# 统一 run id
RUN_ID = os.environ.get("PIPE_RUN_ID") or datetime.now().strftime("%Y%m%d-%H%M%S")
os.environ["PIPE_RUN_ID"] = RUN_ID

RUN_DATE  = datetime.now().strftime("%Y-%m-%d")
RUN_MONTH = datetime.now().strftime("%Y-%m")

ARTI_DIR    = SCRIPT_DIR / "run_artifacts" / RUN_ID
ARTI_DIR.mkdir(parents=True, exist_ok=True)
HISTORY_DIR = SCRIPT_DIR / "history_logs"
HISTORY_DIR.mkdir(parents=True, exist_ok=True)
# --- 禁止删除 history_logs ---
import shutil as _shutil
try:
    _HIST_ROOT = HISTORY_DIR.resolve()
    _ORIG_RMTREE = _shutil.rmtree

    def _guarded_rmtree(path, *args, **kwargs):
        p = Path(path).resolve()
        # 任何指向 history_logs 或其子目录的删除请求一律拒绝
        if p == _HIST_ROOT or _HIST_ROOT in p.parents or "history_logs" in str(p).replace("\\", "/"):
            raise RuntimeError(f"Refuse to delete protected path: {p}")
        return _ORIG_RMTREE(path, *args, **kwargs)

    _shutil.rmtree = _guarded_rmtree
    (HISTORY_DIR / ".protected").touch(exist_ok=True)
except Exception as _e:
    logging.warning(f"保护 history_logs 失败：{_e}")

# [CLEANUP_CALL] 只清理 run_artifacts（保留 history_logs）
prune_old_runs(SCRIPT_DIR)

# === NEW: 立刻尝试读取 PIPE_SEED 并冻结随机性（影响 GA/代理训练等所有后续随机过程）===
maybe_seed()

# === NEW: 记录运行环境，便于复现/审计 ===
try:
    import platform, subprocess
    env_txt = ARTI_DIR / "env.txt"
    py = sys.version.replace("\n"," ")
    pkgs = subprocess.run([sys.executable, "-m", "pip", "freeze"], capture_output=True, text=True)
    gpu = ""
    if TORCH_AVAILABLE and torch.cuda.is_available():
        gpu = f"GPU={torch.cuda.get_device_name(0)} CUDA={torch.version.cuda}"
    env_txt.write_text(
        f"PY={py}\nPLAT={platform.platform()}\n{gpu}\n"
        f"PIPE_RUN_ID={RUN_ID}\n"
        f"PIPE_SEED={os.environ.get('PIPE_SEED','')}\n"
        f"PYTHONHASHSEED={os.environ.get('PYTHONHASHSEED','')}\n\n"
        f"pip freeze:\n{pkgs.stdout if pkgs.returncode==0 else '(pip freeze failed)'}",
        encoding="utf-8"
    )
except Exception:
    pass

# === 设备检测与配置 (RTX 5080 增强版) ===
DEVICE = "cpu"
AMP_DTYPE = torch.float32

if TORCH_AVAILABLE and torch.cuda.is_available():
    try:
        # 自检：尝试在 GPU 上进行一次微小计算，检测是否报 kernel 错误
        t_test = torch.tensor([1.0], device="cuda")
        _ = t_test * 2.0
        
        DEVICE = "cuda"
        # 5080 支持 bfloat16，速度更快且不溢出
        if torch.cuda.is_bf16_supported():
            AMP_DTYPE = torch.bfloat16
        else:
            AMP_DTYPE = torch.float16
            
        logging.info(f"成功启用 GPU: {torch.cuda.get_device_name(0)} (显存: {torch.cuda.get_device_properties(0).total_memory/1024**3:.1f}GB)")
        
        # 针对 50 系列的矩阵加速设置
        try:
            torch.set_float32_matmul_precision("high")
        except: pass
        
    except RuntimeError as e:
        logging.error(f"显卡驱动/PyTorch版本不兼容 (no kernel image)，强制降级为 CPU 模式。")
        logging.error(f"请运行: pip install --pre torch --index-url https://download.pytorch.org/whl/nightly/cu124")
        DEVICE = "cpu"
else:
    logging.info("未检测到 GPU，使用 CPU 模式")

# 如果最后是 CPU，限制线程防止卡死
if DEVICE == "cpu":
    torch.set_num_threads(4)

# === 备用 fast_eval 函数 ===
if not FAST_EVAL_AVAILABLE:
    def fast_eval(df: pd.DataFrame, params: Dict[str, float]) -> Tuple[float, float]:
        """
        备用快速评估函数，当 fast_eval 模块不可用时使用
        这是一个简化的评估函数，仅用于测试
        """
        try:
            # 简单的模拟评估
            short_ma = params.get('short_ma', 10)
            long_ma = params.get('long_ma', 30)
            threshold = params.get('threshold', 0.02)
            
            # 计算简单的移动平均
            if len(df) < max(short_ma, long_ma):
                return -100.0, 100.0
            
            # 模拟收益计算
            short_avg = df['Close'].rolling(short_ma).mean().iloc[-1]
            long_avg = df['Close'].rolling(long_ma).mean().iloc[-1]
            
            # 简单的策略逻辑
            if short_avg > long_avg * (1 + threshold):
                return 15.0, 25.0  # 模拟收益和回撤
            elif short_avg < long_avg * (1 - threshold):
                return -10.0, 15.0
            else:
                return 5.0, 10.0
                
        except Exception as e:
            logging.warning(f"备用评估函数失败: {e}")
            return -50.0, 50.0  # 默认值
    
    logging.info("使用备用 fast_eval 函数")

# ====== 可选：短窗快速筛（先做短周期真回测，差到离谱才放弃全周期）======
SHORT_SCREEN_ON = False       # 可按需要打开/关闭
SHORT_MONTHS     = 18
SHORT_RET_ADJ_FLOOR = -30.0
SHORT_MDD_CAP       = 90.0

# [TAG:COARSE_CFG] 粗寻优与代理模型配置（采样量、推理块、TabTransformer结构）
COARSE_SAMPLE_N = int(os.environ.get("COARSE_SAMPLE_N", 100_000))
COARSE_PRED_N   = int(os.environ.get("COARSE_PRED_N", 1_000_000))
TOP_K           = int(os.environ.get("TOP_K", 20_000))
COARSE_DATALOADER_WORKERS = 0

# ---------- 代理模型（TabTransformer）统一配置 ----------
SURROGATE_CFG = {
    "dim":   int(os.environ.get("SUR_DIM",   512)),
    "depth": int(os.environ.get("SUR_DEPTH", 6)),
    "heads": int(os.environ.get("SUR_HEADS", 8)),
}
SURROGATE_VERSION = 1  # 仅用于将来升级兼容

# === 粗寻优早停参数 ===
COARSE_PATIENCE_CHUNKS = 6
COARSE_IMPROVE_EPS    = 0.003

# --- 粗寻优分位与边际放宽（新增） ---
COARSE_QUANTILES = (5, 95)   # 从原 10~90 放宽到 5~95
COARSE_PAD_FRAC  = 0.05      # 在原始 PARAM_BOUNDS 跨度上再各放宽 5%

# [TAG:HV_STOP] 帕累托超体积(HV)早停的参考点与容忍
HV_STOP_ON   = os.environ.get("GA_HV_STOP", "1") == "1"
HV_PATIENCE  = int(os.environ.get("GA_HV_PATIENCE", "8"))       # 连续无明显提升的“容忍代数”
HV_DELTA     = float(os.environ.get("GA_HV_DELTA", "0.003"))    # 相对提升阈值（例如 0.3%）
# 参考点：ret_ref 越低越安全、mdd_ref 越高越安全；按你策略的量纲给个保守默认
HV_REF_RET   = float(os.environ.get("GA_HV_REF_RET", "0.0"))    # 0（必要时可设成 -5 更保守）
HV_REF_MDD   = float(os.environ.get("GA_HV_REF_MDD", "120.0"))  # 120% 作为回撤上界

def _hv2d_ret_mdd(points, ref_ret, ref_mdd):
    """
    计算 2D 超体积：X=ret_adj (越大越好), Y=mdd_abs (越小越好)。
    参考点为 (ref_ret, ref_mdd)，仅对“比参考点更优”的区域积分。
    参数:
      points: 可迭代 [(ret_adj, mdd_abs), ...]
    返回:
      hv: float
    """
    # 清洗与过滤
    clean = []
    for (r, m) in points:
        try:
            r, m = float(r), float(m)
            if np.isfinite(r) and np.isfinite(m):
                clean.append((r, m))
        except Exception:
            continue
    if not clean:
        return 0.0
    # 仅保留比参考点更优的点（ret > ref_ret 且 mdd < ref_mdd）
    clean = [(r, m) for (r, m) in clean if (r > ref_ret and m < ref_mdd)]
    if not clean:
        return 0.0
    # 按 ret 升序，右往左维护后缀最小 mdd
    clean.sort(key=lambda t: t[0])
    n = len(clean)
    suff_min_mdd = [0.0] * n
    cur = float("inf")
    for i in range(n - 1, -1, -1):
        cur = min(cur, clean[i][1])
        suff_min_mdd[i] = cur
    # 梯形累加：宽度=ret差；高度=ref_mdd - suffix_min_mdd
    hv = 0.0
    prev_ret = ref_ret
    for i in range(n):
        width  = max(0.0, clean[i][0] - prev_ret)
        height = max(0.0, ref_mdd - suff_min_mdd[i])
        hv += width * height
        prev_ret = clean[i][0]
    return float(hv)

# ---------- GA / NSGA-II ----------
CPU_CNT = multiprocessing.cpu_count()
N_JOBS   = max(1, CPU_CNT - 2)
POP_SIZE = 6000  # 全局固定 GA 种群规模为 6000（不再受环境变量 POP_SIZE 影响）
N_GEN    = int(os.environ.get("N_GEN", 40))

# ---- 优化目标：1=最大收益；2=最小最大回撤 ----
# 环境变量 OPT_MODE 优先；非 AUTO 模式下也可交互输入（见 __main__）
OPT_MODE = int(os.environ.get("OPT_MODE", "1"))

# 代理/近似预筛参数（可按 GPU 情况调优）
OFFSPRING_MULT   = 8
RANDOM_EXPLORE   = 0.25

# CuPy RawKernel 真实批量回测：GA 仍在 CPU，候选真评估尽量整批上 GPU。
GPU_TRUE_EVAL_ON = os.environ.get("GPU_TRUE_EVAL_ON", "1") == "1"
GPU_TRUE_THREADS = int(os.environ.get("GPU_TRUE_THREADS", "128"))
GPU_TRUE_AUDIT_N = int(os.environ.get("GPU_TRUE_AUDIT_N", "0"))  # >0 时抽样用 CPU 金标准比对日志

# === 退火策略 ===
EXP_START, EXP_END = 0.25, 0.08
SUR_TOP_MIN, SUR_TOP_MAX = 2.5, 3.5

# [TAG:PARAM_BOUNDS] 参数范围与整数/小数开关
PARAM_BOUNDS = {
    "short_ma":  (7, 29),
    "long_ma":   (29, 91),
    "short_vwap":(5, 10),
    "long_vwap": (11, 45),
    "threshold": (0.002, 0.01),
    "stop_loss_N1": (1.0, 3.0),
    "stop_loss_N2": (1.0, 3.0),
    "take_profit_N1": (3.0, 7.0),
    "cooldown_days": (2, 4),
}
FREQ_BONUS = 1.2
HOLD_PENALTY_COEF = 1.5
TARGET_HOLD_LO, TARGET_HOLD_HI = 15, 45
INT_IDX = {0,1,2,3,8}


def _normalize_cooldown_days(value) -> int:
    try:
        return max(2, min(4, int(round(float(value)))))
    except Exception:
        return max(2, min(4, int(round(float(os.environ.get("COOLDOWN_DAYS", "2"))))))


def _cooldown_until_from_exec(trading_index, exec_pos: int, cooldown_days: int):
    cooldown_days = _normalize_cooldown_days(cooldown_days)
    if cooldown_days <= 0:
        return None
    target_pos = exec_pos + cooldown_days
    if target_pos < len(trading_index):
        return trading_index[target_pos]
    exec_day = pd.Timestamp(trading_index[exec_pos])
    return exec_day + pd.offsets.BDay(cooldown_days)

# [TAG:CV_CONFIG] 交叉验证/嵌套CV/候选训练窗/权重衰减
# 开关
CV_ON = bool(int(os.environ.get("CV_ON", "1")))       # 1=启用；0=关闭
# 切分（改成 6/2/2）
CV_TRAIN_MONTHS = int(os.environ.get("CV_TRAIN_MONTHS", 6))
CV_VAL_MONTHS   = int(os.environ.get("CV_VAL_MONTHS", 2))
CV_STEP_MONTHS  = int(os.environ.get("CV_STEP_MONTHS", 2))
CV_MIN_FOLDS    = int(os.environ.get("CV_MIN_FOLDS", 3))
CV_PURGED_DAYS  = int(os.environ.get("CV_PURGED_DAYS", 0))   # 反泄漏（可选）
CV_EMBARGO_DAYS = int(os.environ.get("CV_EMBARGO_DAYS", 0))  # 禁止靠近验证期尾部
CV_DECAY        = float(os.environ.get("CV_DECAY", 0.9))      # 最近折叠更重
# 新增：避免 CV_ALIGN / USE_NESTED_CV / CV_TRAIN_MONTHS_CAND 未定义
CV_ALIGN = os.environ.get("CV_ALIGN", "forward").lower()  # forward|tail
USE_NESTED_CV = bool(int(os.environ.get("USE_NESTED_CV", "1")))
CV_TRAIN_MONTHS_CAND = [int(x) for x in os.environ.get("CV_TRAIN_MONTHS_CAND", "16,20,24").split(",") if x.strip()]

# ====== Walk-Forward（月度）开关与训练窗 ======
WF_ON = bool(int(os.environ.get("WF_ON", "0")))          # 1=按月WF；0=整段优化
WF_TRAIN_MONTHS = int(os.environ.get("WF_TRAIN_MONTHS", "24"))

# 正则化（模型复杂度 & 周转惩罚）
REG_PARAM_L2 = float(os.environ.get("REG_PARAM_L2", 0.15))   # 参数复杂度系数
REG_TURNOVER = float(os.environ.get("REG_TURNOVER", 0.30))   # 交易频率惩罚
TPY_TARGET   = float(os.environ.get("TPY_TARGET", 10.0))     # 目标年化交易次数

# 最终附加预测输出。默认关闭，避免每只股票额外训练轻量 Transformer 干扰寻优耗时。
PREDICT22D_ON = os.environ.get("PREDICT22D_ON", "0") == "1"

# ============================ 通用 I/O 工具 ============================
def _save_json(obj, path: Path):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)

def _append_rows_csv(rows: List[Dict], path: Path):
    if not rows:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    write_header = not path.exists()
    with open(path, "a", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        if write_header:
            w.writeheader()
        w.writerows(rows)

# === NEW: CV 折与汇总写盘（单独文件 + 历史归档） ===
def _write_cv_artifacts(symbol: Optional[str], cv_rows: List[Dict], meta: Dict):
    """
    把CV每折明细与汇总信息同时写到：
      1) 当次运行产物：run_artifacts/<RUN_ID>/<symbol>/
         - cv_folds_<RUN_ID>.csv     （每折明细：fold_idx、时间窗、avg_ret、mdd、tpy、median_hold、score_ratio…）
         - cv_summary_<RUN_ID>.csv   （聚合行：每个训练窗的折数、加权ratio/tpy/持有期惩罚/mdd等；非嵌套则仅一行）
         - cv_meta_<RUN_ID>.json     （元信息：是否嵌套、候选训练窗、对齐方式、实际折数等）
      2) 历史目录：history_logs/<symbol>/
         - cv_folds_<RUN_ID>.csv
         - cv_summary_history.csv    （把本次summary追加到历史汇总里）
         - cv_meta_<RUN_ID>.json
    """
    try:
        sym = (symbol or "UNKNOWN")
        art_dir = ARTI_DIR / sym
        hist_dir = HISTORY_DIR / sym
        art_dir.mkdir(parents=True, exist_ok=True)
        hist_dir.mkdir(parents=True, exist_ok=True)

        # 1) 每折明细（本次run与历史各写一份）
        if cv_rows:
            _append_rows_csv(cv_rows, art_dir / f"cv_folds_{RUN_ID}.csv")
            _append_rows_csv(cv_rows, hist_dir / f"cv_folds_{RUN_ID}.csv")

        # 2) 元信息（包含折数/是否嵌套/所选训练窗等）
        _save_json(meta, art_dir / f"cv_meta_{RUN_ID}.json")
        _save_json(meta, hist_dir / f"cv_meta_{RUN_ID}.json")

        # 3) 汇总（嵌套：每个训练窗一行；非嵌套：单行）
        summary_rows = []
        if isinstance(meta.get("tm_summaries"), list) and meta["tm_summaries"]:
            for s in meta["tm_summaries"]:
                summary_rows.append({"run_id": RUN_ID, "symbol": sym, **s})
        else:
            summary_rows.append({
                "run_id": RUN_ID, "symbol": sym,
                "train_months": meta.get("cv_train_months"),
                "folds": meta.get("folds_written"),
                "ratio_cv": meta.get("ratio_cv"),
                "tpy_cv": meta.get("tpy_cv"),
                "hold_cv": meta.get("hold_cv"),
                "mdd_cv": meta.get("mdd_cv"),
            })
        _append_rows_csv(summary_rows, art_dir / f"cv_summary_{RUN_ID}.csv")
        _append_rows_csv(summary_rows, hist_dir / "cv_summary_history.csv")

    except Exception as e:
        logging.warning(f"写入 CV 折与汇总文件失败：{e}")

# ====== CV 工具 ======
def _make_cv_splits(start_date: str, end_date: str,
                    train_months: int = None,
                    val_months: int = None,
                    step_months: int = None,
                    align: str = None):
    s = pd.to_datetime(start_date); e = pd.to_datetime(end_date)
    tm = train_months or CV_TRAIN_MONTHS
    vm = val_months   or CV_VAL_MONTHS
    sm = step_months  or CV_STEP_MONTHS
    al = (align or os.environ.get("CV_ALIGN", "forward")).lower()
    folds = []
    if al == "tail":
        # 从尾部向前尽可能贴近 e 的方向堆折
        tr_end = s + pd.DateOffset(months=tm)
        # forward构造全部，再只取“最靠近 e 的若干折”
        tmp=[]
        tr_start = s
        while True:
            tr_end  = tr_start + pd.DateOffset(months=tm)
            val_start = tr_end + pd.DateOffset(days=CV_PURGED_DAYS)
            val_end   = val_start + pd.DateOffset(months=vm) - pd.DateOffset(days=CV_EMBARGO_DAYS)
            if val_end > e: break
            tmp.append((tr_start, tr_end, val_start, min(val_end, e)))
            tr_start = tr_start + pd.DateOffset(months=sm)
        folds = tmp  # 若需更“贴尾”，也可只保留 tmp 的最后 K 折
    else:
        tr_start = s
        while True:
            tr_end  = tr_start + pd.DateOffset(months=tm)
            val_start = tr_end + pd.DateOffset(days=CV_PURGED_DAYS)
            val_end   = val_start + pd.DateOffset(months=vm) - pd.DateOffset(days=CV_EMBARGO_DAYS)
            if val_end > e: break
            folds.append((tr_start, tr_end, val_start, min(val_end, e)))
            tr_start = tr_start + pd.DateOffset(months=sm)
    return folds

def _cv_weights(n: int):
    if n <= 0: return []
    w = np.array([CV_DECAY**(n-1-i) for i in range(n)], dtype=float)
    w /= w.sum()
    return w.tolist()

def _param_complexity(short_ma, long_ma, short_vwap, long_vwap, threshold):
    # 小窗口/更灵敏 ⇒ 更复杂：取0~1归一化加权（可按你的经验再调）
    s  = (30 - short_ma) / 23.0
    l  = (91 - long_ma)  / 62.0
    sv = (10 - short_vwap)/ 5.0
    lv = (45 - long_vwap) /34.0
    th = (0.05 - threshold)/0.045
    return float(max(0.0, 0.3*s + 0.3*l + 0.15*sv + 0.15*lv + 0.10*th))

# ============================ 随机与快速估值 ============================

def rand_param(key: str, param_bounds=None):
    if param_bounds is None:
        param_bounds = PARAM_BOUNDS
    lo, hi = param_bounds[key]
    if key in ("short_ma", "long_ma", "short_vwap", "long_vwap"):
        return random.randint(int(lo), int(hi))
    return round(random.uniform(float(lo), float(hi)), 2)

# 极简收益估值（Transformer 标签生成用）
def quick_estimate_fitness(df: pd.DataFrame, p: Dict[str, float]) -> float:
    sl = p['stop_loss_N1']; sl2 = p['stop_loss_N2']
    tp = p['take_profit_N1']

    if df['Close'].shape[0] < 160:
        return -1e9

    required_columns = [
        f"{p['short_ma']}日均线",
        f"{p['long_ma']}日均线",
        f"{p['short_vwap']}日VWAP",
        f"{p['long_vwap']}日VWAP",
    ]
    for col in required_columns:
        if col not in df.columns:
            return -1e9
    try:
        # 优先尝试“数组签名”的 fast_eval
        ret, dd = fast_eval(
            df['Close'].values[-150:], df['Open'].values[-150:],
            df[f"{p['short_ma']}日均线"].values[-150:],
            df[f"{p['long_ma']}日均线"].values[-150:],
            df[f"{p['short_vwap']}日VWAP"].values[-150:],
            df[f"{p['long_vwap']}日VWAP"].values[-150:],
            p['threshold'], sl, sl2, tp
        )
        return ret/(abs(dd)+1e-6)
    except TypeError:
        # 兼容“DataFrame+params”签名的备用 fast_eval
        ret, dd = fast_eval(df, p)
        return ret/(abs(dd)+1e-6)
    except Exception:
        return -1e9

# ============================ 资源监控 ============================
class ResourceMonitor:
    def __init__(self, interval=1):
        self.interval = interval
        self.running = False
        self.cpu_usage = []
        self.memory_usage = []

    def start(self):
        self.running = True
        while self.running:
            try:
                if PSUTIL_AVAILABLE:
                    self.cpu_usage.append(psutil.cpu_percent())
                    self.memory_usage.append(psutil.virtual_memory().percent)
                else:
                    # 备用监控方法
                    self.cpu_usage.append(0.0)  # 无法获取 CPU 使用率
                    self.memory_usage.append(0.0)  # 无法获取内存使用率
                time.sleep(self.interval)
            except Exception as e:
                logging.warning(f"资源监控失败: {e}")
                break

    def stop(self):
        self.running = False

    def save_report(self, report_path: str):
        try:
            if PSUTIL_AVAILABLE and self.cpu_usage and self.memory_usage:
                avg_cpu = sum(self.cpu_usage) / len(self.cpu_usage)
                avg_memory = sum(self.memory_usage) / len(self.memory_usage)
            else:
                avg_cpu = 0.0
                avg_memory = 0.0
                
            with open(report_path, 'w', encoding='utf-8') as f:
                f.write(f"平均CPU使用率: {avg_cpu:.2f}%\n")
                f.write(f"平均内存使用率: {avg_memory:.2f}%\n")
                if not PSUTIL_AVAILABLE:
                    f.write("注意: psutil 库未安装，无法获取准确的系统资源使用情况\n")
                    
            logging.info(f"资源使用报告已保存至 {report_path}")
        except Exception as e:
            logging.error(f"保存资源报告失败: {e}")

# ============================ 技术指标预计算 ============================

def 预计算ATR(数据: pd.DataFrame, period=14):
    df = 数据.copy()
    df['Close_prev'] = df['Close'].shift(1)
    df['High_Low'] = df['High'] - df['Low']
    df['High_PC'] = (df['High'] - df['Close_prev']).abs()
    df['Low_PC'] = (df['Low'] - df['Close_prev']).abs()
    df['TR'] = df[['High_Low', 'High_PC', 'Low_PC']].max(axis=1)
    atr_col = f'ATR_{period}'
    df[atr_col] = df['TR'].rolling(window=period, min_periods=1).mean()
    df.drop(['Close_prev','High_Low','High_PC','Low_PC','TR'], axis=1, inplace=True)
    return df

def 预计算移动平均线(数据: pd.DataFrame, 均线周期列表: List[int]):
    ma_data = {}
    for period in 均线周期列表:
        column_name = f'{period}日均线'
        ma_data[column_name] = 数据['Close'].rolling(window=period, min_periods=1).mean()
    ma_df = pd.DataFrame(ma_data, index=数据.index)
    数据 = pd.concat([数据, ma_df], axis=1)
    return 数据

def 预计算VWAP(数据: pd.DataFrame, VWAP周期列表: List[int]):
    vwap_data = {}
    for period in VWAP周期列表:
        column_name = f'{period}日VWAP'
        vwap = (数据['Close'] * 数据['Volume']).rolling(window=period, min_periods=1).sum() / \
               数据['Volume'].rolling(window=period, min_periods=1).sum().replace(0, np.nan)
        vwap_data[column_name] = vwap
    vwap_df = pd.DataFrame(vwap_data, index=数据.index)
    数据 = pd.concat([数据, vwap_df], axis=1)
    return 数据

# 预计算 & 输出 feather，供跨进程共享

def prepare_df_feather(xlsx_path: str, cutoff_date: Optional[str] = None) -> str:
    数据 = pd.read_excel(xlsx_path)
    if 'Date' not in 数据.columns:
        raise KeyError(f"{xlsx_path} 缺少 'Date' 列")
    for col in ['Open','Close','High','Low','Volume']:
        if col not in 数据.columns:
            raise KeyError(f"{xlsx_path} 缺少 '{col}' 列")

    数据['Date'] = pd.to_datetime(数据['Date'])
    数据 = 数据.sort_values('Date').set_index('Date')
    
    # === 数据日期范围验证 & 截断到 min(今天, cutoff_date) ===
    from datetime import datetime
    current_date = datetime.now().date()
    max_allowed = current_date
    if cutoff_date:
        try:
            max_allowed = min(current_date, pd.to_datetime(cutoff_date).date())
        except Exception:
            pass
    data_start = 数据.index.min().date()
    data_end   = 数据.index.max().date()
    if data_end > max_allowed:
        logging.warning(f"⚠️ {xlsx_path} 含超出允许日期（最新: {data_end}），将截断到 {max_allowed}")
        print(f"⚠️ {Path(xlsx_path).name} 含超出允许日期（最新: {data_end}），已截断到 {max_allowed}")
        数据 = 数据[数据.index.date <= max_allowed]
    logging.info(f"数据范围: {data_start} 到 {数据.index.max().date()}（已按上限 {max_allowed} 截断）")
    for c in ['Open','Close','High','Low','Volume']:
        数据[c] = 数据[c].astype(float)

    short_ma_range = range(7,30)
    long_ma_range  = range(29,92)
    均线周期列表 = sorted(set([3,5] + list(short_ma_range) + list(long_ma_range)))
    数据 = 预计算移动平均线(数据, 均线周期列表)

    short_vwap_range = range(5,11)
    long_vwap_range  = range(11,46)
    VWAP周期列表 = sorted(set(list(short_vwap_range) + list(long_vwap_range)))
    数据 = 预计算VWAP(数据, VWAP周期列表)
    数据 = 预计算ATR(数据, period=14)

    sym = Path(xlsx_path).stem
    SYM_DIR = HISTORY_DIR / sym
    SYM_DIR.mkdir(parents=True, exist_ok=True)
    out_path = (SYM_DIR / f"{sym}.feather").as_posix()
    feather.write_feather(数据.reset_index(), out_path)
    return out_path

# [TAG:COARSE] 粗寻优与代理训练/推理（Top-K 分位生成精细边界）
def transformer_coarse_search(
    df: pd.DataFrame,
    symbol: Optional[str] = None,
    save_model_path: Optional[str] = None
) -> Dict[str, Tuple[float, float]]:

    # ✅ 关键：np 必须在函数内“无条件定义”，否则会出现 UnboundLocalError
    import numpy as np
    import torch.nn as nn
    
    """
    1) 生成 COARSE_SAMPLE_N 训练样本 -> quick_estimate 作为标签
    2) 训练 TabTransformer（或 MLP）
    3) 流式推理 COARSE_PRED_N，在线小顶堆维护 Top-K
    4) 由 Top-K 统计 10%-90% 分位 -> bounds_snapshot.json
    5) （可选）保存代理模型供 GA 阶段做 GPU 预筛
    """
    # --- 若启用了 PIPE_SEED，则为当前标的派生子种子（coarse 阶段专用） ---
    if symbol is not None and PIPE_SEED is not None:
        try:
            seed_for_symbol(f"{symbol}|coarse")
        except AssertionError:
            logging.warning(f"[{symbol}] PIPE_SEED 尚未初始化，coarse search 保持随机。")

    param_keys = list(PARAM_BOUNDS.keys())
    _oneoff_dir = ARTI_DIR / "coarse"
    _oneoff_dir.mkdir(parents=True, exist_ok=True)

    # ---------- 1) 训练集 ----------
    logging.info("开始生成训练样本…")
    X, y = [], []
    for _ in tqdm(range(COARSE_SAMPLE_N), desc="生成训练样本"):
        s = {k: rand_param(k, PARAM_BOUNDS) for k in param_keys}
        X.append([s[k] for k in param_keys])
        y.append(quick_estimate_fitness(df, s))
    X = torch.tensor(X, dtype=torch.float32)
    y = torch.tensor(y, dtype=torch.float32).unsqueeze(-1)

    # ---------- 2) 训练 ----------
    # 获取连续特征的数量
    real_cont_dim = X.shape[1]
    
    logging.info(f"开始训练代理模型… (Input Dim: {real_cont_dim})")
    
    if real_cont_dim == 0:
        logging.warning("警告：检测到连续特征维度为 0！将添加一个全 0 的虚拟特征以防止模型崩溃。")
        dummy_col = torch.zeros((X.shape[0], 1), dtype=X.dtype)
        X = torch.cat([X, dummy_col], dim=1)
        real_cont_dim = 1

    # === 【修复 A】：定义配置参数，防止 NameError ===
    mlp_hidden = 256
    mlp_depth = 4
    mlp_drop = 0.1

    # === 【修复 B】：统一模型架构，使其与 run_ga_on_cpu 中的加载逻辑一致 ===
    class ContOnlySurrogate(nn.Module):
        def __init__(self, num_continuous: int, dim_out: int = 1):
            super().__init__()
            # 动态构建 MLP，匹配 run_ga_on_cpu 里的加载结构 (Linear -> SiLU -> Dropout)
            layers = []
            d_in = num_continuous
            eff_depth = max(2, mlp_depth)
            
            for _ in range(eff_depth - 1):
                layers.append(nn.Linear(d_in, mlp_hidden))
                layers.append(nn.SiLU())  # 统一使用 SiLU
                layers.append(nn.Dropout(mlp_drop))
                d_in = mlp_hidden
                
            layers.append(nn.Linear(d_in, dim_out))
            self.net = nn.Sequential(*layers)

        def forward(self, x_cont=None, x_categ=None):
            if x_cont is None:
                raise ValueError("x_cont is required")
            return self.net(x_cont)

    logging.info(f"COARSE surrogate 使用 MLP (dim={mlp_hidden}, depth={mlp_depth})，跳过 TabTransformer")
    raw_model = ContOnlySurrogate(num_continuous=real_cont_dim, dim_out=1).to(DEVICE)
    model = raw_model

    opt = torch.optim.AdamW(model.parameters(), lr=3e-4)
    bs_base = 65_536 if torch.cuda.is_available() else 256
    
    if not isinstance(X, torch.Tensor):
        X = torch.tensor(X, dtype=torch.float32)
    if not isinstance(y, torch.Tensor):
        y = torch.tensor(y, dtype=torch.float32).reshape(-1, 1)

    ds = TensorDataset(X, y)
    
    def make_loader(bs):
        return DataLoader(
            ds, batch_size=bs, shuffle=True,
            pin_memory=torch.cuda.is_available(),
            num_workers=COARSE_DATALOADER_WORKERS,
            persistent_workers=False
        )
    
    bs = bs_base
    dl = make_loader(bs)
    model.train()
    
    scaler = GradScaler(enabled=torch.cuda.is_available()) if GradScaler else None
    loss_log = []

    # 开始训练循环
    for epoch in range(5): 
        it = iter(dl)
        while True:
            try:
                xb, yb = next(it)
            except StopIteration:
                break
            
            try:
                xb, yb = xb.to(DEVICE, non_blocking=True), yb.to(DEVICE, non_blocking=True)
                
                with amp_autocast(enabled=torch.cuda.is_available(), dtype=AMP_DTYPE):
                    pred = model(xb)
                    loss = torch.nn.functional.mse_loss(pred, yb)
                
                loss_log.append(float(loss.item()))
                
                if scaler:
                    scaler.scale(loss).backward()
                    scaler.step(opt); scaler.update(); opt.zero_grad(set_to_none=True)
                else:
                    loss.backward(); opt.step(); opt.zero_grad(set_to_none=True)
                    
            except torch.cuda.OutOfMemoryError:
                if torch.cuda.is_available():
                    torch.cuda.empty_cache()
                new_bs = max(4096, bs // 2)
                if new_bs == bs:
                    continue 
                else:
                    bs = new_bs
                    logging.warning(f"训练 OOM，降批量到 {bs}")
                    dl = make_loader(bs)
                    it = iter(dl)
                continue

    _save_json({"run_id": RUN_ID, "loss": loss_log}, _oneoff_dir / "coarse_train_loss.json")

    # （可选）保存模型
    if save_model_path is not None:
        try:
            # 此时 mlp_hidden 等变量已定义，不会报错
            payload = {
                "state_dict": model.state_dict(),
                "cfg": {**dict(SURROGATE_CFG), "dim": mlp_hidden, "depth": mlp_depth, "dropout": mlp_drop},
                "param_keys": list(param_keys),
                "version": SURROGATE_VERSION,
                "library": "mlp_cont_surrogate",
                "surrogate_type": "mlp_cont",
                "run_id": RUN_ID,
                "num_continuous": real_cont_dim,
                "model_type": "mlp_cont_only",
            }
            torch.save(payload, save_model_path)
            logging.info(f"代理模型已保存: {save_model_path}")
        except Exception as e:
            logging.warning(f"保存代理模型失败: {e}")

    if torch.cuda.is_available(): torch.cuda.empty_cache()

    # ---------- 3) 流式推理 ----------
    logging.info("开始推理阶段（流式 Top-K）…")
    PRED_CHUNK = 262_144 if torch.cuda.is_available() else 8192
    topk_heap, cnt = [], 0
    model.eval()
    with torch.inference_mode():
        best_topk_mean = -1e9
        no_imp_chunks  = 0
        for start in range(0, COARSE_PRED_N, PRED_CHUNK):
            batch_n = min(PRED_CHUNK, COARSE_PRED_N - start)
            batch_samples = [{k: rand_param(k, PARAM_BOUNDS) for k in param_keys} for _ in range(batch_n)]
            Xb_cpu = np.array([[s[k] for k in param_keys] for s in batch_samples], dtype=np.float32)

            done = False
            while not done:
                try:
                    Xb = torch.tensor(Xb_cpu, dtype=torch.float32, device=DEVICE)
                    with amp_autocast(enabled=torch.cuda.is_available(), dtype=AMP_DTYPE):
                        out = model(Xb).squeeze(-1).detach().to(torch.float32).cpu().numpy()
                    done = True
                except torch.cuda.OutOfMemoryError:
                    if torch.cuda.is_available():
                        torch.cuda.empty_cache()
                    if batch_n <= 8192:
                        # 降级到小批循环
                        out_list = []
                        sub_bs = 4096
                        for st in range(0, Xb_cpu.shape[0], sub_bs):
                            Xsub = torch.tensor(Xb_cpu[st:st+sub_bs], dtype=torch.float32, device=DEVICE)
                            with amp_autocast(enabled=torch.cuda.is_available(), dtype=AMP_DTYPE):
                                out_sub = model(Xsub).squeeze(-1).detach().to(torch.float32).cpu().numpy()
                            out_list.append(out_sub)
                        out = np.concatenate(out_list, axis=0)
                        done = True
                    else:
                        batch_n //= 2
                        Xb_cpu = Xb_cpu[:batch_n]
                        logging.warning(f"推理 OOM，临时把当前块减半到 {batch_n}")

            for sc, samp in zip(out, batch_samples):
                item = (float(sc), cnt, samp); cnt += 1
                if len(topk_heap) < TOP_K: heapq.heappush(topk_heap, item)
                else: heapq.heappushpop(topk_heap, item)
            
            if ((start // PRED_CHUNK) % 5) == 0:
                logging.info(f"推理进度: {start + batch_n}/{COARSE_PRED_N}")

            curr_topk = heapq.nlargest(TOP_K, topk_heap, key=lambda x: x[0])
            curr_mean = float(np.mean([t[0] for t in curr_topk])) if curr_topk else -1e9
            improve = (curr_mean - best_topk_mean) / (abs(best_topk_mean) + 1e-6)

            if improve > COARSE_IMPROVE_EPS:
                best_topk_mean = curr_mean
                no_imp_chunks = 0
            else:
                no_imp_chunks += 1

            if no_imp_chunks >= COARSE_PATIENCE_CHUNKS:
                logging.info(f"Top-K 收敛早停：no_imp_chunks={no_imp_chunks}, 已推理 {start + batch_n}")
                break

            if torch.cuda.is_available(): torch.cuda.empty_cache()
            
    topk = heapq.nlargest(TOP_K, topk_heap, key=lambda x: x[0])
    topk_scores = np.array([t[0] for t in topk], dtype=np.float32)
    top_samples = [t[2] for t in topk]

    _top_rows = []
    for sc, _, samp in topk:
        row = {"run_id": RUN_ID, "score": float(sc)}; row.update(samp); _top_rows.append(row)
    _append_rows_csv(_top_rows, (ARTI_DIR / "coarse" / "topk_params.csv"))
    np.save((ARTI_DIR / "coarse" / "topk_scores.npy").as_posix(), topk_scores)

    coarse_bounds: Dict[str, Tuple[float,float]] = {}
    for k in param_keys:
        arr = np.array([s[k] for s in top_samples])
        qlo, qhi = np.percentile(arr, COARSE_QUANTILES)
        lo0, hi0 = PARAM_BOUNDS[k]
        span = hi0 - lo0
        lo = max(lo0, qlo - COARSE_PAD_FRAC * span)
        hi = min(hi0, qhi + COARSE_PAD_FRAC * span)
        if k in ('short_ma', 'long_ma', 'short_vwap', 'long_vwap'):
            lo, hi = int(round(lo)), int(round(hi))
        coarse_bounds[k] = (lo, hi)

    logging.info(f"Coarse bounds: {coarse_bounds}")
    _save_json({"original_bounds": PARAM_BOUNDS, "coarse_bounds": coarse_bounds},
               (ARTI_DIR / "coarse" / "bounds_snapshot.json"))

    return coarse_bounds

# [TAG:ENTRY_EXIT] 开/平仓执行与下日开盘排队（next_delta）
# [TAG:STOPS] 止损/止盈触发（N1/N2，ATR倍数）
# [TAG:COOLDOWN] 冷却期与持仓天数上限
def 应用策略(df: pd.DataFrame, short_ma, long_ma, short_vwap, long_vwap,
           threshold, stop_loss_N1, stop_loss_N2, take_profit_N1,
           cooldown_days=None,
           fees_bps: float = 2.0, slip_bps: float = 3.0,
           init_position: int = 0,            # 初始持仓
           takeover_reset: bool = False,      # 接管重置
           carry_price: Optional[float] = None  # 接管参考价
    ):
    # ------ 参数边界裁剪 (保持不变) ------
    short_ma   = max(7,  min(29, int(round(short_ma))))
    long_ma    = max(29, min(91, int(round(long_ma))))
    short_vwap = max(5,  min(10, int(round(short_vwap))))
    long_vwap  = max(11, min(45, int(round(long_vwap))))
    threshold = max(0.005, min(0.05, threshold))
    stop_loss_N1   = round(max(1.0, min(3.0, stop_loss_N1)), 1)
    stop_loss_N2   = round(max(1.0, min(3.0, stop_loss_N2)), 1)
    take_profit_N1 = round(max(3.0, min(7.0, take_profit_N1)), 1)

    req = [f'{short_ma}日均线', f'{long_ma}日均线', f'{short_vwap}日VWAP', f'{long_vwap}日VWAP', 'ATR_14']
    for c in req:
        if c not in df.columns:
            raise KeyError(f"缺少必要的列: {c}")

    df = df.copy()
    for col, default in [('信号', 0.0), ('交易信号', ''), ('每日利润', 0.0), ('持仓', 0.0)]:
        if col not in df.columns:
            df[col] = default
    df['信号'] = df['信号'].astype(float)

    # ------ 执行/状态变量 ------
    position = float(init_position)
    next_delta = 0.0
    fee_bps_total = float(fees_bps) + float(slip_bps)
    exec_trades = []
    avg_cost = 0.0
    fee_rate = fee_bps_total * 1e-4

    # 接管时的入场参考价
    entry_price = 0.0
    if takeover_reset and position > 0:
        entry_price = float(carry_price) if (carry_price is not None) else float(df['Close'].iloc[0])
    
    partial_exit_1 = (position < 100) and (position > 0)
    partial_exit_2 = (position == 0)
    hold_days = 0

    # === 混合模式状态变量 ===
    highest_close = 0.0
    if position > 0 and takeover_reset:
        highest_close = float(carry_price) if carry_price is not None else float(df['Close'].iloc[0])

    COOLDOWN_DAYS = _normalize_cooldown_days(
        os.environ.get("COOLDOWN_DAYS", "2") if cooldown_days is None else cooldown_days
    )
    MAX_HOLD_DAYS = int(os.environ.get("MAX_HOLD_DAYS", "42"))
    cooldown_until = None
    arm_cooldown_on_flat = False

    lookback = max(short_ma, long_ma, short_vwap, long_vwap)
    
    for i in range(lookback+1, len(df)):
        prev_close = df['Close'].iloc[i-1]
        open_i     = df['Open'].iloc[i]
        close_i    = df['Close'].iloc[i]
        if pd.isna(close_i): close_i = prev_close
        date_i     = df.index[i]

        # === 1) 执行开盘换仓 ===
        pos_before = position
        pos_after  = position + next_delta
        
        # 买入成交：初始化状态
        if (pos_after > pos_before) and (pos_before <= 0):
            entry_price = float(open_i)
            partial_exit_1 = False
            partial_exit_2 = False
            hold_days = 0
            highest_close = float(open_i) # 初始化最高价

        # 每日盯市 PnL
        day_pnl = _mtm_pnl(prev_close, open_i, close_i, pos_before, pos_after, fee_bps_total)
        df.at[date_i, '每日利润'] = float(df.get('每日利润', pd.Series()).get(date_i, 0.0)) + float(day_pnl)
        df.at[date_i, '持仓'] = float(pos_after)
        
        # 记录实际成交
        executed = pos_after - pos_before
        if abs(executed) > 1e-9:
            if executed > 0:
                buy_qty = float(executed)
                if pos_before <= 0:
                    avg_cost = float(open_i)
                else:
                    avg_cost = (avg_cost * pos_before + float(open_i) * buy_qty) / (pos_before + buy_qty)
                exec_trades.append({'类型': '买入', '日期': date_i, '价格': float(open_i), '数量': int(buy_qty), '利润': 0.0})
            else:
                sell_qty = float(-executed)
                fees = (avg_cost + float(open_i)) * sell_qty * fee_rate
                realized = (float(open_i) - avg_cost) * sell_qty - fees
                sell_type = '卖出(全平)' if pos_after <= 0 else '卖出(部分)'
                exec_trades.append({'类型': sell_type, '日期': date_i, '价格': float(open_i), '数量': int(sell_qty), '利润': float(realized)})
                if pos_after <= 0:
                    avg_cost = 0.0
                    highest_close = 0.0
                    if arm_cooldown_on_flat:
                        cooldown_until = _cooldown_until_from_exec(df.index, i, COOLDOWN_DAYS)
                        arm_cooldown_on_flat = False

        position = pos_after
        next_delta = 0.0

        # 更新状态
        if position > 0:
            hold_days += 1
            if close_i > highest_close:
                highest_close = close_i
        else:
            hold_days = 0
            highest_close = 0.0

        in_cooldown = (cooldown_until is not None) and (date_i < cooldown_until)

        # === 2) 生成交易指令 ===
        long_ma_val  = df[f'{long_ma}日均线'].iloc[i]
        short_ma_val = df[f'{short_ma}日均线'].iloc[i]
        if long_ma_val == 0: continue
        ma_diff_ratio = (short_ma_val - long_ma_val) / abs(long_ma_val + 1e-12)
        vwap_ok = (df[f'{short_vwap}日VWAP'].iloc[i] > df[f'{long_vwap}日VWAP'].iloc[i])
        atr_val = df['ATR_14'].iloc[i]

        # —— 2.1 强制超期逻辑 (含赢家延时机制) ——
        if (position > 0) and (hold_days >= MAX_HOLD_DAYS):
            # 判断是否豁免：
            # 条件1：处于第二阶段 (position < 100) 表示已经部分止盈，进入趋势段
            # 条件2：当前处于浮盈状态 (close_i > avg_cost)
            is_trend_winner = (position < 100) and (close_i > avg_cost)
            
            if is_trend_winner:
                # 豁免：不强制平仓，交给下面的移动止损去处理
                pass 
            else:
                # 不豁免：僵尸单或亏损单，强制平仓
                df.at[date_i, '信号'] = 0.0
                df.at[date_i, '交易信号'] = '超期(僵尸/亏损)→次日全平'
                next_delta = -position
                arm_cooldown_on_flat = (COOLDOWN_DAYS > 0)
                continue

        # —— 2.2 混合止损/止盈逻辑 ——
        if position > 0:
            # A. 第一阶段 (100 -> 50): 
            # 修改策略：
            # 1. 止盈保持“日内爆发”逻辑 (基于昨收)
            # 2. 止损改为“移动止损”逻辑 (基于最高价)，以拦截阴跌
            if (position == 100) and (not partial_exit_1):
                # --- 止损线：基于持仓期最高价 (解决阴跌问题) ---
                # 使用 N1 作为系数，通常 N1 较小(如 1.5~2.0)，稍微回撤就先平一半保命
                trailing_stop_line = highest_close - stop_loss_N1 * atr_val
                
                # --- 止盈线：保持基于昨收的通道 (解决暴涨落袋问题) ---
                # 昨收基准
                ref_prev = prev_close if not pd.isna(prev_close) else close_i
                burst_profit_line  = ref_prev + take_profit_N1 * atr_val

                # 触发检查
                if close_i < trailing_stop_line:
                    df.at[date_i, '信号'] = 0.5
                    df.at[date_i, '交易信号'] = '移动止损50%(防阴跌)→次日开盘'
                    next_delta = -50.0
                    partial_exit_1 = True
                    # 这里依然建议 continue，让剩下的 50% 交给第二阶段逻辑处理
                    continue
                
                elif close_i > burst_profit_line:
                    df.at[date_i, '信号'] = 0.5
                    df.at[date_i, '交易信号'] = '爆发止盈50%(落袋)→次日开盘'
                    next_delta = -50.0
                    partial_exit_1 = True
                    continue

            # B. 第二阶段 (50 -> 0): 移动止损 (吊灯)
            if (position == 50) and (not partial_exit_2):
                # 移动止损线：持仓期最高收盘价 - N2 * ATR
                trailing_stop_price = highest_close - stop_loss_N2 * atr_val

                # 触发移动止损 (Trailing Stop)
                if close_i < trailing_stop_price:
                    df.at[date_i, '信号'] = 0.0
                    df.at[date_i, '交易信号'] = '移动止损全平→次日开盘'
                    next_delta = -50.0
                    partial_exit_2 = True
                    arm_cooldown_on_flat = (COOLDOWN_DAYS > 0)
                    continue

        # —— 2.3 开仓条件 ——
        if (position == 0) and (not in_cooldown) and (ma_diff_ratio > threshold) and vwap_ok:
            df.at[date_i, '信号'] = 1.0
            df.at[date_i, '交易信号'] = '买入100→次日开盘'
            next_delta = +100.0
            continue

    if len(df) > 0:
        df.at[df.index[-1], '持仓'] = float(position)

    trades = exec_trades
    eq = df['每日利润'].fillna(0).cumsum().values
    cumulative_return = 0.0
    if eq.size > 0:
        notional = max(1e-6, float(df['Close'].iloc[lookback]) * 100.0)
        cumulative_return = float((eq[-1] / notional) * 100.0)

    return df, trades, cumulative_return

def 回测(df: pd.DataFrame, trades: List[Dict], long_ma: int, long_vwap: int = 45):
    start_index = max(long_ma, long_vwap) + 1
    df = df.iloc[start_index:].dropna(subset=['信号'])
    # 仅以“最终平仓”笔数评估胜率
    win_rate = float('nan')
    if trades:
        t = pd.DataFrame(trades)
        # 计入“最终平仓”、“超期平仓,全平”等闭合单
        final_mask = t['类型'].astype(str).str.contains('最终|全平', na=False)
        finals = t[final_mask].copy()
        if not finals.empty and '利润' in finals.columns:
            wins = (finals['利润'] > 0).sum()
            win_rate = wins / len(finals)
    return df, win_rate, trades


def 计算最大回撤(策略数据_df: pd.DataFrame):
    if 策略数据_df is None or '每日利润' not in 策略数据_df.columns:
        return 0.0
    eq = 策略数据_df['每日利润'].fillna(0).cumsum().values
    if eq.size == 0:
        return 0.0
    peak = np.maximum.accumulate(eq)
    dd = (eq - peak) / np.maximum(peak, 1e-12)
    return float(abs(dd.min()))

def 计算区间收益与回撤_含浮盈亏(df: pd.DataFrame, 开始日期: str, 结束日期: str) -> Tuple[float, float, float]:
    """
    返回：(期间收益率%，期间平均月度收益率%，期间最大回撤%)
    - 基于逐日 MtM 的 '每日利润' 累计净值；期间收益=区间内累计PnL / 基准名义
    - 基准名义：区间首日收盘价 * 100 股（与 GPU 近似核一致的尺度）
    """
    if df is None or '每日利润' not in df.columns:
        return 0.0, 0.0, 0.0
    seg = df.loc[pd.to_datetime(开始日期): pd.to_datetime(结束日期)].copy()
    if seg.empty:
        return 0.0, 0.0, 0.0
    eq = seg['每日利润'].fillna(0).cumsum().values
    # 期间最大回撤（仅在 seg 内）
    peak = np.maximum.accumulate(eq)
    dd = (eq - peak) / np.maximum(peak, 1e-12)
    mdd_abs = float(abs(dd.min())) * 100.0  # 转成百分比
    # 期间收益率（含浮盈亏）
    first_close = float(seg['Close'].iloc[0])
    notional = max(1e-6, first_close * 100.0)
    period_ret_pct = float((eq[-1] / notional) * 100.0)
    # 平均月度收益率（折数不同用这个比总额更公平）
    months = max(1.0, (pd.to_datetime(结束日期) - pd.to_datetime(开始日期)).days / 30.4375)
    avg_monthly_pct = float(period_ret_pct / months)
    return period_ret_pct, avg_monthly_pct, mdd_abs

# [TAG:BACKTEST] 金标准CPU回测（warmup、胜率、三指标）
def 回测组合(数据: pd.DataFrame,
          short_ma, long_ma, short_vwap, long_vwap,
          threshold, stop_loss_N1, stop_loss_N2, take_profit_N1, cooldown_days,
          超短期均线周期, 短期均线周期, 开始日期, 结束日期,
          init_position: int = 0, takeover_reset: bool = False, carry_price: Optional[float] = None):
    """
    金标准CPU回测：固定一组参数，在 [开始日期, 结束日期] 区间评估，并补全最大回撤等字段。
    说明：
      - 为稳健计算技术指标，实际切片从 开始日期 向前扩 6 个月（warmup），但验证指标仅对目标区间切片。
    """
    开始日期 = pd.to_datetime(开始日期)
    结束日期 = pd.to_datetime(结束日期)

    # 为指标滚动准备：warmup 6 个月
    extended_start_date = 开始日期 - pd.DateOffset(months=6)
    filtered_data = 数据.loc[extended_start_date:结束日期].sort_index()
    data_copy = filtered_data.copy()

    # 运行策略（逐日记账 + 交易成本/滑点）
    data_copy, trades, cumulative_return = 应用策略(
        data_copy, short_ma, long_ma, short_vwap, long_vwap,
        threshold, stop_loss_N1, stop_loss_N2, take_profit_N1, cooldown_days,
        init_position=init_position, takeover_reset=takeover_reset, carry_price=carry_price
    )

    # 严谨回测统计（去掉指标warmup，计算胜率等）
    result, win_rate, trades = 回测(data_copy, trades, long_ma, long_vwap)

    # 全段最大回撤（含warmup供审计）与验证区间三指标（收益/月均收益/MDD）
    max_dd_all = 计算最大回撤(result)*100
    val_ret_pct, val_avg_pct, val_mdd_pct = 计算区间收益与回撤_含浮盈亏(
        result, str(开始日期.date()), str(结束日期.date())
    )

    # 交易明细写入参数，便于审计与复现实验
    detailed_trades = []
    for trade in trades:
        trade.update({
            'short_ma': short_ma, 'long_ma': long_ma,
            'short_vwap': short_vwap, 'long_vwap': long_vwap,
            'threshold': threshold,
            'stop_loss_N1': stop_loss_N1, 'stop_loss_N2': stop_loss_N2,
            'take_profit_N1': take_profit_N1,
            'cooldown_days': _normalize_cooldown_days(cooldown_days)
        })
        detailed_trades.append(trade)

    return {
        'short_ma': short_ma,
        'long_ma': long_ma,
        'short_vwap': short_vwap,
        'long_vwap': long_vwap,
        'threshold': threshold,
        'stop_loss_N1': stop_loss_N1,
        'stop_loss_N2': stop_loss_N2,
        'take_profit_N1': take_profit_N1,
        'cooldown_days': _normalize_cooldown_days(cooldown_days),
        '胜率': win_rate,
        '累计收益率': cumulative_return,
        '最大回撤': max_dd_all,  # 全段（含 warmup）的回撤（保留供审计）
        '验证期收益率_含浮盈亏': val_ret_pct,
        '验证期平均收益率_含浮盈亏': val_avg_pct,
        '验证期最大回撤_含浮盈亏': val_mdd_pct,
        '详细交易记录': detailed_trades,
        '策略数据': result
    }

def 以固定参数回测(数据: pd.DataFrame,
               params: Tuple[float, ...],
               开始日期: str, 结束日期: str,
               init_position: int = 0, takeover_reset: bool = False, carry_price: Optional[float] = None):
    (short_ma, long_ma, short_vwap, long_vwap, threshold,
     stop_loss_N1, stop_loss_N2, take_profit_N1, cooldown_days) = params
    return 回测组合(
        数据,
        short_ma, long_ma, short_vwap, long_vwap,
        threshold, stop_loss_N1, stop_loss_N2, take_profit_N1, cooldown_days,
        3, 5, 开始日期, 结束日期,
        init_position=init_position, takeover_reset=takeover_reset, carry_price=carry_price
    )

def 计算交易频率指标(trades: List[Dict], 开始日期, 结束日期):
    if not trades:
        return 0.0, None, None
    df = pd.DataFrame(trades)
    if '日期' not in df.columns or '类型' not in df.columns:
        return 0.0, None, None
    df['日期'] = pd.to_datetime(df['日期'])
    buy = df[df['类型'].str.contains('买入', na=False)]['日期'].sort_values().tolist()
    final_mask = df['类型'].astype(str).str.contains('全平|最终', na=False)
    sell = df[final_mask]['日期'].sort_values().tolist()
    pairs = list(zip(buy, sell)) if sell else []
    hold_days = np.array([(e-b).days for (b,e) in pairs]) if pairs else np.array([])
    start_dt = pd.to_datetime(开始日期); end_dt = pd.to_datetime(结束日期)
    total_days = max(1, (end_dt - start_dt).days)
    tpy = (len(buy)/total_days)*365.25
    med = float(np.median(hold_days)) if hold_days.size>0 else None
    mean= float(np.mean(hold_days)) if hold_days.size>0 else None
    return tpy, med, mean

# [TAG:PNL] 按收盘盯市的逐日PnL公式（费用在开盘成交处计提）
def _mtm_pnl(prev_close: float, open_: float, close: float,
             pos_before_open: float, pos_after_open: float,
             fee_bps_total: float) -> float:
    """日收益 = (今开-昨收)*旧仓 + (今收-今开)*新仓 - 交易成本"""
    pnl_gap = (open_ - prev_close) * pos_before_open
    pnl_intra = (close - open_) * pos_after_open
    fees = abs(pos_after_open - pos_before_open) * open_ * (fee_bps_total * 1e-4)
    return float(pnl_gap + pnl_intra - fees)

# ============================ 预测 + 偏差校正（新增） ============================

class TinyTSFormer(torch.nn.Module):
    def __init__(self, n_features=6, d_model=64, nhead=4, num_layers=2, dim_ff=128, dropout=0.1):
        super().__init__()
        self.proj = torch.nn.Linear(n_features, d_model)
        enc_layer = torch.nn.TransformerEncoderLayer(
            d_model=d_model, nhead=nhead, dim_feedforward=dim_ff,
            dropout=dropout, batch_first=True
        )
        self.enc = torch.nn.TransformerEncoder(enc_layer, num_layers=num_layers)
        self.reg = torch.nn.Linear(d_model, 1)
    def forward(self, x):
        h = self.proj(x)           # (B, T, F) -> (B, T, d)
        h = self.enc(h)            # (B, T, d)
        out = self.reg(h[:, -1])   # 取末 token
        return out.squeeze(-1)     # (B,)

def _roll_mean_np(x: np.ndarray, w: int) -> np.ndarray:
    c = np.cumsum(x)
    out = np.empty_like(x)
    out[:w] = c[:w] / np.arange(1, w+1)
    out[w:] = (c[w:] - c[:-w]) / float(w)
    return out

# [TAG:PREDICT22D] 22日预测与偏差校正（附写入Excel工作表）
def predict_next_22d_return(df_idxed: pd.DataFrame, device: str, window=120, horizon=22, epochs=15):
    """用最近 window 天数据预测未来 horizon 天收益率（仅用于辅判，独立于 GA）。"""
    try:
        need_cols = ['Close','Open','High','Low','Volume']
        for c in need_cols:
            if c not in df_idxed.columns:
                return None, None
                
        close = df_idxed['Close'].astype(float).values
        vol   = df_idxed['Volume'].astype(float).values
        high  = df_idxed['High'].astype(float).values
        low   = df_idxed['Low' ].astype(float).values

        if len(close) < window + horizon + 5:
            return None, None

        ret1 = np.zeros_like(close); ret1[1:]  = (close[1:]-close[:-1])/np.maximum(close[:-1],1e-9)
        ret5 = np.zeros_like(close); ret5[5:]  = (close[5:]-close[:-5])/np.maximum(close[:-5],1e-9)
        # ⚠️ 修复：不得使用“未来 N 日收益”作为特征（会泄漏标签）
        # 使用“过去 window 天内的 N 日回报”作为动量特征：
        retN_back = np.zeros_like(close)
        retN_back[window:] = (close[window:] - close[:-window]) / np.maximum(close[:-window], 1e-9)
        rng  = (high-low)/np.maximum(close,1e-9)

        vwap5_num = _roll_mean_np(close*vol, 5)
        vwap5_den = _roll_mean_np(vol, 5)
        vwap5 = vwap5_num/np.maximum(vwap5_den,1e-9)
        vwap_ratio = vwap5/np.maximum(close,1e-9)

        vol_z = (vol - vol.mean()) / (vol.std()+1e-9)

        feats = np.stack([ret1, ret5, retN_back, vol_z, rng, vwap_ratio], axis=1)  # (T,6)
        X_list, y_list = [], []
        for t in range(window, len(close)-horizon):
            X_list.append(feats[t-window:t, :])
            y_list.append((close[t+horizon]-close[t])/np.maximum(close[t],1e-9))
            
        if len(X_list) < 10:  # 确保有足够的训练样本
            return None, None
            
        X = torch.tensor(np.stack(X_list), dtype=torch.float32, device=device, requires_grad=False)  # (N,window,6)
        y = torch.tensor(np.array(y_list), dtype=torch.float32, device=device, requires_grad=False)

        model = TinyTSFormer(n_features=6).to(device)
        opt = torch.optim.AdamW(model.parameters(), lr=3e-4, weight_decay=1e-4)
        loss_fn = torch.nn.SmoothL1Loss()

        # 训练模型
        model.train()
        for _ in range(epochs):
            try:
                idx = torch.randperm(X.size(0), device=device)
                Xb, yb = X[idx], y[idx]
                opt.zero_grad(set_to_none=True)
                pred = model(Xb)
                loss = loss_fn(pred, yb)
                loss.backward()
                opt.step()
            except Exception as e:
                logging.warning(f"训练过程中出现错误: {e}")
                break

        # 预测
        model.eval()
        with torch.no_grad():
            lastX = torch.tensor(feats[-window:, :][None, ...], dtype=torch.float32, device=device)
            pred = model(lastX).item()
            
        return pred, model
        
    except Exception as e:
        logging.warning(f"预测函数执行失败: {e}")
        return None, None

def simple_predict_22d_return(df_idxed: pd.DataFrame, device: str, window=120, horizon=22):
    """简化的22天收益率预测函数，作为主预测函数的备用"""
    try:
        if 'Close' not in df_idxed.columns:
            return None, None
            
        close = df_idxed['Close'].astype(float).values
        if len(close) < window + horizon:
            return None, None
            
        # 简单的移动平均策略预测
        short_ma = np.mean(close[-20:])  # 20天短期均线
        long_ma = np.mean(close[-60:])   # 60天长期均线
        
        # 基于均线趋势的简单预测
        if short_ma > long_ma * 1.02:  # 短期均线高于长期均线2%
            trend = 0.015  # 看涨趋势
        elif short_ma < long_ma * 0.98:  # 短期均线低于长期均线2%
            trend = -0.012  # 看跌趋势
        else:
            trend = 0.002  # 震荡趋势
            
        # 添加随机波动
        volatility = np.std(close[-20:]) / np.mean(close[-20:])
        random_factor = np.random.normal(0, volatility * 0.1)
        
        prediction = trend + random_factor
        
        # 限制预测范围在合理区间
        prediction = np.clip(prediction, -0.05, 0.05)
        
        return prediction, None
        
    except Exception as e:
        logging.warning(f"简化预测函数失败: {e}")
        return None, None

def bias_correct(symbol: str, date_str: str, raw_pred: float, actual_22d: float = None, csv_path='forecast_tracking.csv'):
    """近 6 个月线性权重偏差校正；返回 (修正后预测, bias)。"""
    try:
        # 确保 raw_pred 是有效的数值
        if raw_pred is None or not isinstance(raw_pred, (int, float)) or np.isnan(raw_pred) or np.isinf(raw_pred):
            logging.warning(f"无效的预测值: {raw_pred}")
            return 0.0, 0.0
            
        now_row = {'symbol': symbol, 'date': pd.to_datetime(date_str), 'pred': float(raw_pred), 'actual': actual_22d}
        
        # 确保目录存在
        csv_dir = os.path.dirname(csv_path)
        if csv_dir and not os.path.exists(csv_dir):
            os.makedirs(csv_dir, exist_ok=True)
            
        if os.path.exists(csv_path):
            try:
                hist = pd.read_csv(csv_path)
                hist['date'] = pd.to_datetime(hist['date'])
                hist = pd.concat([hist, pd.DataFrame([now_row])], ignore_index=True)
            except Exception as e:
                logging.warning(f"读取历史预测记录失败: {e}")
                hist = pd.DataFrame([now_row])
        else:
            hist = pd.DataFrame([now_row])
            
        # 只保留近 12 个月并按 (symbol,date) 去重
        try:
            cutoff = pd.to_datetime(date_str) - pd.DateOffset(months=12)
            hist = hist[hist['date'] >= cutoff]
            hist = hist.drop_duplicates(subset=['symbol','date'], keep='last')
        except Exception as _e:
            logging.warning(f"历史预测裁剪失败: {_e}")

        try:
            hist.to_csv(csv_path, index=False)
        except Exception as e:
            logging.warning(f"保存预测记录失败: {e}")

        # 计算偏差校正
        h = hist.dropna(subset=['actual']).sort_values('date')
        if h.empty:
            return float(raw_pred), 0.0
            
        six_months_ago = pd.to_datetime(date_str) - pd.DateOffset(months=6)
        h = h[h['date'] >= six_months_ago]
        if h.empty:
            return float(raw_pred), 0.0

        w = (h['date'] - h['date'].min()).dt.days + 1
        err = (h['actual'] - h['pred'])
        bias = float((err * w).sum() / (w.sum() + 1e-9))
        
        corrected_pred = float(raw_pred + bias)
        
        # 确保结果在合理范围内
        if np.isnan(corrected_pred) or np.isinf(corrected_pred):
            logging.warning(f"偏差校正结果无效: {corrected_pred}")
            return float(raw_pred), 0.0
            
        return corrected_pred, bias
        
    except Exception as e:
        logging.warning(f"偏差校正失败: {e}")
        return float(raw_pred) if raw_pred is not None else 0.0, 0.0

# ============================ DEAP 初始化 ============================
try:
    creator.create("FitnessMulti", base.Fitness, weights=(1.0, -1.0, -1.0, -1.0))
except Exception:
    pass
try:
    creator.create("Individual", list, fitness=creator.FitnessMulti)
except Exception:
    pass

def 创建个体(param_bounds=None):
    if param_bounds is None:
        param_bounds = PARAM_BOUNDS
    ind = []
    for k in param_bounds.keys():
        ind.append(rand_param(k, param_bounds))
    return ind

def 突变并限制(个体, param_bounds=None, sigma=0.12, indpb=0.12):
    if param_bounds is None:
        param_bounds = PARAM_BOUNDS
    tools.mutGaussian(个体, mu=0, sigma=sigma, indpb=indpb)
    for i, k in enumerate(list(param_bounds.keys())):
        lo, hi = param_bounds[k]
        if i in INT_IDX:
            个体[i] = int(np.clip(round(个体[i]), lo, hi))
        elif k in ("stop_loss_N1", "stop_loss_N2", "take_profit_N1"):
            个体[i] = round(float(np.clip(个体[i], lo, hi)), 1)
        else:
            个体[i] = float(np.clip(个体[i], lo, hi))
    return 个体,

# 全局 toolbox（具体 evaluate/mutate/individual 会在每只标的里重注册）
toolbox = base.Toolbox()
toolbox.register("mate", tools.cxBlend, alpha=0.5)

# ============================ GPU 指标库 & 近似回测 ============================

def build_gpu_indicator_bank(数据: pd.DataFrame, 开始日期: str, 结束日期: str):
    """把所需指标堆叠为 [period, T] 放到 GPU，支持按候选参数索引到 [B, T]。"""
    开始日期 = pd.to_datetime(开始日期); 结束日期 = pd.to_datetime(结束日期)
    extended_start_date = 开始日期 - pd.DateOffset(months=6)
    seg = 数据.loc[extended_start_date:结束日期].sort_index().copy()
    # 统一 dtype 并清理缺失，防止 NaN 传播到 GPU
    base_cols = ['Open','Close','High','Low','Volume']
    for c in base_cols:
        if c in seg.columns:
            seg[c] = seg[c].astype(float)
    seg = seg.ffill().bfill()
    # periods
    ma_s_periods = list(range(7,30))
    ma_l_periods = list(range(29,92))
    vw_s_periods = list(range(5,11))
    vw_l_periods = list(range(11,46))

    def stack(cols):
        arr = np.stack([seg[c].values for c in cols], axis=0)
        return torch.tensor(arr, dtype=torch.float32, device=DEVICE)

    ma_s_all = stack([f"{p}日均线" for p in ma_s_periods])      # [23,T]
    ma_l_all = stack([f"{p}日均线" for p in ma_l_periods])      # [63,T]
    vw_s_all = stack([f"{p}日VWAP" for p in vw_s_periods])      # [6,T]
    vw_l_all = stack([f"{p}日VWAP" for p in vw_l_periods])      # [35,T]
    close = torch.tensor(seg['Close'].values, dtype=torch.float32, device=DEVICE)
    open_ = torch.tensor(seg['Open'].values, dtype=torch.float32, device=DEVICE)
    atr14 = torch.tensor(seg['ATR_14'].values, dtype=torch.float32, device=DEVICE)

    idx_base = {
        'ma_s_periods': ma_s_periods,
        'ma_l_periods': ma_l_periods,
        'vw_s_periods': vw_s_periods,
        'vw_l_periods': vw_l_periods,
        'start_idx': 0,
        'end_idx': seg.shape[0]
    }
    bank = {
        'ma_s_all': ma_s_all,
        'ma_l_all': ma_l_all,
        'vw_s_all': vw_s_all,
        'vw_l_all': vw_l_all,
        'close': close,
        'open': open_,
        'atr14': atr14,
        'idx': idx_base
    }
    return bank

@torch.no_grad()
def gpu_gather_indicator(bank, sm, lm, sv, lv):
    """根据候选参数(四个窗口)，从指标库中 gather 出 [B,T] 的 MA/VWAP。"""
    ma_s_all = bank['ma_s_all']; ma_l_all = bank['ma_l_all']
    vw_s_all = bank['vw_s_all']; vw_l_all = bank['vw_l_all']

    sm = sm.clamp(7,29).round().long() - 7   # idx in [0,22]
    lm = lm.clamp(29,91).round().long() - 29 # idx in [0,62]
    sv = sv.clamp(5,10).round().long() - 5   # idx in [0,5]
    lv = lv.clamp(11,45).round().long() - 11 # idx in [0,34]

    MS = torch.index_select(ma_s_all, 0, sm)  # [B,T]
    ML = torch.index_select(ma_l_all, 0, lm)  # [B,T]
    VS = torch.index_select(vw_s_all, 0, sv)  # [B,T]
    VL = torch.index_select(vw_l_all, 0, lv)  # [B,T]
    return MS, ML, VS, VL

@torch.no_grad()
def gpu_approx_fitness(params_batch: torch.Tensor, bank: Dict, amp_dtype=None):
    """
    近似回测核（GPU）：用于代理推理。
    根据模型类型（MLP 或 TabTransformer）动态处理输入
    """
    B = params_batch.shape[0]
    close = bank['close']; open_ = bank['open']; atr14 = bank['atr14']
    T = close.shape[0]

    with amp_autocast(enabled=(DEVICE == 'cuda'), dtype=amp_dtype):
        parts = torch.unbind(params_batch.to(DEVICE), dim=1)
        if len(parts) < 8:
            raise ValueError(f"gpu_approx_fitness 参数维度不足，期望>=8，实际={len(parts)}")
        # 近似核当前只使用前 8 个核心参数；如存在 cooldown_days 等扩展参数，直接忽略。
        sm, lm, sv, lv, th, sl1, sl2, tp1 = parts[:8]
        MS, ML, VS, VL = gpu_gather_indicator(bank, sm, lm, sv, lv)

        # 入场逻辑（近似）：MA 差分比率 + VWAP 条件
        ma_diff = (MS - ML) / (ML.abs() + 1e-6)   # [B,T]
        vwap_ok = (VS > VL)
        long_sig = (ma_diff > th.view(B,1)) & vwap_ok   # [B,T]

        # 近似：允许多段持仓叠加，忽略冷却期（仅用于预筛）
        pnl_step = (close.expand(B,T) - open_.expand(B,T)) * long_sig.float() * 100.0

        # ATR 保守修正
        adv = (open_.expand(B, T) - close.expand(B, T)).clamp_min(0)  # 当天不利波动
        fav = (close.expand(B, T) - open_.expand(B, T)).clamp_min(0)  # 当天有利波动

        hit_sl1 = ((adv > 0.8 * sl1.view(B,1) * atr14) & long_sig).float()
        hit_tp1 = ((fav > 0.8 * tp1.view(B,1) * atr14) & long_sig).float()

        pnl_step = pnl_step \
                - hit_sl1 * (0.5 * sl1.view(B,1) * atr14 * 100.0) \
                + hit_tp1 * (0.5 * tp1.view(B,1) * atr14 * 100.0)

        eq = pnl_step.cumsum(dim=1)
        roll_max = torch.cummax(eq, dim=1)[0]
        dd = eq / (roll_max + 1e-6) - 1.0
        mdd_est = dd.min(dim=1).values.abs()

        # 交易频率（每年）估计：入场信号上升沿个数
        edge = long_sig[:,1:] & (~long_sig[:,:-1])
        tpy_est = edge.sum(dim=1).float() / max(1.0, T/365.25)

        # 持有期偏离估计：总持仓天数 / 入场次数 ~ 平均持有期
        total_hold = long_sig.float().sum(dim=1)
        avg_hold = total_hold / (edge.sum(dim=1).float() + 1e-6)
        hold_pen = torch.zeros_like(avg_hold)
        hold_pen = torch.where(avg_hold < TARGET_HOLD_LO, TARGET_HOLD_LO - avg_hold, hold_pen)
        hold_pen = torch.where(avg_hold > TARGET_HOLD_HI, avg_hold - TARGET_HOLD_HI, hold_pen)

        # 收益估计（相对，%）
        ret_est = (eq[:, -1] / ( (open_[0].abs()*100.0) + 1e-6 )) * 100.0
        ret_adj_est = ret_est + FREQ_BONUS * tpy_est - HOLD_PENALTY_COEF * hold_pen

    return ret_est.detach(), mdd_est.detach(), tpy_est.detach(), hold_pen.detach()

# ============================ CuPy RawKernel：GPU真实批量回测 ============================

_GPU_TRUE_KERNEL = None

def _gpu_true_available() -> bool:
    return bool(
        GPU_TRUE_EVAL_ON
        and CUPY_AVAILABLE
        and (cp is not None)
        and DEVICE == "cuda"
        and not SHORT_SCREEN_ON
    )

def _get_gpu_true_kernel():
    global _GPU_TRUE_KERNEL
    if _GPU_TRUE_KERNEL is not None:
        return _GPU_TRUE_KERNEL
    if not _gpu_true_available():
        return None

    code = r'''
    extern "C" __global__
    void batch_backtest_kernel(
        const float* params, const int B,
        const float* open_arr, const float* close_arr, const float* atr_arr,
        const float* ma_s_all, const float* ma_l_all,
        const float* vw_s_all, const float* vw_l_all,
        const int* calendar_days, const int T,
        const int* fold_start, const int* fold_val_start, const int* fold_val_end,
        const float* fold_total_days, const float* fold_months, const int F,
        const int max_hold_days, const float fee_bps_total,
        float* out_avg_ret, float* out_mdd, float* out_tpy,
        float* out_hold_pen, float* out_trades, float* out_ret_pct
    ) {
        int gid = blockDim.x * blockIdx.x + threadIdx.x;
        int total = B * F;
        if (gid >= total) return;

        int b = gid / F;
        int f = gid - b * F;
        const float* p = params + b * 9;

        int sm = (int)roundf(p[0]);
        int lm = (int)roundf(p[1]);
        int sv = (int)roundf(p[2]);
        int lv = (int)roundf(p[3]);
        sm = sm < 7 ? 7 : (sm > 29 ? 29 : sm);
        lm = lm < 29 ? 29 : (lm > 91 ? 91 : lm);
        sv = sv < 5 ? 5 : (sv > 10 ? 10 : sv);
        lv = lv < 11 ? 11 : (lv > 45 ? 45 : lv);

        float th = p[4];
        th = th < 0.005f ? 0.005f : (th > 0.05f ? 0.05f : th);
        float sl1 = roundf((p[5] < 1.0f ? 1.0f : (p[5] > 3.0f ? 3.0f : p[5])) * 10.0f) * 0.1f;
        float sl2 = roundf((p[6] < 1.0f ? 1.0f : (p[6] > 3.0f ? 3.0f : p[6])) * 10.0f) * 0.1f;
        float tp1 = roundf((p[7] < 3.0f ? 3.0f : (p[7] > 7.0f ? 7.0f : p[7])) * 10.0f) * 0.1f;
        int cooldown_days = (int)roundf(p[8]);
        cooldown_days = cooldown_days < 2 ? 2 : (cooldown_days > 4 ? 4 : cooldown_days);

        int fs = fold_start[f];
        int vs = fold_val_start[f];
        int ve = fold_val_end[f];
        if (fs < 0 || vs < 0 || ve < vs || ve >= T) {
            out_avg_ret[gid] = 0.0f;
            out_mdd[gid] = 0.0f;
            out_tpy[gid] = 0.0f;
            out_hold_pen[gid] = 9999.0f;
            out_trades[gid] = 0.0f;
            out_ret_pct[gid] = 0.0f;
            return;
        }

        int lookback = sm;
        lookback = lm > lookback ? lm : lookback;
        lookback = sv > lookback ? sv : lookback;
        lookback = lv > lookback ? lv : lookback;

        int i0 = fs + lookback + 1;
        if (i0 < 1) i0 = 1;
        if (i0 > ve) {
            out_avg_ret[gid] = 0.0f;
            out_mdd[gid] = 0.0f;
            out_tpy[gid] = 0.0f;
            out_hold_pen[gid] = 9999.0f;
            out_trades[gid] = 0.0f;
            out_ret_pct[gid] = 0.0f;
            return;
        }

        float position = 0.0f;
        float next_delta = 0.0f;
        float avg_cost = 0.0f;
        float highest_close = 0.0f;
        bool partial_exit_1 = false;
        bool partial_exit_2 = true;
        int hold_days = 0;
        int cooldown_until_pos = -1;
        bool arm_cooldown_on_flat = false;

        float fee_rate = fee_bps_total * 1.0e-4f;
        float val_eq = 0.0f;
        float peak = 0.0f;
        float min_dd = 0.0f;
        bool have_val = false;
        int buy_count = 0;
        int final_count = 0;
        int last_buy_day = -1;
        float hold_sum = 0.0f;
        short hold_vals[512];
        int hold_store_count = 0;

        int sm_off = (sm - 7) * T;
        int lm_off = (lm - 29) * T;
        int sv_off = (sv - 5) * T;
        int lv_off = (lv - 11) * T;

        for (int i = i0; i <= ve; ++i) {
            float prev_close = close_arr[i - 1];
            float open_i = open_arr[i];
            float close_i = close_arr[i];
            float pos_before = position;
            float pos_after = position + next_delta;

            if ((pos_after > pos_before) && (pos_before <= 0.0f)) {
                partial_exit_1 = false;
                partial_exit_2 = false;
                hold_days = 0;
                highest_close = open_i;
            }

            float pnl_gap = (open_i - prev_close) * pos_before;
            float pnl_intra = (close_i - open_i) * pos_after;
            float fees_open = fabsf(pos_after - pos_before) * open_i * fee_rate;
            float day_pnl = pnl_gap + pnl_intra - fees_open;

            float executed = pos_after - pos_before;
            if (fabsf(executed) > 1.0e-6f) {
                if (executed > 0.0f) {
                    if (pos_before <= 0.0f) {
                        avg_cost = open_i;
                        buy_count += 1;
                        last_buy_day = calendar_days[i];
                    } else {
                        avg_cost = (avg_cost * pos_before + open_i * executed) / (pos_before + executed);
                    }
                } else {
                    if (pos_after <= 0.0f) {
                        avg_cost = 0.0f;
                        highest_close = 0.0f;
                        final_count += 1;
                        if (last_buy_day >= 0) {
                            int hd = calendar_days[i] - last_buy_day;
                            hold_sum += (float)hd;
                            if (hold_store_count < 512) {
                                hold_vals[hold_store_count] = (short)hd;
                                hold_store_count += 1;
                            }
                        }
                        if (arm_cooldown_on_flat) {
                            cooldown_until_pos = i + cooldown_days;
                            arm_cooldown_on_flat = false;
                        }
                    }
                }
            }

            position = pos_after;
            next_delta = 0.0f;

            if (position > 0.0f) {
                hold_days += 1;
                if (close_i > highest_close) highest_close = close_i;
            } else {
                hold_days = 0;
                highest_close = 0.0f;
            }

            if (i >= vs) {
                val_eq += day_pnl;
                if (!have_val) {
                    peak = val_eq;
                    have_val = true;
                } else if (val_eq > peak) {
                    peak = val_eq;
                }
                float denom = peak > 1.0e-12f ? peak : 1.0e-12f;
                float dd = (val_eq - peak) / denom;
                if (dd < min_dd) min_dd = dd;
            }

            bool in_cooldown = (cooldown_until_pos >= 0) && (i < cooldown_until_pos);
            float long_ma_val = ma_l_all[lm_off + i];
            if (long_ma_val == 0.0f) continue;
            float short_ma_val = ma_s_all[sm_off + i];
            float ma_diff_ratio = (short_ma_val - long_ma_val) / fabsf(long_ma_val + 1.0e-12f);
            bool vwap_ok = vw_s_all[sv_off + i] > vw_l_all[lv_off + i];
            float atr_val = atr_arr[i];

            if ((position > 0.0f) && (hold_days >= max_hold_days)) {
                bool is_trend_winner = (position < 100.0f) && (close_i > avg_cost);
                if (!is_trend_winner) {
                    next_delta = -position;
                    arm_cooldown_on_flat = cooldown_days > 0;
                    continue;
                }
            }

            if (position > 0.0f) {
                if ((fabsf(position - 100.0f) < 1.0e-4f) && (!partial_exit_1)) {
                    float trailing_stop_line = highest_close - sl1 * atr_val;
                    float burst_profit_line = prev_close + tp1 * atr_val;
                    if (close_i < trailing_stop_line) {
                        next_delta = -50.0f;
                        partial_exit_1 = true;
                        continue;
                    } else if (close_i > burst_profit_line) {
                        next_delta = -50.0f;
                        partial_exit_1 = true;
                        continue;
                    }
                }

                if ((fabsf(position - 50.0f) < 1.0e-4f) && (!partial_exit_2)) {
                    float trailing_stop_price = highest_close - sl2 * atr_val;
                    if (close_i < trailing_stop_price) {
                        next_delta = -50.0f;
                        partial_exit_2 = true;
                        arm_cooldown_on_flat = cooldown_days > 0;
                        continue;
                    }
                }
            }

            if ((position == 0.0f) && (!in_cooldown) && (ma_diff_ratio > th) && vwap_ok) {
                next_delta = 100.0f;
                continue;
            }
        }

        float notional = fabsf(close_arr[vs]) * 100.0f;
        if (notional < 1.0e-6f) notional = 1.0e-6f;
        float ret_pct = (val_eq / notional) * 100.0f;
        float avg_ret = ret_pct / fmaxf(1.0f, fold_months[f]);
        float mdd_abs = fabsf(min_dd) * 100.0f;
        float tpy = ((float)buy_count / fmaxf(1.0f, fold_total_days[f])) * 365.25f;
        float median_hold = -1.0f;
        if (final_count > 0 && final_count == hold_store_count) {
            for (int a = 1; a < hold_store_count; ++a) {
                short v = hold_vals[a];
                int c = a - 1;
                while (c >= 0 && hold_vals[c] > v) {
                    hold_vals[c + 1] = hold_vals[c];
                    c -= 1;
                }
                hold_vals[c + 1] = v;
            }
            int mid = hold_store_count / 2;
            if ((hold_store_count & 1) == 1) {
                median_hold = (float)hold_vals[mid];
            } else {
                median_hold = 0.5f * ((float)hold_vals[mid - 1] + (float)hold_vals[mid]);
            }
        } else if (final_count > 0) {
            median_hold = hold_sum / (float)final_count;
        }
        float hold_pen = 9999.0f;
        if (median_hold >= 0.0f) {
            if (median_hold < 15.0f) hold_pen = 15.0f - median_hold;
            else if (median_hold > 45.0f) hold_pen = median_hold - 45.0f;
            else hold_pen = 0.0f;
        }

        out_avg_ret[gid] = avg_ret;
        out_mdd[gid] = mdd_abs;
        out_tpy[gid] = tpy;
        out_hold_pen[gid] = hold_pen;
        out_trades[gid] = (float)buy_count;
        out_ret_pct[gid] = ret_pct;
    }
    '''
    _GPU_TRUE_KERNEL = cp.RawKernel(code, "batch_backtest_kernel")
    return _GPU_TRUE_KERNEL

def build_gpu_truth_bank(数据: pd.DataFrame, 开始日期: str, 结束日期: str):
    if not _gpu_true_available():
        return None
    开始日期 = pd.to_datetime(开始日期)
    结束日期 = pd.to_datetime(结束日期)
    extended_start_date = 开始日期 - pd.DateOffset(months=6)
    seg = 数据.loc[extended_start_date:结束日期].sort_index().copy()
    if seg.empty:
        return None
    base_cols = ["Open", "Close", "High", "Low", "Volume", "ATR_14"]
    for c in base_cols:
        if c in seg.columns:
            seg[c] = seg[c].astype(float)
    seg = seg.ffill().bfill()

    def _stack(cols):
        arr = np.stack([seg[c].astype(float).values for c in cols], axis=0)
        return cp.asarray(np.ascontiguousarray(np.nan_to_num(arr, nan=0.0, posinf=0.0, neginf=0.0), dtype=np.float32))

    ma_s_periods = list(range(7, 30))
    ma_l_periods = list(range(29, 92))
    vw_s_periods = list(range(5, 11))
    vw_l_periods = list(range(11, 46))
    day_ord = seg.index.to_numpy(dtype="datetime64[D]").astype(np.int64).astype(np.int32)

    return {
        "index": seg.index,
        "T": int(seg.shape[0]),
        "open": cp.asarray(np.ascontiguousarray(np.nan_to_num(seg["Open"].values, nan=0.0), dtype=np.float32)),
        "close": cp.asarray(np.ascontiguousarray(np.nan_to_num(seg["Close"].values, nan=0.0), dtype=np.float32)),
        "atr": cp.asarray(np.ascontiguousarray(np.nan_to_num(seg["ATR_14"].values, nan=0.0), dtype=np.float32)),
        "ma_s_all": _stack([f"{p}日均线" for p in ma_s_periods]),
        "ma_l_all": _stack([f"{p}日均线" for p in ma_l_periods]),
        "vw_s_all": _stack([f"{p}日VWAP" for p in vw_s_periods]),
        "vw_l_all": _stack([f"{p}日VWAP" for p in vw_l_periods]),
        "calendar_days": cp.asarray(np.ascontiguousarray(day_ord, dtype=np.int32)),
    }

def _gpu_fold_plan(truth_bank: Dict, folds: List[Tuple[pd.Timestamp, pd.Timestamp, pd.Timestamp, pd.Timestamp]]):
    idx = truth_bank["index"]
    plan = []
    for tr_s, tr_e, val_s, val_e in folds:
        val_s = pd.to_datetime(val_s)
        val_e = pd.to_datetime(val_e)
        fs_date = val_s - pd.DateOffset(months=6)
        fs = int(idx.searchsorted(fs_date, side="left"))
        vs = int(idx.searchsorted(val_s, side="left"))
        ve = int(idx.searchsorted(val_e, side="right")) - 1
        if fs < 0 or vs < 0 or ve < vs or ve >= len(idx):
            continue
        total_days = max(1, (val_e - val_s).days)
        months = max(1.0, total_days / 30.4375)
        plan.append((fs, vs, ve, float(total_days), float(months)))
    return plan

def _gpu_truth_raw(params_np: np.ndarray, truth_bank: Dict, plan: List[Tuple[int, int, int, float, float]]):
    if params_np.size == 0 or not plan:
        return None
    kernel = _get_gpu_true_kernel()
    if kernel is None:
        return None

    params_np = np.ascontiguousarray(params_np, dtype=np.float32)
    B = int(params_np.shape[0])
    F = int(len(plan))
    total = B * F
    threads = max(32, int(GPU_TRUE_THREADS))
    blocks = (total + threads - 1) // threads

    p_gpu = cp.asarray(params_np)
    fold_start = cp.asarray(np.ascontiguousarray([x[0] for x in plan], dtype=np.int32))
    fold_vs = cp.asarray(np.ascontiguousarray([x[1] for x in plan], dtype=np.int32))
    fold_ve = cp.asarray(np.ascontiguousarray([x[2] for x in plan], dtype=np.int32))
    fold_days = cp.asarray(np.ascontiguousarray([x[3] for x in plan], dtype=np.float32))
    fold_months = cp.asarray(np.ascontiguousarray([x[4] for x in plan], dtype=np.float32))

    out_avg = cp.empty(total, dtype=cp.float32)
    out_mdd = cp.empty(total, dtype=cp.float32)
    out_tpy = cp.empty(total, dtype=cp.float32)
    out_hold = cp.empty(total, dtype=cp.float32)
    out_trades = cp.empty(total, dtype=cp.float32)
    out_ret = cp.empty(total, dtype=cp.float32)

    kernel(
        (blocks,), (threads,),
        (
            p_gpu, B,
            truth_bank["open"], truth_bank["close"], truth_bank["atr"],
            truth_bank["ma_s_all"], truth_bank["ma_l_all"],
            truth_bank["vw_s_all"], truth_bank["vw_l_all"],
            truth_bank["calendar_days"], int(truth_bank["T"]),
            fold_start, fold_vs, fold_ve, fold_days, fold_months, F,
            int(os.environ.get("MAX_HOLD_DAYS", "42")), np.float32(5.0),
            out_avg, out_mdd, out_tpy, out_hold, out_trades, out_ret,
        )
    )
    cp.cuda.Stream.null.synchronize()

    def _host(x):
        return cp.asnumpy(x).reshape(B, F).astype(np.float64, copy=False)

    return {
        "avg_ret": _host(out_avg),
        "mdd": _host(out_mdd),
        "tpy": _host(out_tpy),
        "hold_pen": _host(out_hold),
        "trades": _host(out_trades),
        "ret_pct": _host(out_ret),
    }

def _regularization_for_params(params_np: np.ndarray):
    regs = []
    for row in params_np:
        sm, lm, sv, lv, th = row[0], row[1], row[2], row[3], row[4]
        reg_param = REG_PARAM_L2 * _param_complexity(
            int(round(sm)), int(round(lm)), int(round(sv)), int(round(lv)), float(th)
        )
        regs.append(float(reg_param))
    return np.asarray(regs, dtype=np.float64)

def _aggregate_gpu_cv(raw: Dict[str, np.ndarray], params_np: np.ndarray, nested: bool = False):
    if raw is None:
        return None
    F = raw["avg_ret"].shape[1]
    if F <= 0:
        return None
    w = np.asarray(_cv_weights(F), dtype=np.float64)
    scores = raw["avg_ret"] / (raw["mdd"] * 0.5 + 5.0)
    tpy_cv = np.sum(raw["tpy"] * w.reshape(1, F), axis=1)
    hold_cv = np.sum(raw["hold_pen"] * w.reshape(1, F), axis=1)
    mdd_cv = np.sum(raw["mdd"] * w.reshape(1, F), axis=1)
    if nested:
        ratio_cv = np.quantile(scores * w.reshape(1, F), 0.5, axis=1)
    else:
        ratio_cv = np.sum(scores * w.reshape(1, F), axis=1)
    reg_param = _regularization_for_params(params_np)
    reg_turn = REG_TURNOVER * np.abs(tpy_cv - TPY_TARGET) / max(1.0, TPY_TARGET)
    ratio_cv = ratio_cv - (reg_param + reg_turn)
    return [
        (float(ratio_cv[i]), float(-tpy_cv[i]), float(hold_cv[i]), float(mdd_cv[i]))
        for i in range(params_np.shape[0])
    ]

def gpu_true_evaluate_batch(个体列表, truth_bank: Dict, 开始日期: str, 结束日期: str, cache_ns=None):
    if not _gpu_true_available() or truth_bank is None or not 个体列表:
        return None

    results = [None] * len(个体列表)
    missing_pos = []
    missing_params = []
    for pos, ind in enumerate(个体列表):
        base_key = _param_key(ind)
        key = (cache_ns,) + base_key if cache_ns is not None else base_key
        if key in FITNESS_CACHE:
            results[pos] = FITNESS_CACHE[key]
        else:
            missing_pos.append(pos)
            missing_params.append(list(ind))

    if not missing_params:
        return results

    params_np = np.ascontiguousarray(missing_params, dtype=np.float32)
    folds = _make_cv_splits(开始日期, 结束日期, align=CV_ALIGN)
    use_cv = CV_ON and (len(folds) >= CV_MIN_FOLDS)
    cand_list = CV_TRAIN_MONTHS_CAND
    use_nested = use_cv and USE_NESTED_CV and (len(cand_list) >= 2)

    try:
        if use_cv and use_nested:
            best = None
            for tm in cand_list:
                folds_tm = _make_cv_splits(
                    开始日期, 结束日期,
                    train_months=tm, val_months=CV_VAL_MONTHS,
                    step_months=CV_STEP_MONTHS, align=CV_ALIGN
                )
                if len(folds_tm) < CV_MIN_FOLDS:
                    continue
                plan = _gpu_fold_plan(truth_bank, folds_tm)
                if len(plan) < CV_MIN_FOLDS:
                    continue
                raw = _gpu_truth_raw(params_np, truth_bank, plan)
                fit_tm = _aggregate_gpu_cv(raw, params_np, nested=True)
                if fit_tm is None:
                    continue
                if best is None:
                    best = fit_tm
                else:
                    best = [fit_tm[i] if fit_tm[i][0] > best[i][0] else best[i] for i in range(len(best))]
            if best is None:
                use_nested = False
            else:
                fits = best
        if use_cv and not use_nested:
            plan = _gpu_fold_plan(truth_bank, folds)
            if len(plan) < CV_MIN_FOLDS:
                return None
            raw = _gpu_truth_raw(params_np, truth_bank, plan)
            fits = _aggregate_gpu_cv(raw, params_np, nested=False)
            if fits is None:
                return None
        if not use_cv:
            single = [(pd.to_datetime(开始日期), pd.to_datetime(开始日期),
                       pd.to_datetime(开始日期), pd.to_datetime(结束日期))]
            plan = _gpu_fold_plan(truth_bank, single)
            if not plan:
                return None
            raw = _gpu_truth_raw(params_np, truth_bank, plan)
            scores = raw["avg_ret"][:, 0] / (raw["mdd"][:, 0] * 0.5 + 5.0)
            fits = [(float(s), 0.0, 0.0, 0.0) for s in scores]

        for pos, fit, ind in zip(missing_pos, fits, missing_params):
            base_key = _param_key(ind)
            key = (cache_ns,) + base_key if cache_ns is not None else base_key
            FITNESS_CACHE[key] = fit
            results[pos] = fit
        return results
    except Exception as e:
        logging.warning(f"GPU真实批量回测失败，退回CPU真评估: {e}")
        return None

# ============================ GA：CPU 真评估 + GPU 真实批量评估/预筛 ============================

FITNESS_CACHE: Dict[Tuple, Tuple[float,float,float,float]] = {}

def _param_key(ind) -> Tuple:
    k = []
    param_keys = list(PARAM_BOUNDS.keys())
    for i, v in enumerate(ind):
        if i in INT_IDX:
            k.append(int(round(v)))
        elif i < len(param_keys) and param_keys[i] in ("stop_loss_N1", "stop_loss_N2", "take_profit_N1"):
            k.append(round(float(v), 1))
        else:
            k.append(round(float(v), 3))
    return tuple(k)

# [TAG:EVAL|CV] 个体真评估（短窗筛→CV→单窗回退；写CV明细/汇总）
def 评估个体(个体, 数据, 开始日期, 结束日期, cache_ns=None):
    # 命中缓存则直接返回（带命名空间，避免不同标的/区间串用）
    base_key = _param_key(个体)
    key = (cache_ns,) + base_key if cache_ns is not None else base_key
    if key in FITNESS_CACHE:
        return FITNESS_CACHE[key]

    short_ma, long_ma, short_vwap, long_vwap, threshold, \
        stop_loss_N1, stop_loss_N2, take_profit_N1, cooldown_days = 个体

    short_ma   = max(7,  min(29, int(round(short_ma))))
    long_ma    = max(29, min(91, int(round(long_ma))))
    short_vwap = max(5,  min(10, int(round(short_vwap))))
    long_vwap  = max(11, min(45, int(round(long_vwap))))
    threshold  = max(0.005, min(0.05, threshold))
    stop_loss_N1   = round(max(1.0, min(3.0, stop_loss_N1)), 1)
    stop_loss_N2   = round(max(1.0, min(3.0, stop_loss_N2)), 1)
    take_profit_N1 = round(max(3.0, min(7.0, take_profit_N1)), 1)
    cooldown_days  = _normalize_cooldown_days(cooldown_days)

    try:
        # ---------- 短窗快速筛（在长窗真评估之前） ----------
        if SHORT_SCREEN_ON:
            short_start = (pd.to_datetime(结束日期) - pd.DateOffset(months=SHORT_MONTHS)).strftime("%Y-%m-%d")
            short_start = max(pd.to_datetime(开始日期), pd.to_datetime(short_start)).strftime("%Y-%m-%d")

            short_res = 回测组合(
                数据, short_ma, long_ma, short_vwap, long_vwap,
                threshold, stop_loss_N1, stop_loss_N2, take_profit_N1, cooldown_days,
                3, 5, short_start, 结束日期
            )
            short_tpy, short_med_hold, _ = 计算交易频率指标(short_res.get('详细交易记录', []), short_start, 结束日期)
            short_mdd = short_res.get('最大回撤', 0.0)

            short_hold_pen = (
                (TARGET_HOLD_LO - short_med_hold) if (short_med_hold is not None and short_med_hold < TARGET_HOLD_LO) else
                ((short_med_hold - TARGET_HOLD_HI) if (short_med_hold is not None and short_med_hold > TARGET_HOLD_HI) else 0.0)
            )
            short_ret_adj = float(short_res.get('累计收益率', 0.0)) + FREQ_BONUS * (short_tpy or 0.0) - HOLD_PENALTY_COEF * (short_hold_pen or 0.0)
            short_mdd_abs = abs(short_mdd)

            if (short_ret_adj < SHORT_RET_ADJ_FLOOR) or (short_mdd_abs > SHORT_MDD_CAP):
                bad = (-1e9, 0.0, 9999.0, 9999.0)
                FITNESS_CACHE[key] = bad
                return bad
                # ---------- CV 真评估（rolling / purged） ----------
        folds = _make_cv_splits(开始日期, 结束日期, align=CV_ALIGN)
        # ---- 新增：CV 折记录准备 ----
        try:
            _sym = _EVAL_CTX.get("symbol") if isinstance(_EVAL_CTX, dict) else None
        except Exception:
            _sym = None
        _cv_log_on = os.environ.get("CV_LOG_FOLDS", "1") == "1"
        _cv_rows = []
        _cv_meta_written = False
        use_cv = CV_ON and (len(folds) >= CV_MIN_FOLDS)
        cand_list = CV_TRAIN_MONTHS_CAND
        use_nested = USE_NESTED_CV and (len(cand_list) >= 2)

        def _hold_pen(median_hold):
            if median_hold is None: return 9999.0
            if median_hold < TARGET_HOLD_LO: return float(TARGET_HOLD_LO - median_hold)
            if median_hold > TARGET_HOLD_HI: return float(median_hold - TARGET_HOLD_HI)
            return 0.0

        if use_cv and use_nested:
            # —— 内层：对每个候选训练窗长度 tm，重建折并打分（验证窗/步长仍用全局设置）
            best_fit = None
            for tm in cand_list:
                folds_tm = _make_cv_splits(开始日期, 结束日期,
                                           train_months=tm,
                                           val_months=CV_VAL_MONTHS,
                                           step_months=CV_STEP_MONTHS,
                                           align=CV_ALIGN)
                if len(folds_tm) < CV_MIN_FOLDS:
                    continue

                scores, tpys, holds, mdds = [], [], [], []
                for _idx, (tr_s, tr_e, val_s, val_e) in enumerate(folds_tm, start=1):
                    vs, ve = str(val_s.date()), str(val_e.date())
                    res = 回测组合(数据, short_ma, long_ma, short_vwap, long_vwap,
                               threshold, stop_loss_N1, stop_loss_N2, take_profit_N1, cooldown_days,
                               3, 5, vs, ve)
                    avg_ret = float(res.get('验证期平均收益率_含浮盈亏', 0.0))
                    mdd_abs = float(res.get('验证期最大回撤_含浮盈亏', 0.0))
                    tpy, median_hold, _ = 计算交易频率指标(res.get('详细交易记录', []), vs, ve)
                    scores.append(avg_ret / (mdd_abs * 0.5 + 5.0)) # 柔化分母
                    tpys.append(float(tpy or 0.0))
                    holds.append(_hold_pen(median_hold))
                    mdds.append(mdd_abs)
                    if _cv_log_on:
                        _cv_rows.append({
                            "run_id": RUN_ID, "symbol": _sym, "fold_idx": _idx, "tm": int(tm),
                            "train_start": str(tr_s.date()), "train_end": str(tr_e.date()),
                            "val_start": vs, "val_end": ve,
                            "avg_ret_pct": avg_ret, "mdd_abs_pct": mdd_abs,
                            "tpy": float(tpy or 0.0),
                            "median_hold": float(median_hold) if median_hold is not None else None,
                            "score_ratio": float(avg_ret / (mdd_abs + 1e-6))
                        })

                w = np.array(_cv_weights(len(folds_tm)), dtype=float)
                # 稳健分位（中位数）+ 衰减权重
                ratio_cv = float(np.quantile(np.array(scores) * w[:len(scores)], 0.5))
                tpy_cv   = float(np.dot(tpys,  w))
                hold_cv  = float(np.dot(holds, w))
                mdd_cv   = float(np.dot(mdds,  w))

                reg_param = REG_PARAM_L2 * _param_complexity(short_ma,long_ma,short_vwap,long_vwap,threshold)
                reg_turn  = REG_TURNOVER * abs(tpy_cv - TPY_TARGET) / max(1.0, TPY_TARGET)
                fit_tm = (ratio_cv - (reg_param + reg_turn), -tpy_cv, hold_cv, mdd_cv)

                if (best_fit is None) or (fit_tm[0] > best_fit[0]):
                    best_fit = fit_tm

            # 写 CV 文件（nested）
            if _cv_log_on and _sym and _cv_rows:
                _append_rows_csv(_cv_rows, (HISTORY_DIR / _sym / f"cv_folds_{RUN_ID}.csv"))
                _save_json({
                    "run_id": RUN_ID, "symbol": _sym, "nested": True,
                    "cv_train_months_cand": cand_list, "val_months": CV_VAL_MONTHS,
                    "step_months": CV_STEP_MONTHS, "align": CV_ALIGN,
                    "min_folds": CV_MIN_FOLDS, "folds_written": len(_cv_rows)
                }, (HISTORY_DIR / _sym / f"cv_meta_{RUN_ID}.json"))
                _cv_meta_written = True
            
                # === 新增代码块 A：写当次 CV 汇总（每 tm 一行 + 统计信息） ===
                try:
                    if _cv_rows:
                        _df = pd.DataFrame(_cv_rows)
                        if 'tm' not in _df.columns:
                            _df['tm'] = int(CV_TRAIN_MONTHS)
                        # 每个 tm 的折数与表现统计
                        by_tm = (
                            _df.groupby('tm', dropna=False)
                               .agg(folds=('fold_idx', 'count'),
                                    score_mean=('score_ratio', 'mean'),
                                    score_median=('score_ratio', 'median'),
                                    mdd_avg_pct=('mdd_abs_pct', 'mean'),
                                    tpy_avg=('tpy', 'mean'),
                                    train_start_min=('train_start', 'min'),
                                    train_end_max=('train_end', 'max'),
                                    val_start_min=('val_start', 'min'),
                                    val_end_max=('val_end', 'max'))
                               .reset_index()
                        )

                        # 组织 CSV 行（当次 run + 历史文件各写一份）
                        sum_rows = []
                        for r in by_tm.itertuples(index=False):
                            sum_rows.append({
                                "run_id": RUN_ID,
                                "symbol": _sym,
                                "nested": True,
                                "tm": int(r.tm) if pd.notna(r.tm) else None,
                                "folds": int(r.folds),
                                "score_mean": float(r.score_mean) if pd.notna(r.score_mean) else None,
                                "score_median": float(r.score_median) if pd.notna(r.score_median) else None,
                                "mdd_avg_pct": float(r.mdd_avg_pct) if pd.notna(r.mdd_avg_pct) else None,
                                "tpy_avg": float(r.tpy_avg) if pd.notna(r.tpy_avg) else None,
                                "train_span": f"{r.train_start_min}~{r.train_end_max}",
                                "val_span": f"{r.val_start_min}~{r.val_end_max}",
                            })
                        _append_rows_csv(sum_rows, (HISTORY_DIR / _sym / f"cv_summary_{RUN_ID}.csv"))
                        _append_rows_csv(sum_rows, (HISTORY_DIR / _sym / "cv_summary_history.csv"))
                except Exception as _e:
                    logging.warning(f"[{_sym}] 生成/写入 CV 汇总失败(nested)：{_e}")
                # === 新增代码块 A 结束 ===


            if best_fit is None:
                # 候选都不足折数：退回“当前全局训练窗长度”的标准 CV
                use_nested = False  # fall back
            else:
                FITNESS_CACHE[key] = best_fit
                return best_fit

        if use_cv and not use_nested:
            scores, tpys, holds, mdds = [], [], [], []
            for _idx, (tr_s, tr_e, val_s, val_e) in enumerate(folds, start=1):
                vs, ve = str(val_s.date()), str(val_e.date())
                res = 回测组合(数据, short_ma, long_ma, short_vwap, long_vwap,
                           threshold, stop_loss_N1, stop_loss_N2, take_profit_N1, cooldown_days,
                           3, 5, vs, ve)
                avg_ret = float(res.get('验证期平均收益率_含浮盈亏', 0.0))
                mdd_abs = float(res.get('验证期最大回撤_含浮盈亏', 0.0))
                tpy, median_hold, _ = 计算交易频率指标(res.get('详细交易记录', []), vs, ve)
                scores.append(avg_ret / (mdd_abs * 0.5 + 5.0)) # 柔化分母
                tpys.append(float(tpy or 0.0))
                holds.append(_hold_pen(median_hold))
                mdds.append(mdd_abs)
                if _cv_log_on:
                    _cv_rows.append({
                        "run_id": RUN_ID, "symbol": _sym, "fold_idx": _idx, "tm": int(CV_TRAIN_MONTHS),
                        "train_start": str(tr_s.date()), "train_end": str(tr_e.date()),
                        "val_start": vs, "val_end": ve,
                        "avg_ret_pct": avg_ret, "mdd_abs_pct": mdd_abs,
                        "tpy": float(tpy or 0.0),
                        "median_hold": float(median_hold) if median_hold is not None else None,
                        "score_ratio": float(avg_ret / (mdd_abs + 1e-6))
                    })

            w = np.array(_cv_weights(len(folds)), dtype=float)
            ratio_cv = float(np.dot(scores, w))
            tpy_cv   = float(np.dot(tpys,   w))
            hold_cv  = float(np.dot(holds,  w))
            mdd_cv   = float(np.dot(mdds,   w))

            reg_param = REG_PARAM_L2 * _param_complexity(short_ma,long_ma,short_vwap,long_vwap,threshold)
            reg_turn  = REG_TURNOVER * abs(tpy_cv - TPY_TARGET) / max(1.0, TPY_TARGET)
            ratio_cv -= (reg_param + reg_turn)

            fit = (ratio_cv, -tpy_cv, hold_cv, mdd_cv)
            FITNESS_CACHE[key] = fit
            # 写 CV 文件（non-nested）
            if _cv_log_on and _sym and _cv_rows:
                _append_rows_csv(_cv_rows, (HISTORY_DIR / _sym / f"cv_folds_{RUN_ID}.csv"))
                if not _cv_meta_written:
                    _save_json({
                        "run_id": RUN_ID, "symbol": _sym, "nested": False,
                        "cv_train_months": CV_TRAIN_MONTHS, "val_months": CV_VAL_MONTHS,
                        "step_months": CV_STEP_MONTHS, "align": CV_ALIGN,
                        "min_folds": CV_MIN_FOLDS, "folds_written": len(_cv_rows)
                    }, (HISTORY_DIR / _sym / f"cv_meta_{RUN_ID}.json"))

                # === 新增代码块 B：写当次 CV 汇总（单一 tm，一行统计） ===
                try:
                    if _cv_rows:
                        _df = pd.DataFrame(_cv_rows)
                        if 'tm' not in _df.columns:
                            _df['tm'] = int(CV_TRAIN_MONTHS)
                        by_tm = (
                            _df.groupby('tm', dropna=False)
                               .agg(folds=('fold_idx', 'count'),
                                    score_mean=('score_ratio', 'mean'),
                                    score_median=('score_ratio', 'median'),
                                    mdd_avg_pct=('mdd_abs_pct', 'mean'),
                                    tpy_avg=('tpy', 'mean'),
                                    train_start_min=('train_start', 'min'),
                                    train_end_max=('train_end', 'max'),
                                    val_start_min=('val_start', 'min'),
                                    val_end_max=('val_end', 'max'))
                               .reset_index()
                        )
                        sum_rows = []
                        for r in by_tm.itertuples(index=False):
                            sum_rows.append({
                                "run_id": RUN_ID,
                                "symbol": _sym,
                                "nested": False,
                                "tm": int(r.tm) if pd.notna(r.tm) else None,
                                "folds": int(r.folds),
                                "score_mean": float(r.score_mean) if pd.notna(r.score_mean) else None,
                                "score_median": float(r.score_median) if pd.notna(r.score_median) else None,
                                "mdd_avg_pct": float(r.mdd_avg_pct) if pd.notna(r.mdd_avg_pct) else None,
                                "tpy_avg": float(r.tpy_avg) if pd.notna(r.tpy_avg) else None,
                                "train_span": f"{r.train_start_min}~{r.train_end_max}",
                                "val_span": f"{r.val_start_min}~{r.val_end_max}",
                            })
                        _append_rows_csv(sum_rows, (HISTORY_DIR / _sym / f"cv_summary_{RUN_ID}.csv"))
                        _append_rows_csv(sum_rows, (HISTORY_DIR / _sym / "cv_summary_history.csv"))
                except Exception as _e:
                    logging.warning(f"[{_sym}] 生成/写入 CV 汇总失败(non-nested)：{_e}")
                # === 新增代码块 B 结束 ===

            return fit

        # —— 折数不够 ⇒ 单窗评估（与你原逻辑一致）——
        result = 回测组合(数据, short_ma, long_ma, short_vwap, long_vwap,
                       threshold, stop_loss_N1, stop_loss_N2, take_profit_N1, cooldown_days,
                       3, 5, 开始日期, 结束日期)
        avg_ret = float(result.get('验证期平均收益率_含浮盈亏', 0.0))
        tpy, median_hold, _ = 计算交易频率指标(result.get('详细交易记录', []), 开始日期, 结束日期)
        mdd_abs = float(result.get('验证期最大回撤_含浮盈亏', 0.0))
        score = avg_ret / (mdd_abs * 0.5 + 5.0)
        fit = (score, 0.0, 0.0, 0.0)
        FITNESS_CACHE[key] = fit
        return fit

    except Exception as e:
        logging.error(f"在评估个体时发生错误: {e}\n{traceback.format_exc()}")
        bad = (-1e9, 0.0, 9999.0, 9999.0)
        FITNESS_CACHE[key] = bad
        return bad

# ============================ 子进程评估上下文（新增） ============================
_EVAL_CTX = {}

def _init_eval(symbol: str, feather_path: str, 开始日期: str, 结束日期: str):
    """
    多进程 initializer：把需要的 DataFrame 裁剪到结束日及之前，索引设为 Date，放入全局上下文。
    """
    from pyarrow import feather as _feather
    import pandas as _pd
    df = _feather.read_feather(feather_path)
    df['Date'] = _pd.to_datetime(df['Date'])
    df = df[df['Date'] <= _pd.to_datetime(结束日期)]
    数据 = df.set_index('Date').sort_index()
    global _EVAL_CTX
    _EVAL_CTX = {
        "symbol": symbol,
        "数据": 数据,
        "开始日期": 开始日期,
        "结束日期": 结束日期,
    }

def _evaluate_in_child(个体, 开始日期: str, 结束日期: str, cache_ns: str = None):
    """
    多进程 map 用的评估函数：从全局上下文里取数据，调用上面的 `评估个体`。
    """
    ctx = _EVAL_CTX if isinstance(_EVAL_CTX, dict) else {}
    数据 = ctx.get("数据", None)
    if 数据 is None:
        # 兜底：返回极差适应度，避免进程崩溃
        return (-1e9, 0.0, 9999.0, 9999.0)
    return 评估个体(个体, 数据, 开始日期, 结束日期, cache_ns=cache_ns)

# [TAG:GA] NSGA-II主循环（代理筛→GPU近似核→CPU真评估→选择）
def run_ga_on_cpu(symbol: str, feather_path: str, coarse_bounds: Dict[str, Tuple[float,float]],
                  开始日期: str, 结束日期: str, *, dry_run: bool = False):
    # 复现提示：提供一个基于 RUN_ID/标的/区间的派生种子，供将来设置 PIPE_SEED 复跑
    # 注意：先给 derived_seed 一个默认值，避免 RUN_ID 未定义或保存 JSON 失败时，后面引用报错。
    derived_seed = None
    try:
        import hashlib as _hl
        sig = f"{RUN_ID}|{symbol}|{开始日期}|{结束日期}"
        derived_seed = int(_hl.sha1(sig.encode("utf-8")).hexdigest()[:8], 16)
        _save_json({"run_id": RUN_ID, "symbol": symbol, "start": 开始日期, "end": 结束日期,
                    "repro_hint_PIPE_SEED": derived_seed},
                   (ARTI_DIR / symbol / "repro_hints.json"))
    except Exception as e:
        # 这里选择不中断流程，但至少打个日志，方便后续排查问题
        logging.warning(f"[{symbol}] 生成/保存 repro_hints.json 失败：{e!r}")
        derived_seed = None
    # --- 若启用了 PIPE_SEED，则为 GA 阶段单独派生子种子 ---
    if PIPE_SEED is not None:
        try:
            # 为 GA 阶段单独派生子种子：包含 symbol + 回测区间，保证同一窗口可复现、不同窗口互不干扰
            seed_for_symbol(f"{symbol}|{开始日期}|{结束日期}|ga")
        except AssertionError:
            logging.warning(f"[{symbol}] PIPE_SEED 尚未初始化，GA 阶段保持随机。")

    # === Data ===
    df = feather.read_feather(feather_path)
    df['Date'] = pd.to_datetime(df['Date'])
    # 保险：再次裁剪，绝不使用结束日之后的数据
    df = df[df['Date'] <= pd.to_datetime(结束日期)]
    数据 = df.set_index('Date').sort_index()

    # === Bounds（保护全局状态，避免串味）===
    global PARAM_BOUNDS
    _OLD_BOUNDS = dict(PARAM_BOUNDS)
    PARAM_BOUNDS = coarse_bounds

    # === Toolbox 注册 ===
    try: toolbox.unregister("individual")
    except: pass
    toolbox.register("individual", tools.initIterate, creator.Individual, partial(创建个体, PARAM_BOUNDS))

    try: toolbox.unregister("population")
    except: pass
    toolbox.register("population", tools.initRepeat, list, toolbox.individual)

    try: toolbox.unregister("mutate")
    except: pass
    toolbox.register("mutate", partial(突变并限制, param_bounds=PARAM_BOUNDS))

    try: toolbox.unregister("select")
    except: pass
    toolbox.register("select", tools.selNSGA2)

    # === 评估函数（CPU 真评估，子进程内读缓存） ===
    cache_ns = f"{symbol}|{开始日期}|{结束日期}"
    评估函数 = partial(_evaluate_in_child, 开始日期=开始日期, 结束日期=结束日期, cache_ns=cache_ns)
    try: toolbox.unregister("evaluate")
    except: pass
    toolbox.register("evaluate", 评估函数)

    # === CPU 并行池 ===
    # 注意：不再设置随机种子 initializer；完全依赖随机性
    ctx = multiprocessing.get_context("spawn")
    pool = ctx.Pool(processes=N_JOBS, initializer=_init_eval,
                    initargs=(symbol, feather_path, 开始日期, 结束日期))

    def _fast_map(func, iterable):
        # 有序返回：保证 ind 与 fit 一一对应（复现的关键）
        return list(pool.imap(func, iterable, chunksize=32))

    toolbox.register("map", _fast_map)

    # === GPU 代理加载 ===
    surrogate_path = (ARTI_DIR / "coarse" / f"{symbol}_surrogate.pt")
    surrogate = None
    surrogate_kind = None
    if surrogate_path.exists():
        try:
            payload = torch.load(surrogate_path, map_location=DEVICE)
            # 兼容：老文件可能只有 state_dict
            if isinstance(payload, dict) and "state_dict" in payload:
                sd = payload["state_dict"]
                cfg = payload.get("cfg", {"dim":512,"depth":6,"heads":8})
                saved_keys = payload.get("param_keys", list(PARAM_BOUNDS.keys()))
            else:
                sd = payload
                cfg = {"dim":512,"depth":6,"heads":8}
                saved_keys = list(PARAM_BOUNDS.keys())

            param_keys = list(PARAM_BOUNDS.keys())
            if saved_keys != param_keys:
                logging.warning(f"[{symbol}] 代理参数名序不一致：saved={saved_keys} current={param_keys}")

            # 兼容：加载 MLP 代理模型
            if isinstance(payload, dict) and payload.get("surrogate_type") == "mlp_cont":
                import torch.nn as nn
                
                # 定义 ContOnlySurrogate 类
                class ContOnlySurrogate(nn.Module):
                    def __init__(self, d_in: int, hidden: int = 256, depth: int = 4, dropout: float = 0.1):
                        super().__init__()
                        layers, d = [], d_in
                        depth = max(2, int(depth))  # 确保至少两层
                        for _ in range(depth - 1):
                            layers += [nn.Linear(d, hidden), nn.SiLU(), nn.Dropout(dropout)]
                            d = hidden
                        layers += [nn.Linear(d, 1)]  # 输出层
                        self.net = nn.Sequential(*layers)

                    def forward(self, x_cont):
                        return self.net(x_cont)
                
                # 使用保存时的配置来初始化模型
                d_in = int(payload.get("num_continuous", len(param_keys)))  # 这里从保存的模型获取输入维度
                hidden = int(cfg.get("dim", 256))  # 网络隐藏层维度
                depth  = int(cfg.get("depth", 4))  # 网络层数
                drop   = float(cfg.get("dropout", 0.05))  # Dropout 比例
                
                surrogate = ContOnlySurrogate(d_in=d_in, hidden=hidden, depth=depth, dropout=drop).to(DEVICE)
                surrogate.load_state_dict(sd, strict=True)
                surrogate_kind = "mlp"
            else:
                # 如果是其他类型的模型，如 TabTransformer，保持原有处理逻辑
                surrogate = TabTransformer(
                    categories=(), num_continuous=len(param_keys),
                    dim=cfg["dim"], depth=cfg["depth"], heads=cfg["heads"], dim_out=1
                ).to(DEVICE)
                surrogate.load_state_dict(sd, strict=True)
                surrogate_kind = "tab_transformer"

            surrogate.eval()
            logging.info(f"[{symbol}] 已加载代理模型 cfg={cfg}")

            # if os.environ.get("TORCHINDUCTOR_DISABLE") != "1":
            #     try:
            #         surrogate = torch.compile(surrogate, mode="reduce-overhead", fullgraph=False)
            #     except Exception:
            #         pass
        except Exception as e:
            logging.warning(f"[{symbol}] 代理加载失败，禁用代理打分：{e}")
            surrogate = None

    @torch.no_grad()
    def gpu_score_params(params_batch: List[List[float]]) -> np.ndarray:
        if surrogate is None:
            return np.zeros(len(params_batch), dtype=np.float32)
        
        # 根据 surrogate_type 判断是使用 MLP 代理还是 TabTransformer
        X = torch.tensor(params_batch, dtype=torch.float32, device=DEVICE)
        if surrogate_kind == "mlp":
            # 对于 MLP 代理，直接输入连续特征
            out = surrogate(x_cont=X).squeeze(-1)
        else:
            # 对于 TabTransformer，处理离散和连续特征
            x_cat = torch.empty((X.shape[0], 0), dtype=torch.long, device=DEVICE)  # 无离散特征
            out = surrogate(x_categ=x_cat, x_cont=X).squeeze(-1)
        
        return out.cpu().numpy()

    # === GPU 指标库 ===
    bank = build_gpu_indicator_bank(数据, 开始日期, 结束日期)

    # === GPU 真实批量评估上下文 ===
    truth_bank = None
    if _gpu_true_available():
        try:
            truth_bank = build_gpu_truth_bank(数据, 开始日期, 结束日期)
            if truth_bank is not None:
                logging.info(f"[{symbol}] 已启用 CuPy RawKernel GPU真实批量回测核")
        except Exception as e:
            truth_bank = None
            logging.warning(f"[{symbol}] GPU真实批量回测核初始化失败，退回CPU真评估: {e}")

    audit_done = False

    def _hybrid_map(func, iterable):
        nonlocal audit_done
        items = list(iterable)
        if not items:
            return []
        gpu_fits = gpu_true_evaluate_batch(items, truth_bank, 开始日期, 结束日期, cache_ns=cache_ns)
        if gpu_fits is not None:
            if (not audit_done) and GPU_TRUE_AUDIT_N > 0:
                try:
                    n = min(int(GPU_TRUE_AUDIT_N), len(items))
                    cpu_fits = _fast_map(func, items[:n])
                    for j, (gf, cf) in enumerate(zip(gpu_fits[:n], cpu_fits), start=1):
                        diff = tuple(float(gf[k]) - float(cf[k]) for k in range(4))
                        logging.info(
                            f"[{symbol}] GPU_TRUE_AUDIT sample={j} "
                            f"gpu={tuple(round(float(x), 6) for x in gf)} "
                            f"cpu={tuple(round(float(x), 6) for x in cf)} "
                            f"diff={tuple(round(float(x), 6) for x in diff)}"
                        )
                except Exception as e:
                    logging.warning(f"[{symbol}] GPU_TRUE_AUDIT 执行失败: {e}")
                finally:
                    audit_done = True
            return gpu_fits
        return _fast_map(func, items)

    try: toolbox.unregister("map")
    except: pass
    toolbox.register("map", _hybrid_map)

    try:
        种群大小 = POP_SIZE
        进化代数 = N_GEN
        交叉概率 = 0.7
        突变概率 = 0.2

        种群 = toolbox.population(n=种群大小)
        # 首代：用 代理+近似核 从 8×MU 候选中挑 MU 个，替换初代
        MU = 种群大小
        try:
            CAND = MU * 8
            param_keys = list(PARAM_BOUNDS.keys())
            rand_pool = [[rand_param(k, PARAM_BOUNDS) for k in param_keys] for _ in range(CAND)]
            # 先用代理打分，取 3×MU 进入近似核，节省显存/时间
            sur_scores = gpu_score_params(rand_pool)
            TOPK0 = min(len(rand_pool), 3 * MU)
            idx_sur0 = np.argsort(-sur_scores)[:TOPK0]
            pool2 = [rand_pool[i] for i in idx_sur0]
            # 近似核二筛（加回撤惩罚，更稳）
            P0 = torch.tensor(pool2, dtype=torch.float32, device=DEVICE)
            ret0, mdd0, _, _ = gpu_approx_fitness(P0, bank, amp_dtype=AMP_DTYPE)
            score0 = ret0 / (mdd0 + 1e-6)
            idx0 = torch.argsort(-score0).tolist()[:MU]
            seed = [creator.Individual(pool2[i]) for i in idx0]
            种群[:len(seed)] = seed
            if torch.cuda.is_available(): torch.cuda.empty_cache()
        except Exception as _e:
            logging.warning(f"首代种子生成失败，退回随机初代: {_e}")

        # 初代真评估（只评估前 70%，其余赋保守劣势，保证选择阶段 fitness 有效）
        invalid_ind = [ind for ind in 种群 if not ind.fitness.valid]
        if invalid_ind:
            cut = int(len(invalid_ind) * 0.7)
            eval_now = invalid_ind[:cut]
            skip_now = invalid_ind[cut:]
            if eval_now:
                fits = toolbox.map(toolbox.evaluate, eval_now)
                for ind, fit in zip(eval_now, fits):
                    ind.fitness.values = fit

                # 记录评估轨迹（gen=0）
                try:
                    trace_rows = []
                    for ind, fit in zip(eval_now, fits):
                        row = {"run_id": RUN_ID, "symbol": symbol, "gen": 0}
                        row.update({k:v for k,v in zip(list(PARAM_BOUNDS.keys()), list(ind))})
                        row.update({"ret_adj": float(fit[0]), "neg_tpy": float(fit[1]),
                                    "hold_pen": float(fit[2]), "mdd_abs": float(fit[3])})
                        trace_rows.append(row)
                    _append_rows_csv(trace_rows, (HISTORY_DIR / symbol / f"eval_trace_{RUN_ID}.csv"))
                except Exception:
                    pass
            # 未评估的给一个很差的占位 fitness，避免 selNSGA2 报错
            for ind in skip_now:
                ind.fitness.values = (-1e9, 0.0, 9999.0, 9999.0)

        # NSGA-II 需要先做一次排序
        种群 = toolbox.select(种群, len(种群))

        # 统计器与 Pareto
        pareto = tools.ParetoFront()
        logbook = []

        MU = 种群大小
        LAMBDA = 种群大小

        best_cv = -1e12; no_imp = 0
        STOP_ON = os.environ.get("GA_EARLY_STOP","1")=='1'
        PATIENCE = int(os.environ.get("GA_PATIENCE_GEN","8"))
        MIN_GEN  = int(os.environ.get("GA_MIN_GEN","25"))
        DELTA    = float(os.environ.get("GA_DELTA","0.003"))  # 0.3% 相对提升
        for gen in range(1, 进化代数 + 1):
            # 退火系数：0 → 1（随代数线性推进）
            ratio = ((gen - 1) / max(1, 进化代数 - 1)) ** 0.5  # 前快后慢
            RANDOM_EXPLORE_NOW = EXP_START + (EXP_END - EXP_START) * ratio
            SUR_TOP_NOW = SUR_TOP_MIN + (SUR_TOP_MAX - SUR_TOP_MIN) * ratio

            # 自适应变异：前大后小（更快收敛）
            sigma_now = 0.18 - 0.10 * ratio   # 0.18 → 0.08
            indpb_now = 0.15 - 0.05 * ratio   # 0.15 → 0.10
            try: toolbox.unregister("mutate")
            except: pass
            toolbox.register("mutate", partial(突变并限制, param_bounds=PARAM_BOUNDS, sigma=sigma_now, indpb=indpb_now))
            
            # 1) 产生超量子代（过采样）
            offspring = algorithms.varOr(种群, toolbox, lambda_=LAMBDA * OFFSPRING_MULT, cxpb=交叉概率, mutpb=突变概率)

            # 2) 代理模型 GPU 打分
            cand_params = [list(ind) for ind in offspring]
            surrogate_scores = gpu_score_params(cand_params)
            idx_sorted = np.argsort(-surrogate_scores)
            top_sur_n = min(len(offspring), int(LAMBDA * SUR_TOP_NOW))
            idx_sur_top = idx_sorted[:top_sur_n].tolist()

            # 3) 近似回测（GPU）：对代理 Top 集合做二次筛选
            cand_top = [offspring[i] for i in idx_sur_top]
            if len(cand_top) > 0:
                P = torch.tensor([list(ind) for ind in cand_top], dtype=torch.float32, device=DEVICE)
                ret_est, mdd_est, tpy_est, hold_pen = gpu_approx_fitness(P, bank, amp_dtype=AMP_DTYPE)
                # 用"收益 / 回撤"排序
                score2 = ret_est / (mdd_est + 1e-6)
                idx2_sorted = torch.argsort(-score2).tolist()
                keep = int(LAMBDA * (1.0 - RANDOM_EXPLORE_NOW))
                idx_keep_in_top = idx2_sorted[:keep]
                chosen_keep = [cand_top[i] for i in idx_keep_in_top]
            else:
                chosen_keep = []

            # 4) 随机探索：在"非 Top"里随机抽取 explore 个
            remain_all = [i for i in range(len(offspring)) if i not in idx_sur_top]
            explore = LAMBDA - len(chosen_keep)
            if explore > 0:
                if len(remain_all) <= explore:
                    idx_rand = remain_all
                else:
                    idx_rand = random.sample(remain_all, explore)
                chosen_explore = [offspring[i] for i in idx_rand]
            else:
                chosen_explore = []

            chosen = chosen_keep + chosen_explore

            # ===== GPU 近似非支配筛，削减无效评估 =====
            if len(chosen) > 0:
                P_tmp = torch.tensor([list(ind) for ind in chosen], dtype=torch.float32, device=DEVICE)
                ret_est, mdd_est, tpy_est, hold_pen = gpu_approx_fitness(P_tmp, bank, amp_dtype=AMP_DTYPE)
                ratio_est = ret_est / (mdd_est + 1e-6)
                obj_mat = (-ratio_est).view(-1, 1).to(torch.float32)  # 取负 ⇒ 越小越好

                keep_mask = torch.ones(obj_mat.size(0), dtype=torch.bool, device=obj_mat.device)
                for i in range(obj_mat.size(0)):
                    if not keep_mask[i]:
                        continue
                    better_or_equal = (obj_mat <= obj_mat[i]).all(dim=1)
                    strictly_better = (obj_mat < obj_mat[i]).any(dim=1)
                    dominated_by_j = better_or_equal & strictly_better
                    dominated_by_j[i] = False
                    if dominated_by_j.any():
                        keep_mask[i] = False

                chosen = [ind for ind, k in zip(chosen, keep_mask.tolist()) if k]
            # ===== 新增结束 =====

            logging.info(
                f"[GA][{symbol}] gen={gen} "
                f"sur_top_now={SUR_TOP_NOW:.3f} explore_now={RANDOM_EXPLORE_NOW:.3f} "
                f"keep={len(chosen_keep)} explore={len(chosen_explore)}"
            )

            # 5) CPU 真评估（先按参数去重，避免同代重复评估）
            unique = {}
            for ind in chosen:
                k = _param_key(ind)
                if k not in unique:
                    unique[k] = ind
            chosen = list(unique.values())

            invalid = [ind for ind in chosen if not ind.fitness.valid]
            if invalid:
                fits = toolbox.map(toolbox.evaluate, invalid)
                for ind, fit in zip(invalid, fits):
                    ind.fitness.values = fit
                # 记录评估轨迹（按代数）
                try:
                    trace_rows = []
                    for ind, fit in zip(invalid, fits):
                        row = {"run_id": RUN_ID, "symbol": symbol, "gen": gen}
                        row.update({k:v for k,v in zip(list(PARAM_BOUNDS.keys()), list(ind))})
                        row.update({"ret_adj": float(fit[0]), "neg_tpy": float(fit[1]),
                                    "hold_pen": float(fit[2]), "mdd_abs": float(fit[3])})
                        _append_rows_csv([row], (HISTORY_DIR / symbol / f"eval_trace_{RUN_ID}.csv"))
                except Exception:
                    pass

            # 6) NSGA-II 选择
            合并 = 种群 + chosen
            种群 = toolbox.select(合并, MU)

            # 7) 记录统计 与 Pareto
            fits_arr = np.array([ind.fitness.values for ind in 种群 if ind.fitness.valid])
            rec = {
                "gen": gen,
                "nevals": len(invalid),
                "random_explore_now": float(RANDOM_EXPLORE_NOW),
                "sur_top_now": float(SUR_TOP_NOW),
            }
            if fits_arr.size > 0:
                rec["avg"] = fits_arr.mean(0); rec["std"] = fits_arr.std(0)
                rec["min"] = fits_arr.min(0);  rec["max"] = fits_arr.max(0)
            logbook.append(rec)
            pareto.update(种群)

            # 按“ret_adj”维度挑当前代最佳
            if fits_arr.size > 0:
                # OPT_MODE=1 → 以 ret_adj 最大做早停；OPT_MODE=2 → 以 -mdd_abs 最大做早停（即 mdd_abs 最小）
                if OPT_MODE == 2:
                    curr = float((-fits_arr[:,3]).max())
                else:
                    curr = float(fits_arr[:,0].max())
                rel_imp = (curr - best_cv) / (abs(best_cv)+1e-9)
                if curr > best_cv + 1e-9:
                    best_cv = curr; no_imp = 0
                else:
                    no_imp += 1
            # === 新增：基于帕累托超体积(HV)的早停 ===
            hv_should_stop = False
            if HV_STOP_ON and len(pareto) > 0:
                # 只取 (ret_adj, mdd_abs) 两维来算 HV，更贴近你的目标
                pts = [(float(ind.fitness.values[0]), float(ind.fitness.values[3])) for ind in pareto]
                hv_curr = _hv2d_ret_mdd(pts, HV_REF_RET, HV_REF_MDD)
                # 记录到日志（以便复盘）
                try:
                    _append_rows_csv([{
                        "run_id": RUN_ID, "symbol": symbol, "gen": gen,
                        "hv2d": hv_curr, "hv_ref_ret": HV_REF_RET, "hv_ref_mdd": HV_REF_MDD
                    }], (HISTORY_DIR / symbol / "ga_hv_history.csv"))
                except Exception:
                    pass
                # 维护 hv_best/no_imp_hv
                if gen == 1:
                    hv_best = hv_curr
                    no_imp_hv = 0
                else:
                    rel_imp_hv = (hv_curr - hv_best) / (abs(hv_best) + 1e-12)
                    if hv_curr > hv_best:
                        hv_best = hv_curr; no_imp_hv = 0
                    else:
                        no_imp_hv = (no_imp_hv + 1) if 'no_imp_hv' in locals() else 1
                    hv_should_stop = (gen >= MIN_GEN) and (no_imp_hv >= HV_PATIENCE) and (rel_imp_hv < HV_DELTA)

            # === 合并两条早停规则：任一触发即可 ===
            should_stop_best = (STOP_ON and fits_arr.size > 0 and gen >= MIN_GEN and no_imp >= PATIENCE and rel_imp < DELTA)
            if should_stop_best or hv_should_stop:
                logging.info(
                    f"[GA] Early stop at gen={gen} | "
                    f"best-improve: {not should_stop_best} (no_imp={no_imp}), "
                    f"hv-improve: {not hv_should_stop} (n_pareto={len(pareto)})"
                )
                break

    finally:
        pool.close(); pool.join()
        PARAM_BOUNDS = _OLD_BOUNDS
        if CUPY_AVAILABLE and cp is not None:
            try:
                cp.get_default_memory_pool().free_all_blocks()
                cp.get_default_pinned_memory_pool().free_all_blocks()
            except Exception:
                pass
        
    # === 保存 GA 日志 ===
    SYM_DIR = HISTORY_DIR / symbol
    ga_hist = []
    for rec in logbook:
        row = {
            "run_id": RUN_ID, "run_date": RUN_DATE, "run_month": RUN_MONTH, "symbol": symbol,
            "gen": int(rec.get("gen", -1)), "nevals": int(rec.get("nevals", 0)),
        }
        for name in ("avg", "std", "min", "max"):
            vals = rec.get(name)
            if vals is not None:
                row[f"{name}_ret_adj"]             = float(vals[0])
                row[f"{name}_neg_trades_per_year"] = float(vals[1])
                row[f"{name}_hold_penalty"]        = float(vals[2])
                row[f"{name}_mdd_abs"]             = float(vals[3])
        ga_hist.append(row)
    _append_rows_csv(ga_hist, SYM_DIR / "ga_logbook_history.csv")

    # === 保存 Pareto 前沿 ===
    pareto_rows = []
    for i, ind in enumerate(pareto):
        pf = list(ind.fitness.values)
        row = {
            "run_id": RUN_ID, "run_date": RUN_DATE, "run_month": RUN_MONTH, "symbol": symbol,
            "rank": i+1,
            "ret_adj": float(pf[0]),
            "neg_trades_per_year": float(pf[1]),
            "hold_penalty": float(pf[2]),
            "mdd_abs": float(pf[3]),
            "short_ma": ind[0], "long_ma": ind[1],
            "short_vwap": ind[2], "long_vwap": ind[3],
            "threshold": ind[4],
            "stop_loss_N1": ind[5], "stop_loss_N2": ind[6],
            "take_profit_N1": ind[7],
            "cooldown_days": _normalize_cooldown_days(ind[8]),
        }
        pareto_rows.append(row)
    _append_rows_csv(pareto_rows, SYM_DIR / "ga_pareto_history.csv")

    # === 选一个代表解 ===
    if len(pareto) == 0:
        最佳个体 = tools.selBest(种群, k=1)[0]
    else:
        if OPT_MODE == 2:
            # 以“最小最大回撤”为主；平手时看 ret_adj、持有期惩罚
            最佳个体 = sorted(
                pareto,
                key=lambda ind: (
                    -ind.fitness.values[3],   # -mdd_abs 大 ⇒ mdd 小
                    ind.fitness.values[0],    # 次要：ret_adj 大
                    -ind.fitness.values[2],   # 再次：持有期惩罚小
                ),
                reverse=True
            )[0]
        else:
            # 默认：最大收益（保持你原先的排序）
            最佳个体 = sorted(
                pareto,
                key=lambda ind: (
                    ind.fitness.values[0],    # ret_adj 大
                    -ind.fitness.values[1],   # 交易频率高（存的是负数）
                    -ind.fitness.values[2],   # 持有期惩罚小
                    -ind.fitness.values[3],   # 回撤小
                ),
                reverse=True
            )[0]

    short_ma, long_ma, short_vwap, long_vwap, threshold, \
    stop_loss_N1, stop_loss_N2, take_profit_N1, cooldown_days = 最佳个体

    # 边界修剪
    short_ma   = max(7,  min(29, int(round(short_ma))))
    long_ma    = max(29, min(91, int(round(long_ma))))
    short_vwap = max(5,  min(10, int(round(short_vwap))))
    long_vwap  = max(11, min(45, int(round(long_vwap))))
    threshold  = max(0.005, min(0.05, threshold))
    stop_loss_N1   = round(max(1.0, min(3.0, stop_loss_N1)), 1)
    stop_loss_N2   = round(max(1.0, min(3.0, stop_loss_N2)), 1)
    take_profit_N1 = round(max(3.0, min(7.0, take_profit_N1)), 1)
    cooldown_days  = _normalize_cooldown_days(cooldown_days)

    # —— 干跑模式：仅返回本轮训练得到的“最优参数”，不写盘、不评估整段 —— 
    if dry_run:
        return (short_ma, long_ma, short_vwap, long_vwap, threshold,
                stop_loss_N1, stop_loss_N2, take_profit_N1, cooldown_days)

    最佳结果 = 回测组合(
        数据,
        short_ma, long_ma, short_vwap, long_vwap,
        threshold,
        stop_loss_N1, stop_loss_N2,
        take_profit_N1, cooldown_days,
        3, 5,
        开始日期, 结束日期
    )

    tpy, med_hold, mean_hold = 计算交易频率指标(最佳结果['详细交易记录'], 开始日期, 结束日期)

    best_row = {
        "run_id": RUN_ID, "run_date": RUN_DATE, "run_month": RUN_MONTH, "symbol": symbol,
        "short_ma": short_ma, "long_ma": long_ma,
        "short_vwap": short_vwap, "long_vwap": long_vwap,
        "threshold": threshold,
        "stop_loss_N1": stop_loss_N1, "stop_loss_N2": stop_loss_N2,
        "take_profit_N1": take_profit_N1,
        "cooldown_days": cooldown_days,
        "ret": float(最佳结果.get('累计收益率', 0.0)),
        "trades_per_year": float(tpy) if tpy is not None else None,
        "median_hold_days": float(med_hold) if med_hold is not None else None,
        "mean_hold_days": float(mean_hold) if mean_hold is not None else None,
        "mdd_abs": float(最佳结果.get('最大回撤', 0.0)),
    }
    _append_rows_csv([best_row], SYM_DIR / "best_params_history.csv")

    策略数据 = 最佳结果['策略数据']
    keep_columns = [
        'Open','Close','High','Low','Volume',
        '交易信号','每日利润',
        f'{short_ma}日均线', f'{long_ma}日均线',
        f'{short_vwap}日VWAP', f'{long_vwap}日VWAP',
        'ATR_14'
    ]
    existing_columns = [col for col in keep_columns if col in 策略数据.columns]
    策略数据 = 策略数据[existing_columns]

    最佳交易记录_df = pd.DataFrame(最佳结果['详细交易记录'])
    # 保存到"当前脚本所在文件夹"
    out_dir = SCRIPT_DIR
    最佳交易记录输出路径 = (out_dir / f"{symbol}_最佳交易记录.xlsx").as_posix()
    策略输出路径 = (out_dir / f"{symbol}_策略数据.xlsx").as_posix()

    try:
        最佳交易记录_df.to_excel(最佳交易记录输出路径, index=False)
    except Exception as e:
        logging.warning(f"[{symbol}] 写入最佳交易记录.xlsx 失败，回退 CSV: {e}")
        最佳交易记录_df.to_csv(最佳交易记录输出路径.replace('.xlsx', '.csv'), index=False, encoding='utf-8-sig')
    try:
        策略数据.to_excel(策略输出路径, index=True)
    except Exception as e:
        logging.warning(f"[{symbol}] 写入策略数据.xlsx 失败，回退 CSV: {e}")
        策略数据.to_csv(策略输出路径.replace('.xlsx', '.csv'), index=True, encoding='utf-8-sig')
    logging.info(f"[{symbol}] 最佳交易记录保存到 {最佳交易记录输出路径}（或 CSV 回退）")
    logging.info(f"[{symbol}] 策略数据保存到 {策略输出路径}（或 CSV 回退）")

    # === 可选：预测22D + 偏差校正，写入 Excel 新工作表 ===
    if PREDICT22D_ON:
        try:
            # 取用于预测的数据片段（与回测窗口保持一致的扩展段）
            ext_start = (pd.to_datetime(开始日期) - pd.DateOffset(months=6)).strftime("%Y-%m-%d")
            seg = 数据.loc[pd.to_datetime(ext_start):pd.to_datetime(结束日期)].sort_index().copy()
            
            # 检查数据是否足够进行预测
            if len(seg) < 150:  # 需要足够的数据
                logging.info(f"[{symbol}] 数据不足，跳过预测22D")
            else:
                # 尝试主预测函数
                pred22_raw, _ = predict_next_22d_return(seg, device=DEVICE, window=120, horizon=22, epochs=15)
                
                # 如果主预测函数失败，尝试备用函数
                if pred22_raw is None:
                    logging.info(f"[{symbol}] 主预测函数失败，尝试备用预测函数")
                    pred22_raw, _ = simple_predict_22d_return(seg, device=DEVICE, window=120, horizon=22)
                    
                if pred22_raw is not None and not (np.isnan(pred22_raw) or np.isinf(pred22_raw)):
                    try:
                        pred22_adj, bias = bias_correct(symbol, 结束日期, pred22_raw, actual_22d=None,
                                                        csv_path=(SCRIPT_DIR / "forecast_tracking.csv").as_posix())
                        
                        # 确保所有值都是有效的数值
                        if all(isinstance(x, (int, float)) and not (np.isnan(x) or np.isinf(x)) 
                               for x in [pred22_raw, pred22_adj, bias]):
                            
                            # 基于最后一个可用收盘价，换算“价格预测”
                            last_close = float(seg['Close'].iloc[-1])

                            # 22 个交易日后的点位预测（原始/校正）
                            price_pred_raw = last_close * (1.0 + float(pred22_raw))
                            price_pred_adj = last_close * (1.0 + float(pred22_adj))

                            pred_df = pd.DataFrame({
                                'symbol'            : [symbol],
                                'as_of'             : [pd.to_datetime(结束日期)],
                                'last_close'        : [last_close],
                                'pred22_raw'        : [float(pred22_raw)],
                                'pred22_adj'        : [float(pred22_adj)],
                                'bias6m'            : [float(bias)],
                                'price_pred_22d_raw': [price_pred_raw],
                                'price_pred_22d_adj': [price_pred_adj],
                            })

                            # （可选）生成 22 日逐日价格路径：将累计收益等比分摊到每日复利
                            try:
                                bdates = pd.bdate_range(seg.index[-1], periods=23)[1:]  # 下一交易日起算，取 22 个交易日
                                step = (1.0 + float(pred22_adj)) ** (1.0 / 22.0) - 1.0
                                daily_mult = np.ones(22) * (1.0 + step)
                                price_path = last_close * np.cumprod(daily_mult)
                                price_path_df = pd.DataFrame({'date': bdates, 'price_pred': price_path})
                            except Exception as _e:
                                logging.warning(f"[{symbol}] 生成价格预测路径失败：{_e}")
                                price_path_df = None

                            # 写入 Excel
                            try:
                                with pd.ExcelWriter(策略输出路径, engine='openpyxl', mode='a', if_sheet_exists='replace') as w:
                                    pred_df.to_excel(w, sheet_name='预测22D', index=False)
                                    if price_path_df is not None:
                                        price_path_df.to_excel(w, sheet_name='价格预测22D路径', index=False)
                            except Exception as e:
                                logging.warning(f"[{symbol}] 写入预测22D 工作表失败，回退 CSV: {e}")
                                pred_df.to_csv(策略输出路径.replace('.xlsx', '_预测22D.csv'), index=False, encoding='utf-8-sig')
                                if price_path_df is not None:
                                    price_path_df.to_csv(策略输出路径.replace('.xlsx', '_价格预测22D路径.csv'), index=False, encoding='utf-8-sig')

                            logging.info(
                                f"[{symbol}] 预测22D: raw={pred22_raw:.4f}, adj={pred22_adj:.4f}, bias={bias:.4f}, "
                                f"last_close={last_close:.4f}, price_raw={price_pred_raw:.4f}, price_adj={price_pred_adj:.4f}"
                            )

                        else:
                            logging.warning(f"[{symbol}] 预测值无效，跳过写入")
                            
                    except Exception as e:
                        logging.warning(f"[{symbol}] 偏差校正失败: {e}")
                else:
                    logging.info(f"[{symbol}] 所有预测函数都失败，跳过预测22D")
                    
        except Exception as e:
            logging.warning(f"[{symbol}] 预测22D 写入失败（忽略，不影响主流程）：{e}")
            # 记录详细的错误信息用于调试
            logging.debug(f"[{symbol}] 预测22D 错误详情: {traceback.format_exc()}")
    else:
        logging.info(f"[{symbol}] PREDICT22D_ON=0，跳过轻量Transformer预测22D")

    # 当次 run 产物（CSV）
    run_sym_dir = ARTI_DIR / symbol
    run_sym_dir.mkdir(parents=True, exist_ok=True)
    最佳交易记录_df.to_csv(run_sym_dir / "trades_this_run.csv", index=False, encoding="utf-8-sig")
    trades_hist = 最佳交易记录_df.copy()
    trades_hist["run_id"] = RUN_ID; trades_hist["run_date"] = RUN_DATE
    trades_hist["run_month"] = RUN_MONTH; trades_hist["symbol"] = symbol
    _append_rows_csv(trades_hist.to_dict(orient="records"), (HISTORY_DIR / symbol / "trades_history.csv"))
    # 显式释放 GPU/内存（长期运行更稳）
    try:
        del bank
    except Exception:
        pass
    try:
        del surrogate
    except Exception:
        pass
    try:
        if torch.cuda.is_available():
            torch.cuda.empty_cache()
    except Exception:
        pass

# ============================ GPU 进程：串行粗寻优 ============================

def run_coarse_on_gpu(symbol: str, feather_path: str, 开始日期: str, 结束日期: str) -> Dict[str, Tuple[float,float]]:
    # === 获取全局锁 ===
    # 注意：在并行环境下，GPU_LOCK 会通过 _init_worker 注入到全局变量
    global GPU_LOCK
    got_lock = False
    
    try:
        # 尝试获取锁。如果 GPU_LOCK 存在（并行模式），则加锁；否则（单机调试）忽略
        if 'GPU_LOCK' in globals() and GPU_LOCK is not None:
            logging.info(f"[{symbol}] 等待 GPU 锁...")
            GPU_LOCK.acquire()
            got_lock = True
            logging.info(f"[{symbol}] 获得 GPU 锁，开始训练/推理...")
        try:
            torch.set_num_threads(1)  # 限制 GPU 进程的 CPU 占用
        except Exception:
            pass

        df = feather.read_feather(feather_path)
        df['Date'] = pd.to_datetime(df['Date'])
        df = df.set_index('Date').sort_index()
        ext_start = pd.to_datetime(开始日期) - pd.DateOffset(months=6)
        df = df.loc[ext_start: pd.to_datetime(结束日期)]

        surrogate_path = (ARTI_DIR / "coarse" / f"{symbol}_surrogate.pt").as_posix()

        coarse_bounds = transformer_coarse_search(df, save_model_path=surrogate_path)

        _bounds_row = {
            "run_id": RUN_ID, "run_date": RUN_DATE, "run_month": RUN_MONTH, "symbol": symbol,
            "short_ma_lo": coarse_bounds["short_ma"][0],   "short_ma_hi": coarse_bounds["short_ma"][1],
            "long_ma_lo":  coarse_bounds["long_ma"][0],    "long_ma_hi":  coarse_bounds["long_ma"][1],
            "short_vwap_lo": coarse_bounds["short_vwap"][0], "short_vwap_hi": coarse_bounds["short_vwap"][1],
            "long_vwap_lo":  coarse_bounds["long_vwap"][0],  "long_vwap_hi":  coarse_bounds["long_vwap"][1],
            "threshold_lo":   coarse_bounds["threshold"][0],  "threshold_hi":   coarse_bounds["threshold"][1],
            "stop_loss_N1_lo": coarse_bounds["stop_loss_N1"][0], "stop_loss_N1_hi": coarse_bounds["stop_loss_N1"][1],
            "stop_loss_N2_lo": coarse_bounds["stop_loss_N2"][0], "stop_loss_N2_hi": coarse_bounds["stop_loss_N2"][1],
            "take_profit_N1_lo": coarse_bounds["take_profit_N1"][0], "take_profit_N1_hi": coarse_bounds["take_profit_N1"][1],
        }
        _append_rows_csv([_bounds_row], (HISTORY_DIR / symbol / "coarse_bounds_history.csv"))

        return coarse_bounds
    finally:
        if got_lock:
            GPU_LOCK.release()
            logging.info(f"[{symbol}] 释放 GPU 锁")

def gpu_worker(jobs: List[Tuple[str, str, str, str]], cpu_job_q):
    try:
        maybe_seed()
        for symbol, feather_path, 开始日期, 结束日期 in jobs:
            try:
                logging.info(f"[GPU] Coarse search for {symbol} …")
                bounds = run_coarse_on_gpu(symbol, feather_path, 开始日期, 结束日期)
                # 避免阻塞过久，设置一个合理超时（比如 300 秒）
                cpu_job_q.put((symbol, feather_path, bounds), timeout=300)
                logging.info(f"[GPU] Done {symbol}, bounds ready → queue")
            except torch.cuda.OutOfMemoryError as e:  # 专门处理 OOM
                logging.error(f"[GPU] {symbol} OOM: {e}")
                try:
                    if torch.cuda.is_available():
                        torch.cuda.empty_cache()
                except Exception:
                    pass
                # 立刻改走 CPU（用原始边界预跑）
                try:
                    cpu_job_q.put((symbol, feather_path, PARAM_BOUNDS), timeout=60)
                except Exception:
                    pass
                continue
            except Exception as e:
                logging.exception(f"[GPU] {symbol} failed")
                # 发生 GPU 或 CUDA 相关异常时，直接让 CPU 评估接手
                try:
                    if ("CUDA" in str(e).upper()) or (TORCH_AVAILABLE and torch.cuda.is_available()):
                        cpu_job_q.put((symbol, feather_path, PARAM_BOUNDS), timeout=60)
                except Exception:
                    pass
                continue
    finally:
        # 无论如何都发终止信号，防止主进程一直阻塞在 get()
        try:
            cpu_job_q.put(None, timeout=60)
        except Exception:
            pass

# [TAG:WF] 月度 Walk-Forward（{16,18,20,22,24} 训练窗→当月最优→次月接管旧仓）
# [TAG:PARAM_PICKER] 五个训练窗的评分逻辑
# [TAG:CARRY] 跨月承接仓位 & 接管参考价
def run_wf_for_symbol(symbol: str, feather_path: str, 开始日期: str, 结束日期: str):
    """月度 WF：对 {16,18,20,22,24} 训练窗各自寻优→选最优参数；次月承接旧仓位并用新参数接管。"""
    from pyarrow import feather as _feather
    df_all = _feather.read_feather(feather_path)
    df_all['Date'] = pd.to_datetime(df_all['Date'])
    数据 = df_all.set_index('Date').sort_index()

    start_dt = pd.to_datetime(开始日期).normalize()
    end_dt   = pd.to_datetime(结束日期).normalize()
    month_starts = pd.date_range(start_dt.replace(day=1),
                                 end_dt.replace(day=1),
                                 freq='MS')

    CANDS = CV_TRAIN_MONTHS_CAND if (isinstance(CV_TRAIN_MONTHS_CAND, list) and CV_TRAIN_MONTHS_CAND) else [16,20,24]

    combined_trades = []
    monthly_segments = []

    # —— 承接状态 —— 
    carry_pos = 0
    last_prev_close = None

    for ms in month_starts:
        val_s = max(ms, start_dt)
        val_e = min(ms + pd.offsets.MonthEnd(0), end_dt)
        if val_s > val_e:
            continue

        # 月首日前一交易日的收盘价（用来做“接管参考价”）
        prev_day = 数据.index[数据.index < val_s]
        if len(prev_day) > 0:
            last_prev_close = float(数据.loc[prev_day[-1], 'Close'])

        # —— 1) 五个训练窗分别寻优并评分 —— 
        best_params = None
        best_score  = -1e18
        best_tm     = None

        for tm in CANDS:
            tr_e = val_s - pd.Timedelta(days=1)
            tr_s = tr_e - pd.DateOffset(months=int(tm)) + pd.Timedelta(days=1)
            if tr_s < 数据.index.min() or tr_e <= tr_s:
                continue

            # 粗寻优+GA（仅训练窗，干跑拿参数）
            coarse_bounds = run_coarse_on_gpu(symbol, feather_path, str(tr_s.date()), str(tr_e.date()))
            params_tm = run_ga_on_cpu(symbol, feather_path, coarse_bounds,
                                      str(tr_s.date()), str(tr_e.date()), dry_run=True)
            if not params_tm:
                continue

            # 训练窗打分：月均收益/回撤 + 频率对称正则
            res_tm = 以固定参数回测(数据, params_tm, str(tr_s.date()), str(tr_e.date()))
            avg_ret = float(res_tm.get('验证期平均收益率_含浮盈亏', 0.0))
            mdd_abs = float(res_tm.get('验证期最大回撤_含浮盈亏', 0.0))
            tpy, med_hold, _ = 计算交易频率指标(res_tm.get('详细交易记录', []), str(tr_s.date()), str(tr_e.date()))
            # 对称频率正则：偏离目标值都会降分
            reg_turn = REG_TURNOVER * abs((tpy or 0.0) - TPY_TARGET) / max(1.0, TPY_TARGET)
            score = (avg_ret / (mdd_abs + 1e-6)) - (REG_PARAM_L2 * _param_complexity(*params_tm[:5])) - reg_turn

            if score > best_score:
                best_score, best_params, best_tm = score, params_tm, tm

        if best_params is None:
            logging.warning(f"[WF][{symbol}] {val_s.date()} 未找到有效训练窗，跳过该月")
            continue

        # —— 2) 用最优参数仅评估【验证月】，并承接旧仓位 —— 
        res = 以固定参数回测(
            数据, best_params, str(val_s.date()), str(val_e.date()),
            init_position=int(carry_pos),
            takeover_reset=True if (carry_pos > 0) else False,
            carry_price=last_prev_close
        )
        seg = res['策略数据'].loc[val_s:val_e].copy()
        if not seg.empty:
            monthly_segments.append(seg)
        td = res.get('详细交易记录', [])
        if td:
            td_df = pd.DataFrame(td)
            td_df['日期'] = pd.to_datetime(td_df['日期'], errors='coerce')
            td_df = td_df[(td_df['日期'] >= val_s) & (td_df['日期'] <= val_e)].copy()
            if not td_df.empty:
                td_df['wf_train_start'] = (val_s - pd.DateOffset(months=int(best_tm))).date()
                td_df['wf_train_end']   = (val_s - pd.Timedelta(days=1)).date()
                td_df['wf_params'] = [best_params]*len(td_df)
                combined_trades.append(td_df)

        # —— 3) 更新承接仓位：以当月最后一天的“持仓”作为下月月初开盘前的仓位 —— 
        if not seg.empty and '持仓' in seg.columns:
            carry_pos = float(seg['持仓'].iloc[-1])
        else:
            carry_pos = 0.0

        logging.info(f"[WF][{symbol}] {val_s.date()} 完成（最优训练窗={best_tm}个月；承接到下月仓位={carry_pos})")

    # —— 输出 WF 合并结果 —— 
    out_dir = SCRIPT_DIR
    if monthly_segments:
        strat_df = pd.concat(monthly_segments).sort_index()
        try:
            strat_df.to_excel((out_dir / f"{symbol}_WF_策略数据.xlsx").as_posix(), index=True)
        except Exception as e:
            logging.warning(f"[WF][{symbol}] 写 WF_策略数据.xlsx 失败，回退 CSV: {e}")
            strat_df.to_csv((out_dir / f"{symbol}_WF_策略数据.csv").as_posix(), index=True, encoding="utf-8-sig")
    if combined_trades:
        trades_df = pd.concat(combined_trades, ignore_index=True)
        try:
            trades_df.to_excel((out_dir / f"{symbol}_WF_最佳交易记录.xlsx").as_posix(), index=False)
        except Exception as e:
            logging.warning(f"[WF][{symbol}] 写 WF_最佳交易记录.xlsx 失败，回退 CSV: {e}")
            trades_df.to_csv((out_dir / f"{symbol}_WF_最佳交易记录.csv").as_posix(), index=False, encoding="utf-8-sig")

# ============================ 汇总与管道主控 ============================

def 汇总年度收益(数据文件夹: str):
    年度收益列表 = []

    for root, _, files in os.walk(数据文件夹):
        for f in files:
            # 1) 优先：最佳交易记录
            if f.endswith('_最佳交易记录.xlsx'):
                p = os.path.join(root, f)
                sym = f.replace('_最佳交易记录.xlsx', '')
                try:
                    df = pd.read_excel(p)
                    if '日期' in df.columns:
                        df['日期'] = pd.to_datetime(df['日期'], errors='coerce')
                        if '利润' not in df.columns:
                            df['利润'] = 0.0
                        tmp = df.dropna(subset=['日期']).copy()
                        tmp['年份'] = tmp['日期'].dt.year
                        grp = tmp.groupby('年份')['利润'].sum()
                        for 年份, 收益值 in grp.items():
                            年度收益列表.append({'股票': sym, '年份': int(年份), '年度收益': float(收益值)})
                        continue  # 已汇总则不必用策略数据回退
                except Exception as e:
                    logging.warning(f"读取交易记录失败 {p}: {e}")

            # 2) 回退：策略数据（用"每日利润"按索引年份汇总）
            if f.endswith('_策略数据.xlsx'):
                p = os.path.join(root, f)
                sym = f.replace('_策略数据.xlsx', '')
                try:
                    df = pd.read_excel(p, index_col=0)
                    df.index = pd.to_datetime(df.index, errors='coerce')
                    df = df[~df.index.isna()].copy()
                    if '每日利润' in df.columns:
                        grp = df.groupby(df.index.year)['每日利润'].sum()
                        for 年份, 收益值 in grp.items():
                            年度收益列表.append({'股票': sym, '年份': int(年份), '年度收益': float(收益值)})
                except Exception as e:
                    logging.warning(f"读取策略数据失败 {p}: {e}")

    年度收益_df = pd.DataFrame(年度收益列表, columns=['股票','年份','年度收益'])
    年度收益输出路径 = os.path.join(数据文件夹, '年度收益.xlsx')
    年度收益_df.to_excel(年度收益输出路径, index=False)
    logging.info(f"年度收益汇总保存到 {年度收益输出路径}（{len(年度收益_df)} 行）")

# ============================ 并行计算包装器 ============================

def _init_worker(gpu_lock, slots_per_stock):
    """
    子进程初始化：
    1. 接收 GPU 锁
    2. 动态调整当前进程内的全局 N_JOBS，避免 CPU 爆炸
    """
    global GPU_LOCK, N_JOBS
    GPU_LOCK = gpu_lock
    
    # 动态调整：总核数 / 并行股票数
    # 比如 24 核跑 4 个股票，每个股票内部 GA 分配 6 个核
    if slots_per_stock > 0:
        N_JOBS = max(1, int(slots_per_stock))
    
    # 强制设置环境变量，防止 PyTorch/Numpy 在子进程内再次自动并行导致死锁
    os.environ["OMP_NUM_THREADS"] = "1"
    os.environ["MKL_NUM_THREADS"] = "1"

def process_stock_task(args):
    """
    单个股票的处理逻辑
    修正：移除了外部显式加锁，完全依赖 run_coarse_on_gpu 内部的锁机制，
    避免双重加锁导致的死锁，同时消除了重复运行粗筛的低效。
    """
    sym, feather_path, start_date, end_date, wf_on = args
    
    try:
        # 1. 无论 WF 还是 GA，都直接调用逻辑
        # 涉及 GPU 训练的部分（run_coarse_on_gpu）会在内部自动抢锁/释放锁
        # 涉及 CPU 密集的部分（run_ga_on_cpu / run_wf）会在释放锁后并行跑
        
        if wf_on:
            logging.info(f"[Parallel] {sym} 开始 Walk-Forward (CPU={N_JOBS})...")
            run_wf_for_symbol(sym, feather_path, start_date, end_date)
        else:
            logging.info(f"[Parallel] {sym} 开始粗筛 + GA (CPU={N_JOBS})...")
            
            # A. 粗筛 (内部会自动加锁训练，或者读取缓存)
            # 这一步只运行一次，获取边界
            cb = run_coarse_on_gpu(sym, feather_path, start_date, end_date)
            
            # B. GA 寻优 (CPU 密集，无锁并行)
            run_ga_on_cpu(sym, feather_path, cb, start_date, end_date, dry_run=False)
            
        return f"{sym} Success"
        
    except Exception as e:
        logging.error(f"[Parallel] {sym} 处理失败: {e}\n{traceback.format_exc()}")
        return f"{sym} Failed: {e}"

# ============================ 修复嵌套并行报错的专用类 ============================
import multiprocessing.pool

class NoDaemonProcess(multiprocessing.Process):
    """一个实际上不是守护进程的进程类，允许它创建子进程"""
    def _get_daemon(self):
        return False
    def _set_daemon(self, value):
        pass
    daemon = property(_get_daemon, _set_daemon)

class NoDaemonPool(multiprocessing.pool.Pool):
    """使用非守护进程的进程池"""
    def Process(self, *args, **kwds):
        proc = super(NoDaemonPool, self).Process(*args, **kwds)
        proc.__class__ = NoDaemonProcess
        return proc
# ==============================================================================

def pipeline_main(数据文件夹: str, 开始日期: str, 结束日期: str):
    from datetime import datetime
    current_date = datetime.now().date()
    try:
        开始日期_dt = pd.to_datetime(开始日期).date()
        结束日期_dt = pd.to_datetime(结束日期).date()
    except Exception as e:
        logging.error(f"日期格式错误: {e}")
        return
    if 结束日期_dt > current_date:
        logging.error(f"错误：结束日期 {结束日期} 不能超过当前日期 {current_date}")
        return
    if 开始日期_dt > 结束日期_dt:
        logging.error(f"错误：开始日期 {开始日期} 不能晚于结束日期 {结束日期}")
        return

    # 启动前清理
    prune_old_runs(SCRIPT_DIR)

    # 1) 预处理
    xlsx_list = []
    for f in os.listdir(数据文件夹):
        if f.lower().endswith(".xlsx"):
            xlsx_list.append(os.path.join(数据文件夹, f))
    
    # 排除非股票文件 (最佳交易记录等)
    xlsx_list = [x for x in xlsx_list if "_最佳交易记录" not in x and "_策略数据" not in x and "年度收益" not in x]

    if not xlsx_list:
        logging.error(f"目录内未找到股票 .xlsx：{数据文件夹}")
        return

    # 准备任务列表
    tasks = []
    logging.info("正在预处理数据 (Feather转换)...")
    for xp in tqdm(xlsx_list, desc="预处理数据"):
        try:
            fpath = prepare_df_feather(xp, cutoff_date=结束日期)
            sym = Path(xp).stem
            tasks.append((sym, fpath, 开始日期, 结束日期, WF_ON))
        except Exception as e:
            logging.warning(f"预处理失败 {xp}: {e}")

    if not tasks:
        logging.error("没有有效的任务。")
        return

    # === 并行配置优化 (针对 AMD 9950X + RTX 5080) ===
    # 9950X 物理16核/逻辑32线程。
    # 策略：增加股票并行度，让 GPU 始终有活干；限制单只股票内部线程，减少上下文切换。
    
    # 建议并行处理 6 只股票 (利用 5080 的大显存)
    default_parallel = 6
    PARALLEL_STOCKS = int(os.environ.get("PARALLEL_STOCKS", str(default_parallel)))
    
    TOTAL_CORES = multiprocessing.cpu_count()
    # 预留 4 个线程给 OS 和 GPU 驱动，剩下的平分给各股票
    SLOTS_PER_STOCK = max(1, (TOTAL_CORES - 4) // PARALLEL_STOCKS)

    logging.info(f"=== 启动并行处理: 同时处理 {PARALLEL_STOCKS} 只股票 ===")
    logging.info(f"=== CPU 资源分配: 每只股票分配 {SLOTS_PER_STOCK} 个核心 (Total: {TOTAL_CORES}) ===")
    logging.info(f"=== GPU 并发策略: 允许 {min(PARALLEL_STOCKS, 4)} 个进程同时访问 RTX 5080 ===")

    # 使用 Manager 管理 GPU 锁
    with Manager() as manager:
        # 【关键修改】使用信号量 Semaphore 代替 Lock
        # RTX 5080 16G 显存非常充裕，允许 4 个进程同时进行 GPU 推理/训练
        # 注意：不要超过 PARALLEL_STOCKS
        gpu_concurrency = min(PARALLEL_STOCKS, 4) 
        gpu_lock = manager.Semaphore(gpu_concurrency)
        
        # 启动进程池
        with NoDaemonPool(processes=PARALLEL_STOCKS, initializer=_init_worker, initargs=(gpu_lock, SLOTS_PER_STOCK)) as pool:
            results = pool.map(process_stock_task, tasks)

    # 打印结果摘要
    success_cnt = sum(1 for r in results if "Success" in r)
    logging.info(f"=== 并行处理结束: 成功 {success_cnt}/{len(tasks)} ===")

    # 3) 汇总年度收益
    try:
        汇总年度收益(数据文件夹)
    except Exception as e:
        logging.warning(f"年度收益汇总失败：{e}")

    prune_old_runs(SCRIPT_DIR)

# ========= [TAG:LOCATOR] 代码定位器（不影响主流程） =========
import inspect, os, re, textwrap

def _print_block(title, src, ctx=28):
    lines = src.splitlines()
    head = "\n".join(lines[:ctx])
    print(f"\n=== {title} ===\n{head}\n...")

def show_where(key: str, context: int = 28):
    key = (key or "").upper()
    here = os.path.abspath(__file__)

    # 映射：常用KEY -> 对应对象 或 特殊查找
    table = {
        "PARAMS": ("GLOBAL", r"^\s*PARAM_BOUNDS\s*=", None),
        "COARSE_CFG": ("GLOBAL", r"^\s*COARSE_SAMPLE_N\s*=", None),
        "CV_CONFIG": ("GLOBAL", r"^\s*CV_ON\s*=", None),
        "EARLY_STOP": ("GLOBAL", r"^\s*PATIENCE\s*=", None),
        "HV_STOP": ("GLOBAL", r"^\s*HV_STOP_ON\s*=", None),
        "PNL": ("FUNC", "_mtm_pnl", None),
        "ENTRY_EXIT": ("FUNC", "应用策略", None),
        "STOPS": ("FUNC", "应用策略", r"止损|止盈"),
        "COOLDOWN": ("FUNC", "应用策略", r"COOLDOWN_DAYS|MAX_HOLD_DAYS"),
        "BACKTEST": ("FUNC", "回测组合", None),
        "EVAL": ("FUNC", "评估个体", None),
        "GA": ("FUNC", "run_ga_on_cpu", None),
        "GPU_APPROX": ("FUNC", "gpu_approx_fitness", None),
        "GPU_BANK": ("FUNC", "build_gpu_indicator_bank", None),
        "SURROGATE_LOAD": ("FUNC", "run_ga_on_cpu", r"surrogate_path|TabTransformer"),
        "COARSE": ("FUNC", "transformer_coarse_search", None),
        "WF": ("FUNC", "run_wf_for_symbol", None),
        "PARAM_PICKER": ("FUNC", "run_wf_for_symbol", r"CANDS|best_params|best_tm"),
        "CARRY": ("FUNC", "run_wf_for_symbol", r"carry_pos|carry_price"),
        "PREDICT22D": ("FUNC", "predict_next_22d_return", None),
        "BIASCORR": ("FUNC", "bias_correct", None),
    }

    if key in ("LIST", "HELP", ""):
        print("可用KEY：\n  " + "\n  ".join(sorted(table.keys())))
        return

    mode, target, sub = table.get(key, (None, None, None))
    if mode is None:
        print(f"未识别的KEY：{key}。可用：LIST")
        return

    with open(here, "r", encoding="utf-8") as f:
        code = f.read()

    if mode == "GLOBAL":
        m = re.search(sub or target, code, flags=re.M)
        if not m:
            print(f"[{key}] 未找到全局片段：{target}")
            return
        _print_block(f"{key} @ {here}:{m.start()}", code[m.start():], ctx=context)
    else:
        # 按函数名找源码块
        obj = globals().get(target)
        if obj is None:
            print(f"[{key}] 未找到函数：{target}")
            return
        try:
            src = inspect.getsource(obj)
            if sub:
                # 如果提供子模式，只给子段上下文
                mm = re.search(sub, src)
                if mm:
                    start = max(0, mm.start() - 200)
                    src = src[start:]
            _print_block(f"{key} -> {target}", src, ctx=context)
        except OSError:
            print(f"[{key}] 读取源码失败（可能被编译包装）")

# 把 --where 集成到命令行（与现有 argparse 共存）
if __name__ == "__main__":
    try:
        _ap = argparse.ArgumentParser(add_help=False)
        _ap.add_argument("--where", nargs="?", const="LIST", help="显示关键代码位置；例如 --where WF")
        _ap.add_argument("--context", type=int, default=28, help="显示的上下文行数")
        _args, _unknown = _ap.parse_known_args()
        if _args.where:
            show_where(_args.where, _args.context)
            sys.exit(0)
    except Exception:
        pass
# ========= [TAG:LOCATOR] 结束 =========

# ============================ 入口 ============================
if __name__ == '__main__':
    try:
        maybe_seed()
        # === 环境检查 ===
        print("=== 程序启动检查 ===")
        prune_old_runs(SCRIPT_DIR)
        print(f"Python 版本: {sys.version}")
        print(f"工作目录: {os.getcwd()}")
        print(f"脚本目录: {SCRIPT_DIR}")
        
        # 检查数据文件
        data_files = [f for f in os.listdir(SCRIPT_DIR) if f.endswith('.xlsx') and not any(k in f for k in ['_最佳交易记录','_策略数据','_best_trades','年度收益','建仓资金汇总'])]
        if not data_files:
            print(f"警告: 在目录 {SCRIPT_DIR} 中未找到任何数据文件 (.xlsx)")
            print("请确保数据文件存在于脚本同一目录中")
        else:
            print(f"找到 {len(data_files)} 个数据文件")
            for f in data_files[:5]:  # 只显示前5个
                print(f"  - {f}")
            if len(data_files) > 5:
                print(f"  ... 还有 {len(data_files) - 5} 个文件")
        
        # Windows 上多进程用 spawn，避免 DLL 问题
        try:
            multiprocessing.set_start_method('spawn', force=True)
            print("多进程模式: spawn")
        except RuntimeError:
            print("多进程模式: 默认")
            pass

        print("\n=== 开始运行 ===")
        
        # 无人值守 / CI 模式：环境变量控制；否则走交互
        AUTO = os.environ.get("PIPE_AUTO", "0") == "1" or (hasattr(sys.stdin, "isatty") and not sys.stdin.isatty())
        if AUTO:
            KEEP_FULL_RUN = os.environ.get("PIPE_KEEP_FULL", "0") == "1"
            数据文件夹 = os.environ.get("PIPE_DATA_DIR", str(SCRIPT_DIR))
            开始日期   = os.environ.get("PIPE_START", "2024-01-01")
            结束日期   = os.environ.get("PIPE_END",   "2025-08-08")
            logging.info(f"AUTO 模式: KEEP_FULL_RUN={KEEP_FULL_RUN}, 数据文件夹={数据文件夹}, 开始={开始日期}, 结束={结束日期}")
        else:
            # 是否保留完整运行过程
            try:
                ans = input("是否保留完整运行过程 (Y/N)? ").strip().lower()
                KEEP_FULL_RUN = (ans == "y")
                if not KEEP_FULL_RUN:
                    logging.warning("本次仅保留每只个股的【策略数据.xlsx】与【最佳交易记录.xlsx】（保存在当前脚本目录）。运行结束后将清理 run_artifacts/，history_logs/ 保留。")
            except (EOFError, KeyboardInterrupt):
                print("\n使用默认设置: 不保留完整运行过程")
                KEEP_FULL_RUN = False

            数据文件夹 = str(SCRIPT_DIR)
            # 获取日期输入
            try:
                开始日期 = input("输入回测开始日期 (YYYY-MM-DD): ").strip()
                if not 开始日期:
                    开始日期 = "2024-01-01"
                    print(f"使用默认开始日期: {开始日期}")
            except (EOFError, KeyboardInterrupt):
                开始日期 = "2024-01-01"
                print(f"使用默认开始日期: {开始日期}")
            try:
                结束日期 = input("输入回测结束日期 (YYYY-MM-DD): ").strip()
                if not 结束日期:
                    结束日期 = "2025-08-08"
                    print(f"使用默认结束日期: {结束日期}")
            except (EOFError, KeyboardInterrupt):
                结束日期 = "2025-08-08"
                print(f"使用默认结束日期: {结束日期}")

            # 交互设置优化目标（可回车跳过，用默认/环境变量）
            try:
                _opt = input("优化目标 [1=最大收益 / 2=最小最大回撤]（回车=默认1或取OPT_MODE环境变量）: ").strip()
                if _opt in ("1", "2"):
                    OPT_MODE = int(_opt)
                    os.environ["OPT_MODE"] = _opt
                    print(f"优化目标已设置为: {OPT_MODE}")
            except (EOFError, KeyboardInterrupt):
                pass

        logging.info("=== Pipeline start: GPU 预筛 + GPU近似 + NSGA-II ===")
        pipeline_main(数据文件夹, 开始日期, 结束日期)

        # 若不保留完整运行过程，清理中间产物（不影响已写到当前脚本目录下的xlsx）
        try:
            if not KEEP_FULL_RUN:
                if AUTO:
                    logging.info("AUTO 模式下由外部 runner 负责归档/清理，跳过 run_artifacts/history_logs 清理。")
                else:
                    if ARTI_DIR.exists():
                        logging.info(f"正在删除中间产物目录：{ARTI_DIR}")
                        shutil.rmtree(ARTI_DIR, ignore_errors=True)
                    logging.info("已完成 run_artifacts/ 的清理，history_logs/ 保留。")
        except Exception as e:
            logging.error(f"清理中间产物失败：{e}")

        logging.info("=== Pipeline done ===")
        # 完成后再清一次（避免上一 run 遗留）
        prune_old_runs(SCRIPT_DIR)
        
    except KeyboardInterrupt:
        print("\n程序被用户中断")
        logging.info("程序被用户中断")
    except Exception as e:
        print(f"\n程序运行出错: {e}")
        logging.error(f"程序运行出错: {e}")
        traceback.print_exc()
        
        # 提供错误解决建议
        print("\n=== 错误解决建议 ===")
        if "fast_eval" in str(e):
            print("1. 确保 fast_eval.py 文件存在于同一目录")
            print("2. 或者安装所需的依赖库")
        elif "torch" in str(e):
            print("1. 安装 PyTorch: pip install torch")
            print("2. 如果使用 GPU，确保安装了 CUDA 版本的 PyTorch")
        elif "deap" in str(e):
            print("1. 安装 DEAP 库: pip install deap")
        elif "pyarrow" in str(e):
            print("1. 安装 PyArrow: pip install pyarrow")
        elif "tab_transformer" in str(e):
            print("1. 安装 TabTransformer: pip install tab-transformer-pytorch")
        
        print("\n如果问题持续存在，请检查:")
        print("1. Python 环境是否正确")
        print("2. 所有依赖库是否已安装")
        print("3. 数据文件是否存在且格式正确")
        sys.exit(1)
