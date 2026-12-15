"""Owner-confirmed common cuff inputs; fill blanks, never replace actual costs."""
from copy import deepcopy
import json,re
from . import unit_multi as fields,unit_plan as plan
from .core import get_setting,money

# All five cuff rows in the owner's unit-multi-filled-30.xlsx declare these
# packaged dimensions. The owner confirmed that the other cuff articles share
# the same unit economics. Financial values are NOT hard-coded from that file.
CUFF_PACKAGE={'Объём, л':.1,'Вес, кг':.1}


def is_cuff(article):return bool(re.match(r'^кафф(?:[_\s-]|$)',str(article).strip(),re.I))


def latest(db):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='unit_scenarios'").fetchone():return {}
    return {r[1]:(r[0],json.loads(r[2])) for r in db.execute('SELECT id,sku,payload FROM unit_scenarios ORDER BY updated,id')}


def common(db,records=None):
    """Transfer unanimous inputs; a missing group cost may use the declared mean."""
    records=latest(db) if records is None else records
    items=[data for sku,(_,data) in records.items() if is_cuff(sku)]
    def unanimous(values):
        values=[v for v in values if v is not None]
        return deepcopy(values[0]) if values and all(v==values[0] for v in values) else None
    rows=[]
    for data in items:
        r=fields.to_row(data)
        for label,value in data.get('_cuff_group_values',{}).items():
            if r.get(label)==value:r[label]=None  # inherited values are not new observations
        rows.append(r)
    row={}
    for label in fields.headers():
        if label=='Артикул':continue
        v=unanimous([r[label] for r in rows])
        if label=='Себестоимость, ₽' and v is None:
            values=[money(r[label]) for r in rows if r[label] is not None]
            if values:v=float(sum(values)/len(values))
        # A conflicting explicit dimension is not resolved using the old file.
        if v is None and not any(r[label] is not None for r in rows):v=CUFF_PACKAGE.get(label)
        if v is not None:row[label]=v
    cfg={}
    keys=set().union(*(d.get('_plan_settings',{}) for d in items)) if items else set()
    for key in keys:
        value=unanimous([(d.get('_plan_settings') or {}).get(key) for d in items])
        if value is not None:cfg[key]=value
    return row,cfg


def fill(db,article,data=None,shared=None):
    """Return a new profile and provenance without changing the database."""
    data=deepcopy(data or {})
    if not is_cuff(article):return data,[]
    shared_row,shared_cfg=common(db) if shared is None else shared
    row=fields.to_row(data);row['Артикул']=article;filled=[]
    cost=db.execute('SELECT amount FROM costs WHERE sku=? ORDER BY since DESC LIMIT 1',(article,)).fetchone()
    for label,value in shared_row.items():
        if row.get(label) is None:
            row[label]=float(cost[0]) if label=='Себестоимость, ₽' and cost else value;filled.append(label)
    if row['Себестоимость, ₽'] is None and cost:
        row['Себестоимость, ₽']=float(cost[0]);filled.append('Себестоимость, ₽')
    cfg=deepcopy(data.get('_plan_settings') or {})
    for key,value in shared_cfg.items():
        if cfg.get(key) is None:cfg[key]=deepcopy(value)
    if not filled and cfg==data.get('_plan_settings',{}):return data,[]
    result=fields.from_row(row,data)
    if cfg:result['_plan_settings']=cfg
    result['_cuff_group_filled']=sorted(set(data.get('_cuff_group_filled',[])+filled))
    result['_cuff_group_values']={**data.get('_cuff_group_values',{}),**{label:row[label] for label in filled}}
    return result,filled


def sync(db,day):
    """Materialize shared inputs in unit plans; preserve every cost-history row."""
    from . import unit_store as store
    records=latest(db);shared=common(db,records)
    articles={r[0] for r in db.execute('SELECT sku FROM products')}|set(records)
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='api_postings'").fetchone():
        for r in db.execute('SELECT payload FROM api_postings'):
            articles.update(p.get('offer_id','') for p in json.loads(r[0]).get('products',[]))
    changes=[]
    for article in sorted(a for a in articles if is_cuff(a)):
        identifier,data=records.get(article,(None,{}));updated,filled=fill(db,article,data,shared)
        if updated==data:continue
        cfg=plan.defaults(day)
        try:cfg.update(json.loads(get_setting(db,'unit_plan_defaults','{}')))
        except (ValueError,TypeError):pass
        cfg.update(updated.get('_plan_settings') or {})
        changes.append((identifier,plan.freeze(updated,cfg)))
    if changes:store.save_many(db,changes,sync_costs=False)
    return len(changes)
