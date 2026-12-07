"""Local planning scenarios; never shares tables with real costs or operations."""
import json


def init(db):
    db.execute('CREATE TABLE IF NOT EXISTS unit_scenarios(id INTEGER PRIMARY KEY AUTOINCREMENT,sku TEXT NOT NULL,payload TEXT NOT NULL,updated TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)')
    db.commit()


def list_scenarios(db):
    init(db)
    return [dict(id=r[0],sku=r[1],data=json.loads(r[2])) for r in db.execute('SELECT id,sku,payload FROM unit_scenarios ORDER BY id')]


def save(db,data,identifier=None):
    init(db)
    sku=str(data.get('B') or '').strip()
    if not sku or len(sku)>120:raise ValueError('Укажите артикул длиной до 120 символов.')
    payload=json.dumps({**data,'B':sku},ensure_ascii=False,allow_nan=False)
    if len(payload)>100_000:raise ValueError('Слишком большой сценарий.')
    with db:
        if identifier is None:
            return db.execute('INSERT INTO unit_scenarios(sku,payload) VALUES(?,?)',(sku,payload)).lastrowid
        cursor=db.execute('UPDATE unit_scenarios SET sku=?,payload=?,updated=CURRENT_TIMESTAMP WHERE id=?',(sku,payload,identifier))
        if cursor.rowcount!=1:raise ValueError('Сценарий уже удалён. Создайте новый.')
    return identifier


def remove(db,identifier):
    init(db)
    with db:db.execute('DELETE FROM unit_scenarios WHERE id=?',(identifier,))
