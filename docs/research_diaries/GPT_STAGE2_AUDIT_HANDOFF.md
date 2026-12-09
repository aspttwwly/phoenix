# GPT 接替审阅与红队审计无损交接手册（Stage 2 · 契约 v6）

> **用途**：供明日（Day 5，2026-12-10）起由 **GPT**（或任意跨家族模型）无缝接替本项目的 Bermuda 交付物审阅、独立物理复算、Phoenix 确定性验真、画布/台账同步与 Day 5 研发日记续写。读完本手册即可零上下文损失直接开工。

---

## 1. 核心工作区与系统坐标

| 项目 | 绝对路径 / 标识符 |
|---|---|
| Phoenix 仓库与分支 | `D:\AI_APP\model_committee_v291` · Git 分支 `studio-research-2026-11`（远端 `origin`） |
| Phoenix 实时服务 | `http://127.0.0.1:8788/studio` · API 前缀 `http://127.0.0.1:8788/api/collaboration/studio` |
| 射流蒙皮项目 `quest_id` | `qst_e5e9a8c495b94525b7f39808e460fcc7`（当前契约 **`v6`** · Stage 2 · 8 项硬约束） |
| Bermuda 产出目录（读入） | `D:\AI_APP\02_分布式射流蒙皮可控姿态力矩\Bermuda\`（含 `状态 S1–S5.md`、`结论报告 V1.md`、`共识池/#1–#13`） |
| Phoenix 指导包目录（写出） | `D:\AI_APP\02_分布式射流蒙皮可控姿态力矩\Phoenix_to_Bermuda\`（已发 `phoenix_day5_bermuda_steering.md` 与 `phoenix_day5_bermuda_chat.txt`） |
| 全流程研发日记（同步面板） | `D:\AI_APP\model_committee_v291\docs\research_diaries\分布式射流蒙皮研发日记.md` |
| Python 解释器 | `C:\Users\roywa\AppData\Local\Programs\Python\Python311\python.exe` |

### 不可逾越的操作禁区
1. **严格只读禁区**：绝不修改 `D:\quant_stock`、`D:\AI_APP\Inverse_Designed_Platform` 或 Sealed Pool 3。
2. **本地离线协作**：严禁试图联网直连阿里百慕大；只通过本地目录读写文件并经由 Phoenix 互证接口入库/导出。
3. **禁止开启定时自动化**：不要私自启用 `jetskin-daily-research-diary` 等定时任务。

---

## 2. 截至 Day 4 收官的已锁死物理事实（不可逆基线）

- **终极航空愿景**：面向**无垂尾隐身构型**（取消垂直尾翼提供偏航控制 + 辅助水平尾翼减小机动偏转角降 RCS），地面滑跑/抬轮无隐身考核交由起落架+差动推力+大偏转平尾，**射流蒙皮主战场为离地后有来流阶段（$V_\infty \ge V_{\text{LOF}}$）的间接气动环量放大**。
- **已证伪/封存的死路（`#5/#6/#8/#9/#10/#13`）**：
  - 纯封闭 ZNMF 在 `q_diss <= 500 W/m²` 下推力密度天花板被 `#13` 锁死在 **`0.80–8.31 Pa`**（11 km 独立复算 `7.26 Pa < 10 Pa`），**彻底无法冲击 Tier-1（`10–30 Pa`）与 Tier-2（`115–285 Pa`）**；台架基准 `G.1`（`h=10 mm, 88.62 µN, 0.142 Pa`）在 Phoenix 判 `RE_ESTIMATE (62.0)`，仅作 Round-1/2 台架归档。
  - 无源 $N \ge 2$ 级串联（`#8`）、无源多级引射（`#10`）、无源单点 RDE 环（`#9`）均已数学证伪封存；外凸挡板（如 Kordík `3.3 mm` 板）违背隐身齐平红线禁止采用；封闭腔唯一保留几何红利为**出口倒圆唇缘**（$C_d: 0.6 \to 0.95 \Rightarrow \bar{F}\times 1.824$）。
