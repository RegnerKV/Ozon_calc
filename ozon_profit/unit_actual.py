"""Read-only article cashflow; no inferred attribution or silent shared allocation."""
from collections import defaultdict
import json
from .core import ZERO,KINDS,money,get_setting
from .dashboard import snapshot
from .api_ledger import PREFIX

LABELS={
 'revenue':'Реализация покупателям', 'points':'Баллы / соинвест',
 'recalculation':'Пересчёт стоимости услуг', 'partner':'Программы партнёров',
 'compensation':'Компенсации', 'commission':'Комиссия Ozon', 'acquiring':'Эквайринг',
 'logistics':'Логистика без разделения', 'forward':'Прямая логистика', 'reverse':'Обратная логистика',
 'return_processing':'Обработка возврата', 'lastmile':'Доставка до места выдачи', 'sorting':'Доставка до СЦ', 'intake':'Приёмка / обработка',
 'crossdock':'Кросс-докинг', 'packing':'Упаковка / доупаковка', 'storage':'Хранение',
 'fines':'Штрафы', 'services':'Прочие услуги', 'advertising':'Реклама',
 'adjustment':'Прочие начисления', 'costs':'Себестоимость', 'tax':'Налоговый резерв',
 'extra':'Внешние расходы по плану', 'profit':'Результат по учтённым операциям',
}
INCOME={'revenue','points','recalculation','partner','compensation','adjustment'}
EXPENSE=set(LABELS)-INCOME-{'profit'}


def _named(label,fallback):
    n=str(label).casefold().replace('_','').replace(' ','')
    if any(v in n for v in ('payperclick','promotion','advert','реклам','продвиж')):return 'advertising'
    if any(v in n for v in ('commission','комисс','вознагражден')):return 'commission'
    if 'компенсац' in n or 'compensation' in n:return 'compensation'
    if 'acquiring' in n or 'эквайр' in n:return 'acquiring'
    if 'crossdock' in n or 'кросс' in n:return 'crossdock'
    if 'packing' in n or 'packagecost' in n or 'упаков' in n:return 'packing'
    if 'storage' in n or 'хранен' in n:return 'storage'
    if 'fine' in n or 'штраф' in n:return 'fines'
    if any(v in n for v in ('обработкавозврат','обработканевыкуп','returnprocessing')):return 'return_processing'
    if any(v in n for v in ('доставкaдосц','доставкадосц','deliverytosc')):return 'sorting'
    if 'приёмк' in n or 'приемк' in n or 'intake' in n:return 'intake'
    if 'сортировоч' in n or 'sorting' in n:return 'sorting'
    if 'меставыдачи' in n or 'lastmile' in n:return 'lastmile'
    if 'обратн' in n or 'reverselog' in n:return 'reverse'
    if 'прямая' in n or 'forwardlog' in n:return 'forward'
    if any(v in n for v in ('logistic','delivery','логист','достав')):return 'logistics'
    return fallback


def source_parts(db,start,end):
    """Only split aggregates when their explanatory components reconcile exactly."""
    mapped={}
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='api_finance'").fetchone():return mapped
    for raw in db.execute('SELECT id,payload FROM api_finance WHERE day BETWEEN ? AND ?',(str(start),str(end))):
        data=json.loads(raw['payload']);prefix=PREFIX+raw['id']+':'
        def fee(key,value,fallback='services'):
            amount=money((value.get('accrued') or {}).get('amount'))
            mapped[prefix+key]=[(_named(value.get('type_name',''),fallback),amount,str(value.get('type_name') or LABELS[fallback]))]
        if data.get('non_item_fee'):fee('service',data['non_item_fee'])
        for i,value in enumerate(data.get('container_fees',[])):fee('container:'+str(i),value)
        for i,item in enumerate(data.get('items',[])):
            for j,value in enumerate(item.get('fees',[])):fee(f'{i}:fee:{j}',value)
            delivery=item.get('delivery') or {};services=delivery.get('services',[])
            if delivery.get('total_accrued') is not None and services:
                expected=money(delivery['total_accrued'].get('amount'))
                values=[(_named(v.get('type_name',''),'logistics'),money((v.get('accrued') or {}).get('amount')),str(v.get('type_name') or 'Логистика')) for v in services]
                if sum((v[1] for v in values),ZERO)==expected:mapped[prefix+f'{i}:delivery']=values
            elif delivery.get('total_accrued') is None:
                for j,value in enumerate(services):fee(f'{i}:delivery:{j}',value,'logistics')
    return mapped


def _category(kind):
    categories={'sale':'revenue','return':'revenue','points':'points','points_reversal':'points','partner':'partner',
        'service_recalculation':'recalculation','compensation':'compensation','commission':'commission',
        'service':'services','service_refund':'services','logistics':'logistics','logistics_refund':'logistics',
        'advertising':'advertising','advertising_refund':'advertising','adjustment':'adjustment','net':'adjustment','restock':'adjustment'}
    return {KINDS[k]:v for k,v in categories.items()}.get(kind)


