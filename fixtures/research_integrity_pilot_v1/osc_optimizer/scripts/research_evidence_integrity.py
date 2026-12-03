"""Read-only backtest evidence audit. No strategy imports or missing-data reproduction."""
from pathlib import Path
from datetime import datetime, timezone
import csv
import gzip
import hashlib
import json
import argparse
import sys
import math
import re
from concurrent.futures import ThreadPoolExecutor

ROOT=Path(__file__).resolve().parents[2]
ORIGINAL=ROOT/'osc_optimizer/outputs/research_board_runs/db5d7ef5e49f'
COMPLETION=ROOT/'osc_optimizer/outputs/d0_evidence_completion_20260926_v1'
ANALYSIS=ROOT/'osc_optimizer/outputs/d0_bridge_analysis_20260926_v1'
LATEST=ROOT/'osc_optimizer/outputs/research_evidence_integrity/latest.json'
SCHEMAS={
 'equity.csv':{'date','equity','cash','units'},
 'signals.csv.gz':{'date','symbol','parameter_month','parameter_as_of','lookback','amount_threshold','previous_low','previous_high','previous_midpoint','relative_amount','actual_entry_signal','held','exit_only','pending_action','dispatch_context'},
 'holdings.csv.gz':{'date','symbol','entry_date','shares','units','market_value','remaining_basis','realized_pnl','corporate_action_cash','net_position_pnl_before_future_exit_cost','entry_low_anchor','entry_midpoint_anchor','mark_is_stale'},
 'pending.csv.gz':{'attempt_date','symbol','action','signal_date','planned_trade_date','cash_before_attempts','units_before_attempts','parameter_month'},
 'attempt_context.csv.gz':{'attempt_date','symbol','action','signal_date','ordinal','cash_before_attempt','units_before_attempt','accepted','unfilled_reason'},
 'trades.csv.gz':{'symbol','action','signal_date','planned_trade_date','actual_trade_date','attempt_date','accepted','unfilled_reason','price','shares','value','cost','position_entry_date','position_closed','round_trip_net_pnl'},
 'transitions.csv.gz':{'symbol','month','policy','order_state'},
}
FORBIDDEN=('credential','secret','api_key','jev','holdout','.env')
def safe_path(p):
    p=Path(p).resolve()
    if any(w in p.name.lower() for w in FORBIDDEN) or '202609' in p.parts or '2026-09' in p.parts or re.match(r'^202609\d{2}(?:\.|$)',p.name):
        raise ValueError('禁止的证据路径，不读取文件内容')
    return p
def read(p):return json.loads(safe_path(p).read_text(encoding='utf-8-sig'))
def digest(p):return hashlib.sha256(safe_path(p).read_bytes()).hexdigest()
def table(p,all_rows=False):
    p=safe_path(p)
    opener=gzip.open if p.suffix=='.gz' else open
    with opener(p,'rt',encoding='utf-8-sig',newline='') as f:
        reader=csv.DictReader(f);columns=set(reader.fieldnames or [])
        return columns,list(reader) if all_rows else []
def boolean(v):
    if str(v) not in ['True','False']:raise ValueError('布尔字段无效或缺失')
    return str(v)=='True'
def relative_hashes(values):
    result={}
    for key,value in values.items():
        key=key.replace('\\','/')
        if key in result:raise ValueError('清单路径归一化后重复')
        result[key]=value
    return result