- **Day 4 红队抓出的 `G.2` 致命陷阱（Stage 2 升级动因）**：
  - Bermuda 的 `G.2` 在 Phoenix 判 `FAIL_CLOSED (-50.0)`（缺失 `low_end_continuity`）；
  - 且 `G.2` 在海平面不可压缩设定下仅取 `Δp_b = 1.0 kPa` 低压头，被迫以 **`3.72 kg/(s·m²)`** 换取 `144.2 Pa` → `4 m²` 需 **`14.88 kg/s`（占 11 km 引擎气量 `25%–40%`）**，且 `10 mm` 蒙皮内导气飙至 **`310 m/s`（`Ma = 0.90` 严重拥塞）**。
- **Stage 2（Day 5 · 契约 `v6`）核心方案**：
  - **主能量通路（`M2`）**：`11 km / Ma 0.85`（$p_\infty = 22.632\text{ kPa}$，$T_\infty = 216.65\text{ K}$，$\rho_\infty = 0.3639\text{ kg/m}^3$，$q_\infty = 11.448\text{ kPa}$）涡扇**冷外涵道可压缩引气**（$\text{PR} = p_{0b}/p_\infty \in [2.2, 3.0]$，$T_{0b} \approx +3^\circ\text{C}\sim +33^\circ\text{C}$ 低温免隔热，$N^* = 1$）；理想基准下达成 `180 Pa` 仅需 `0.47–0.57 kg/(s·m²)`（降 `6.5–8×`）、齐平缝 `0.30%–0.47%`、内流 `Ma = 0.17–0.27`、引擎功耗 `< 1%`。
  - **先导控流（`M2 × M3` 融合）**：低功耗压电/声学先导（`< 20 W/m²`, `TI < 0.05`）驱动 **G.3 无活动件 Coanda 比例分流阀** vs **G.4 分布式高速开关微阀阵列**，重点攻克 `low_end_continuity >= 0.90`（含 5% 裕度需 `>= 0.945`）。

---

## 3. Day 5 接替审阅的 5 步标准红队审计流程（SOP）

### 第 1 步：通读 Bermuda Day 5 新交付物并对照 STOP 清单
检查 `D:\AI_APP\02_分布式射流蒙皮可控姿态力矩\Bermuda\` 下新增的状态报告、结论报告更新与共识池新条目（`#14+`），核查是否偷偷回退到海平面 `1 kPa` 低压头、纯 ZNMF 或外凸挡板。

### 第 2 步：独立 Python 物理复算（零盲信原则）
严禁轻信 Bermuda 报告里的数字！必须用独立 Python 逐项核验：
1. **11 km 可压缩冷涵道引气 + Fanno 摩阻压降**：验证喷口压比 $p_{0,\text{exit}}/p_\infty$（注意超过临界压比 `1.893` 会进入壅塞/欠膨胀，推力含 $(p_e - p_\infty)A_e$ 项！）、水力直径 $D_h \approx 2 h_{\text{net}}$ 在 `L = 1.0 m` 处的 Fanno 摩擦参数 $4 f L / D_h$ 引起的总压降与出口马赫数、`internal_duct_mach <= 0.35` 是否真实成立；
2. **引擎全账核验**：核验冲压动量阻力 $\dot{m} V_\infty$（$V_\infty = 250.81\text{ m/s}$）+ 风扇压缩功 $\dot{m} c_p T_{0\infty}[(p_{0b}/p_{0\infty})^{(\gamma-1)/\gamma}-1]/\eta_{\text{fan}}$ 与主发动机推力折损；
3. **Coanda 迟滞与待机漏气红队专查（极高价值抓漏点！）**：
   - 若 `G.3` 声称 `low_end_continuity >= 0.95`，核查其是否真正给出了附壁迟滞消除机理（通气口 vent / 分流楔）的定量模型，而不是拍脑袋假设线性比例；
   - **重点抓漏：待机零偏航状态下的持续引气损耗（`standby_bleed_leakage_pct`）**——若 Coanda 分流阀只是把气泄到中性口而上游不关断，直飞巡航时会白白浪费 3–5% 引擎气量！核查其与 `G.4` 数字开关阀阵列的巡航能耗权衡；
