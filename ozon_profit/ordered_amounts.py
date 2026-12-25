"""Buyer-price totals for ordered units, with explicit tiered coinvest estimates."""
from collections import defaultdict
from datetime import datetime
from decimal import Decimal,ROUND_HALF_UP
import json
from .core import ZERO,money,get_setting
from .ordered_units import MOSCOW,SPLIT_STATUS


def rub_price(value,currency=None):
    if isinstance(value,dict):currency=value.get('currency');value=value.get('amount')
    if currency!='RUB' or value is None or isinstance(value,bool):return None
    try:value=money(value)
    except ValueError:return None
    return value if value>0 else None


def _financial(posting,product):
    matches=[p for p in (posting.get('forecast_data') or {}).get('products',[]) if str(p.get('product_id'))==str(product.get('sku'))]
    if matches and all(p==matches[0] for p in matches):return matches[0]
    return {}


def _buyer(financial):return rub_price(financial.get('customer_price'),financial.get('customer_currency_code'))


def _seller(financial,product):
    currency=financial.get('currency_code')
    quoted=product.get('price')
    if currency is None and isinstance(quoted,dict) and quoted.get('currency')=='RUB':currency='RUB'
    if currency is None and financial.get('commissions_currency_code')=='RUB':currency='RUB'
    return rub_price(financial.get('price'),currency)


def cached_prices(db):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='order_price_details'").fetchone():return {}
    return {(r[0],r[1]):json.loads(r[2]) for r in db.execute('SELECT posting,ozon_sku,payload FROM order_price_details')}


def refresh_prices(db,client):
    """Optional FBO enrichment. One bad response cannot erase prices or finances."""
    from .seller_api import ApiError
    db.execute('CREATE TABLE IF NOT EXISTS order_price_details(posting TEXT,ozon_sku TEXT,payload TEXT NOT NULL,PRIMARY KEY(posting,ozon_sku))');db.commit()
    cache=cached_prices(db);failed=0;loaded=0
    for raw in db.execute("SELECT payload FROM api_postings WHERE schema='fbo'").fetchall():
        posting=json.loads(raw[0]);number=posting['posting_number']
        products=posting.get('products',[])
        if all(_buyer(_financial(posting,p)) is not None or _buyer(cache.get((number,str(p.get('sku'))),{})) is not None for p in products):continue
        try:items=client.fbo_price_details(number)
        except ApiError:failed+=1;continue
        requested={str(p.get('sku')) for p in products}
        with db:
            for value in items:
                sku=str(value.get('product_id'))
                if sku not in requested:continue
                # Unknown/foreign prices never replace an older known RUB price.
                old=cache.get((number,sku),{})
                if _buyer(old) is not None and _buyer(value) is None:continue
                db.execute('INSERT OR REPLACE INTO order_price_details VALUES(?,?,?)',(number,sku,json.dumps(value,ensure_ascii=False,default=str)))
                loaded+=1
    return loaded,failed


def _snapshots(db,start,end):
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='api_order_snapshots'").fetchone():
        rows=db.execute('SELECT start,end,payload,schemes FROM api_order_snapshots WHERE NOT(end<? OR start>?) ORDER BY id DESC',(str(start),str(end))).fetchall()
        if rows:return [dict(r) for r in rows]
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='api_postings'").fetchone():
        return [dict(start='',end='',schemes='',payload=json.dumps([json.loads(r[0]) for r in db.execute('SELECT payload FROM api_postings')]))]
    return []


