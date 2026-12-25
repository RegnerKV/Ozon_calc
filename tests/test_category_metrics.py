from copy import deepcopy
from decimal import Decimal as D
import json
from datetime import date
import pytest
from ozon_profit.core import connect,save_cost,set_setting,import_operations,calculate
from ozon_profit.seller_api import init_tables
from ozon_profit.product_metrics import summarize,FIELDS
from ozon_profit.category_metrics import category,grouped,members,counts
from ozon_profit.ordered_units import summary
from ozon_profit.result_views import line,category_romi


def seed_categories(db):
    init_tables(db);set_setting(db,'fish_cost_policy','0');set_setting(db,'api_on_start','0');set_setting(db,'api_interval','0')
    for article,cost in [('кафф_кварц',30),('кафф_лабрадорит',30),('чокер_небо',100)]:save_cost(db,article,article,'2026-01-01',cost)
    rows=[dict(id=a,sku=a,name=a,day='2026-12-02',kind='sale',qty=q,amount=v) for a,q,v in [('кафф_кварц',2,200),('кафф_лабрадорит',3,600),('чокер_небо',1,500)]]
    rows += [dict(id='return',sku='кафф_кварц',day='2026-12-03',kind='return',qty=1,amount=-100),
             dict(id='ads',day='2026-12-03',kind='advertising',qty=0,amount=-90),
             dict(id='service',day='2026-12-03',kind='service',qty=0,amount=-120)]
    import_operations(db,b'fictional-categories','categories.xlsx',rows)
    postings=[]
    for n,(article,qty,status) in enumerate([('кафф_кварц',4,'delivered'),('кафф_лабрадорит',6,'delivering'),('кафф_лабрадорит',2,'cancelled'),
                                            ('чокер_небо',1,'delivered'),('новинка_товар',2,'delivering'),('подвеска_рыба',1,'delivering'),('подвески_камни',1,'delivering')]):
        postings.append(dict(posting_number=str(n),schema='fbs',status=status,order_created_at='2026-12-02T00:00:00Z',products=[dict(offer_id=article,quantity=qty)]))
    db.execute('INSERT INTO api_order_snapshots(start,end,payload,schemes) VALUES(?,?,?,?)',('2026-12-01','2026-12-31',json.dumps(postings),'fbo,fbs'));db.commit()


def test_categories_sum_allocated_articles_once_and_recompute_ratios_without_mutation():
    db=connect(':memory:');seed_categories(db);result=calculate(db,'2026-12-01','2026-12-31');before=deepcopy(result)
    products=summarize(result)['products'];groups=grouped(products)
    assert set(groups)=={'кафф','чокер'}
    for field in FIELDS:assert sum(g[field] for g in groups.values())==sum(p[field] for p in products.values())
    assert sum(g['profit'] for g in groups.values())==result['profit']==692
    cuff=groups['кафф'];assert cuff['costs']==150 and cuff['sold_quantity']==5 and cuff['returned_quantity']==1
    assert cuff['quantity']==4 and cuff['profit']==D('399.5')
    assert cuff['drr']==cuff['advertising']/cuff['revenue']*100
    assert cuff['margin']==cuff['profit']/cuff['revenue']*100
    assert cuff['unit_profit']==cuff['profit']/4 and result==before


def test_direct_expense_percent_is_weighted_by_actual_group_amounts_not_average():
    db=connect(':memory:');seed_categories(db)
    import_operations(db,b'direct-category-ads','direct.xlsx',[dict(id='direct-ad',sku='кафф_кварц',day='2026-12-03',kind='advertising',amount=-20)])
    products=summarize(calculate(db,'2026-12-01','2026-12-31'))['products'];g=grouped(products)['кафф']
    assert g['drr']==(products['кафф_кварц']['advertising']+products['кафф_лабрадорит']['advertising'])/700*100
    assert g['drr']!=(products['кафф_кварц']['drr']+products['кафф_лабрадорит']['drr'])/2


def test_orders_cancellations_dynamic_prefix_and_unknown_finance_are_preserved():
    db=connect(':memory:');seed_categories(db)
    orders=summary(db,'2026-12-01','2026-12-31');products=summarize(calculate(db,'2026-12-01','2026-12-31'))['products'];m=members(products,orders)
    assert set(m)=={'кафф','чокер','новинка','подвеска','подвески'}
    assert counts(orders,m['кафф'])==dict(total=12,cancelled=2)
    row=line('новинка',counts(orders,m['новинка']),None,category=True)
    assert row['Заказано, шт.']==2 and row['Отменено, шт.']==0
    assert row['Продано, шт.'] is row['Чистая прибыль, ₽'] is row['Себестоимость, ₽'] is None
    assert category('КаФФ_новый_длинный')=='кафф' and category('чокер')=='чокер'
    orders['total']=None
    assert counts(orders,m['кафф'])==dict(total=None,cancelled=None)


def test_category_with_one_missing_cost_cannot_publish_partial_profit_as_complete():
    db=connect(':memory:');seed_categories(db);db.execute("DELETE FROM costs WHERE sku='кафф_кварц'");db.commit()
    g=grouped(summarize(calculate(db,'2026-12-01','2026-12-31'))['products'])['кафф']
    assert g['blocked'] and category_romi(g,True) is None
    assert line('кафф',dict(total=12,cancelled=2),g,category=True)['Чистая прибыль, ₽'] is None


def test_dashboard_category_switch_details_and_restart_preserve_store_totals(tmp_path,monkeypatch):
    from streamlit.testing.v1 import AppTest
    from ui_harness import result_frame
    db=connect(tmp_path/'profit.db');seed_categories(db);db.close();monkeypatch.setenv('OZON_PROFIT_DATA_DIR',str(tmp_path))
    app=AppTest.from_file('app.py',default_timeout=30).run()
    app.selectbox(key='overview_period').set_value('Свои даты').run()
    app.date_input(key='period_start').set_value(date(2026,12,1));app.date_input(key='period_end').set_value(date(2026,12,31)).run()
    store=next(m.value for m in app.metric if m.label=='Чистая прибыль · предварительно')
    app.radio(key='result_view').set_value('По категориям').run();assert not app.exception
    table=result_frame(app).set_index('Категория')
    assert table.loc['кафф','Заказано, шт.']==12 and table.loc['кафф','Чистая прибыль, ₽']==399.5
    assert table.loc['кафф','Возвраты, шт.']==1 and table.loc['кафф','Отменено, шт.']==2
    app.selectbox(key='category_dashboard').set_value('кафф').run();assert not app.exception
    assert next(m.value for m in app.metric if m.label=='Чистая прибыль по категории')=='399,50 ₽'
    assert next(m.value for m in app.metric if m.label=='Чистая прибыль · предварительно')==store
    app.selectbox(key='category_dashboard').set_value('новинка').run()
    assert next(m.value for m in app.metric if m.label=='Заказано по категории')=='2 шт.'
    assert next(m.value for m in app.metric if m.label=='Продано по категории')=='Нет данных'
    restarted=AppTest.from_file('app.py',default_timeout=30).run()
    assert restarted.radio(key='result_view').value=='По категориям'
    app.radio(key='result_view').set_value('По товарам').run()
    assert not app.exception and 'Артикул' in result_frame(app).columns
