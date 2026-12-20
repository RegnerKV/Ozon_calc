"""Manual dates, automatic provenance, dashboard totals and persistence."""
from copy import deepcopy
from datetime import date
from decimal import Decimal as D
import json
import pytest
from ozon_profit.core import connect,save_cost,set_setting,import_operations,calculate,get_setting
from ozon_profit.catalog import apply_library,FISH_POLICY
from ozon_profit import product_costs,unit_store


def seed(db):
    set_setting(db,'fish_cost_policy','1');set_setting(db,'tax_base','sales')
    db.executemany('INSERT INTO cost_library VALUES(?,?,?)',[('Подвеска Рыба','2026-01-01','25'),('Подвеска Рыба','2026-12-01','25')]);db.commit()
    for sku,note in [('кафф_рыба',FISH_POLICY+'; с упаковкой'),('кафф_юнит','Из юнит-экономики · сценарий №1')]:
        save_cost(db,sku,sku,'2026-01-01','25',False,note)
        save_cost(db,sku,sku,'2026-12-10','25',False,note)
    unit_store.init(db)
    db.execute('INSERT INTO unit_scenarios(sku,payload) VALUES(?,?)',('кафф_юнит',json.dumps({'B':'кафф_юнит','P':999})));db.commit()
    entries=[]
    for sku in ('кафф_рыба','кафф_юнит'):
        for day in ('2026-11-30','2026-12-02','2026-12-12'):
            entries.append(dict(id=sku+day,day=day,kind='sale',amount=100,qty=1,sku=sku,name=sku,order_no=sku+day))
    import_operations(db,b'manual-cost-fixture','fictional.xlsx',entries)


def test_backdated_manual_cost_overrides_later_entries_and_survives_library():
    db=connect(':memory:');seed(db);apply_library(db)
    before=[tuple(r) for r in db.execute('SELECT * FROM operations ORDER BY id')]
    archive=[tuple(r) for r in db.execute('SELECT * FROM unit_scenarios')]
    original=product_costs.rows(db,'2026-12-15');edited=deepcopy(original)
    for r in edited:r['amount']='30'
    assert product_costs.save_changes(db,original,edited,'2026-12-01')==2
    apply_library(db);apply_library(db)
    assert calculate(db,'2026-12-01','2026-12-31')['costs']==120
    assert calculate(db,'2026-11-30','2026-11-30')['costs']==50
    assert calculate(db,'2026-12-01','2026-12-31')['profit']==264
    assert all(r['amount']=='30' and r['note'].startswith(product_costs.MANUAL) for r in db.execute("SELECT * FROM costs WHERE since>='2026-12-01'"))
    assert [tuple(r) for r in db.execute('SELECT * FROM operations ORDER BY id')]==before
    assert [tuple(r) for r in db.execute('SELECT * FROM unit_scenarios')]==archive


def test_same_value_can_be_applied_to_an_earlier_date_explicitly():
    db=connect(':memory:');save_cost(db,'A','A','2026-01-01',25);save_cost(db,'A','A','2026-12-10',30)
    original=product_costs.rows(db,'2026-12-15');edited=deepcopy(original);edited[0]['apply']=True
    assert product_costs.save_changes(db,original,edited,'2026-12-01')==1
    assert db.execute("SELECT amount FROM costs WHERE sku='A' AND since='2026-12-01'").fetchone()[0]=='30'


def test_variable_inherited_history_before_the_manual_date_survives_repeated_startup():
    db=connect(':memory:');set_setting(db,'fish_cost_policy','1')
    db.executemany('INSERT INTO cost_library VALUES(?,?,?)',[('Подвеска Рыба','2026-01-01','25'),('Подвеска Рыба','2026-09-01','35')])
    db.execute("INSERT INTO products VALUES('подвеска_малина','Малина')");db.commit();apply_library(db)
    assert db.execute("SELECT amount FROM costs WHERE sku='подвеска_малина' AND since='2026-09-01'").fetchone()[0]=='35'
    product_costs.save_manual(db,'подвеска_малина','Малина','2026-12-01',30)
    apply_library(db);apply_library(db)
    assert db.execute("SELECT amount FROM costs WHERE sku='подвеска_малина' AND since='2026-09-01'").fetchone()[0]=='35'
    assert db.execute("SELECT amount FROM costs WHERE sku='подвеска_малина' ORDER BY since DESC LIMIT 1").fetchone()[0]=='30'