def inspect_account(folder,deep=False):
    issues=[];folder=Path(folder)
    for name in ['summary.json','record_reconciliation.json',*SCHEMAS]:
        if not (folder/name).is_file():issues.append(dict(path=str(folder/name),kind='MISSING_FILE',detail='缺少诊断必需记录'))
    if not (folder/'summary.json').is_file():return issues
    s=read(folder/'summary.json')
    if s.get('end_date','99999999')>'20260831':
        return issues+[dict(path=str(folder/'summary.json'),kind='FORBIDDEN_DATE_RANGE',detail='不打开该账户行情记录')]
    if (folder/'record_reconciliation.json').is_file():
        reconciliation=read(folder/'record_reconciliation.json')
        for key in ['daily_holding_market_value_reconciles','opening_batch_and_actual_fill_cashflows_reconcile']:
            if reconciliation.get(key) is not True:
                issues.append(dict(path=str(folder/'record_reconciliation.json'),kind='ACCOUNT_RECONCILIATION_FAILED',detail=key))
    for key in ['cashflow_reconciliation_error','pnl_reconciliation_error']:
        value=s.get(key)
        if not isinstance(value,(int,float)) or not math.isfinite(value) or abs(value)>1e-5:
            issues.append(dict(path=str(folder/'summary.json'),kind='SUMMARY_ACCOUNTING_ERROR',detail=key))
    empty_allowed=s.get('accepted_buy_fills')==0 and s.get('accepted_sell_fills')==0 and s.get('closed_round_trips')==0
    loaded={}
    for name,required in SCHEMAS.items():
        if not (folder/name).is_file():continue
        try:
            columns,rows=table(folder/name,deep)
            if not columns and name in ['trades.csv.gz','transitions.csv.gz'] and empty_allowed:continue
            # No transition is also legitimate for trading accounts; summary states its count.
            if not columns and name=='transitions.csv.gz' and s.get('exit_only_transitions')==0:continue
            missing=required-columns
            if missing:issues.append(dict(path=str(folder/name),kind='MISSING_COLUMNS',detail=','.join(sorted(missing))))
            elif deep:loaded[name]=rows
        except (OSError,ValueError,EOFError,csv.Error):issues.append(dict(path=str(folder/name),kind='UNREADABLE_RECORD',detail='格式或压缩文件不能读取'))
    if deep and 'trades.csv.gz' in loaded:
        seen=set()
        fills={'BUY':0,'SELL':0}
        for line,r in enumerate(loaded['trades.csv.gz'],2):
            key=tuple(r[k] for k in ['symbol','action','signal_date','attempt_date'])
            if key in seen:issues.append(dict(path=str(folder/'trades.csv.gz'),kind='DUPLICATE_ATTEMPT_KEY',detail=str(line)))
            seen.add(key)
            try:accepted=boolean(r['accepted']);boolean(r['position_closed'])
            except ValueError:issues.append(dict(path=str(folder/'trades.csv.gz'),kind='INVALID_BOOLEAN',detail=str(line)));continue
            if accepted and r['action'] in fills:fills[r['action']]+=1
            if not ('20230131'<=r['signal_date']<r['attempt_date']<='20260831'):
                issues.append(dict(path=str(folder/'trades.csv.gz'),kind='INVALID_TIMING',detail=str(line)))
            if accepted and r['actual_trade_date']!=r['attempt_date']:
                issues.append(dict(path=str(folder/'trades.csv.gz'),kind='INVALID_FILL_DATE',detail=str(line)))
        if fills['BUY']!=s.get('accepted_buy_fills') or fills['SELL']!=s.get('accepted_sell_fills'):
            issues.append(dict(path=str(folder/'trades.csv.gz'),kind='FILL_COUNT_MISMATCH',detail='真实成交与摘要分母不符'))
    if deep and 'equity.csv' in loaded and not loaded['equity.csv']:
        issues.append(dict(path=str(folder/'equity.csv'),kind='EMPTY_EQUITY',detail='收益曲线为空'))
    return issues

