"""Read-only, 100% buyout scenario for existing orders, never new demand.

Actual accounting is evaluated by core.calculate in an in-memory copy. Only
unrealized units are added; modeled charges already booked for those units are
replaced in that copy, so they are not charged twice. Unknown inputs stay unknown.
"""
from collections import Counter,defaultdict
from copy import deepcopy
from datetime import datetime
from decimal import Decimal as D
import hashlib,json,re
from . import unit_plan as plan,unit_multi as fields,unit_plan_tariffs as tariffs
from . import ordered_units
from .core import ZERO,money,get_setting,connect,calculate
from .api_ledger import project,OWNED
from . import forecast_expenses as expenses

PENDING={'awaiting_registration','acceptance_in_progress','awaiting_approve','awaiting_packaging','awaiting_deliver','arbitration','client_arbitration','delivering','driver_pickup','not_accepted','sent_by_seller','delivered'}
TERMINAL={'posting_returned_to_warehouse','posting_canceled','returned','returning','cancelled','canceled'}
MODELED={'sale','commission','logistics','points','points_reversal','partner','service_recalculation'}
NOTE='Сценарий 100% выкупа уже оформленных товаров: без новых заказов, новых отмен и возвратов. Уже отменённые, возвращённые и учтённые продажи повторно не прогнозируются. Итог = прибыль по учтённым начислениям за период + ожидаемое изменение по оставшимся заказам этого периода. Выкуп может состояться позже окончания периода.'
COST_NOTE='Оценка включает комиссию, эквайринг, доставку и обработку, рекламу, прочие расходы, себестоимость и налоговый резерв по настройкам «Обзора». Реклама — резерв 10% от предельной цены без предположения о дополнительном возмещении этого резерва соинвестом, но не меньше уже списанного по заказу. Остальные статьи — средние по завершённым продажам за доступные 90 дней в пределах текущих правил соинвеста. Общие уже оплаченные расходы распределяются оценочно по количеству проданных и оставшихся изделий, чтобы не резервировать их повторно. Новые отмены и возвраты не предполагаются. Соинвест и будущие удержания — предварительная модель. Снимок тарифов — 07.12.2026.'
BUYOUT_NOTE='Выкуп Ozon: условная оценка по обычной модели цены, комиссии, соинвеста и доставки по маршруту. Это допущение по вашему выбору, а не среднее фактических списаний по выкупам Ozon; особые удержания и валютные условия могут отличаться.'


def _number(value,label):
    if value is None or isinstance(value,str) and not value.strip():raise ValueError('Нет '+label+'.')
    if isinstance(value,dict):
        if value.get('currency')!='RUB':raise ValueError('Не подтверждена валюта RUB: '+label+'.')
        value=value.get('amount')
        if value is None or isinstance(value,str) and not value.strip():raise ValueError('Нет '+label+'.')
    return money(value)


def _cluster(value,options):
    def normal(v):return re.sub(r'[^\w]','',str(v or '').casefold().replace('ё','е'))
    matches=[name for name in options if normal(name)==normal(value)]
    if len(matches)!=1:raise ValueError('Не сопоставлен кластер '+str(value or '(не получен)')+'.')
    return matches[0]


def selected_postings(db,start,end):
    coverage=ordered_units.summary(db,start,end)
    if coverage['total'] is None:return [],coverage
    row=db.execute('SELECT payload FROM api_order_snapshots WHERE start<=? AND end>=? ORDER BY id DESC LIMIT 1',(str(start),str(end))).fetchone()
    selected=set(coverage['schemes']);postings={p['posting_number']:p for p in json.loads(row[0]) if not p.get('schema') or p['schema'] in selected}
    children=defaultdict(list)
    for number,p in postings.items():
        if p.get('parent_posting_number') in postings:children[p['parent_posting_number']].append(number)
    out=[]
    for root,p in postings.items():
        if p.get('parent_posting_number') in postings:continue
        stamp=datetime.fromisoformat(p['order_created_at'].replace('Z','+00:00')).astimezone(ordered_units.MOSCOW).date().isoformat()
        if not str(start)<=stamp<=str(end):continue
        queue=[root]
        while queue:
            number=queue.pop();current=postings[number];queue.extend(children[number])
            if current['status']!=ordered_units.SPLIT_STATUS:out.append({**current,'forecast_order_day':stamp})
    return out,coverage


