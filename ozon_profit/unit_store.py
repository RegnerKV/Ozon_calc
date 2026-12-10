"""Persist UNIT scenarios and synchronize explicit unit costs by seller article."""
from datetime import datetime,date,timezone,timedelta
import json
from .unit_economics import dec


COST_NOTE='Из юнит-экономики'


def today():return datetime.now(timezone(timedelta(hours=3))).date()


def init(db):
    db.execute('CREATE TABLE IF NOT EXISTS unit_scenarios(id INTEGER PRIMARY KEY AUTOINCREMENT,sku TEXT NOT NULL,payload TEXT NOT NULL,updated TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)')
    db.commit()


def list_scenarios(db):
    init(db)
    return [dict(id=r[0],sku=r[1],data=json.loads(r[2])) for r in db.execute('SELECT id,sku,payload FROM unit_scenarios ORDER BY id')]


def prepared(data):
    data=dict(data);data.pop('expected',None)
    sku=str(data.get('B') or '').strip()
    if not sku or len(sku)>120:raise ValueError('Укажите артикул длиной до 120 символов.')
    data['B']=sku
    cost=data.get('P')
    if cost not in (None,''):
        value=dec(cost)
        if value<0:raise ValueError('Себестоимость не может быть отрицательной: '+sku)
    payload=json.dumps(data,ensure_ascii=False,allow_nan=False)
    if len(payload)>100_000:raise ValueError('Слишком большой сценарий.')
    return data,payload


def _sync_cost(db,data,since,identifier):
    if data.get('P') in (None,''):return False
    sku=data['B'];value=dec(data['P'])
    existing=db.execute('SELECT name FROM products WHERE sku=?',(sku,)).fetchone()
    name=str(data.get('name') or (existing[0] if existing else sku)).strip() or sku
    db.execute('INSERT INTO products VALUES(?,?) ON CONFLICT(sku) DO UPDATE SET name=excluded.name',(sku,name))
    # A newly saved value applies from the selected date, even if an old
    # import/migration already left later cost entries. History before it stays.
    db.execute('UPDATE costs SET amount=?,estimated=0,note=? WHERE sku=? AND since>=?',(str(value),COST_NOTE+' · сценарий №'+str(identifier),sku,str(since)))
    db.execute('INSERT OR REPLACE INTO costs VALUES(?,?,?,?,?)',(sku,str(since),str(value),0,COST_NOTE+' · сценарий №'+str(identifier)))
    return True


def save_many(db,items,since=None,*,sync_costs=True):
    """All-or-nothing scenario + cost writes. IDs edit; unique articles upsert."""
    init(db);since=str(since or today());date.fromisoformat(since)
    rows=[(identifier,*prepared(data)) for identifier,data in items]
    if not rows:raise ValueError('Нет товаров для сохранения.')
    by_sku={};ids=set();costs={};targets=[]
    existing={r[0]:r[1] for r in db.execute('SELECT id,sku FROM unit_scenarios')}
    for identifier,sku in existing.items():by_sku.setdefault(sku,[]).append(identifier)
    for identifier,data,payload in rows:
        sku=data['B']
        if identifier is None:
            matches=by_sku.get(sku,[])
            if len(matches)>1:raise ValueError('Для артикула '+sku+' есть несколько сценариев. Укажите № сценария из выгрузки.')
            identifier=matches[0] if matches else None
        elif identifier not in existing:raise ValueError('Сценарий уже удалён или № взят из другой базы: '+str(identifier))
        elif existing[identifier]!=sku:raise ValueError('№ сценария принадлежит другому артикулу: '+sku+'. Для нового товара оставьте № пустым.')
        target=identifier if identifier is not None else ('new',sku)
        if target in ids:raise ValueError('Повтор товара / сценария в таблице: '+sku)
        ids.add(target)
        if data.get('P') not in (None,''):
            value=dec(data['P'])
            if sku in costs and costs[sku]!=value:raise ValueError('Разная себестоимость у сценариев артикула '+sku+'. Для массового сохранения задайте одно значение.')
            costs[sku]=value
        targets.append((identifier,data,payload))
    result=[]
    with db:
        for identifier,data,payload in targets:
            if identifier is None:
                identifier=db.execute('INSERT INTO unit_scenarios(sku,payload) VALUES(?,?)',(data['B'],payload)).lastrowid
            else:
                db.execute("UPDATE unit_scenarios SET sku=?,payload=?,updated=strftime('%Y-%m-%d %H:%M:%f','now') WHERE id=?",(data['B'],payload,identifier))
            if sync_costs:_sync_cost(db,data,since,identifier)
            result.append(identifier)
    return result


def save(db,data,identifier=None,since=None):
    """Single-card saves may deliberately create a scenario copy or rename it."""
    init(db);data,payload=prepared(data);since=str(since or today());date.fromisoformat(since)
    with db:
        if identifier is None:
            identifier=db.execute('INSERT INTO unit_scenarios(sku,payload) VALUES(?,?)',(data['B'],payload)).lastrowid
        else:
            cursor=db.execute("UPDATE unit_scenarios SET sku=?,payload=?,updated=strftime('%Y-%m-%d %H:%M:%f','now') WHERE id=?",(data['B'],payload,identifier))
            if cursor.rowcount!=1:raise ValueError('Сценарий уже удалён. Создайте новый.')
        _sync_cost(db,data,since,identifier)
    return identifier


def sync_existing(db):
    """One migration for scenarios saved before automatic cost synchronization."""
    from .core import get_setting
    if get_setting(db,'unit_cost_sync_v1')=='1':return
    init(db);seen=set()
    rows=db.execute('SELECT id,sku,payload FROM unit_scenarios ORDER BY updated DESC,id DESC').fetchall()
    with db:
        for identifier,sku,payload in rows:
            if sku in seen:continue
            data=json.loads(payload)
            if data.get('P') in (None,''):continue
            try:data,_=prepared(data)
            except ValueError:continue  # Invalid old drafts never overwrite valid costs.
            _sync_cost(db,data,today(),identifier);seen.add(sku)
        db.execute("INSERT OR REPLACE INTO settings VALUES('unit_cost_sync_v1','1')")


def remove(db,identifier):
    init(db)
    with db:db.execute('DELETE FROM unit_scenarios WHERE id=?',(identifier,))