def test_exact_new_recipe_can_replace_default_but_not_explicit_manual_cost():
    db=connect(':memory:');set_setting(db,'fish_cost_policy','1')
    db.execute("INSERT INTO cost_library VALUES('Подвеска Рыба','2026-01-01','25')")
    db.execute("INSERT INTO products VALUES('новый_кафф','Кафф на ухо')");db.commit();apply_library(db)
    assert db.execute("SELECT amount FROM costs WHERE sku='новый_кафф' ORDER BY since DESC").fetchone()[0]=='25'
    db.execute("INSERT INTO cost_library VALUES('Кафф на ухо','2026-12-01','40')");db.commit();apply_library(db)
    assert db.execute("SELECT amount FROM costs WHERE sku='новый_кафф' ORDER BY since DESC").fetchone()[0]=='40'
    product_costs.save_manual(db,'новый_кафф','Кафф на ухо','2026-12-01',30)
    db.execute("INSERT INTO cost_library VALUES('Кафф на ухо','2026-12-10','99')");db.commit();apply_library(db)
    assert db.execute("SELECT amount FROM costs WHERE sku='новый_кафф' ORDER BY since DESC").fetchone()[0]=='30'


def test_unchanged_unchecked_rows_are_not_falsely_reported_as_saved():
    db=connect(':memory:');save_cost(db,'A','A','2026-01-01',25)
    rows=product_costs.rows(db,'2026-12-15')
    assert product_costs.save_changes(db,rows,deepcopy(rows),'2026-12-01')==0
    assert db.execute('SELECT count(*) FROM costs').fetchone()[0]==1


@pytest.mark.parametrize('bad',[None,'','-1','NaN'])
def test_invalid_batch_cannot_partially_save_other_products(bad):
    db=connect(':memory:');seed(db)
    original=product_costs.rows(db,'2026-12-15');edited=deepcopy(original)
    for r in edited:r['amount']='30'
    edited[-1]['amount']=bad;before=[tuple(r) for r in db.execute('SELECT * FROM costs ORDER BY sku,since')]
    with pytest.raises(ValueError):product_costs.save_changes(db,original,edited,'2026-12-01')
    assert [tuple(r) for r in db.execute('SELECT * FROM costs ORDER BY sku,since')]==before


def test_future_manual_cost_preserves_earlier_sales_and_full_cost_precision():
    db=connect(':memory:');seed(db)
    product_costs.save_manual(db,'кафф_рыба','кафф_рыба','2027-01-01','30.005')
    assert calculate(db,'2026-12-01','2026-12-31')['costs']==100
    row=db.execute("SELECT * FROM costs WHERE sku='кафф_рыба' AND since='2027-01-01'").fetchone()
    assert row['amount']=='30.005' and row['note'].startswith(product_costs.MANUAL)


def test_returns_keep_the_original_sale_cost_before_the_correction():
    db=connect(':memory:');seed(db)
    product_costs.save_manual(db,'кафф_рыба','кафф_рыба','2026-12-01',30)
    import_operations(db,b'original-sale-return','return.xlsx',[
        dict(id='return',day='2026-12-20',kind='return',amount=-100,qty=1,sku='кафф_рыба',name='кафф_рыба',order_no='кафф_рыба2026-11-30'),
        dict(id='restock',day='2026-12-20',kind='restock',amount=0,qty=1,sku='кафф_рыба',name='кафф_рыба',order_no='кафф_рыба2026-11-30')])
    assert calculate(db,'2026-12-01','2026-12-31')['costs']==85  # 2*30 + 2*25 - original 25


