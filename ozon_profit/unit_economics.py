"""Independent planning model transcribed from UNIT TabLab 1.2 (04.12).

Reference ranges use the complete supplied tables. Never reads or writes the
financial ledger. Monetary calculation uses Decimal; no eval of workbook code.
"""
from decimal import Decimal as D, ROUND_CEILING, ROUND_HALF_UP
from functools import lru_cache
from pathlib import Path
import gzip,json

ZERO=D(0)


class UnitError(ValueError):pass


def dec(value):
    try:
        v=D(str(value).replace(' ','').replace('\u00a0','').replace('\u202f','').replace(',','.'))
        if not v.is_finite():raise ValueError()
        return v
    except Exception:raise UnitError('Ожидалось конечное число.') from None


def up(v):return v.to_integral_value(rounding=ROUND_CEILING)
def rnd(v):return v.to_integral_value(rounding=ROUND_HALF_UP)


@lru_cache(maxsize=1)
def reference():
    with gzip.open(Path(__file__).with_name('unit_data')/'reference.json.gz','rt',encoding='utf-8') as f:r=json.load(f)
    r['route_index']={}
    for index,row in enumerate(r['routes'],3):r['route_index'].setdefault((row[1],row[2]),[]).append((*tuple(dec(x) for x in (row[5],row[6],row[3],row[4])),index))
    r['cross_index']={}
    for a,b,pallet,box in r['cross']:
        old=r['cross_index'].get((a,b),(ZERO,ZERO))
        r['cross_index'][a,b]=(old[0]+dec(pallet),old[1]+dec(box))
    r['commission_index']={}
    r['commission_rows']={}
    for index,row in enumerate(r['commissions'],3):
        r['commission_index'].setdefault((row[1],row[2]),row)
        r['commission_rows'].setdefault((row[1],row[2]),index)
    return r


def distribute(n,weights,names):
    if n==0:return {name:ZERO for name in names}
    total=sum((weights.get(name,ZERO) for name in names),ZERO)
    if total<=0:raise UnitError('Для распределения заказов нужны положительные доли открытых кластеров.')
    result={};cumulative=ZERO;previous=ZERO
    for name in names:
        cumulative+=weights.get(name,ZERO)
        current=rnd(n*cumulative/total);result[name]=current-previous;previous=current
    return result


def _origin(destination,loaded,r):
    if destination in loaded:return destination
    for name in r['priority'].get(destination,[]):
        if name in loaded:return name
    raise UnitError('Нет доступного склада по приоритету доставки: '+destination)


def _route(origin,destination,volume,price,r,expanded=None):
    matches=[row for row in r['route_index'].get((origin,destination),[]) if row[0]<=volume<=row[1]]
    if not matches:raise UnitError(f'Нет тарифа логистики: {origin} → {destination}, {volume} л.')
    if expanded is not None and any(row[4]>1000 for row in matches):expanded.add('Логистика: использованы тарифы после строки 1000 исходного файла.')
    return sum((row[2 if price<=300 else 3] for row in matches),ZERO)