def _cost(db,sku,day):
    row=db.execute('SELECT amount,estimated FROM costs WHERE sku=? AND since<=? ORDER BY since DESC LIMIT 1',(sku,str(day))).fetchone()
    if row is None:raise ValueError('Нет себестоимости на дату оценки.')
    return _number(row[0],'себестоимости'),bool(row[1])


def estimate(db,posting,product,data,day,group_common=None):
    """One ordered unit at 100% buyout; exact observed route, no demand weights."""
    flag=product.get('is_marketplace_buyout')
    buyout=flag is True or isinstance(flag,str) and flag.strip().lower()=='true'
    if not buyout and flag is not None and flag is not False and not (isinstance(flag,str) and flag.strip().lower()=='false'):raise ValueError('Не распознан признак выкупа Ozon; обычные условия не подтверждены.')
    from .forecast_inputs import profile,POINTS,load
    if buyout and not load(db).get('approximate_buyout',True):raise ValueError('Выкуп Ozon: приближённая оценка отключена в параметрах прогноза.')
    data,profile_notes=profile(db,posting,product,data,group_common)
    details=posting.get('forecast_data') or {}
    if not details.get('version'):raise ValueError('Нажмите «Обновить»: в сохранённых заказах ещё нет кластеров и финансовых данных для прогноза.')
    origin=_cluster(details.get('cluster_from_name') or details.get('cluster_from'),tariffs.origins())
    dest=_cluster(details.get('cluster_to_name') or details.get('cluster_to'),tariffs.clusters())
    matches=[p for p in details.get('products',[]) if str(p.get('product_id'))==str(product.get('sku'))]
    if len(matches)>1:raise ValueError('Неоднозначная цена SKU в отправлении.')
    financial=matches[0] if matches else {};row=fields.to_row(data);notes=list(profile_notes)
    if buyout:notes.append(BUYOUT_NOTE)
    api_price=financial.get('price') is not None
    price=financial.get('price')
    if price is None:
        price=row['Предельная цена, ₽'];notes.append('Цена до соинвеста — из плана')
    price=_number(price,'цены до соинвеста')
    if price<=0:raise ValueError('Цена должна быть больше нуля.')
    # FBS has an explicitly described customer_price. FBO's generic product.price
    # does not establish this business meaning; use the declared plan share.
    buyer=financial.get('customer_price')
    if buyer is not None:
        if financial.get('customer_currency_code') not in (None,'RUB'):raise ValueError('Цена покупателя не в RUB.')
        buyer=_number(buyer,'цены покупателя')
        if not 0<=buyer<=price:raise ValueError('Цена покупателя противоречит цене до соинвеста.')
        coinvest=(1-buyer/price)*100
    else:
        coinvest=_number(row['Соинвест, %'],'планового соинвеста');notes.append('Соинвест — из плана')
    if financial.get('currency_code') not in (None,'RUB'):raise ValueError('Цена продавца не в RUB.')
    quoted=product.get('price')
    if isinstance(quoted,dict) and quoted.get('currency') not in (None,'RUB'):raise ValueError('Товар не в RUB.')
    if api_price and financial.get('currency_code')!='RUB' and not (isinstance(quoted,dict) and quoted.get('currency')=='RUB') and financial.get('commissions_currency_code')!='RUB':raise ValueError('Не подтверждена валюта RUB для цены отправления.')
    cfg=plan.validate_settings(data.get('_plan_settings') or {})
    declared_cfg=deepcopy(cfg)
    if posting.get('schema') not in ('fbo','fbs'):raise ValueError('Неизвестна схема FBO / FBS.')
    scheme='FBS' if posting['schema']=='fbs' else row['Схема']
    if scheme not in ('FBO','FBO ПВЗ','FBS') or (posting['schema']=='fbo' and scheme=='FBS'):raise ValueError('Схема в плане не совпадает с отправлением.')
    if scheme=='FBS' and cfg.get('fbs_point') not in POINTS:raise ValueError('Укажите общую точку сдачи FBS в параметрах прогноза.')
    volume=_number(row['Объём, л'],'объёма товара в упаковке')
    forward=tariffs.rate(tariffs.tier(volume),origin,dest,price,posting['forecast_order_day'])
    try:cost,estimated=_cost(db,product['offer_id'],day)
    except ValueError:
        if db.execute('SELECT 1 FROM costs WHERE sku=? LIMIT 1',(product['offer_id'],)).fetchone() or 'Себестоимость, ₽' not in data.get('_cuff_group_filled',[]) or row['Себестоимость, ₽'] is None:raise
        cost=_number(row['Себестоимость, ₽'],'общей себестоимости кафф');estimated=True
        notes.append('Себестоимость — из общей юнитки кафф, только для прогноза')
    if estimated:notes.append('Себестоимость помечена примерной')
    rate=financial.get('commission_percent')
    if rate is not None:
        if financial.get('commissions_currency_code') not in (None,'RUB'):raise ValueError('Комиссия не в RUB.')
        row['Комиссия, %']=float(_number(rate,'процента комиссии'));cfg['category']=None
    else:notes.append('Комиссия — по условиям плана')
    row.update({'Артикул':product['offer_id'],'Предельная цена, ₽':float(price),'Соинвест, %':float(coinvest),'Себестоимость, ₽':float(cost),'Схема':scheme,'Выкуп, %':100,'ДРР на заказ, %':0,'НДС, %':'0%','Приёмка FBO':'Бесплатная'})
    # Stock intake/supply was performed before an FBO customer order. These
    # expenses remain in actuals; no second supply or advertising is simulated.
    cfg={k:v for k,v in cfg.items() if not k.startswith('manual_')}
    cfg.update(as_of=posting['forecast_order_day'],coinvest_mode='new' if posting['forecast_order_day']>='2026-12-01' else 'old',logistics_mode='manual',forward_tariff=float(forward),reverse_tariff=0.,crossdock_unit=0.,supply_mode='self',fbs_origin=origin,
        legal='ooo',tax_system='none',tax_rate=0.,no_other_expenses=True,fbs_late_pct=0.)
    # Existing business overhead is in actuals, not a second per-unit allocation.
    for h in ('Прочие+косвен./мес, ₽','Расходы на артикул/мес, ₽','Взносы фикс./год, ₽'):row[h]=0
    source=fields.from_row(row,data);source['_plan_extras']={'storage_month':0}
    evaluated=plan.evaluate(source,cfg);v=evaluated['settled']
    required=('revenue','commission','acquiring','forward','intake','lastmile','sorting','other')
    missing=[k for k in required if v.get(k) is None]
    if missing:raise ValueError('; '.join(evaluated['reasons'][:4]) or 'Не хватает параметров расчёта.')
    return dict(cash={k:v[k] for k in required},intake_gross=-evaluated['values']['intake'],tariff=forward,cost=cost,origin=origin,dest=dest,price=price,
        lastmile_unlimited=price*_number(cfg['lastmile_pct'],'процента доставки до выдачи')/100,
        intake_per_posting=scheme=='FBS',scheme=scheme,notes=notes,source=source,settings=cfg,approximate_buyout=buyout,declared_settings=declared_cfg)