4. **耐压夹层重量核验**：在内部过压 `27–45 kPa`（`0.27–0.45 atm`）下，碳纤面板+隔栅+阀体总面密度是否真实 `<= 6.0 kg/m²`、`h <= 15.0 mm`。

### 第 3 步：运行 Phoenix `physics_envelope_v1` 确定性验真（契约 v6 · 8 项硬约束）
运行以下脚本对 Bermuda 交付的 `G.3` / `G.4` JSON spec 做确定性裁决（**必须全部 8 项必填且最小裕度 >= 5.0% 才能判 `GO`**）：

```powershell
@'
import json, urllib.request
from collaboration.studio_verifiers import verify_physics_envelope

qid = "qst_e5e9a8c495b94525b7f39808e460fcc7"
with urllib.request.urlopen(f"http://127.0.0.1:8788/api/collaboration/studio/quests/{qid}") as r:
    contract = json.loads(r.read().decode("utf-8"))["quest"]

# 将 Bermuda 交付的 G.3 / G.4 spec 填入此处执行验真
spec_g3 = {
    "architecture": "M2xM3_11km_cold_bleed_coanda_proportional_valve",
    "metrics": {
        "skin_thickness_mm": 0.0,
        "areal_density_kg_m2": 0.0,
        "avg_thrust_uN": 0.0,
        "skin_thrust_density_Pa": 0.0,
        "power_thermal_index": 0.0,
        "low_end_continuity": 0.0,
        "internal_duct_mach": 0.0,
        "bleed_mass_flux_kg_s_m2": 0.0,
    },
}
res = verify_physics_envelope(spec_g3, contract)
print(json.dumps(res, ensure_ascii=False, indent=2))
'@ | & 'C:\Users\roywa\AppData\Local\Programs\Python\Python311\python.exe' -
```

### 第 4 步：回写 Phoenix 后台（画布节点 + 共识记忆 + 互证台账）
1. 将确认的 `G.3`/`G.4` 节点、新共识（`#14+`）与红队审计卡片写入 Phoenix（可通过 `http://127.0.0.1:8788/api/collaboration/studio/...` 带 `X-Phoenix-CSRF` 写入，注意先 `GET /api/collaboration/session` 拿 CSRF Cookie）；
2. 将 Day 4 导出检查点 `xcp_afe98334a9f84b11`（`PENDING_VERIFICATION`）按实测核验后置绿 `CONFIRMED`，并登记 Day 5 入库与 Day 5→6 导出检查点（杜绝重复检查点）。

### 第 5 步：续写 Day 5 研发日记并提交推送
按既定四段式结构（1. Bermuda 做了什么；2. 我们做了什么；3. 核心数据、数学表达式与红队复算对比；4. 阶段结论与次日靶点）续写 `docs/research_diaries/分布式射流蒙皮研发日记.md`（同步更新顶部版本号、节点/记忆数与 Mermaid 流程图），`git add`、`git commit` 并推送至 `studio-research-2026-11`。