def calculate(data,mode='Всего'):
    r=reference();out={};expanded=set()
    def n(key,default=None):
        value=data.get(key,default)
        if value is None or value=='':raise UnitError('Заполните: '+r['headers'].get(key,key))
        value=dec(value)
        if value<0:raise UnitError('Значение не может быть отрицательным: '+r['headers'].get(key,key))
        return value
    def pct(key,default=None):
        value=n(key,default)
        if value>1:raise UnitError('Процент должен быть от 0 до 100: '+r['headers'].get(key,key))
        return value
    if not str(data.get('B') or '').strip():raise UnitError('Укажите артикул.')
    q=n('Q');volume=n('E');weight=n('F');cost=n('P');share=pct('R');coinvest=pct('I')
    if q<=0 or q!=up(q):raise UnitError('Количество заказов должно быть положительным целым числом.')
    if volume<=0:raise UnitError('Объём должен быть положительным.')
    if data.get('M') not in (None,''):
        if coinvest>=1:raise UnitError('Соинвест должен быть меньше 100%.')
        price=n('M')/(1-coinvest)
    else:price=n('N')
    if price<=0:raise UnitError('Укажите положительную цену.')
    fbo_orders=up(q*share);fbs_orders=q-fbo_orders
    buy_fbo=pct('T') if fbo_orders else ZERO
    buy_fbs=pct('U') if fbs_orders else ZERO
    fbo_sold=up(fbo_orders*buy_fbo);fbs_sold=up(fbs_orders*buy_fbs)
    fbo_back=fbo_orders-fbo_sold;fbs_back=fbs_orders-fbs_sold;sold=fbo_sold+fbs_sold
    if mode not in ('Всего','На заказ','На продажу'):raise UnitError('Неизвестный режим расчёта.')
    divisor=q if mode=='На заказ' else sold if mode=='На продажу' else D(1)
    if divisor==0:raise UnitError('Нет выкупов для расчёта на одну продажу.')
    out.update(O=price,S=1-share,AO=fbo_orders,AP=fbo_sold,AQ=fbo_back,BH=fbs_orders,BI=fbs_sold,BJ=fbs_back)
    out.update(W=fbo_sold*price,X=fbs_sold*price)
    out['Z']=(out['W']+out['X'])/divisor;out['Y']=out['Z']*coinvest
    raw_weights=data.get('weights',{})
    if any(value is None for value in raw_weights.values()):raise UnitError('Заполните доли кластеров: для отсутствующего спроса явно укажите 0%.')
    weights={name:dec(value) for name,value in raw_weights.items()}
    if any(w<0 or w>1 for w in weights.values()):raise UnitError('Доли кластеров должны быть от 0 до 100%.')
    closed=set(data.get('closed',[]));names=[name for name in r['clusters'] if name not in closed]
    logistics={};details=[]
    for scheme,orders,back in [('fbo',fbo_orders,fbo_back),('fbs',fbs_orders,fbs_back)]:
        if orders==0:logistics[scheme]=(ZERO,ZERO);continue
        loaded=data.get(scheme+'_clusters',[])
        if not loaded:raise UnitError('Укажите кластеры отгрузки '+scheme.upper()+'.')
        deliveries=distribute(orders,weights,names);returns=distribute(back,weights,names)
        forward=reverse=ZERO
        if back>0 and data.get('BD') not in ('FBO','FBS'):raise UnitError('Выберите схему возврата.')
        for destination,count in deliveries.items():
            returning=returns[destination]
            if count==0 and returning==0:continue
            origin=_origin(destination,loaded,r)
            forward_cost=count*_route(origin,destination,volume,price,r,expanded) if count else ZERO
            target=destination if data.get('BD')=='FBO' else origin
            reverse_cost=returning*_route(destination,target,volume,price,r,expanded) if returning else ZERO
            forward-=forward_cost;reverse-=reverse_cost
            details.append(dict(scheme=scheme.upper(),origin=origin,destination=destination,orders=int(count),returns=int(returning),forward=str(-forward_cost),reverse=str(-reverse_cost)))
        logistics[scheme]=(forward,reverse)
    out['AR'],out['AS']=logistics['fbo'];out['BK'],out['BL']=logistics['fbs'];out['AT']=out['AR']+out['AS']
    adjustments={'0-6 часов':0,'6,5–7 часов':.0025,'7,5–8 часов':.005,'8,5–9 часов':.0075,'9,5–10 часов':.01,'10,5–11 часов':.0125,'11,5–12 часов':.015,'12,5–13 часов':.0175,'13,5–14 часов':.02,'14,5–15 часов':.0225,'15,5–16 часов':.025,'16,5–17 часов':.0275,'17,5 часов и более':.03}
    if fbs_orders and data.get('L') in (None,'') and data.get('AV') not in adjustments:raise UnitError('Укажите среднее время отгрузки FBS для расчёта комиссии.')
    adjustment=dec(adjustments.get(data.get('AV'),0))-(D('.005') if data.get('AV')=='0-6 часов' and data.get('AW') else ZERO)
    out['AY']=adjustment
    row=r['commission_index'].get((data.get('C'),data.get('D')))
    band=0 if price<=100 else 1 if price<=300 else 2
    for col,idx,count in [('J',3,fbo_orders),('K',6,fbo_orders),('L',12,fbs_orders)]:
        if col!='K' and data.get(col) not in (None,''):
            rate=pct(col)
        elif row is not None and row[idx+band] is not None:
            rate=dec(row[idx+band])+(adjustment if col=='L' else ZERO)
            if count and r['commission_rows'][data.get('C'),data.get('D')]>108:expanded.add('Комиссия: использована категория после строки 108 исходного файла.')
        elif count==0 or col=='K':rate=None
        else:raise UnitError('Не найдена комиссия по категории и типу товара. Укажите её вручную.')
        if rate is not None and not 0<=rate<=1:raise UnitError('Итоговая комиссия должна быть от 0 до 100%.')
        out[col]=rate
    penalty_rates={'0–2%':(0,0),'2,1–5%':(.01,.02),'5,1–10%':(.02,.04),'10,1–20%':(.04,.08),'Больше 20%':(.08,.08)}
    for key,pct_key,index,cap in [('BB','AZ',0,2000),('BC','BA',1,4000)]:
        fraction=pct(pct_key,0) if data.get(pct_key) is not None else ZERO
        if fbs_orders and fraction:
            if data.get('AX') not in penalty_rates:raise UnitError('Укажите индекс ошибок FBS.')
            out[key]=-up(fbs_orders*fraction)*min(price*dec(penalty_rates[data['AX']][index]),D(cap))/divisor
        else:out[key]=ZERO
    out['BM']=out['BK']+out['BL']+(out['BB']+out['BC'])*divisor
    shipping={'Самоприемка СЦ':0,'СЦ':10,'ППЗ и ПВЗ':10,'ППЗ УТК Садовод, Люблино, Фуд Сити в Москве':17,'ППЗ Горбушка':2}
    if fbs_orders and data.get('BE') not in shipping:raise UnitError('Укажите точку отгрузки FBS.')
    out['BF']=D(shipping.get(data.get('BE'),0));out['BG']=out['BF']*fbs_orders
    out['BO']=(out['AR']+out['AS']+out['BM']-out['BG'])/divisor
    cross=ZERO
    if fbo_orders:
        if not data.get('AB') or not data.get('AC'):raise UnitError('Укажите зону и тип точки отгрузки FBO.')
        box_share=pct('AJ');box_size=n('G') if box_share else D(1);pallet_size=n('H') if box_share<1 else D(1)
        if box_share and box_size<=0 or box_share<1 and pallet_size<=0:raise UnitError('Кратность используемого грузоместа должна быть положительной.')
        origin=data['AB'];point=data['AC'];sort_comp=min(5+max(0,up(volume)-1),60) if data.get('AF') else ZERO;sort_zone=min(up(volume)*5,200) if data.get('AH') else ZERO
        extra=D(15) if point=='Пункты выдачи заказов (ПВЗ)' else D(10) if point=='Пункты приёма заказов (ППЗ)' else D('1.55') if point=='Отгрузка курьеру Ozon*' else ZERO
        to_sc=D(40) if point in ('Пункты выдачи заказов (ПВЗ)','Пункты приёма заказов (ППЗ)') else ZERO
        for destination,count in distribute(fbo_orders,weights,data['fbo_clusters']).items():
            if count==0:continue
            tariff=r['cross_index'].get((origin,destination))
            if tariff is None:raise UnitError('Нет тарифа кросс-докинга: '+origin+' → '+destination)
            boxes=rnd(count*box_share);pallets=count-boxes
            places=(up(boxes/box_size) if boxes else ZERO)+(up(pallets/pallet_size) if pallets else ZERO)
            box_volume=up(boxes*volume);pallet_volume=up(pallets*volume)
            handling=places*extra if to_sc else (box_volume+pallet_volume)*extra
            cross-=abs(box_volume*tariff[1]+pallet_volume*tariff[0]+handling+places*to_sc+count*(sort_comp+sort_zone))
        out.update(AD=extra,AE=to_sc,AG=sort_comp,AI=sort_zone,AK=1-box_share)
    out['AL']=cross/divisor
    out['BR']=-q*min(price*D('.018'),25)/divisor
    packaging={'Пакет':(5,10),'Коробка XS':(15,10),'Коробка S':(20,10),'Коробка M':(35,10),'Коробка L':(35,15),'Коробка XL':(60,20)}
    pack_pct=pct('BX');package=data.get('BU')
    if pack_pct and package not in packaging:raise UnitError('Выберите упаковку возвратов.')
    pack=packaging.get(package,(0,0));out.update(BV=D(pack[0]),BW=D(pack[1]))
    out['BY']=-up(pack_pct*q)*sum(pack)/divisor
    dispose=up((fbo_back+fbs_back)*pct('CC'));out['CD']=-dispose*cost/divisor
    out['CE']=-dispose*min(max(weight,1)*n('CB'),n('CB')*5)/divisor
    out['CI']=-up(pct('CH')*(fbo_back+fbs_back))*15/divisor
    storage={'Обычные':'2.5','КГТ':'.08','Пожароопасные':'.6','Шины':'.14'}
    storage_share=pct('CN');days=n('CO')
    if storage_share and data.get('CL') not in storage:raise UnitError('Выберите категорию хранения.')
    out['CM']=D(storage.get(data.get('CL'),'0'));out['CP']=-up(volume)*up(storage_share*q)*out['CM']*days/divisor
    out['CS']=-abs(out['W']*out['J']) if fbo_orders else ZERO
    out['CT']=-abs(out['X']*out['L']) if fbs_orders else ZERO
    out['CU']=-abs(out['CS']+out['CT'])/divisor
    out['CY']=-abs(q*price*pct('CX'))/divisor
    out['DC']=-abs(sold*price*(1-coinvest)*pct('DB'))/divisor
    out['DG']=-abs(out['Z']*pct('DF'))
    schedules=['Ежедневные выплаты','На следующей неделе','Через 1 неделю','Через 2 недели','Стандартный график']
    if data.get('DJ') not in schedules or data.get('DK') not in ('Ozon Банк','Другой банк'):raise UnitError('Выберите график выплат и банк.')
    bank_rates=['.0374','.0291','.0194','.0097','0'] if data['DK']=='Ozon Банк' else ['.0499','.0389','.0259','.0129','0']
    out['DL']=D(bank_rates[schedules.index(data['DJ'])])
    out['DM']=-abs(sum((out[k] for k in ['Z','AL','BO','BR','BY','CE','CI','CP','CU','DC','DG']),ZERO)*out['DL'])
    out['DP']=-abs(sold*cost)/divisor
    out['DS']=sum((out[k] for k in ['AL','BO','BR','BY','CD','CE','CI','CP','CU','CY','DP','DC','DG','DM']),ZERO)
    taxable=out['Z']-out['Y'];vat_rate=pct('DX');tax_rate=pct('DW');deduction=pct('DY')
    if data.get('DU') not in ('Доход','Доход - расход') or data.get('DV') not in ('Доход','Доход - расход'):raise UnitError('Выберите варианты расчёта налога и НДС.')
    outgoing=taxable*vat_rate/(1+vat_rate)
    incoming=max(ZERO,-(out['DS']+out['Y']))*vat_rate/(1+vat_rate)*deduction if data['DV']=='Доход - расход' else ZERO
    out['EA']=-max(ZERO,outgoing-incoming)
    out['DZ']=-max(max(ZERO,(taxable+out['DS']+out['Y']+out['EA'])*tax_rate),max(ZERO,taxable)*D('.01')) if data['DU']=='Доход - расход' else -max(ZERO,taxable/(1+vat_rate)*tax_rate)
    out['EB']=out['DZ']+out['EA'];out['EE']=out['Z']+out['DS']+out['EB']
    for result,amount in [('AM','AL'),('BP','BO'),('BS','BR'),('BZ','BY'),('CF','CE'),('CJ','CI'),('CQ','CP'),('CV','CU'),('CZ','CY'),('DD','DC'),('DH','DG'),('DN','DM'),('DQ','DP'),('EC','EB'),('EF','EE')]:out[result]=out[amount]/out['Z'] if out['Z'] else None
    out['EG']=out['EE']/abs(out['DP']) if out['DP'] else None
    return dict(values=out,routes=details,mode=mode,version=r['version'],expanded_reference=sorted(expanded))