def test_api_dashboard_recalculates_cost_without_reloading_or_changing_accruals():
    from ozon_profit.dashboard import snapshot
    from test_december_finance import stage,fixture
    db=stage([fixture()]);before=[tuple(r) for r in db.execute('SELECT * FROM api_finance ORDER BY id')]
    first,issues,_=snapshot(db,'2026-12-01','2026-12-04')
    assert not issues and first['costs']==100
    product_costs.save_manual(db,'demo','Demo','2026-12-01',30)
    after,issues,_=snapshot(db,'2026-12-01','2026-12-04')
    assert not issues and after['costs']==30 and after['profit']==D('871.862')
    assert after['net']==first['net'] and after['tax']==first['tax']
    assert [tuple(r) for r in db.execute('SELECT * FROM api_finance ORDER BY id')]==before


def test_editor_save_recalculates_dashboard_and_survives_app_restart(tmp_path,monkeypatch):
    from streamlit.testing.v1 import AppTest
    db=connect(tmp_path/'profit.db');seed(db);db.close()
    monkeypatch.setenv('OZON_PROFIT_DATA_DIR',str(tmp_path))
    app=AppTest.from_file('app.py',default_timeout=30).run()
    assert app.sidebar.radio[0].options==['Обзор','Товары','План продаж','Настройки']
    app.sidebar.radio[0].set_value('Товары').run()
    grid=app.dataframe[0].value
    assert set(grid.amount)=={'25'}  # dormant UNIT price 999 must not migrate
    app.date_input(key='edit_cost_since').set_value(date(2026,12,1))
    app.session_state['product_editor_0']={'edited_rows':{i:{'amount':'30'} for i in range(len(grid))},'added_rows':[],'deleted_rows':[]}
    app.button(key='save_product_changes').click().run()
    assert not app.exception and any('Сохранено товаров: 2' in v.value for v in app.success)
    app.sidebar.radio[0].set_value('Обзор').run()
    app.selectbox(key='overview_period').set_value('Свои даты').run()
    app.date_input(key='period_start').set_value(date(2026,12,1));app.date_input(key='period_end').set_value(date(2026,12,31)).run()
    assert not app.exception
    assert next(m.value for m in app.metric if m.label=='Себестоимость')=='120,00 ₽'
    assert next(m.value for m in app.metric if m.label=='Чистая прибыль · предварительно')=='264,00 ₽'
    restarted=AppTest.from_file('app.py',default_timeout=30).run()
    restarted.sidebar.radio[0].set_value('Товары').run()
    assert not restarted.exception and set(restarted.dataframe[0].value.amount)=={'30'}
    db=connect(tmp_path/'profit.db')
    assert get_setting(db,'unit_cost_sync_v1')==''
    assert json.loads(db.execute('SELECT payload FROM unit_scenarios').fetchone()[0])['P']==999
    db.close()


def test_editor_can_apply_the_unchanged_amount_from_an_earlier_date(tmp_path,monkeypatch):
    from streamlit.testing.v1 import AppTest
    from ozon_profit import ui_pages
    monkeypatch.setattr(ui_pages,'today',lambda:date(2026,12,15))
    monkeypatch.setenv('OZON_PROFIT_DATA_DIR',str(tmp_path))
    db=connect(tmp_path/'profit.db');save_cost(db,'кафф','Кафф','2026-01-01',25);save_cost(db,'кафф','Кафф','2026-12-10',30);db.close()
    app=AppTest.from_file('app.py',default_timeout=30).run();app.sidebar.radio[0].set_value('Товары').run()
    assert app.dataframe[0].value.iloc[0]['amount']=='30'
    app.date_input(key='edit_cost_since').set_value(date(2026,12,1))
    app.session_state['product_editor_0']={'edited_rows':{0:{'apply':True}},'added_rows':[],'deleted_rows':[]}
    app.button(key='save_product_changes').click().run()
    assert not app.exception and any('Сохранено товаров: 1' in x.value for x in app.success)
    db=connect(tmp_path/'profit.db');assert db.execute("SELECT amount FROM costs WHERE sku='кафф' AND since='2026-12-01'").fetchone()[0]=='30';db.close()
    app.button(key='save_product_changes').click().run()
    assert not app.exception and any('Нет изменений' in x.value for x in app.info)
