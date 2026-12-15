"""Explicit 10% ad reserve and observed auxiliary expenses for the scenario only."""
from collections import Counter,defaultdict
from datetime import date,timedelta
from .core import ZERO,money,get_setting
from .unit_actual import source_parts,LABELS

AD_RATE=money('0.10')
EXTRA={'intake','crossdock','packing','storage','fines','services','adjustment'}


def segments(row,parts):
    if row['id'].endswith(':commission'):return [('commission',money(row['amount']),LABELS['commission'])]
    fallback={'commission':'commission','logistics':'logistics','logistics_refund':'logistics','advertising':'advertising',
        'advertising_refund':'advertising','service':'services','service_refund':'services','adjustment':'adjustment'}.get(row['kind'])
    if not fallback:return []
    amount=money(row['amount']);values=parts.get(row['id'])
    if values and sum((v[1] for v in values),ZERO)==amount:
        return [('services' if category=='logistics' and fallback=='services' else category,value,label) for category,value,label in values]
    return [(fallback,amount,LABELS.get(fallback,fallback))]


def sample(db,history,end):
    lower=max(str(date.fromisoformat(str(end))-timedelta(days=89)),get_setting(db,'api_start','0001-01-01'))
    # Do not blend different service/co-invest rules across 1 December.
    if str(end)>='2026-12-01':lower=max(lower,'2026-12-01')
    from .api_ledger import project
    issues=project(db,lower,end).issues
    rows=[r for r in history if lower<=r['day']<=str(end)]
    sold=Counter();keys=set()
    for r in rows:
        if r['kind']=='sale' and money(r['qty'])>0:
            sold[r['sku']]+=money(r['qty']);keys.add((r['order_no'],r['sku']))
    units=sum(sold.values(),ZERO);direct=defaultdict(Counter);shared=Counter();parts=source_parts(db,lower,end);sold_numbers={n for n,s in keys}
    for r in rows:
        # Direct unfinished/cancelled orders do not teach us completed-unit costs.
        if r['order_no'] and (r['order_no'],r['sku']) not in keys and (r['sku'] or r['order_no'] not in sold_numbers):continue
        for category,amount,_ in segments(r,parts):
            if category not in EXTRA:continue
            if r['sku'] and sold[r['sku']]:direct[r['sku']][category]-=amount
            elif not r['sku']:shared[category]-=amount
    return dict(start=lower,end=str(end),sold=sold,units=units,direct=direct,shared=shared,issues=issues)


def quote(stats,article,scheme,cfg,manual=None):
    """Net cash means, never a second co-invest discount or an inferred income."""
    if stats['issues']:raise ValueError('История расходов для среднего требует сверки. '+stats['issues'][0])
    if not stats['units']:
        if manual is not None:
            value=money(manual)
            if value<0:raise ValueError('Прочие расходы не могут быть отрицательными.')
            return ({'services':value} if value else {}),'Прочие расходы: явно заданный резерв на изделие'
        if cfg.get('no_other_expenses'):return {},'Прочие расходы: в плане явно указано отсутствие дополнительных расходов'
        raise ValueError('Нет завершённых продаж для среднего прочих расходов и нет подтверждённых плановых условий.')
    categories=EXTRA-({'intake'} if scheme=='FBS' else set())
    own=stats['sold'][article];result={}
    for category in sorted(categories):
        if own:value=stats['direct'][article][category]/own+stats['shared'][category]/stats['units']
        else:value=(sum((v[category] for v in stats['direct'].values()),ZERO)+stats['shared'][category])/stats['units']
        # Refunds do not create an assumed future income.
        if value>0:result[category]=value
    source='артикула' if own else 'магазина'
    return result,'Прочие расходы: среднее '+source+' за '+stats['start']+' — '+stats['end']+', продано '+str(own or stats['units'])+' шт.; общие списания распределены оценочно'


def booked_pools(baseline,parts):
    """Already-paid non-attributable expenses, explicitly allocated as estimates."""
    pools=defaultdict(Counter)
    for r in baseline:
        if r['order_no'] and r['sku']:continue
        for category,amount,_ in segments(r,parts):
            if category=='advertising' or category in EXTRA:pools[(r['order_no'],r['sku'])][category]-=amount
    return pools


def shared_credit(pools,entries,sold_rows,pending_rows):
    """Quantity allocation only in the forecast; capped by each expense budget.

    Reallocate a share of already-booked costs rather than charging them again.
    Both this estimate and its allocation basis are exposed beside the forecast.
    """
    units=Counter()
    for r in sold_rows:
        if r['kind']=='sale':units[(r['order_no'],r['sku'])]+=max(ZERO,money(r['qty']))
    for r in pending_rows:
        if r.get('К выкупу, шт.') is not None:units[(r['Отправление'],r['Артикул'])]+=money(r['К выкупу, шт.'])
    denominators={(n,s):sum((q for (number,sku),q in units.items() if (not n or number==n) and (not s or sku==s)),ZERO) for n,s in pools}
    credits={}
    for e in entries:
        number=e['posting']['posting_number'];sku=e['product']['offer_id'];quantity=e['quantity'];by_category=Counter()
        for (pool_order,pool_sku),values in pools.items():
            if pool_order and pool_order!=number or pool_sku and pool_sku!=sku:continue
            denominator=denominators[(pool_order,pool_sku)]
            if not denominator:continue
            for category,value in values.items():
                if value>0:by_category[category]+=value*quantity/denominator
        credits[(number,sku)]=by_category
    return credits
