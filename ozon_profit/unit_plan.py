"""Independent per-unit planning model. Inputs + versioned tariffs, never history.

The P&L has one set of leaves: subtotals are display rows and never expenses.
Gross tariff view and expected cash-after-coinvest view have the same profit.
"""
from copy import deepcopy
from datetime import datetime,timezone
from decimal import Decimal as D,ROUND_HALF_UP
from . import unit_multi as fields,unit_plan_tariffs as tariff
from .unit_economics import dec,UnitError

MODEL='tariff-plan-2026-12-v1'
Z=D(0)
LABELS={
 'revenue':'Предельная цена','commission':'Комиссия Ozon','acquiring':'Эквайринг',
 'forward':'Логистика прямая','intake':'Приёмка','lastmile':'До места выдачи',
 'reverse':'Обратная логистика','return_processing':'Обработка возврата','sorting':'Доставка до СЦ',
 'packing':'Доупаковка при невыкупе','logistics_total':'Логистика общая',
 'advertising':'Реклама','costs':'Себестоимость','crossdock':'Кросс-докинг','storage':'Хранение',
 'other':'Прочее','ins_fixed':'Страховые взносы фиксированные','ins_variable':'Страховые взносы переменные',
 'expense_total':'ИТОГО расходов','profit_before_tax':'Прибыль до налогов','vat':'НДС к уплате',
 'tax':'Налог','profit':'Чистая прибыль',
}
LOG_KEYS=('forward','intake','lastmile','reverse','return_processing','sorting','packing')
EXPENSE_KEYS=('commission','acquiring',*LOG_KEYS,'advertising','costs','crossdock','storage','other','ins_fixed','ins_variable')
TOTALS={'logistics_total','expense_total','profit_before_tax','profit'}


def defaults(day):
    return dict(as_of=str(day),acquiring_pct=1.,lastmile_pct=.7,tax_system='none',tax_rate=0.,legal='ip',has_staff=False,
        no_other_expenses=False,coinvest_mode='new' if str(day)>='2026-12-01' else 'old',
        logistics_mode='clusters',shares={},warehouses=[],fbs_origin=None,fbs_point=None,returns_to_ozon=True,
        fbs_hours='6',fbs_index='2',fbs_late_pct=0.,old_speed_pct=0.,
        supply_mode='box',supply_channel='sc',supply_zone=None,deferral_days=0,fashion_program=False,
        forward_tariff=None,reverse_tariff=None,crossdock_unit=None,category=None,ip_variable_pct=1.)


def validate_settings(cfg):
    from datetime import date
    if not isinstance(cfg,dict):raise UnitError('Не найдены условия планового расчёта.')
    if not cfg.get('as_of'):raise UnitError('Укажите тарифную дату плана.')
    try:date.fromisoformat(cfg['as_of'])
    except (ValueError,TypeError) as exc:raise UnitError('Неверная тарифная дата плана.') from exc
    cfg={**defaults(cfg['as_of']),**deepcopy(cfg)}
    if cfg['as_of']<'2026-08-28':raise UnitError('Снимок плановых тарифов поддерживает даты с 28.08.2026.')
    if cfg.get('coinvest_mode') not in ('old','new'):raise UnitError('Выберите порядок зачёта соинвеста.')
    if cfg.get('tax_system') not in ('none','usn_d','usn_dr','osno'):raise UnitError('Выберите налоговую систему.')
    if cfg.get('legal') not in ('ip','ooo'):raise UnitError('Выберите форму бизнеса.')
    for key,options in {'logistics_mode':('clusters','manual'),'supply_mode':('box','pallet','self'),'supply_channel':('sc','pvz','ppz')}.items():
        if cfg.get(key) not in options:raise UnitError('Проверьте условия логистики и поставки.')
    for key in ('has_staff','no_other_expenses','fashion_program','returns_to_ozon'):
        if not isinstance(cfg[key],bool):raise UnitError('Параметр должен быть Да / Нет: '+key)
    for key in ('acquiring_pct','lastmile_pct','tax_rate','fbs_late_pct','ip_variable_pct'):
        value=dec(cfg[key])
        if not 0<=value<=100:raise UnitError('Некорректный процент: '+key)
    if cfg['as_of']<'2026-12-01' and cfg['coinvest_mode']=='new':raise UnitError('Новый порядок соинвеста действует с 01.12.2026.')
    return cfg


