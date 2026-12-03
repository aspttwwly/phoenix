"""Synthetic evidence gaps: no research replay or external inputs."""
from pathlib import Path
import csv
import gzip
import json
import sys
import tempfile
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import research_evidence_integrity as evidence

class EvidenceTests(unittest.TestCase):
    def write(self,p,value):p.write_text(json.dumps(value),encoding='utf-8')
    def fixture(self,p):
        p.mkdir(exist_ok=True)
        self.write(p/'summary.json',dict(end_date='20260831',accepted_buy_fills=0,accepted_sell_fills=0,
            closed_round_trips=0,exit_only_transitions=0,cashflow_reconciliation_error=0,pnl_reconciliation_error=0))
        self.write(p/'record_reconciliation.json',dict(daily_holding_market_value_reconciles=True,
            opening_batch_and_actual_fill_cashflows_reconcile=True))
        for name,columns in evidence.SCHEMAS.items():
            self.table(p/name,sorted(columns),[dict(date='20240102',equity='500000',cash='500000',units='0')] if name=='equity.csv' else [])
    def table(self,p,columns,rows):
        opener=gzip.open if p.suffix=='.gz' else open
        with opener(p,'wt',encoding='utf-8',newline='') as f:
            w=csv.DictWriter(f,fieldnames=columns);w.writeheader();w.writerows(rows)
    def kinds(self,p):return {x['kind'] for x in evidence.inspect_account(p,True)}

    def test_valid_zero_trade_account_is_not_a_gap(self):
        with tempfile.TemporaryDirectory() as t:
            p=Path(t);self.fixture(p)
            # Existing exporter legitimately writes a completely empty trade file.
            with gzip.open(p/'trades.csv.gz','wt',encoding='utf-8') as f:f.write('')
            self.assertEqual(self.kinds(p),set())

    def test_missing_dimension_and_wrong_schema_are_reported(self):
        with tempfile.TemporaryDirectory() as t:
            p=Path(t);self.fixture(p);(p/'holdings.csv.gz').unlink()
            self.table(p/'signals.csv.gz',['date'],[])
            self.assertTrue({'MISSING_FILE','MISSING_COLUMNS'}<=self.kinds(p))

    def test_false_is_not_accepted_duplicate_attempts_and_bad_timing_fail(self):
        with tempfile.TemporaryDirectory() as t:
            p=Path(t);self.fixture(p)
            r={k:'' for k in evidence.SCHEMAS['trades.csv.gz']}
            r.update(symbol='000001.SZ',action='BUY',signal_date='20240101',attempt_date='20240102',accepted='False',position_closed='False')
            self.table(p/'trades.csv.gz',sorted(r),[r])
            self.assertEqual(self.kinds(p),set())
            self.table(p/'trades.csv.gz',sorted(r),[r,r])
            self.assertIn('DUPLICATE_ATTEMPT_KEY',self.kinds(p))
            r['accepted']='';r['attempt_date']='20240101'
            self.table(p/'trades.csv.gz',sorted(r),[r])
            self.assertIn('INVALID_BOOLEAN',self.kinds(p))
            r['accepted']='False';self.table(p/'trades.csv.gz',sorted(r),[r])
            self.assertIn('INVALID_TIMING',self.kinds(p))

    def test_accounting_failure_cannot_be_diagnosis_ready(self):
        with tempfile.TemporaryDirectory() as t:
            p=Path(t);self.fixture(p)
            s=evidence.read(p/'summary.json');s['pnl_reconciliation_error']=10;self.write(p/'summary.json',s)
            self.assertIn('SUMMARY_ACCOUNTING_ERROR',self.kinds(p))
            self.write(p/'record_reconciliation.json',dict(daily_holding_market_value_reconciles=False))
            self.assertIn('ACCOUNT_RECONCILIATION_FAILED',self.kinds(p))

    def test_holdout_summary_stops_before_csv_open(self):
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as t:
            p=Path(t);self.fixture(p)
            s=evidence.read(p/'summary.json');s['end_date']='20260930';self.write(p/'summary.json',s)
            with patch.object(evidence,'table',side_effect=AssertionError('must not read')):
                self.assertIn('FORBIDDEN_DATE_RANGE',self.kinds(p))

    def test_future_export_requires_all_registered_accounts_and_hashes(self):
        with tempfile.TemporaryDirectory() as t:
            p=Path(t);self.fixture(p/'account')
            job=dict(requiresEvidenceProfile='D0_BRIDGE_V1',evidenceExpectedAccounts={'formal':1})
            r=dict(status='COMPLETE',profile='D0_BRIDGE_V1',expectedAccounts={'formal':1},endDate='20260831',holdoutConsumed=False,
                accounts=[dict(scope='formal',path='account')],semanticChecksPassed=True,
                fileHashes={f'account/{q.name}':evidence.digest(q) for q in (p/'account').iterdir()})
            self.write(p/'evidence_manifest.json',r);evidence.validate_declared_export(p,job)
            # Windows-produced JSON uses backslashes; verification is portable.
            r['fileHashes']={k.replace('/','\\'):v for k,v in r['fileHashes'].items()}
            self.write(p/'evidence_manifest.json',r);evidence.validate_declared_export(p,job)
            r['accounts']=[];self.write(p/'evidence_manifest.json',r)
            with self.assertRaisesRegex(ValueError,'分母'):evidence.validate_declared_export(p,job)
            r['accounts']=[dict(scope='formal',path='account')];self.write(p/'evidence_manifest.json',r)
            with (p/'account/equity.csv').open('a',encoding='utf-8') as f:f.write('\n')
            with self.assertRaisesRegex(ValueError,'哈希'):evidence.validate_declared_export(p,job)

    def test_ambiguous_manifest_paths_fail_closed(self):
        with self.assertRaisesRegex(ValueError,'重复'):
            evidence.relative_hashes({'a/b.csv':'a','a\\b.csv':'b'})

if __name__=='__main__':unittest.main()
