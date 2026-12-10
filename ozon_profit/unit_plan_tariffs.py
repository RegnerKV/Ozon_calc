"""Versioned planning tariff snapshots; no shop history or API calls."""
from datetime import date
from decimal import Decimal as D, ROUND_CEILING, ROUND_HALF_UP
from functools import lru_cache
from pathlib import Path
import gzip,json,re
from .unit_economics import dec,UnitError

ZERO=D(0)

@lru_cache(maxsize=1)
def reference():return json.loads(gzip.decompress((Path(__file__).with_name('unit_data')/'plan_tariffs.json.gz').read_bytes()))

def clusters():return reference()['TRF']['D']
def origins():return reference()['TRF']['O']

def ceil(n):return dec(n).to_integral_value(rounding=ROUND_CEILING)

def tier(volume):
    if volume is None or dec(volume)<=0:raise UnitError('Укажите объём товара в упаковке.')
    v=dec(volume)
    for i,label in enumerate(reference()['TRF']['V']):
        if label.startswith('От '):return i
        upper=dec(re.findall(r'[\d,.]+',label)[-1])
        if v<=upper:return i
    return len(reference()['TRF']['V'])-1

def rate(vi,origin,dest,price,day):
    t=reference()['TRF'];oi=t['O'].index(origin) if origin in t['O'] else -1;di=t['D'].index(dest)
    high=dec(price).quantize(D('.01'),rounding=ROUND_HALF_UP)>300
    if oi<0:raise UnitError('Неизвестный кластер отправления: '+origin)
    if day<'2026-08-28':
        raw=t['old']['T'][vi][oi][di] if high else t['old']['TLflat'][vi]
    elif not high:
        raw=t['new']['TL'][vi][oi][di]
        if raw is None:raw=t['new']['defTL'][vi]
    else:
        grid=t['new2'] if day>='2026-10-30' else t['new']
        raw=grid['T'][vi][oi][di]
        if raw is None:raw=grid['defT'][vi]
    if raw is None:raise UnitError('Нет тарифа маршрута '+origin+' → '+dest)
    return dec(raw)

def default_rate(vi,price,day):
    t=reference()['TRF']
    if day<'2026-08-28':
        if dec(price)>300:raise UnitError('Нет универсального тарифа до 28.08.2026.')
        return dec(t['old']['TLflat'][vi])
    if dec(price)<=300:return dec(t['new']['defTL'][vi])
    return dec(t['new2' if day>='2026-10-30' else 'new']['defT'][vi])

def logistics(volume,price,scheme,cfg):
    vi=tier(volume);t=reference()['TRF'];day=cfg['as_of'];shares=cfg.get('shares') or {};loaded=set(cfg.get('warehouses') or [])
    if not shares or sum((dec(v) for v in shares.values()),ZERO)<=0:raise UnitError('Задайте доли заказов по кластерам.')
    if any(c not in t['D'] or dec(v)<0 for c,v in shares.items()):raise UnitError('Проверьте кластеры и доли заказов.')
    total_share=sum((dec(v) for v in shares.values()),ZERO)
    if abs(total_share-100)>D('.01'):raise UnitError('Сумма долей заказов должна быть 100%.')
    fwd=ret=ZERO;details=[]
    for dest,weight in shares.items():
        weight=dec(weight)/total_share
        if not weight:continue
        di=t['D'].index(dest)
        local=rate(vi,dest,dest,price,day) if dest in t['O'] else default_rate(vi,price,day)
        if scheme=='FBS':
            origin=cfg.get('fbs_origin')
            if origin not in t['O']:raise UnitError('Выберите кластер отправления FBS.')
            back=local
            if not cfg.get('returns_to_ozon',True):back=rate(vi,dest,origin,price,day) if dest in t['O'] else default_rate(vi,price,day)
        else:
            if dest in loaded:origin=dest
            else:origin=next((t['O'][i] for i in t['NEAR'][di] if t['O'][i] in loaded),None)
            if not origin:raise UnitError('Нет склада FBO, обслуживающего кластер '+dest)
            back=local
        forward=rate(vi,origin,dest,price,day)
        fwd+=forward*weight;ret+=back*weight;details.append(dict(dest=dest,origin=origin,share=weight))
    return fwd,ret,details

