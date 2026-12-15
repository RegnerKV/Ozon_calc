"""Minimal forecast inputs, independent of saving a complete unit plan."""
from copy import deepcopy
from decimal import Decimal as D
import json
from . import unit_multi as fields,unit_plan as plan
from .core import get_setting,money

POINTS={'sc':'СЦ — самоприёмка','sc_trust':'СЦ — доверительная / поштучная','pvz':'ПВЗ / ППЗ','courier':'Курьер','utk':'ППЗ УТК','gorb':'ППЗ Горбушка'}
PARAMS={'Предельная цена, ₽':'price', 'Объём, л':'volume_l','Вес, кг':'weight_kg','Соинвест, %':'coinvest_pct','Комиссия, %':'commission_pct'}


# Confirmed by the owner: existing FBS orders are handed over at PVZ / PPZ.
# Explicit saved preferences (including an empty selection) take precedence.
DEFAULT_FBS_POINT='pvz'

def load(db):
    raw=get_setting(db,'open_forecast_inputs','')
    if not raw:return {'fbs_point':DEFAULT_FBS_POINT}
    try:value=json.loads(raw)
    except (ValueError,TypeError):return {}
    return value if isinstance(value,dict) else {}


def save(db,settings,rows):
    from .core import set_setting
    if settings.get('fbs_point') not in (None,*POINTS):raise ValueError('Выберите точку сдачи FBS.')
    if settings.get('extra_unit') is not None and money(settings['extra_unit'])<0:raise ValueError('Прочие расходы не могут быть отрицательными.')
    for key in ('acquiring_pct','lastmile_pct'):
        value=money(settings[key])
        if not 0<=value<=100:raise ValueError('Процент должен быть от 0 до 100.')
    products=deepcopy(load(db).get('products',{}))
    for row in rows:
        sku=str(row.get('Артикул') or '').strip()
        if not sku:continue
        values={}
        for label,key in PARAMS.items():
            v=row.get(label)
            if fields.blank(v):continue
            v=money(v)
            if v<0 or key in ('volume_l','weight_kg','price') and v==0 or key.endswith('_pct') and (v>100 or key=='coinvest_pct' and v>=100):raise ValueError('Некорректное значение: '+sku+' / '+label)
            values[key]=float(v)
        if values:products[sku]=values
        else:products.pop(sku,None)
    result={**settings,'products':products}
    set_setting(db,'open_forecast_inputs',json.dumps(result,ensure_ascii=False,allow_nan=False))


def stored_dimensions(db):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='forecast_dimensions'").fetchone():return {}
    return {r[0]:json.loads(r[1]) for r in db.execute('SELECT article,payload FROM forecast_dimensions')}


def _positive(value):
    if value is None or isinstance(value,bool):return None
    try:value=money(value)
    except ValueError:return None
    return value if value>0 else None


def dimensions(item):
    """Convert declared physical dimensions, never volumetric weight, to litres."""
    dims=[_positive(item.get(k)) for k in ('depth','height','width')]
    factor={'mm':D('.000001'),'cm':D('.001'),'in':D('.016387064')}.get(item.get('dimension_unit'))
    volume=dims[0]*dims[1]*dims[2]*factor if all(v is not None for v in dims) and factor is not None else None
    factor={'g':D('.001'),'kg':D(1),'oz':D('.028349523125'),'lb':D('.45359237')}.get(item.get('weight_unit'))
    weight=_positive(item.get('weight'));weight=weight*factor if weight is not None and factor is not None else None
    return dict(volume_l=str(volume) if volume is not None else None,weight_kg=str(weight) if weight is not None else None)


def refresh_dimensions(db,client):
    """Optional enrichment after normal sync; a failure never replaces finances."""
    db.execute('CREATE TABLE IF NOT EXISTS forecast_dimensions(article TEXT PRIMARY KEY,payload TEXT NOT NULL,updated TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)');db.commit()
    plans={}
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='unit_scenarios'").fetchone():
        for r in db.execute('SELECT sku,payload FROM unit_scenarios ORDER BY updated,id'):plans[r[0]]=fields.to_row(json.loads(r[1]))
    known=stored_dimensions(db);manual=load(db).get('products',{});wanted={}
    for r in db.execute('SELECT payload FROM api_postings'):
        p=json.loads(r[0])
        if p.get('status')=='cancelled':continue
        for item in p.get('products',[]):
            sku=item.get('sku');article=item.get('offer_id')
            if not sku or not article:continue
            row=plans.get(article,{})
            if any(row.get(label) is None and manual.get(article,{}).get(key) is None for label,key in (('Объём, л','volume_l'),('Вес, кг','weight_kg'))):wanted[str(sku)]=article
    if not wanted:return 0
    items=client.forecast_dimensions(wanted)
    with db:
        for article,value in items.items():db.execute("INSERT INTO forecast_dimensions(article,payload) VALUES(?,?) ON CONFLICT(article) DO UPDATE SET payload=excluded.payload,updated=CURRENT_TIMESTAMP",(article,json.dumps(value,ensure_ascii=False)))
    return len(items)


def profile(db,posting,product,saved,group_common=None):
    """Existing unit fields win; missing fields use declared forecast/API inputs."""
    options=load(db);article=product['offer_id'];base=deepcopy(saved or {})
    row=fields.to_row(base);row['Артикул']=article;notes=[]
    manual=options.get('products',{}).get(article,{})
    auto=stored_dimensions(db).get(article,{})
    for label,key in PARAMS.items():
        if row.get(label) is not None:continue
        value=manual.get(key)
        if value is not None:row[label]=value;notes.append(label+' — из параметров прогноза')
        elif key in ('volume_l','weight_kg') and auto.get(key) is not None:row[label]=float(money(auto[key]));notes.append(label+' — из габаритов Ozon')
    from .unit_groups import fill,is_cuff
    base,filled=fill(db,article,fields.from_row(row,base),shared=group_common)
    row=fields.to_row(base)
    if is_cuff(article) and (filled or base.get('_cuff_group_filled')):
        notes.append('Пропуски заполнены общими параметрами кафф; общая себестоимость — оценка по сохранённым каффам, индивидуальная имеет приоритет')
    cfg=plan.defaults(posting['forecast_order_day'])
    try:cfg.update(json.loads(get_setting(db,'unit_plan_defaults','{}')))
    except (ValueError,TypeError):pass
    cfg.update(base.get('_plan_settings') or {})
    if not saved or not base.get('_plan_settings'):
        cfg['acquiring_pct']=options.get('acquiring_pct',cfg['acquiring_pct']);cfg['lastmile_pct']=options.get('lastmile_pct',cfg['lastmile_pct'])
        notes.append('Общие условия прогноза; отдельная юнитка не требуется')
    if posting.get('schema')=='fbs' and row.get('Схема')!='FBS':cfg['fbs_point']=None
    if not cfg.get('fbs_point') and options.get('fbs_point'):
        cfg['fbs_point']=options['fbs_point'];notes.append('Общая точка сдачи FBS')
    row['Схема']='FBS' if posting.get('schema')=='fbs' else 'FBO ПВЗ' if row.get('Схема')=='FBO ПВЗ' else 'FBO'
    data=fields.from_row(row,base);data['_plan_settings']=cfg
    return data,notes