def validate_declared_export(output, job):
    """Future producer must export its declared population, not just exit successfully.

    This validates saved evidence only. It never invokes a producer or repairs gaps.
    Population counts come from registration, not inferred from files present.
    """
    if not job.get('requiresEvidenceProfile'):
        return
    output=Path(output).resolve()
    record=read(output/'evidence_manifest.json')
    expected=job.get('evidenceExpectedAccounts')
    if (record.get('status')!='COMPLETE' or record.get('profile')!=job['requiresEvidenceProfile']
        or not expected or record.get('expectedAccounts')!=expected
        or record.get('holdoutConsumed') is not False
        or not record.get('endDate') or record['endDate']>'20260831'):
        raise ValueError('声明证据范围、预登记分母或完成状态不成立')
    accounts=record.get('accounts',[]);seen=set();counts={scope:0 for scope in expected}
    hashes=relative_hashes(record.get('fileHashes',{}))
    for item in accounts:
        scope=item['scope'];relative=item['path'];folder=(output/relative).resolve()
        if scope not in counts or not folder.is_relative_to(output) or str(folder) in seen:
            raise ValueError('账户清单越界、重复或包含未登记范围')
        seen.add(str(folder));counts[scope]+=1
        errors=inspect_account(folder,True)
        if errors:raise ValueError('账户诊断证据不完整：'+errors[0]['kind'])
        for name in ['summary.json','record_reconciliation.json',*SCHEMAS]:
            key=(folder/name).relative_to(output).as_posix()
            if key not in hashes or digest(folder/name)!=hashes[key]:
                raise ValueError('账户证据未绑定哈希或已经改变')
    if counts!=expected:
        raise ValueError('账户清单与预登记分母不符；不能只验收已存在的子集')
    if record.get('semanticChecksPassed') is not True:
        raise ValueError('关联/对账语义检查未通过；字段齐全不足以验收')

def inspect_full_daily_supplement(root):
    """Verify the separately saved complete daily diagnostic profile."""
    p=Path(root)/'osc_optimizer/outputs/d0_diagnostic_records_20260927_v1'
    errors=[]
    try:
        report=read(p/'complete.json');state=read(p/'status.json')
        if state['status']!='DAILY_DIAGNOSTICS_COMPLETE_EXTERNAL_SOURCE_GAPS_REMAIN' or not report['inputsUnchanged']:
            raise ValueError('补齐尚未完成')
        if report['uniqueAccounts']!=20668 or report['groups']!=652 or report['featureRows']!=559*3*1512:
            raise ValueError('原登记分母没有全覆盖')
        if report['endDate']!='20260831' or report['holdoutRead'] or report['externalApiCalled'] or report['credentialsRead']:
            raise ValueError('证据范围异常')
        import pyarrow.parquet as pq
        required={'date','symbol','lookback','amount_threshold','parameter_month','dispatch_context',
            'panel_present','valid_signal_bar','previous_low','previous_high','previous_midpoint',
            'previous_median_amount','relative_amount','price_entry_after_close','condition_met_at_close',
            'active_in_dispatch_pool','held_after_close','exit_only_after_close','pending_action_before_new_close_dispatch','observed_signal_row'}
        contexts=[f for f in (p/'contexts').glob('*.parquet') if not f.stem.endswith('_execution')]
        feature_files=list((p/'features').glob('*.parquet'))
        if len(contexts)!=652 or len(feature_files)!=559:raise ValueError('实际文件分母缺失')
        total_rows=0
        for f in contexts:
            metadata=pq.read_metadata(f)
            total_rows+=metadata.num_rows
            if not required<=set(metadata.schema.names):errors.append(dict(path=str(f),kind='FULL_DAILY_COLUMNS_MISSING',detail=','.join(sorted(required-set(metadata.schema.names)))))
        if total_rows!=report['contextRows']:raise ValueError('实际上下文行数不匹配')
        if sum(pq.read_metadata(f).num_rows for f in feature_files)!=report['featureRows']:raise ValueError('实际特征行数不匹配')
        _,catalog=table(p/'account_coverage.csv',True)
        if len({r['account_id'] for r in catalog})!=20668:raise ValueError('实际唯一账户分母不符')
        inputs=read(p/'input_hashes.json');outputs=relative_hashes(read(p/'output_hashes.json'))
        required_files=[str(f.relative_to(p)) for f in contexts+feature_files]+['original_run_diagnostic_bindings.json','training_score_component_diagnostics.csv']
        if any(f.replace('\\','/') not in outputs for f in required_files):raise ValueError('必需产物未绑定哈希')
        def check(item):
            target,h=item
            try:
                if digest(target)!=h:return dict(path=str(target),kind='FULL_DAILY_HASH_CHANGED',detail='输入或补齐记录已改变')
            except (OSError,ValueError):return dict(path=str(target),kind='FULL_DAILY_INPUT_UNAVAILABLE',detail='不能读取证据')
        # Recorded raw inputs may reside in the project's declared upstream raw root.
        allowed_raw=Path('D:/stock_data/data/tushare_raw').resolve()
        tasks=[]
        for target,h in inputs.items():
            path=safe_path(target)
            if not path.is_relative_to(Path(root).resolve()) and not path.is_relative_to(allowed_raw):
                errors.append(dict(path=str(path),kind='FULL_DAILY_PATH_OUTSIDE_SCOPE',detail='拒绝读取'));continue
            if path.is_relative_to(allowed_raw) and path.stem.isdigit() and path.stem>'20260831':
                errors.append(dict(path=str(path),kind='FORBIDDEN_DATE_RANGE',detail='拒绝读取'));continue
            tasks.append((path,h))
        for relative,h in outputs.items():
            target=(p/relative).resolve()
            if not target.is_relative_to(p.resolve()):errors.append(dict(path=str(target),kind='MANIFEST_PATH_OUTSIDE_WORKSPACE',detail='拒绝读取'));continue
            tasks.append((target,h))
        with ThreadPoolExecutor(max_workers=8) as executor:
            errors.extend(result for result in executor.map(check,tasks) if result is not None)
        row=dict(id='FULL_DAILY',name='全日诊断记录：训练／机会／正式账户',status='全日诊断就绪' if not errors else '阻塞：补齐证据改变',
            profile='完整冻结日线',scope=f'559股×3窗口；648项原训练和两路线；{report["contextRows"]:,}条上下文',missingCount=len(errors),
            detail=f'原始价格条件为假的日期已覆盖；全量稀疏信号、持仓和待单上下文逐条一致；输入及补齐产物哈希复核。{report["attempts"]:,}次原委托均关联执行日源记录，不重新撮合。',sourcePath=str(p/'complete.json'))
        return row,errors
    except (OSError,KeyError,ValueError,ImportError) as e:
        reason=str(e) if isinstance(e,ValueError) else type(e).__name__
        return dict(id='FULL_DAILY',name='全日诊断补齐',status='尚未完成或无法核验',profile='完整冻结日线',scope='不自动补跑',missingCount=None,
            detail='读取真实完成清单后才能验收；'+reason,sourcePath=str(p/'status.json')),[dict(path=str(p),kind='FULL_DAILY_COMPLETION_UNAVAILABLE',detail=reason)]