def _history(db,start,end):
    """Use the same projection as actual accounting, including older sales."""
    all_rows=[dict(r) for r in db.execute('SELECT * FROM operations')]
    a=get_setting(db,'api_start');b=get_setting(db,'api_end')
    if a and b and get_setting(db,'api_last_success'):
        p=project(db,a,b)
        all_rows=[r for r in all_rows if not (a<=r['day']<=b and r['id'].startswith(('api-ledger:','ozon-xlsx:')))]+p.rows
    return all_rows


def _cash_rows(key,number,sku,quantity,values,day,new):
    kinds={'revenue':'sale','commission':'commission','acquiring':'service','forward':'logistics','intake':'service','lastmile':'logistics','sorting':'logistics','funding':'service_recalculation' if new else 'points','shipping_service':'service','advertising':'advertising','miscellaneous':'service'}
    out=[]
    for name,value in values.items():
        if value==0 and name!='revenue':continue
        out.append(dict(id='open-forecast:'+key+':'+name,day=str(day),order_no=number,sku=sku,name=sku,kind=kinds[name],amount=str(value*quantity),qty=str(quantity if name=='revenue' else 0)))
    return out


def _simulate(db,base,additions,removed,forecast_costs=None):
    """The financial formula, cost history and tax clamp remain core.calculate."""
    memory=connect(':memory:')
    try:
        db.backup(memory)
        with memory:
            memory.execute('DELETE FROM operations WHERE day BETWEEN ? AND ? AND '+OWNED,(base.start,base.end))
            memory.execute('INSERT OR REPLACE INTO settings VALUES(?,?)',('tax_base',get_setting(db,'tax_base','sales')))
            memory.execute("INSERT OR IGNORE INTO imports(digest,name) VALUES('open-order-scenario','Сценарий 100% выкупа')")
            for r in base.rows+additions:
                if r['id'] in removed:continue
                memory.execute('INSERT OR REPLACE INTO operations VALUES(?,?,?,?,?,?,?,?,?)',(r['id'],r['day'],r['order_no'],r['sku'],r.get('name') or r['sku'],r['kind'],str(r['amount']),str(r['qty']),'open-order-scenario'))
            for sku,cost in (forecast_costs or {}).items():
                if not memory.execute('SELECT 1 FROM costs WHERE sku=? AND since<=?',(sku,base.end)).fetchone():
                    memory.execute('INSERT OR IGNORE INTO products VALUES(?,?)',(sku,sku))
                    memory.execute('INSERT INTO costs VALUES(?,?,?,?,?)',(sku,base.end,str(cost),1,'Общая юнитка кафф · только сценарий'))
        return calculate(memory,base.start,base.end)
    finally:memory.close()


