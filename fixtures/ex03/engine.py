"""Research replay with monthly plan revisions and close-stop/next-open exits.

The old fixed-horizon Engine/Policy contract is deliberately not modified.
Shared fee, legal quantity and calendar contracts remain reusable.
"""
from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP
import math
import numpy as np


def cents(x):
    return int((Decimal(str(x))*100).quantize(Decimal('1'),rounding=ROUND_HALF_UP))


def price(x):
    return math.floor(float(x)*100+1e-8)/100


def quantity(entry, rule):
    q=rule.round_buy(int(50000/entry))
    q=max(300,q)
    return q if rule.valid(q) and cents(q*entry)<=15000000 else 0


def geometry(entry,c,d,p,*,revision=False):
    if not all(math.isfinite(v) for v in (entry,c,d)) or d<=0:return None
    s,t1,t2=map(price,(entry-p.stop*d,c-p.a*d,c+p.b*d))
    # Revisions may put TP below original cost; they still must have ordered prices.
    valid=0<s<t1<t2 if revision else 0<s<entry<t1<t2
    return (s,t1,t2) if valid else None


def metrics(cumulative,peak_cost):
    g=np.asarray(cumulative,dtype=float)
    delta=np.diff(np.r_[0.,g]);high=np.maximum.accumulate(np.r_[0.,g])[1:]
    dd=float(np.max(high-g)) if len(g) else 0.
    std=float(np.std(delta,ddof=1)) if len(delta)>1 else 0.
    sharpe=float(np.sqrt(252)*np.mean(delta)/std) if std>1e-12 else None
    k=float(peak_cost);nav=k+g
    valid=k>0 and len(g)>0 and bool(np.all(nav>0))
    ratio=float(np.max(1-nav/np.maximum.accumulate(np.r_[k,nav])[1:])) if valid else None
    ann=float((nav[-1]/k)**(252/len(g))-1) if valid else None
    return dict(net=float(g[-1]) if len(g) else 0.,peak_cost=k,sharpe=sharpe,
                max_drawdown_cny=dd,max_drawdown=ratio,return_on_peak=float(g[-1]/k) if valid else None,
                annualized_net=ann,calmar=ann/ratio if valid and ratio>0 else None,
                days=len(g),positive_normalized_equity=valid)


@dataclass
class Position:
    id: str
    entry_index: int
    entry_day: str
    entry: float
    factor: float
    initial: int
    remaining: int
    leg1: int
    sold1: int
    stop: float
    tp1: float
    tp2: float
    outlay: int
    proceeds: int=0
    pending: str|None=None
    revision: int=0
    last_mark: float=0.


