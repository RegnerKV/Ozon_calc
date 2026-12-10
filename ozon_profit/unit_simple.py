"""Compact manual assumptions + frozen, explicitly estimated article history.

Uses the existing forecast convention: commission / buyer revenue, other fees
and service recalculations / net sold units. Never alters the actual ledger.
"""
from datetime import datetime,timezone
from decimal import Decimal as D
from .core import money,ZERO,get_setting
from .unit_economics import dec,UnitError
from .unit_actual import report,LABELS,INCOME,EXPENSE

MODEL='history-unit-v1'
MANUAL={'B':'Артикул','N':'Предельная цена, ₽','I':'Соинвест, %','P':'Себестоимость, ₽'}
EXCLUDED={'profit','costs','tax','extra'}


def parameters(data):
    data=dict(data)
    # The previous planning model explicitly used M / (1 - I). This adapts
    # old saved plans only; it is never used for historical API seller prices.
    if data.get('_unit_model')!=MODEL and data.get('N') in (None,'') and data.get('M') not in (None,'') and data.get('I') not in (None,''):
        share=dec(data['I'])
        if 0<=share<1:data['N']=float(dec(data['M'])/(1-share))
    return data


def buyer_price(data):
    data=parameters(data)
    price=dec(data['N']) if data.get('N') not in (None,'') else None
    share=dec(data['I']) if data.get('I') not in (None,'') else None
    if price is not None and price<=0:raise UnitError('Предельная цена должна быть положительной.')
    if share is not None and not 0<=share<1:raise UnitError('Соинвест должен быть от 0 до менее 100%.')
    if price is None or share is None:return None
    return price*(1-share)


def capture(db,data,start,end,prepared=None):
    if str(end)<str(start):raise ValueError('Проверьте даты истории плана.')
    data=parameters(data)
    facts=report(db,start,end,data['B'],prepared);units=facts['units']
    components={}
    for row in facts['rows']:
        key=row['category']
        if key in ('compensation','adjustment'):continue
        components[key]=components.get(key,ZERO)+row['amount']
    for key,value in facts['values'].items():
        if value==0 and key not in EXCLUDED|{'compensation','adjustment'}:components.setdefault(key,ZERO)
    basis=dict(start=str(start),end=str(end),saved_at=datetime.now(timezone.utc).isoformat(),
        values={k:str(v/units) for k,v in components.items()} if units is not None and units>0 else {},
        shared_keys=sorted(facts.get('shared_keys',set())),
        covered=bool(facts['rows']) and units is not None and units>0 and not facts['issues'],
        tax_rate=get_setting(db,'tax_rate','4'),tax_base=get_setting(db,'tax_base','sales_points'),
        units=str(units) if units is not None else None,reason=facts['reason'])
    price=components.get('revenue',ZERO)/units if units is not None and units>0 else None
    basis['buyer']=str(price) if price is not None else None
    basis['cost']=None
    if data.get('P') not in (None,''):basis['cost']=str(dec(data['P']))
    else:
        from .unit_store import today
        cost=db.execute('SELECT amount FROM costs WHERE sku=? AND since<=? ORDER BY since DESC LIMIT 1',(data['B'],str(today()))).fetchone()
        if cost:basis['cost']=cost[0]
    return {**data,'_unit_model':MODEL,'_unit_basis':basis}


def evaluate(data):
    values={key:None for key in LABELS};reasons=[]
    price=buyer_price(data);values['revenue']=price
    if price is None:reasons.append('Укажите предельную цену и соинвест.')
    basis=data.get('_unit_basis') or {};raw={k:dec(v) for k,v in basis.get('values',{}).items()}
    reference_buyer=dec(basis['buyer']) if basis.get('buyer') is not None else None
    for key,amount in raw.items():
        if key in EXCLUDED or key=='revenue':continue
        if key in ('commission','points','partner'):
            values[key]=amount*price/reference_buyer if price is not None and reference_buyer is not None and reference_buyer>0 else None
        else:values[key]=amount
    overrides=data.get('_unit_overrides') or {}
    for key,value in overrides.items():
        if key not in LABELS or key in ('revenue','profit','costs','tax'):continue
        if value is not None:
            amount=dec(value)
            if amount<0:raise UnitError('Плановая сумма статьи должна быть неотрицательной.')
            values[key]=-amount if key in EXPENSE else amount
    cost=data.get('P') if data.get('P') not in (None,'') else basis.get('cost')
    if cost is not None:values['costs']=-dec(cost)
    else:reasons.append('Нет себестоимости.')
    unresolved=set(basis.get('shared_keys',[]))-set(k for k,v in overrides.items() if v is not None)
    if unresolved:reasons.append('В истории есть расходы / начисления без артикула: '+', '.join(LABELS.get(k,k) for k in sorted(unresolved))+'. Уточните плановые суммы этих статей.')
    if not basis.get('covered'):reasons.append('Нет полной истории продаж артикула для оценки удержаний. Доступны цена и себестоимость; остальные статьи можно уточнить вручную.')
    # Imported ad/order assumptions can be computed without asking for them again.
    if overrides.get('advertising') is None and data.get('_unit_ad_order_pct') is not None:
        buyout=data.get('_unit_buyout')
        if buyout is not None and dec(buyout)>0 and data.get('N') is not None:
            values['advertising']=-dec(data['N'])*dec(data['_unit_ad_order_pct'])/dec(buyout)
    active_keys=set(raw)-EXCLUDED-{'revenue'}
    active_keys|={k for k,v in overrides.items() if v is not None and k in LABELS and k not in EXCLUDED}
    if values['advertising'] is not None:active_keys.add('advertising')
    # No history requires manual amounts for each broad expense family. Do not
    # turn missing fees into a free marketplace just to show a profit number.
    manual_coverage=all(overrides.get(k) is not None for k in ('commission','logistics','services','advertising'))
    covered=basis.get('covered') or manual_coverage
    if covered and not unresolved and price is not None and cost is not None and all(values[k] is not None for k in active_keys):
        net=price+sum((values[k] for k in active_keys),ZERO)
        base=basis.get('tax_base','sales_points');taxable=price
        if base in ('sales_points','sales_points_partner'):taxable+=sum((values.get(k) or ZERO for k in ('points',)),ZERO)
        if base in ('sales_partner','sales_points_partner'):taxable+=values.get('partner') or ZERO
        if base=='net':taxable=net
        values['tax']=-max(ZERO,taxable)*dec(basis.get('tax_rate','4'))/100
        extra=-dec(overrides['extra']) if overrides.get('extra') is not None else ZERO
        values['extra']=extra if overrides.get('extra') is not None else None
        values['profit']=net+values['costs']+values['tax']+extra
        if manual_coverage:reasons=[r for r in reasons if not r.startswith('Нет полной истории')]
    return dict(values=values,reasons=reasons,basis=basis,estimated=True,
        note='Оценка по зафиксированной истории: комиссия — доля оплаты покупателя, остальные удержания и пересчёты услуг — средние на проданную штуку. Условия соинвеста и тарифы будущих продаж могут отличаться. Разовые компенсации задаются отдельным предположением.')