def selected_lines(db,start,end):
    """Keep sound groups when other prices, dates or split groups are incomplete."""
    selected=set(json.loads(get_setting(db,'api_schemes','["fbo","fbs"]')))
    snapshots=_snapshots(db,start,end);notes=[];lines=[];seen=set();newer=[]
    complete=any(s['start'] and s['start']<=str(start)<=str(end)<=s['end'] and selected<=set(s['schemes'].split(',')) for s in snapshots)
    if not complete:notes.append('Загрузка не покрывает весь период или все выбранные схемы; показана доступная часть.')
    for snapshot in snapshots:
        scope=set(snapshot['schemes'].split(','));postings={};duplicates=set()
        for p in json.loads(snapshot['payload']):
            if p.get('schema') and p['schema'] not in selected:continue
            number=p.get('posting_number')
            if not number:notes.append('Пропущено отправление без номера.');continue
            if number in postings:duplicates.add(number)
            postings[number]=p
        children=defaultdict(list)
        for n,p in postings.items():
            if p.get('parent_posting_number') in postings:children[p['parent_posting_number']].append(n)
        reached=set()
        for root,p in postings.items():
            if p.get('parent_posting_number') in postings:continue
            group=[];queue=[root];visited=set()
            while queue:
                n=queue.pop()
                if n in visited:break
                visited.add(n);group.append(n);queue.extend(children[n])
            reached.update(visited)
            if seen.intersection(visited):continue
            seen.update(visited)
            try:
                stamp=datetime.fromisoformat(p['order_created_at'].replace('Z','+00:00'))
                if stamp.tzinfo is None:raise ValueError()
                day=stamp.astimezone(MOSCOW).date().isoformat()
            except (KeyError,ValueError,TypeError,AttributeError):notes.append('Не учтено отправление '+root+': неизвестна дата оформления.');continue
            if not str(start)<=day<=str(end):continue
            scheme=p.get('schema') or (next(iter(scope)) if len(scope)==1 else None)
            if any(s['start'] and s['start']<=day<=s['end'] and scheme in s['schemes'].split(',') for s in newer):continue
            for n in group:
                current=postings[n]
                if n in duplicates:notes.append('Не учтён повтор отправления '+n+'.');continue
                if current.get('status')==SPLIT_STATUS:
                    if not children[n]:notes.append('У разделённого отправления '+n+' ещё нет состава частей.')
                    continue
                if not current.get('products'):notes.append('Не получен состав отправления '+n+'.')
                for product in current.get('products',[]):
                    quantity=product.get('quantity')
                    if not isinstance(quantity,int) or isinstance(quantity,bool) or quantity<=0:
                        notes.append('Не учтён товар отправления '+n+': неизвестно количество.');continue
                    lines.append((current,product))
        if reached!=set(postings):notes.append('Часть отправлений пропущена из-за некорректных связей разделения.')
        newer.append(snapshot)
    return lines,notes,complete


def report(db,start,end):
    lines,notes,complete=selected_lines(db,start,end);cache=cached_prices(db);plans={}
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='unit_scenarios'").fetchone():
        for r in db.execute('SELECT sku,payload FROM unit_scenarios ORDER BY updated,id'):plans[r[0]]=json.loads(r[1])
    try:manual=json.loads(get_setting(db,'open_forecast_inputs','{}')).get('products',{})
    except (ValueError,TypeError):manual={}
    low=high=ZERO;quantity=priced=estimated=0;rows=[];estimates={17:0,50:0}
    for posting,product in lines:
        number=posting['posting_number'];article=product.get('offer_id') or str(product.get('sku') or 'Без артикула');qty=product['quantity'];quantity+=qty
        financial=_financial(posting,product);extra=cache.get((number,str(product.get('sku'))),{})
        price=_buyer(financial);source='Цена покупателя Ozon';assumed=False
        if price is None and posting.get('schema')=='fbo':price=_buyer(extra);source='Цена покупателя Ozon — детализация FBO'
        if price is None:
            seller=_seller(financial,product)
            if seller is None and posting.get('schema')=='fbo':seller=_seller(extra,product)
            origin='данные заказа Ozon'
            if seller is None:seller=rub_price(plans.get(article,{}).get('N'),'RUB');origin='сохранённая юнитка'
            if seller is None:seller=rub_price(manual.get(article,{}).get('price'),'RUB');origin='сохранённая предельная цена'
            if seller is not None:
                percent=17 if seller<=300 else 50
                price=(seller*(1-Decimal(percent)/100)).quantize(Decimal('.01'),rounding=ROUND_HALF_UP)
                source=f'Оценка: предельная цена − {percent}% соинвеста ('+origin+')';assumed=True
        amount=price*qty if price is not None else None
        bucket=None
        if price is not None:
            bucket='До 300 ₽ включительно' if price<=300 else 'Свыше 300 ₽'
            if price<=300:low+=amount
            else:high+=amount
            priced+=qty
            if assumed:estimated+=qty;estimates[percent]+=qty
        else:source='Не учтено: нет рублёвой цены покупателя и предельной цены'
        cancelled='Да' if posting.get('status')=='cancelled' else 'Нет' if posting.get('status') else 'Не указан'
        rows.append({'Отправление':number,'Артикул':article,'Количество, шт.':qty,'Цена покупателя / оценка, ₽':price,'Сумма, ₽':amount,'Группа':bucket,'Источник цены':source,'Отменено':cancelled})
    return dict(total=low+high,low=low,high=high,quantity=quantity,priced=priced,estimated=estimated,estimates=estimates,rows=rows,notes=list(dict.fromkeys(notes)),complete=complete and not notes and quantity==priced)