def context(db,start,end):
    result,issues,_=snapshot(db,start,end)
    parts=source_parts(db,start,end)
    # IDs are not included in core.details: align to source IDs by its stable ordering.
    ledger=[dict(r) for r in db.execute('SELECT * FROM operations WHERE day BETWEEN ? AND ?',(str(start),str(end)))]
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='api_finance'").fetchone() and db.execute('SELECT 1 FROM api_finance WHERE day BETWEEN ? AND ? LIMIT 1',(str(start),str(end))).fetchone():
        from .api_ledger import project
        p=project(db,start,end)
        if not p.issues:
            ledger=[r for r in ledger if not r['id'].startswith(('api-ledger:','ozon-xlsx:'))]+p.rows
    raw_ids=[r['id'] for r in sorted(ledger,key=lambda r:(r['day'],r['id']))]
    return dict(result=result,issues=issues,parts=parts,raw_ids=raw_ids)


def report(db,start,end,sku,prepared=None):
    prepared=prepared or context(db,start,end)
    result=prepared['result'];issues=prepared['issues']
    empty=dict(values={key:None for key in LABELS},units=None,sold=None,returned=None,
        rows=[],shared=[],issues=list(issues),coverage_confirmed=False,complete=False,reason='Нет операций артикула за период.')
    if issues or result['stale_api'] or result['net_mode']:
        empty['reason']='Нужны сверенные подробные начисления за выбранный период.'
        return empty
    parts=prepared['parts'];raw_ids=prepared['raw_ids']
    own=[];shared=[];totals=defaultdict(lambda:ZERO);shared_keys=set()
    details=[];sold=ZERO;returned=ZERO;cost=ZERO;tax=ZERO;cost_missing=False
    for index,row in enumerate(result['details']):
        if row['sku'] and row['sku']!=sku:continue
        identifier=raw_ids[index] if index<len(raw_ids) else ''
        kind=_category(row['kind']);value=money(row['amount'])
        if kind is None:continue
        if identifier.endswith(':commission'):kind='commission'
        segments=parts.get(identifier,[(kind,value,row['kind'])])
        # Never let labels/components alter the original cashflow amount.
        if sum((v[1] for v in segments),ZERO)!=value:segments=[(kind,value,row['kind'])]
        if not row['sku']:
            for key,amount,label in segments:
                if amount:shared_keys.add(key);shared.append(dict(day=row['day'],category=key,label=label,amount=amount))
            continue
        own.append(row)
        if row['kind']==KINDS['sale']:sold+=money(row['quantity'])
        elif row['kind']==KINDS['return']:returned+=money(row['quantity'])
        cost+=money(row['cost']);tax+=money(row['tax']);cost_missing|=bool(row.get('issue'))
        for key,amount,label in segments:
            totals[key]+=amount;details.append(dict(day=row['day'],category=key,label=label,amount=amount,order=row['order_no']))
    if not own:return {**empty,'shared':shared,'reason':'Нет операций артикула за период.'}
    known_api=bool(get_setting(db,'api_last_success')) and bool(result['count']) and get_setting(db,'api_start')<=str(start)<=str(end)<=get_setting(db,'api_end') and bool(db.execute('SELECT 1 FROM api_finance WHERE day BETWEEN ? AND ? LIMIT 1',(str(start),str(end))).fetchone())
    values={k:(totals[k] if k in totals else ZERO if known_api else None) for k in LABELS}
    # A generic aggregate cannot establish a missing fine-grained component as zero.
    if totals['logistics']:
        for key in ('forward','reverse','lastmile','sorting','intake','return_processing','packing'):
            if key not in totals:values[key]=None
    if totals['services']:
        for key in ('acquiring','crossdock','packing','storage','fines'):
            if key not in totals:values[key]=None
    for key in shared_keys:values[key]=None
    values['costs']=None if cost_missing else -cost
    values['tax']=-tax if result['tax_adjustment']==0 else None
    # External business costs are not Ozon charges and are never inferred from API.
    values['extra']=None
    profit=sum((money(r['amount'])-money(r['cost'])-money(r['tax']) for r in own),ZERO)
    complete=not shared and not cost_missing and result['tax_adjustment']==0
    values['profit']=profit if complete else None
    reason='Общие расходы не распределены на артикул.' if shared else 'Нет подтверждённой себестоимости / налогового резерва.' if not complete else ''
    return dict(values=values,units=sold-returned,sold=sold,returned=returned,rows=details,shared=shared,
        issues=[],coverage_confirmed=known_api,complete=complete,reason=reason,shared_keys=shared_keys)
