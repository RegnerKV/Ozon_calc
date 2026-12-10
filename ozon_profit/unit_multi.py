"""The exact 36 input fields and list choices from the supplied multi-item template."""
from functools import lru_cache
from pathlib import Path
import json
from .unit_economics import dec,UnitError
from .unit_simple import parameters,buyer_price


@lru_cache(maxsize=1)
def schema():return json.loads((Path(__file__).with_name('unit_data')/'multi_schema.json').read_text(encoding='utf-8'))


def headers():return list(schema()['headers'])


def choices():return schema()['choices']


CORE={'Артикул':'B','Предельная цена, ₽':'N','Соинвест, %':'I','Себестоимость, ₽':'P'}
PERCENT={'Соинвест, %','Комиссия, %','% с доупаковкой','Выкуп, %','ДРР на заказ, %','НДС, %','Доля в продажах, %'}
PACKING={'Коробка XS':'Коробка XS (25 ₽)','Коробка S':'Коробка S (30 ₽)','Коробка M':'Коробка M (45 ₽)','Коробка L':'Коробка L (50 ₽)','Коробка XL':'Коробка XL (80 ₽)'}


def blank(value):
    if value is None:return True
    if isinstance(value,str):return not value.strip()
    try:return bool(value!=value)
    except (TypeError,ValueError):return True


def _vat(value):
    if blank(value):return None
    n=dec(str(value).strip().rstrip('%').strip())
    return format(n.normalize(),'f')+'%'


def normalize(row):
    out={}
    for key in headers():
        value=row.get(key)
        if blank(value):out[key]=None;continue
        if key=='Артикул':
            value=str(value).strip()
            if len(value)>120:raise UnitError('Артикул длиннее 120 символов.')
        elif key in choices():
            try:value=_vat(value) if key=='НДС, %' else str(value).strip()
            except ValueError as exc:raise UnitError(key+': '+str(exc)) from exc
            if value not in choices()[key]:raise UnitError(key+': выберите '+', '.join(choices()[key])+'.')
        else:
            try:value=dec(str(value).strip().rstrip('%').strip())
            except ValueError as exc:raise UnitError(key+': '+str(exc)) from exc
            if value<0:raise UnitError(key+': значение должно быть неотрицательным.')
            if key in PERCENT and (value>100 or key=='Соинвест, %' and value>=100):raise UnitError(key+': неверный процент.')
            if key in ('Предельная цена, ₽','Объём, л') and value<=0:raise UnitError(key+': нужно положительное значение.')
            value=float(value)
        out[key]=value
    return out


def to_row(data):
    data=parameters(data);saved=data.get('_source_inputs') or {};row={k:saved.get(k) for k in headers()}
    def fill(key,value):
        if key not in saved:row[key]=value
    share=data.get('R');scheme=row['Схема']
    if 'Схема' not in saved:scheme='FBO' if share==1 else 'FBS' if share==0 else None;row['Схема']=scheme
    for label,key in CORE.items():
        value=data.get(key)
        row[label]=float(dec(value)*100) if key=='I' and value is not None else value
    fill('Объём, л',data.get('E'));fill('Вес, кг',data.get('F'))
    fill('В коробке, шт',data.get('G'))
    if data.get('H') is not None and data.get('E') is not None:fill('На палете, л',float(dec(data['H'])*dec(data['E'])))
    rate=data.get('L') if scheme=='FBS' else data.get('K') if scheme=='FBO ПВЗ' else data.get('J') if scheme=='FBO' else None
    if rate is not None:fill('Комиссия, %',float(dec(rate)*100))
    buyout=data.get('_unit_buyout',data.get('U') if scheme=='FBS' else data.get('T') if scheme in ('FBO','FBO ПВЗ') else None)
    if buyout is not None:fill('Выкуп, %',float(dec(buyout)*100))
    drr=data.get('_unit_ad_order_pct',data.get('CX'))
    if drr is not None:fill('ДРР на заказ, %',float(dec(drr)*100))
    if data.get('DX') is not None:
        vat=_vat(dec(data['DX'])*100)
        if vat in choices()['НДС, %']:fill('НДС, %',vat)
    pack=PACKING.get(data.get('BU'))
    if pack:fill('Доупаковка',pack)
    if data.get('BX') is not None and buyout is not None and dec(buyout)<1:fill('% с доупаковкой',float(dec(data['BX'])*100/(1-dec(buyout))))
    return row


def from_row(row,base=None):
    row=normalize(row);data=dict(base or {})
    for label,key in CORE.items():
        value=row[label];data[key]=value/100 if key=='I' and value is not None else value
    if not data['B']:raise UnitError('Укажите артикул.')
    data['_source_inputs']=row
    data['M']=float(buyer_price({**data,'M':None})) if data.get('N') is not None and data.get('I') is not None else None
    # Derived aliases are retained for existing model/storage interfaces; the
    # spreadsheet and visible form contain only the source template's fields.
    data['E']=row['Объём, л'];data['F']=row['Вес, кг'];data['G']=row['В коробке, шт']
    if row['Схема'] in ('FBO','FBO ПВЗ'):data['R']=1
    elif row['Схема']=='FBS':data['R']=0
    data['_unit_buyout']=row['Выкуп, %']/100 if row['Выкуп, %'] is not None else None
    data['_unit_ad_order_pct']=row['ДРР на заказ, %']/100 if row['ДРР на заказ, %'] is not None else None
    data['CX']=data['_unit_ad_order_pct']
    if row['Комиссия, %'] is not None:
        if row['Схема']=='FBS':data['L']=row['Комиссия, %']/100
        elif row['Схема']=='FBO ПВЗ':data['K']=row['Комиссия, %']/100
        elif row['Схема']=='FBO':data['J']=row['Комиссия, %']/100
    if row['Выкуп, %'] is not None:
        if row['Схема']=='FBS':data['U']=row['Выкуп, %']/100
        elif row['Схема'] in ('FBO','FBO ПВЗ'):data['T']=row['Выкуп, %']/100
    if row['НДС, %'] is not None:data['DX']=float(dec(row['НДС, %'].rstrip('%'))/100)
    return data