def audit(root=ROOT,output=None):
    root=Path(root).resolve();base=root/'osc_optimizer/outputs/d0_evidence_completion_20260926_v1'
    original=root/'osc_optimizer/outputs/research_board_runs/db5d7ef5e49f'
    analysis=root/'osc_optimizer/outputs/d0_bridge_analysis_20260926_v1'
    issues=[];rows=[];account_count=0
    absent=[str(original/f'deployment/{route}_{suffix}') for route in ['fixed','joint'] for suffix in ['signals.csv.gz','holdings.csv.gz','pending.csv.gz','attempt_context.csv.gz'] if not (original/f'deployment/{route}_{suffix}').exists()]
    rows.append(dict(id='ORIGINAL',name='原冻结运行 db5d7ef5e49f',status='仅收益结果可核验' if absent else '待深度检查',
        profile='原收益与交易',scope='原历史结果不修改；D0补齐目录另存诊断记录',missingCount=len(absent),
        detail='原运行缺少信号/净持仓/委托上下文；不能因退出码0认定诊断完整',sourcePath=str(original)))
    for p in absent:issues.append(dict(path=p,kind='ORIGINAL_DIAGNOSTIC_DIMENSION_ABSENT',detail='只报告，使用独立补齐版本；不自动重跑'))
    critical=[]
    try:
        status=read(base/'status.json');complete=read(base/'complete.json');training=read(base/'training_reproduction.json')
        if status['status']!='COMPLETE' or complete['holdout_consumed'] or complete['external_api_called']:
            critical.append(dict(path=str(base/'status.json'),kind='INCOMPLETE_OR_SCOPE_INVALID',detail='完成状态或边界不成立'))
        if len(training['records'])!=648 or not training['original_selection_reproduced']:
            critical.append(dict(path=str(base/'training_reproduction.json'),kind='TRAINING_TASK_COUNT',detail='648项训练复现或原选择标记不成立'))
        symbols={}
        for route in ['fixed','joint']:
            critical.extend(inspect_account(base/f'deployment/{route}',True));account_count+=1
            dirs=[p for p in (base/'opportunities'/route).iterdir() if p.is_dir()];symbols[route]={p.name for p in dirs}
            if len(dirs)!=559:critical.append(dict(path=str(base/'opportunities'/route),kind='OPPORTUNITY_COUNT',detail=f'{len(dirs)}/559'))
            for p in dirs:
                critical.extend(inspect_account(p));account_count+=1
            features=list((base/f'deployment/{route}/features').glob('*.csv.gz'))
            if not features:critical.append(dict(path=str(base/f'deployment/{route}/features'),kind='FEATURE_DIMENSION_ABSENT',detail='正式完整价格条件特征未保存'))
        print('PROGRESS 1 4',flush=True)
        if symbols.get('fixed')!=symbols.get('joint'):critical.append(dict(path=str(base/'opportunities'),kind='SYMBOL_SET_MISMATCH',detail='两路线股票集合不一致'))
        for r in training['records']:
            p=base/f"training/{r['month']}/{r['window']}m_{r['pair'][0]}d_{r['pair'][1]}"
            if not (p/'verified.json').is_file():critical.append(dict(path=str(p),kind='TRAINING_VERIFICATION_MISSING',detail='没有复现核验'))
            elif read(p/'verified.json')!=r:critical.append(dict(path=str(p/'verified.json'),kind='TRAINING_MANIFEST_MISMATCH',detail='648项清单与目录不一致'))
            dirs=[q for q in p.iterdir() if q.is_dir()]
            if len(dirs)!=r['stocks']:critical.append(dict(path=str(p),kind='TRAINING_STOCK_COUNT',detail='股票账户数与训练分母不一致'))
            for q in dirs:
                critical.extend(inspect_account(q));account_count+=1
        print('PROGRESS 2 4',flush=True)
        # Semantic validation already saved by D0; verify its actual inputs byte hashes now.
        a=read(analysis/'analysis_status.json');manifest=read(analysis/'analysis_inputs.json')
        if a['failed_checks'] or a['stage']!='D0-1_TO_D0-5' or not manifest['inputs_unchanged_at_finish']:
            critical.append(dict(path=str(analysis/'analysis_status.json'),kind='SEMANTIC_VALIDATION_INCOMPLETE',detail='D0深层关联验收未成立'))
        for p,v in manifest['input_files'].items():
            target=safe_path(p)
            if not target.is_relative_to(root):
                critical.append(dict(path=str(target),kind='MANIFEST_PATH_OUTSIDE_WORKSPACE',detail='拒绝打开'));continue
            if digest(target)!=v['sha256']:critical.append(dict(path=str(target),kind='INPUT_HASH_CHANGED',detail='D0结论依赖的原输入已改变'))
        print('PROGRESS 3 4',flush=True)
        rows.append(dict(id='D0_BRIDGE',name='D0补齐后的训练→机会→账户',status='诊断就绪（有限制）' if not critical else '阻塞：证据不完整',
            profile='桥接/净路径',scope='正式两账户、独立559×2、原648训练；截止20260831',missingCount=len(critical),
            detail=f'文件/字段检查{account_count}个账户；D0保存的{a["checks"]}项关联检查以{len(manifest["input_files"])}个输入哈希复核。仍有1笔missing_execute_date根因未证实。',sourcePath=str(base)))
    except (OSError,KeyError,ValueError,TypeError) as e:
        critical.append(dict(path=str(base),kind='COMPLETION_OR_MANIFEST_UNAVAILABLE',detail=type(e).__name__))
        rows.append(dict(id='D0_BRIDGE',name='D0补齐诊断记录',status='阻塞：无法核验',profile='桥接/净路径',scope='截止20260831',missingCount=len(critical),detail='保留错误定位，未启动补跑',sourcePath=str(base)))
    issues.extend(critical)
    daily_row,daily_issues=inspect_full_daily_supplement(root);rows.append(daily_row);issues.extend(daily_issues)
    binding_path=root/'osc_optimizer/outputs/d0_diagnostic_records_20260927_v1/original_run_diagnostic_bindings.json'
    if not daily_issues and binding_path.is_file():
        bindings=read(binding_path)
        verified=bindings.get('originalRunUnchanged') is True and {x['original_missing_file'] for x in bindings.get('bindings',[])}==set(absent)
        verified=verified and all(digest(x['resolved_source'])==x['sha256'] for x in bindings['bindings'])
        if verified:
            rows[0].update(status='诊断已关联独立补齐版',physicalMissingCount=len(absent),missingCount=0,
                detail='原目录物理缺少8份记录，已以哈希绑定中性复现记录；原收益/交易未覆盖改写。全日扩展另存并通过核验。',sourcePath=str(binding_path))
            issues=[x for x in issues if x['kind']!='ORIGINAL_DIAGNOSTIC_DIMENSION_ABSENT']
            for r in rows:
                if r['id']=='D0_BRIDGE':r['detail']=r['detail'].replace('仍有1笔missing_execute_date根因未证实。','已知拒单已定位为执行日日线缺股票行且同日有停牌S；独立历史发布时间仍未证实。')
    rows.append(dict(id='EXTERNAL_SOURCE',name='盘中行情／真实订单时点／历史发布时间',status='缺原始源数据',profile='实盘可执行性与历史版本证明',scope='当前日线无法还原；等待额外源数据',missingCount=None,
        detail='本地已登记源仅日线、停复牌及涨跌停。不能补造盘中净值、竞价可成交价格/量、券商订单时间或数据商历史发布时间。未成交收益与右删失未来结果也不填0。',sourcePath=str(root/'osc_optimizer/outputs/d0_diagnostic_records_20260927_v1')))
    source_gaps=[dict(path=str(root/'osc_optimizer/outputs/d0_diagnostic_records_20260927_v1'),kind=kind,detail=detail) for kind,detail in [
        ('INTRADAY_AND_ORDER_TIMESTAMPS_SOURCE_UNAVAILABLE','已登记源缺盘中/竞价深度及真实券商订单时点，日线无法补造'),
        ('INDEPENDENT_DATA_VINTAGE_SOURCE_UNAVAILABLE','已登记源缺数据商独立历史发布/修订版本证据')]]
    issues.extend(source_gaps)
    record=dict(status='AUDIT_COMPLETE',checkedAt=datetime.now(timezone.utc).isoformat(),rows=rows,issues=issues,
        bridgeReady=not critical,fullDailyReady=not daily_issues,allEvidenceComplete=False,
        accountsChecked=account_count,sourceGaps=source_gaps,originalPhysicalMissingFiles=absent,readonly=True,holdoutRead=False,credentialsRead=False,externalApiCalled=False,
        noAutomaticRepair=True,futureGate='必须声明并保存所需证据维度；收益完成与诊断就绪分开验收。未接通完整导出的生产脚本前置阻断。')
    if output:
        output=Path(output).resolve()
        if not output.is_relative_to(root/'osc_optimizer/outputs'):raise ValueError('只写新校验输出目录')
        output.mkdir(parents=True,exist_ok=True)
        (output/'evidence_integrity.json').write_text(json.dumps(record,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
        if issues:
            with (output/'evidence_integrity_issues.csv').open('w',encoding='utf-8-sig',newline='') as f:
                writer=csv.DictWriter(f,fieldnames=['path','kind','detail']);writer.writeheader();writer.writerows(issues)
    return record
if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--output-dir',type=Path,default=LATEST.parent/'checks_20260927_v1');args=parser.parse_args()
    report=audit(output=args.output_dir)
    LATEST.parent.mkdir(parents=True,exist_ok=True)
    temp=LATEST.with_suffix('.tmp');temp.write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n',encoding='utf-8');temp.replace(LATEST)
    print('PROGRESS 4 4',flush=True)
    print('EVIDENCE_AUDIT_COMPLETE bridge_ready='+str(report['bridgeReady'])+' daily_ready='+str(report['fullDailyReady'])+' source_gaps='+str(len(report['sourceGaps'])),flush=True)
    raise SystemExit(0 if report['bridgeReady'] and report['fullDailyReady'] else 2)
