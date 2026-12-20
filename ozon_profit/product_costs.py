"""Explicit product corrections take effect from the chosen date onwards."""
from datetime import date
from .core import money

MANUAL='Вручную в «Товарах»'


def rows(db,day):
    result=[]
    for p in db.execute('SELECT * FROM products ORDER BY name,sku'):
        c=db.execute('SELECT * FROM costs WHERE sku=? AND since<=? ORDER BY since DESC LIMIT 1',(p['sku'],str(day))).fetchone()
        result.append(dict(apply=False,sku=p['sku'],name=p['name'],amount=c['amount'] if c else '',note=c['note'] if c else '',since=c['since'] if c else ''))
    return result


def _validated(sku,name,amount,note):
    sku=str(sku or '').strip();name=str(name or '').strip()
    if not sku or not name:raise ValueError('Укажите артикул и название товара.')
    if amount is None or str(amount).strip()=='':raise ValueError('Укажите себестоимость изменённого товара.')
    value=money(amount)
    if value<0:raise ValueError('Себестоимость не может быть отрицательной.')
    note=str(note or '').strip()
    if not note.startswith(MANUAL):note=MANUAL+('; '+note if note else '')
    return sku,name,value,note


def _write(db,record,since):
    sku,name,value,note=record
    db.execute('INSERT INTO products VALUES(?,?) ON CONFLICT(sku) DO UPDATE SET name=excluded.name',(sku,name))
    # Later rows from earlier imports/edits must not override this correction.
    # Dates and all history before the correction are retained.
    db.execute('UPDATE costs SET amount=?,estimated=0,note=? WHERE sku=? AND since>=?',(str(value),note,sku,str(since)))
    db.execute('INSERT OR REPLACE INTO costs VALUES(?,?,?,?,?)',(sku,str(since),str(value),0,note))


def save_manual(db,sku,name,since,amount,note=''):
    date.fromisoformat(str(since));record=_validated(sku,name,amount,note)
    with db:_write(db,record,since)


def save_changes(db,original,edited,since):
    """Validate the entire edit before writing. Checked rows can change only date."""
    from .catalog import FISH_POLICY
    date.fromisoformat(str(since));known={r['sku']:r for r in original};changes=[];seen=set()
    for new in edited:
        sku=new.get('sku')
        if sku not in known or sku in seen:raise ValueError('Изменился состав таблицы товаров. Откройте раздел заново.')
        seen.add(sku);old=known[sku]
        if not new.get('apply') and all(new.get(k)==old.get(k) for k in ('name','amount','note')):continue
        note=new.get('note','')
        if note==old.get('note') and str(note).startswith((FISH_POLICY,'Из сохранённой таблицы:','Из юнит-экономики')):note=''
        changes.append(_validated(sku,new.get('name',''),new.get('amount'),note))
    with db:
        for record in changes:_write(db,record,since)
    return len(changes)