### 第 6 步（必附！）：生成 Day 6 反馈包时一并附上「双向吹吸同口径定量 PK」双分支指令
科学家已明确指定：**明日（Day 5→Day 6）给 Bermuda 发反馈时，必须一并附带以下双向吹吸（喷气 + 吸气协同，类比汽车后轮主动转向）同口径定量 PK 课题——即便当日额度不足以立即展开全量推导，也须指令 Bermuda 先在推理树上建立 `G.5a` 与 `G.5b` 两个正式子分支（凤凰画布已预先建好节点 `scnd_e4d230d950ba4c979ecc3dbdaac4aa39` 与 `scnd_785766aa3b944dbba00d20a69a562735` 及知识卡 `smem_e2cc31bacc1848f0a15fa8b5eebc8b08`）**：
- **核心前提**：均在契约 `v6` 全部 8 项硬红线下、基于 `11 km / Ma 0.85`（`p_∞ = 22.63 kPa, q_∞ = 11.45 kPa`）冷外涵道高压引气（`PR = 2.2–3.0`）+ 无活动件文丘里引射负压（`< 22.63 kPa`，零额外真空泵重量）开展对比；严禁退化回同一孔口高频往复 ZNMF（`#13` 已封顶 `<= 8.31 Pa`）。
- **分支 A（`G.5a` · 方法 1：同口双母线稳态换向）**：同一套齐平微缝按机动指令在“高压吹气母线”与“文丘里负压吸气母线”间准稳态一键正反切换（开孔率减半 `0.4%–0.6%` 最利 RCS）。须定量核算：① 双向共用唇缘对吹气 $C_d$ 与吸气总压损失的妥协折损；② 左右对称翼面“一吹一吸”差动纯偏航力偶增益 $\Delta C_n$ 与寄生滚转抑制；③ 换向管路充放气动态响应时间 $\tau(\text{ms})$；④ 含换向阀的厚度、面密度与引擎净引气代价。
- **分支 B（`G.5b` · 方法 2：顺流向交错矩阵相隔组）**：同一蒙皮内顺流向交错排布前排吸气微缝组（边界层抽吸专用几何）与后排 Coanda 吹气微缝组（倒圆唇缘 $C_d \to 0.95$），同区域支持 CFJ 协同射流，且以相隔子组按需数字点亮实现低端连续调幅与待机零耗气。须定量核算：① 吹-吸防短路回吸临界间距（顺流向 $s/h_{\text{slot}} \ge 5\text{–}10$ 或展向错位边界）；② CFJ 协同减阻增升与净引气节省 vs 文丘里混流总压损失；③ `15 mm` 夹层双层交叉风道结构重量（`<= 6.0 kg/m²`）与总开槽占比（`<= 0.8%`）；④ 数字分组下的 `low_end_continuity >= 0.95` 与战损冗余。
- **同口径 PK 必填对比指标**：单位面积等效偏航力矩增益 $\Delta C_n/S_{\text{ctrl}}$、净引气质量流率 `kg/(s·m²)`、文丘里自抽吸总压净盈亏、整板厚度与面密度、齐平开槽占比、`low_end_continuity`、切换响应时间 $\tau$。

---

## 4. 明日交给 GPT 的一键开场指令（直接复制发送）

> 请先阅读交接手册 `D:\AI_APP\model_committee_v291\docs\research_diaries\GPT_STAGE2_AUDIT_HANDOFF.md` 以及我们昨天发给 Bermuda 的 Stage 2 校准包 `D:\AI_APP\02_分布式射流蒙皮可控姿态力矩\Phoenix_to_Bermuda\phoenix_day5_bermuda_steering.md`。  
> 然后读取 `D:\AI_APP\02_分布式射流蒙皮可控姿态力矩\Bermuda\` 下今天新导出的 Day 5 报告与新共识，严格按交接手册第 3 节的 6 步红队审计流程执行：① 独立 Python 复算 11 km 可压缩引气、Fanno 摩阻、Coanda 迟滞/待机漏气与承压面密度；② 对交付的 `G.3`/`G.4` JSON spec 跑 Phoenix `physics_envelope_v1`（契约 `v6` 8 项硬约束）给出确定性裁决；③ 同步 Phoenix 画布、台账与 `分布式射流蒙皮研发日记.md` 的 Day 5 章节；④ 生成 Day 6 给 Bermuda 的反馈包时，**务必按第 6 步一并附上「`G.5a` 同口双母线稳态换向 vs `G.5b` 顺流向交错矩阵相隔组」双向吹吸同口径定量 PK 课题**（要求 Bermuda 即使不能立即展开论证也先立起这两个子分支）。