def freeze(data,cfg):
    data=deepcopy(data);data['_plan_model']=MODEL;data['_plan_settings']=validate_settings(cfg)
    data['_plan_saved_at']=datetime.now(timezone.utc).isoformat();data['_plan_reference']=tariff.reference()['source_version']
    storage=(data.get('_plan_extras') or {}).get('storage_month')
    if storage is not None and dec(storage)<0:raise UnitError('Хранение не может быть отрицательным.')
    result=evaluate(data,cfg)
    for key in ('values','settled','metrics'):
        data['_plan_'+key]={k:format(v.normalize(),'f') if v is not None else None for k,v in result[key].items()}
    data['_plan_reasons']=result['reasons']
    return data


def evaluate(data,cfg=None,*,cash_overrides=None):
    cfg=deepcopy(cfg or data.get('_plan_settings') or {})
    values={k:None for k in LABELS};reasons=[];e={};aux={}
    def need(label,v):
        if v is None:raise UnitError('Укажите '+label+'.')
        return dec(v)
    def req(name):return need(name,row.get(name))
    def opt(name):
        v=row.get(name)
        if v is None and cfg.get('no_other_expenses'):return Z
        return need(name,v)
    def run(key,fn,target=e):
        try:target[key]=fn()
        except (ValueError,TypeError,KeyError,ZeroDivisionError) as exc:
            target[key]=None
            message=str(exc) if isinstance(exc,ValueError) else 'Не хватает параметров для '+LABELS.get(key,key)+'.'
            if message not in reasons:reasons.append(message)
        return target[key]
    def n(key):return need(LABELS.get(key,key),e.get(key))
    def a(key):
        value=aux.get(key)
        if value is None:raise UnitError('Не хватает параметров: '+{'price':'предельная цена','buyer':'цена покупателя','rate':'ставка комиссии','comm_full':'тарифная комиссия','scheme':'схема продаж','buyout':'выкуп','speed':'отгрузка FBS','route':'маршруты и тарифы логистики','supply':'поставка и кросс-докинг','coinvest':'зачёт соинвеста','vat_rate':'ставка НДС','vat_output':'исходящий НДС','input_vat':'входящий НДС','ded_base':'состав расходов','undoc':'расходы без документов','ip':'форма бизнеса'}.get(key,key)+'.')
        return value
    def monthly(value):
        if value==0:return Z
        sales=req('Продажи/мес')
        if sales<=0:raise UnitError('Для месячных расходов нужны положительные продажи в месяц.')
        return value/sales
    def annual(value):return monthly(value/12) if value else Z
    try:
        if cash_overrides and (set(cash_overrides)-{'intake','lastmile','sorting'} or any(dec(v)<0 for v in cash_overrides.values())):raise UnitError('Некорректная оценка расходов отправления.')
        row=fields.normalize(fields.to_row(data));cfg=validate_settings(cfg)
    except (ValueError,KeyError) as exc:return dict(values=values,settled=values.copy(),reasons=[str(exc)],meta={},metrics={})
    run('price',lambda:req('Предельная цена, ₽'),aux)
    run('buyer',lambda:a('price')*(1-req('Соинвест, %')/100),aux)
    def buyout():
        b=req('Выкуп, %')/100
        if b<=0:raise UnitError('Выкуп должен быть больше нуля для расчёта на проданную штуку.')
        return b
    run('buyout',buyout,aux)
    def scheme():
        if row['Схема'] is None:raise UnitError('Выберите схему FBO / FBO ПВЗ / FBS.')
        return row['Схема']
    run('scheme',scheme,aux)
    run('rate',lambda:tariff.commission(row,cfg) if a('price') is not None else None,aux)
    def speed():
        if a('scheme')!='FBS':return Z,Z
        if cfg['as_of']<'2026-11-19':return -a('price')*dec(cfg['old_speed_pct'])/100,Z
        rates={str(i):D(i-6)*D('.25') for i in range(6,19)}
        indices={'2':0,'5':1,'10':2,'20':4,'99':8}
        if str(cfg['fbs_hours']) not in rates or str(cfg['fbs_index']) not in indices:raise UnitError('Проверьте время отгрузки и индекс ошибок FBS.')
        time=a('price')*rates[str(cfg['fbs_hours'])]/100
        penalty=min(a('price')*dec(indices[str(cfg['fbs_index'])])/100,D(2000))*dec(cfg['fbs_late_pct'])/100/a('buyout')
        return time,penalty
    run('speed',speed,aux)
    run('comm_full',lambda:a('price')*a('rate'),aux)
    run('commission',lambda:a('comm_full')+sum(a('speed'),Z))
    run('acquiring',lambda:a('price')*dec(cfg['acquiring_pct'])/100)
    def route():
        if cfg['logistics_mode']=='manual':
            if cfg.get('manual_scheme') is not None and a('scheme')!=cfg['manual_scheme']:raise UnitError('Изменилась схема продаж: обновите плановые ставки логистики.')
            if cfg.get('manual_volume_tier') is not None and tariff.tier(req('Объём, л'))!=cfg['manual_volume_tier']:raise UnitError('Изменился диапазон объёма: обновите плановые ставки логистики.')
            if cfg.get('manual_price_band') is not None and (0 if a('price').quantize(D('.01'),rounding=ROUND_HALF_UP)<=300 else 1)!=cfg['manual_price_band']:raise UnitError('Цена перешла порог 300 ₽: обновите плановые ставки логистики.')
            f=need('ставку прямой логистики за заказ',cfg.get('forward_tariff'))
            r=Z if a('buyout')==1 else need('ставку обратной логистики за невыкуп',cfg.get('reverse_tariff'))
            if f<0 or r<0:raise UnitError('Ставки логистики не могут быть отрицательными.')
            return f,r,[]
        return tariff.logistics(req('Объём, л'),a('price'),a('scheme'),cfg)
    run('route',route,aux)
    run('forward',lambda:a('route')[0]/a('buyout'))
    run('reverse',lambda:a('route')[1]*(1-a('buyout'))/a('buyout'))
    run('lastmile',lambda:dec(cash_overrides['lastmile']) if cash_overrides and 'lastmile' in cash_overrides else min(a('price')*dec(cfg['lastmile_pct'])/100,D(25))/a('buyout'))
    run('return_processing',lambda:D(15)*(1-a('buyout'))/a('buyout'))
    def intake():
        if cash_overrides and 'intake' in cash_overrides:return dec(cash_overrides['intake'])
        sch=a('scheme')
        if sch=='FBS':
            points={'sc':0,'sc_trust':10,'courier':0,'pvz':10,'utk':17,'gorb':2}
            if cfg['fbs_point'] not in points:raise UnitError('Выберите точку сдачи FBS.')
            return (Z if cfg['as_of']<'2026-09-29' else dec(points[cfg['fbs_point']]))/a('buyout')
        if sch=='FBO ПВЗ':return (D(5) if cfg['as_of']<'2026-12-05' else D('4.5')+D('.5')*max(Z,tariff.ceil(req('Объём, л'))-5))+5/a('buyout')
        if row['Приёмка FBO'] is None:raise UnitError('Выберите платную или бесплатную приёмку FBO.')
        return Z if row['Приёмка FBO']=='Бесплатная' else min(D(5)+max(Z,tariff.ceil(req('Объём, л'))-1),D(60))
    run('intake',intake)
    def sorting():
        if cash_overrides and 'sorting' in cash_overrides:return dec(cash_overrides['sorting'])
        if cfg['as_of']<'2026-12-01':return Z
        factor=1-a('buyout')
        if a('scheme')=='FBO ПВЗ' or a('scheme')=='FBS' and cfg.get('fbs_point') in ('pvz','utk','gorb'):factor+=1
        if not factor:return Z
        fee=7+min(D(32),max(Z,tariff.ceil(req('Вес, кг')-3)))
        return fee*factor/a('buyout')
    run('sorting',sorting)
    def packing():
        if a('buyout')==1 or row['% с доупаковкой']==0:return Z
        package=row['Доупаковка']
        if package is None:raise UnitError('Выберите вариант доупаковки (или «Нет»).')
        cost=dec(package.split('(')[1].split(' ')[0])
        return Z if not cost else cost*req('% с доупаковкой')/100*(1-a('buyout'))/a('buyout')
    run('packing',packing)
    def supply():
        if a('scheme')=='FBS' or cfg.get('supply_mode')=='self':return Z,Z
        if cfg['logistics_mode']=='manual':
            if cfg.get('manual_volume') is not None and req('Объём, л')!=dec(cfg['manual_volume']):raise UnitError('Изменился объём: обновите плановую стоимость кросс-докинга.')
            if any(cfg.get('manual_'+k) is not None and cfg[k]!=cfg['manual_'+k] for k in ('supply_mode','supply_channel','supply_zone')):raise UnitError('Изменилась поставка: обновите плановую стоимость кросс-докинга.')
            if cfg.get('manual_pallet_liters') is not None and req('На палете, л')!=dec(cfg['manual_pallet_liters']):raise UnitError('Изменилось заполнение паллеты: обновите плановую стоимость кросс-докинга.')
            cost=need('кросс-докинг на штуку',cfg.get('crossdock_unit'))
            if cost<0:raise UnitError('Кросс-докинг не может быть отрицательным.')
            partner=Z
            if cfg['as_of']>='2026-12-01' and cfg['supply_channel'] in ('pvz','ppz'):
                box=req('В коробке, шт')
                if box<=0:raise UnitError('Количество изделий в коробке должно быть больше нуля.')
                partner=min(cost,(D(55) if cfg['supply_channel']=='pvz' else D(50))/box)
            return cost,partner
        conf=deepcopy(cfg)
        if a('scheme')=='FBO ПВЗ' and conf['supply_mode']=='pallet':conf['supply_mode']='box'
        return tariff.crossdock(req('Объём, л'),row,conf,a('route')[2])
    run('supply',supply,aux);run('crossdock',lambda:a('supply')[0])
    run('advertising',lambda:a('price')*req('ДРР на заказ, %')/100/a('buyout'))
    run('costs',lambda:req('Себестоимость, ₽'))
    def storage():
        v=(data.get('_plan_extras') or {}).get('storage_month')
        if v is None and cfg.get('no_other_expenses'):v=Z
        value=need('плановое хранение в месяц (или 0)',v)
        if value<0:raise UnitError('Хранение не может быть отрицательным.')
        return monthly(value)
    run('storage',storage)
    def other():
        general=opt('Прочие+косвен./мес, ₽')
        return monthly(general*req('Доля в продажах, %')/100 if general else Z)+monthly(opt('Расходы на артикул/мес, ₽'))
    run('other',other)
    run('logistics_total',lambda:sum((n(k) for k in LOG_KEYS),Z))
    def coinvest():
        cv=a('price')-a('buyer');full=a('comm_full');time,penalty=a('speed')
        eligible_intake=n('intake') if a('scheme')=='FBO' or a('scheme')=='FBS' and cfg.get('fbs_point')=='sc_trust' else Z
        svc=n('forward')+n('advertising')+n('crossdock')-a('supply')[1]+eligible_intake
        if cfg['coinvest_mode']=='new':
            comm_new=max(full*D('.01'),full-cv);remaining=max(Z,cv-(full-comm_new));total=svc+n('reverse')
            off=min(remaining,D('.99')*total);kr=off/total if total else Z;premium=max(Z,remaining-D('.99')*total)
            document=max(Z,comm_new+time)+svc*(1-kr)
            return dict(commission=comm_new+time+penalty,kr=kr,premium=premium,vat_documented=document,
                eligible_intake=eligible_intake,service_offset=off,coinvest=cv,credit=Z)
        vat_own=full+time+svc;cap=D('.99')*(vat_own+n('reverse'))
        premium=max(Z,cv-cap);doc=max(Z,vat_own-min(cv,cap))
        return dict(commission=n('commission'),kr=Z,premium=premium,vat_documented=doc,
            eligible_intake=eligible_intake,service_offset=Z,coinvest=cv,credit=cv)
    run('coinvest',coinvest,aux)
    def vat_rate():
        if cfg['tax_system']=='none':
            if row['НДС, %'] not in (None,'0%'):raise UnitError('Для режима «Без налога» выберите НДС 0% либо задайте налоговую систему с НДС.')
            return Z
        if row['НДС, %'] is None:raise UnitError('Выберите НДС для товара.')
        vat=dec(row['НДС, %'].rstrip('%'))/100
        if cfg['tax_system']=='osno' and vat not in (D('.1'),D('.22')):raise UnitError('Для ОСНО выберите НДС 10% или 22%.')
        return vat
    run('vat_rate',vat_rate,aux)
    def input_vat():
        if a('vat_rate') not in (D('.1'),D('.22')):return Z
        other=cost=Z
        for rate in (22,10,7,5):
            v=opt(f'Расходы с НДС {rate}%/мес, ₽')
            other+=monthly(v*req('Доля в продажах, %')/100 if v else Z)*rate/(100+rate)
            cost+=opt(f'Себест. с НДС {rate}%, ₽/шт')*rate/(100+rate)
        return a('coinvest')['vat_documented']*D(22)/122+other+cost
    run('input_vat',input_vat,aux)
    run('vat_output',lambda:Z if a('vat_rate')==0 else (a('buyer')+a('coinvest')['premium'])*a('vat_rate')/(1+a('vat_rate')),aux)
    run('vat',lambda:max(Z,a('vat_output')-a('input_vat')))
    run('ded_base',lambda:sum((n(k) for k in EXPENSE_KEYS if k not in ('ins_fixed','ins_variable')),Z),aux)
    def undoc():
        if cfg['tax_system'] not in ('usn_dr','osno'):return Z
        general=opt('Прочие без док-тов, ₽/мес')
        total=opt('Себест. без док-тов, ₽/шт')+monthly(general*req('Доля в продажах, %')/100 if general else Z)+monthly(opt('На артикул без док-тов, ₽/мес'))
        if total>n('costs')+n('other'):raise UnitError('Расходы без документов превышают себестоимость и прочие расходы.')
        return total
    run('undoc',undoc,aux)
    def is_ip():
        if cfg['legal']=='ip' and cfg['tax_system']=='osno':raise UnitError('Расчёт НДФЛ ИП на ОСНО требует отдельной модели; выберите применимый режим.')
        return cfg['legal']=='ip'
    run('ip',is_ip,aux)
    run('ins_fixed',lambda:annual(opt('Взносы фикс./год, ₽')*req('Доля в продажах, %')/100) if a('ip') and opt('Взносы фикс./год, ₽') else Z)
    def variable():
        if not a('ip'):return Z
        base=a('buyer')+a('coinvest')['premium']-a('vat_output') if cfg['tax_system']=='usn_d' else a('price')-a('ded_base')+a('undoc')-a('vat_output')+a('input_vat')
        return max(Z,base)*dec(cfg['ip_variable_pct'])/100
    run('ins_variable',variable)
    def tax():
        sys=cfg['tax_system'];r=dec(cfg['tax_rate'])/100
        if sys=='none':return Z
        if sys=='usn_d':
            gross=(a('buyer')+a('coinvest')['premium']-a('vat_output'))*r
            ins=n('ins_fixed')+n('ins_variable');reduction=min(ins,gross/2) if cfg['has_staff'] else ins
            return max(Z,gross-reduction)
        if sys=='usn_dr':
            base=a('price')-a('ded_base')+a('undoc')-n('ins_fixed')-n('ins_variable')-a('vat_output')+a('input_vat')
            return max(base*r,(a('buyer')+a('coinvest')['premium'])*D('.01'))
        return max(Z,a('price')-a('vat_output')-a('ded_base')+a('undoc')-n('ins_fixed')-n('ins_variable')+a('input_vat'))*r
    run('tax',tax)
    values['revenue']=aux.get('price')
    for key in EXPENSE_KEYS+('vat','tax'):values[key]=-e[key] if e.get(key) is not None else None
    values['logistics_total']=-e['logistics_total'] if e.get('logistics_total') is not None else None
    def sums(view):
        def total(keys):return sum((view[k] for k in keys),Z) if all(view.get(k) is not None for k in keys) else None
        view['expense_total']=total(EXPENSE_KEYS)
        view['profit_before_tax']=total(('revenue','expense_total'))
        view['profit']=total(('profit_before_tax','vat','tax'))
    sums(values);settled=values.copy();settled['revenue']=aux.get('buyer')
    cv=aux.get('coinvest')
    if cv:
        settled['commission']=-cv['commission'];kr=cv['kr']
        for key in ('forward','reverse','advertising'):settled[key]=values[key]*(1-kr) if values[key] is not None else None
        if values['crossdock'] is not None:settled['crossdock']=-(n('crossdock')-a('supply')[1])*(1-kr)-a('supply')[1]
        if values['intake'] is not None:settled['intake']=-(n('intake')-cv['eligible_intake'])-cv['eligible_intake']*(1-kr)
        if values['other'] is not None:
            settled['other']=values['other']+(cv['premium'] if cfg['coinvest_mode']=='new' else cv['credit'])
            # Time-to-ship fees and fines are separate fees in finance, not sales commission.
            time,penalty=a('speed');separate=max(Z,time)+penalty
            settled['commission']+=separate;settled['other']-=separate
        settled['logistics_total']=sum((settled[k] for k in LOG_KEYS),Z) if all(settled[k] is not None for k in LOG_KEYS) else None
    else:
        for key in ('commission','forward','reverse','advertising','crossdock','intake','other','logistics_total'):settled[key]=None
    sums(settled)
    metrics={}
    if values['profit'] is not None:
        profit=values['profit'];price=values['revenue'];investment=n('costs')+n('crossdock')
        sales=row['Продажи/мес'];stock=row['Остаток, шт.']
        metrics['margin']=profit/price*100 if price else None
        metrics['roi']=profit/investment*100 if investment>0 else None
        metrics['profit_month']=profit*dec(sales) if sales is not None else None
        metrics['money_stock']=investment*dec(stock) if stock is not None else None
        metrics['profit_batch']=profit*dec(stock) if stock is not None else None
        metrics['turnover_weeks']=dec(stock)/dec(sales)*D('4.33') if stock is not None and sales is not None and dec(sales)>0 else None
        metrics['roi_year']=metrics['profit_month']*12/metrics['money_stock']*100 if metrics['profit_month'] is not None and metrics['money_stock'] is not None and metrics['money_stock']>0 else None
    return dict(values=values,settled=settled,reasons=reasons,meta={**aux,'settings':cfg},metrics=metrics)


def snapshot(data):
    if data.get('_plan_model')!=MODEL:
        return dict(values={k:None for k in LABELS},settled={k:None for k in LABELS},metrics={},reasons=['Пересохраните план в новом тарифном калькуляторе. Старые прогнозы по истории не используются.'])
    if '_plan_values' not in data:return evaluate(data)
    return {**{key:{k:dec(v) if v is not None else None for k,v in data.get('_plan_'+key,{}).items()} for key in ('values','settled','metrics')},'reasons':data.get('_plan_reasons',[])}