def replay_stock(store,start,end,routes,membership,fee,rule,*,record=False,symbol='S',slippage=.001):
    days=store.calendar
    indices=np.flatnonzero((np.asarray(days)>=start)&(np.asarray(days)<=end))
    if len(membership)!=len(days):raise ValueError('MEMBERSHIP_LENGTH')
    pos=None;cash=funding=0;peak=0;entries=closed=0;trade_months=set();closed_nets=[];durations=[]
    g=[];costs=[];markets=[];qtys=[];stale=[]
    tables={k:[] for k in ('opportunities','orders','fills','positions','revisions','trades')}
    events=[];current_month=None;features=None;p=None

    def emit(table,row):
        if record:tables[table].append(dict(symbol=symbol,**row))

    def transact(day,phase,side,q,px,reason):
        nonlocal cash,funding,peak,pos
        notional=cents(px*q);f=cents(fee.charge(side,Decimal(notional)/100,day))
        flow=notional-f if side=='SELL' else -notional-f
        if cash+flow<0:
            funding-=cash+flow;cash=-flow
        cash+=flow
        if side=='SELL':
            pos.remaining-=q;pos.proceeds+=flow
        event=dict(day=day,phase=phase,side=side,quantity=q,price=px,notional=notional/100,fee=f/100,
                   cash_delta=flow/100,plan_id=pos.id,revision=pos.revision,reason=reason,
                   cost_delta=(q*pos.entry)*(1 if side=='BUY' else -1))
        if record:
            event['event_id']=f'{symbol}:{pos.id}:{day}:{side}:{reason}'
            events.append(dict(symbol=symbol,**event))
            emit('orders',dict(**event,status='FILLED_IDEAL_PROXY'))
            emit('fills',event)
        peak=max(peak,pos.remaining*pos.entry)
        return notional+f

    for i in indices:
        day=days[i];month=day[:7];newmonth=month!=current_month
        if newmonth:
            current_month=month;p=routes.get(month);features=store.get(p) if p else None
            if pos and p and not pos.pending:
                c,d,_,_=features
                revised=geometry(pos.entry,c[i]/pos.factor,d[i]/pos.factor,p,revision=True)
                if revised:
                    old=(pos.stop,pos.tp1,pos.tp2);pos.stop,pos.tp1,pos.tp2=revised;pos.revision+=1
                    emit('revisions',dict(day=day,effective_at=day+'T09:00:00+08:00',data_date=store.previous_date[i],
                         plan_id=pos.id,revision=pos.revision,parameter_id=p.id,old=old,new=revised,
                         remaining=pos.remaining,sold1=pos.sold1,status='APPLIED'))
                else:emit('revisions',dict(day=day,plan_id=pos.id,parameter_id=p.id,status='INVALID_KEEP_PREVIOUS'))
        tradable=store.tradeable[i]
        if pos and tradable:
            ratio=store.raw['adj_factor'][i]/pos.factor
            op,hi,cl=(store.raw[k][i]*ratio for k in ('open','high','close'))
            if i>pos.entry_index:
                if pos.pending:
                    transact(day,0,'SELL',pos.remaining,price(op*(1-slippage)),'CLOSE_STOP_NEXT_OPEN')
                else:
                    first=min(pos.leg1-pos.sold1,pos.remaining)
                    if first>0 and hi>=pos.tp1:
                        transact(day,1,'SELL',first,price(pos.tp1*(1-slippage)),'TP1');pos.sold1+=first
                    if pos.remaining and hi>=pos.tp2:
                        transact(day,1,'SELL',pos.remaining,price(pos.tp2*(1-slippage)),'TP2')
            if pos.remaining:
                pos.last_mark=cl
                if cl<=pos.stop and not pos.pending:
                    pos.pending=day
                    emit('orders',dict(day=day,phase=2,plan_id=pos.id,revision=pos.revision,
                         side='SELL',quantity=pos.remaining,status='PENDING_NEXT_OPEN',reason='CLOSE_STOP',price=None))
            else:
                closed+=1;trade_months.add(pos.entry_day[:7]);net=(pos.proceeds-pos.outlay)/100
                closed_nets.append(net);durations.append(i-pos.entry_index)
                emit('trades',dict(plan_id=pos.id,entry_day=pos.entry_day,exit_day=day,initial_quantity=pos.initial,
                     entry_outlay=pos.outlay/100,exit_proceeds=pos.proceeds/100,net=net,holding_sessions=i-pos.entry_index,status='CLOSED'))
                pos=None
        if membership[i]:
            reason=None;plan=None;entry=None;allowed=None;entry_floor=None;q=0
            if pos:reason='ALREADY_HOLDING'
            elif p is None:reason='NO_QUALIFIED_OWN_PARAMETER'
            elif not tradable:reason='NO_ACTUAL_BAR'
            else:
                entry=store.raw['close'][i];factor=store.raw['adj_factor'][i];c,d,lower,repair=features
                if not np.isfinite(c[i]) or not np.isfinite(d[i]) or d[i]<=0 or not np.isfinite(lower[i]):reason='FEATURE_UNAVAILABLE'
                else:
                    allowed=min(lower[i]/factor,price((c[i]-p.a*d[i])/factor)-.01)
                    entry_floor=price(p.stop*d[i]/factor)+.01
                    if entry>allowed:reason='ABOVE_ENTRY_BOUNDARY'
                    elif not repair[i]:reason='REPAIR_FILTER'
                    else:
                        plan=geometry(entry,c[i]/factor,d[i]/factor,p)
                        if not plan:reason='INVALID_PRICE_GEOMETRY'
                        else:
                            q=quantity(entry,rule)
                            if not q:reason='MINIMUM_300_EXCEEDS_150000'
            emit('opportunities',dict(day=day,decision_at=day+'T15:05:00+08:00',data_date=store.previous_date[i],
                 parameter_id=p.id if p else None,reference_price=entry,entry_upper=allowed,entry_lower=entry_floor,
                 accepted=reason is None,reason=reason or 'ACCEPTED',quantity=q,levels=plan,p_profit=None,mu_net=None))
            if reason is None:
                first=200 if q==300 else rule.round_buy(q//2)
                pos=Position(f'{day}:{entries+1}',i,day,entry,factor,q,q,first,0,*plan,0,last_mark=entry)
                pos.outlay=transact(day,3,'BUY',q,entry,'ENTRY');entries+=1
        market=cents(pos.remaining*pos.last_mark) if pos else 0
        g.append((cash+market-funding)/100);markets.append(market/100)
        costs.append(pos.remaining*pos.entry if pos else 0);qtys.append(pos.remaining if pos else 0)
        stale.append(bool(pos and not tradable))
        if pos:
            emit('positions',dict(day=day,plan_id=pos.id,quantity=pos.remaining,original_entry=pos.entry,
                market_value=market/100,remaining_cost=pos.remaining*pos.entry,stop=pos.stop,tp1=pos.tp1,tp2=pos.tp2,
                sold1=pos.sold1,pending_stop=pos.pending,revision=pos.revision,stale_mark=not tradable,
                entry_factor=pos.factor,mark=pos.last_mark,holding_sessions=i-pos.entry_index))
    if pos:
        emit('trades',dict(plan_id=pos.id,entry_day=pos.entry_day,exit_day=None,initial_quantity=pos.initial,
             remaining=pos.remaining,entry_outlay=pos.outlay/100,exit_proceeds=pos.proceeds/100,
             net=(pos.proceeds+cents(pos.remaining*pos.last_mark)-pos.outlay)/100,
             holding_sessions=int(indices[-1])-pos.entry_index,status='OPEN_CENSORED'))
    m=metrics(g,peak)
    m.update(entries=entries,closed=closed,open=int(pos is not None),completed_entry_months=len(trade_months),
             max_single_trade_loss=min([0.,*closed_nets]),sum_losing_trades=sum(v for v in closed_nets if v<0),
             average_holding_sessions=float(np.mean(durations)) if durations else None,
             max_holding_sessions=max(durations,default=None),actual_external_funding=funding/100,
             stale_mark_days=sum(stale))
    return dict(metrics=m,cumulative=np.array(g),cost=np.array(costs),market=np.array(markets),
                quantity=np.array(qtys),days=[days[i] for i in indices],events=events,tables=tables)


def aggregate(results):
    if not results:raise ValueError('EMPTY_ACCOUNT')
    days=results[0]['days']
    if any(r['days']!=days for r in results):raise ValueError('CALENDAR_MISMATCH')
    g=np.sum([r['cumulative'] for r in results],axis=0)
    market=np.sum([r['market'] for r in results],axis=0)
    costs=np.sum([r['cost'] for r in results],axis=0)
    concurrent=np.sum([r['quantity']>0 for r in results],axis=0)
    events=sorted((e for r in results for e in r['events']),key=lambda e:(e['day'],e['phase'],e['symbol'],e['event_id']))
    if len({e['event_id'] for e in events})!=len(events):raise ValueError('DUPLICATE_FILL')
    byday={d:[] for d in days}
    for e in events:byday[e['day']].append(e)
    cash=funding=0;cost=peak=0.;rows=[]
    for i,d in enumerate(days):
        inflow=0
        for e in byday[d]:
            flow=cents(e['cash_delta'])
            if cash+flow<0:inflow-=cash+flow;funding-=cash+flow;cash=-flow
            cash+=flow;cost+=e['cost_delta'];peak=max(peak,cost)
        if abs(cost-costs[i])>.011:raise ValueError('COST_CONSERVATION')
        net=(cash+cents(market[i])-funding)/100
        if abs(net-g[i])>.011:raise ValueError('PNL_CONSERVATION')
        rows.append(dict(day=d,cash=cash/100,inflow=inflow/100,total_funding=funding/100,market_value=market[i],
                         assets=cash/100+market[i],net=net,remaining_cost=costs[i],positions=int(concurrent[i])))
    m=metrics(g,peak)
    m.update(entries=sum(r['metrics']['entries'] for r in results),closed=sum(r['metrics']['closed'] for r in results),
             open=sum(r['metrics']['open'] for r in results),peak_external_funding=funding/100,
             peak_concurrent=int(max(concurrent,default=0)),average_cost=float(np.mean(costs)),
             fees=sum(e['fee'] for e in events),fill_count=len(events))
    return dict(metrics=m,daily=rows,events=events)