def crossdock(volume,row,cfg,details):
    mode=cfg.get('supply_mode');day=cfg['as_of']
    if mode=='self':return ZERO,ZERO
    if mode not in ('box','pallet'):raise UnitError('Выберите способ поставки товара.')
    ch=cfg.get('supply_channel');zone=cfg.get('supply_zone')
    if ch not in ('sc','pvz','ppz'):raise UnitError('Выберите точку сдачи кросс-докинга.')
    tables=reference()['XD_OLD'] if day<'2026-10-30' else reference()['TRF']['XD']
    table=tables.get(zone)
    if table is None:raise UnitError('Нет тарифной зоны кросс-докинга: '+str(zone))
    if ch!='sc':mode='box'
    v=dec(volume);box=row['В коробке, шт'];pallet=row['На палете, л']
    if mode=='pallet':
        if pallet is None:raise UnitError('Укажите литров на палете (полная — 1900 л).')
        if dec(pallet)<v or dec(pallet)<=0:raise UnitError('Литров на палете меньше объёма товара.')
        liters=v*max(ceil(pallet),D(1900))/dec(pallet)
    else:
        if box is None or dec(box)<=0:raise UnitError('Укажите количество изделий в коробке.')
        liters=ceil(dec(box)*v)/dec(box)
    total=ZERO
    for part in details:
        route=table[clusters().index(part['origin'])]
        if route is None:raise UnitError('Нет маршрута кросс-докинга '+str(zone)+' → '+part['origin'])
        r=dec(route[1 if mode=='pallet' else 0]);mult=D(1)
        if part['origin'] in ('Новосибирск','Омск','Красноярск','Алматы','Астана') and ('2026-10-01' if part['origin']=='Красноярск' else '2026-07-24')<=day<='2027-01-15':mult=ZERO
        if part['origin'] in ('Алматы','Астана') and day>='2027-01-16' and zone not in ('Алматы','Актобе','Астана','Атырау','Костанай','Шымкент','Кыргызстан','Беларусь','Западная Беларусь'):mult=D('.5')
        total+=r*mult*liters*part['share']
    partner=ZERO
    if ch!='sc':
        if day>='2026-12-01':
            if box is None or dec(box)<=0:raise UnitError('Укажите количество изделий в коробке.')
            partner=(D(15) if ch=='pvz' else D(10))+40;partner/=dec(box)
        else:partner=(D(5) if ch=='pvz' else D(4))*liters
    return total+partner,partner

@lru_cache(maxsize=1)
def categories():
    data=reference()['OZ_CATDATA']
    return [(data['T'][r[0]]+' / '+data['S'][r[1]]+' / '+r[2],data['RT'][r[3]]) for r in data['R']]

def commission(row,cfg):
    price=dec(row['Предельная цена, ₽']);scheme=row['Схема'];category=cfg.get('category');value=row['Комиссия, %']
    if category:
        cat=next((r for name,r in categories() if name==category),None)
        if cat is None:raise UnitError('Категория не найдена в справочнике.')
        offset=(0 if cfg['as_of']<'2026-08-28' else 6)+(3 if scheme in ('FBS','FBO ПВЗ') else 0)
        value=dec(cat[offset+(0 if price<=100 else 1 if price<=300 else 2)])*100
    if value is None:raise UnitError('Укажите комиссию или выберите категорию товара.')
    value=dec(value)
    if cfg.get('fashion_program') and cfg['as_of']<='2028-01-31' and row['Fashion'] is None:raise UnitError('Укажите, относится ли товар к Fashion.')
    fashion=cfg.get('fashion_program') and row['Fashion']=='Да' and cfg['as_of']<='2028-01-31' and value>27
    if fashion:value=D(27)
    days=cfg.get('deferral_days',0)
    rates=dict(zip([0,14,28,42,56,84,112,168],[0,.22,.44,.7,1,1.5,2,3] if cfg['as_of']>='2026-09-28' else [0,.45,.9,1.35,1.8,2.7,3.6,5.4]))
    if days not in rates:raise UnitError('Неизвестный срок отсрочки.')
    value-=dec(rates[days])
    if scheme=='FBO ПВЗ' and not fashion and cfg['as_of']<='2027-01-31':value-=3
    return max(ZERO,value)/100