def _line_profit(db,sku,cost,rows,day):
    memory=connect(':memory:')
    try:
        with memory:
            memory.execute('INSERT INTO products VALUES(?,?)',(sku,sku))
            memory.execute('INSERT INTO costs VALUES(?,?,?,?,?)',(sku,str(day),str(cost),0,''))
            memory.executemany('INSERT INTO settings VALUES(?,?)',[(k,get_setting(db,k,v)) for k,v in (('tax_rate','4'),('tax_base','sales'))])
            memory.execute("INSERT INTO imports(digest,name) VALUES('line','Прогноз')")
            memory.executemany('INSERT INTO operations VALUES(?,?,?,?,?,?,?,?,?)',[(r['id'],r['day'],r['order_no'],r['sku'],r['name'],r['kind'],r['amount'],r['qty'],'line') for r in rows])
        return calculate(memory,str(day),str(day))
    finally:memory.close()


def report(db,start,end):
    postings,coverage=selected_postings(db,start,end)
    empty=dict(total=None,addition=None,fact=None,pending_units=None,covered_units=0,rows=[],reasons=[],partial_addition=None,approximate_buyout_units=0)
    if coverage['total'] is None:return {**empty,'reasons':[coverage['reason']]}
    baseline=project(db,start,end)
    if baseline.issues:return {**empty,'reasons':['Нужны сверенные финансовые начисления за выбранный период.']}
    actual=_simulate(db,baseline,[],set())
    base_known=not actual['missing'] and not actual['net_mode'] and not actual['stale_api']
    history=_history(db,start,end);sold=Counter();returned=set()
    stats=expenses.sample(db,history,end)
    from .unit_actual import source_parts
    classified=source_parts(db,start,end)
    sale_groups=set()
    def group(r):return (r['id'].split(':')[2] if r['id'].startswith('api-ledger:accrual:') else r['id'],r['order_no'],r['sku'])
    def modeled_amount(r,include_intake=False):
        segments=expenses.segments(r,classified)
        if segments:
            return sum((v for category,v,_ in segments if category in ('commission','acquiring','forward','lastmile','logistics','sorting','advertising') or category in expenses.EXTRA and (category!='intake' or include_intake)),ZERO)
        return money(r['amount']) if r['kind'] in MODELED-{'sale'} else ZERO
    for r in history:
        key=(r['order_no'],r['sku'])
        if r['kind']=='sale':sold[key]+=money(r['qty']);sale_groups.add(group(r))
        if r['kind']=='return':returned.add(key);sale_groups.add(group(r))
    unresolved_sales=set();links={str(r[0]):r[1] for r in db.execute('SELECT ozon_sku,sku FROM product_links')}
    for raw in db.execute('SELECT id,payload FROM api_finance'):
        payload=json.loads(raw['payload']);number=payload.get('posting',{}).get('posting_number','')
        for item in payload.get('items',[]):
            amount=(item.get('commission') or {}).get('sale_amount') or {}
            if amount.get('amount') is not None and money(amount['amount'])!=0:
                article=links.get(str(item.get('sku')));event=(raw['id'].split(':')[-1],number,article)
                if article and event not in sale_groups:unresolved_sales.add((number,article))
    plans={}
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='unit_scenarios'").fetchone():
        for r in db.execute('SELECT sku,payload FROM unit_scenarios ORDER BY updated,id'):plans[r['sku']]=json.loads(r['payload'])
    from .unit_groups import common
    group_common=common(db)
    prepared=[];rows=[];pending=0;reasons=[];covered=0;approximate=0;removed=set();additions=[];blocked=False;forecast_costs={}
    for p in postings:
        by_article=defaultdict(list)
        for line in p['products']:by_article[line['offer_id']].append(line)
        combined=[]
        for article,lines in by_article.items():
            product=dict(lines[0]);product['quantity']=sum(q['quantity'] for q in lines)
            if any(str(q.get('sku'))!=str(product.get('sku')) or q.get('price')!=product.get('price') or q.get('is_marketplace_buyout')!=product.get('is_marketplace_buyout') for q in lines):product['forecast_composition_issue']=True
            combined.append(product)
        p={**p,'products':combined}
        if p['status']=='cancelled' or p.get('substatus') in TERMINAL:continue
        for product in p['products']:
            sku=product['offer_id'];number=p['posting_number'];key=(number,sku);qty=D(product['quantity'])-sold[key]
            if qty<0:
                blocked=True;reasons.append('Продано больше состава отправления: '+number+' / '+sku)
                continue
            if qty==0:continue
            # A known return without its source sale cannot be projected as a new sale.
            if key in returned and not sold[key]:
                reasons.append('Есть возврат без исходной продажи: '+number+' / '+sku);pending+=product['quantity'];rows.append({'Отправление':number,'Артикул':sku,'К выкупу, шт.':None,'Что проверить':reasons[-1]});continue
            pending+=qty
            row={'Отправление':number,'Артикул':sku,'К выкупу, шт.':int(qty) if qty==qty.to_integral_value() else None,'Откуда':None,'Куда':None,'Прямая логистика, ₽':None,'Ожидается до налога, ₽':None,'Прибыль при выкупе, ₽ (оценка)':None,'Что проверить':''}
            details=p.get('forecast_data') or {}
            for label,keyname,options in (('Откуда','cluster_from',tariffs.origins()),('Куда','cluster_to',tariffs.clusters())):
                try:row[label]=_cluster(details.get(keyname+'_name') or details.get(keyname),options)
                except ValueError:pass
            try:
                if key in unresolved_sales:raise ValueError('Есть начисление продажи / возврата без подтверждённого количества. Повторный выкуп не прогнозируется.')
                if product.get('forecast_composition_issue'):raise ValueError('Неоднозначные цены / SKU одного артикула в отправлении.')
                if p['status'] not in PENDING:raise ValueError('Неизвестный статус: '+p['status'])
                if qty!=qty.to_integral_value():raise ValueError('Не подтверждено оставшееся количество.')
                future=estimate(db,p,product,plans.get(sku),end,group_common)
                # The original declaration (before forecast overrides) controls
                # a no-history fallback; missing data never silently mean zero.
                from .forecast_inputs import load
                extra,extra_note=expenses.quote(stats,sku,future['scheme'],future['declared_settings'],load(db).get('extra_unit'))
                future['extra']=extra;future['notes'].append(extra_note)
                include_intake=future['cash']['intake']<0 or future['scheme']!='FBS'
                precharges=[{**r,'forecast_replaced_amount':modeled_amount(r,include_intake=include_intake)} for r in baseline.rows if (r['order_no'],r['sku'])==key and group(r) not in sale_groups and modeled_amount(r,include_intake=include_intake)!=0]
                if sold[key] and precharges:raise ValueError('Частичный выкуп: нельзя однозначно отнести предварительные удержания к оставшимся изделиям.')
                row['Себестоимость, ₽']=float(future['cost']*qty)
                row['Прямая логистика по тарифу, ₽']=float(future['tariff']*qty)
                row.update({'Откуда':future['origin'],'Куда':future['dest'],'Прямая логистика, ₽':float(-future['cash']['forward']*qty),'Что проверить':'; '.join(future['notes']) or 'Расчёт по данным отправления'})
                prepared.append(dict(posting=p,product=product,quantity=qty,estimate=future,row=row,precharges=precharges))
            except (ValueError,KeyError,TypeError) as exc:row['Что проверить']=str(exc);reasons.append(str(exc))
            rows.append(row)
    # Last-mile 25 RUB cap and FBS acceptance are per posting, not per unit.
    groups=defaultdict(list)
    credits=expenses.shared_credit(expenses.booked_pools(baseline.rows,classified),prepared,baseline.rows,rows)
    for item in prepared:groups[item['posting']['posting_number']].append(item)
    for number,items in groups.items():
        p=items[0]['posting'];all_keys={(q['offer_id'],str(q.get('sku'))) for q in p['products']}
        estimated_keys={(i['product']['offer_id'],str(i['product'].get('sku'))) for i in items}
        if not all_keys<=estimated_keys and any(i['estimate']['lastmile_unlimited']>0 for i in items):
            for item in items:
                item['row']['Что проверить']='Не хватает данных полного состава отправления для ограничения доставки до выдачи.'
            continue
        if len({(i['estimate']['scheme'],i['estimate']['settings'].get('fbs_point') if i['estimate']['scheme']=='FBS' else None) for i in items})>1:
            for item in items:item['row']['Что проверить']='Условия схемы / точки сдачи товаров одного отправления противоречат друг другу.'
            continue
        total_quantity=sum((D(i['product']['quantity']) for i in items),ZERO)
        sorting=ZERO
        if any(i['estimate']['cash']['sorting']<0 for i in items):
            try:weight_kg=sum((_number(fields.to_row(i['estimate']['source'])['Вес, кг'],'веса товара')*D(i['product']['quantity']) for i in items),ZERO)
            except ValueError as exc:
                for item in items:item['row']['Что проверить']=str(exc)
                continue
            sorting=D(7)+min(D(32),max(ZERO,tariffs.ceil(weight_kg-3)))
        weights=[i['estimate']['lastmile_unlimited']*D(i['product']['quantity']) for i in items];weight=sum(weights,ZERO);cap=min(D(25),weight)
        for item,w in zip(items,weights):
            q=item['quantity'];f=item['estimate'];overrides={'sorting':sorting/total_quantity,'lastmile':cap*w/weight/D(item['product']['quantity']) if weight else ZERO}
            if f['intake_per_posting']:overrides['intake']=f['intake_gross']/sum((D(i['product']['quantity']) for i in items),ZERO)
            evaluated=plan.evaluate(f['source'],f['settings'],cash_overrides=overrides);reevaluated=evaluated['settled']
            v={k:reevaluated[k] for k in f['cash']}
            cv=evaluated['meta']['coinvest'];funding=cv['premium'] if p['forecast_order_day']>='2026-12-01' else cv['credit']
            v['funding']=funding;v['shipping_service']=v.pop('other')-funding
            credited=credits.get((number,item['product']['offer_id']),Counter())
            booked_ads=sum((-amount for charged in item['precharges'] for category,amount,_ in expenses.segments(charged,classified) if category=='advertising'),ZERO)
            ad_credit=max(ZERO,credited['advertising'])
            v['advertising']=-max(f['price']*expenses.AD_RATE,(booked_ads+ad_credit)/q)
            categories=expenses.EXTRA-({'intake'} if f['scheme']=='FBS' else set());booked_extra=Counter()
            for charged in item['precharges']:
                for category,amount,_ in expenses.segments(charged,classified):
                    if category in categories:booked_extra[category]-=amount
            extra_targets={k:max(f['extra'].get(k,ZERO)*q,booked_extra[k]+max(ZERO,credited[k])) for k in categories}
            v['miscellaneous']=-sum(extra_targets.values(),ZERO)/q
            other_credit=sum((max(ZERO,credited[k]) for k in categories),ZERO)
            if booked_ads+ad_credit>f['price']*expenses.AD_RATE*q:item['row']['Что проверить']+='; Реклама выше 10%: сохранена уже списанная сумма'
            if any(booked_extra[k]+max(ZERO,credited[k])>f['extra'].get(k,ZERO)*q for k in categories):item['row']['Что проверить']+='; Прочие расходы не ниже уже списанной суммы'
            # Plain acquiring charges may be a separate service; only explicit
            # categories we can model are replaced. Other shared costs stay put.
            for charged in item['precharges']:
                offset=dict(charged);offset.update(id='open-forecast-offset:'+charged['id'],amount=str(-charged['forecast_replaced_amount']),qty='0')
                additions.append(offset)
            token=hashlib.sha256((number+'\0'+item['product']['offer_id']).encode()).hexdigest()[:24]
            for key,credit in (('advertising',ad_credit),('other',other_credit)):
                if credit:
                    additions.append(dict(id='open-forecast-shared:'+token+':'+key,day=str(end),order_no=number,sku=item['product']['offer_id'],name=item['product']['offer_id'],kind='advertising_refund' if key=='advertising' else 'service_refund',amount=str(credit),qty='0'))
            if ad_credit or other_credit:item['row']['Что проверить']+='; Часть общих уже оплаченных расходов отнесена на эти единицы оценочно по количеству'
            additions.extend(_cash_rows(token,number,item['product']['offer_id'],q,v,end,p['forecast_order_day']>='2026-12-01'))
            item['row']['Прямая логистика, ₽']=float(-v['forward']*q)
            item['row']['Ожидается до налога, ₽']=float((sum(v.values(),ZERO)-f['cost'])*q)
            item['row']['Учтено по этим статьям, ₽']=float(sum((r['forecast_replaced_amount'] for r in item['precharges']),ZERO))
            line=_line_profit(db,item['product']['offer_id'],f['cost'],_cash_rows(token,number,item['product']['offer_id'],q,v,end,p['forecast_order_day']>='2026-12-01'),end)
            composition='; '.join(expenses.LABELS[category]+': '+str(value.quantize(D('.01')))+' ₽' for category,value in sorted(extra_targets.items()) if value)
            item['row'].update({'Прибыль при выкупе, ₽ (оценка)':float(line['profit']),'Комиссия после соинвеста, ₽':float(-v['commission']*q),'Эквайринг, ₽':float(-v['acquiring']*q),'Реклама — резерв 10%, ₽':float(-v['advertising']*q),'Прочие расходы (оценка), ₽':float(-v['miscellaneous']*q),'Состав прочих расходов':composition or 'Нет дополнительных расходов по источнику','Налоговый резерв, ₽':float(line['tax']),'Уже учтено общих расходов (оценка), ₽':float(ad_credit+other_credit)})
            item['row']['Обработка и доставка до выдачи, ₽']=float(-(v['intake']+v['lastmile']+v['sorting']+v['shipping_service'])*q)
            item['row']['Ожидаемая выручка и выплаты, ₽']=float((v['revenue']+v['funding'])*q)
            forecast_costs[item['product']['offer_id']]=f['cost']
            covered+=int(q)
            if f['approximate_buyout']:approximate+=int(q)
    after=_simulate(db,baseline,additions,removed,forecast_costs)
    partial=after['profit']-actual['profit'] if base_known and not after['missing'] else None
    complete=pending==D(pending).to_integral_value() and covered==pending and base_known and not after['missing'] and not blocked
    if not base_known:reasons.append('Не завершён фактический расчёт прибыли / себестоимости.')
    return dict(total=after['profit'] if complete else None,addition=partial if complete else None,fact=actual['profit'] if base_known else None,
        pending_units=int(pending) if pending==D(pending).to_integral_value() else None,covered_units=covered,rows=rows,reasons=list(dict.fromkeys(reasons)),partial_addition=partial,approximate_buyout_units=approximate)
