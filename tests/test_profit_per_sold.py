from copy import deepcopy
from decimal import Decimal as D
from datetime import date
import pytest
from ozon_profit.core import connect,calculate
from ozon_profit.product_metrics import summarize,profit_per_sold
from ozon_profit.category_metrics import grouped
from ozon_profit.result_views import line,PER_SOLD_COLUMN
from test_category_metrics import seed_categories


def test_article_and_category_use_sold_units_despite_returns_and_do_not_change_profit():
    db=connect(':memory:');seed_categories(db);result=calculate(db,'2026-12-01','2026-12-31');before=deepcopy(result)
    products=summarize(result)['products'];cuff=grouped(products)['кафф']
    assert products['кафф_кварц']['sold_quantity']==2 and products['кафф_кварц']['quantity']==1
    assert profit_per_sold(products['кафф_кварц'])==D('9.25')
    assert cuff['sold_quantity']==5 and cuff['quantity']==4 and profit_per_sold(cuff)==D('79.9')
    assert profit_per_sold(cuff)!=(profit_per_sold(products['кафф_кварц'])+profit_per_sold(products['кафф_лабрадорит']))/2
    assert line('кафф',dict(total=12,cancelled=2),cuff,category=True)[PER_SOLD_COLUMN]==79.9
    assert calculate(db,'2026-12-01','2026-12-31')==before


@pytest.mark.parametrize('product,expected',[(None,None),
    (dict(blocked=False,profit=D(100),sold_quantity=D(0)),None),
    (dict(blocked=False,profit=D(100),sold_quantity=D(-1)),None),
    (dict(blocked=True,profit=D(100),sold_quantity=D(2)),None),
    (dict(blocked=False,profit=D(-100),sold_quantity=D(2)),D(-50)),
    (dict(blocked=False,profit=D(0),sold_quantity=D(2)),D(0))])
def test_unknown_zero_and_negative_results_are_distinct(product,expected):
    assert profit_per_sold(product)==expected


def test_table_and_detail_cards_match_for_both_views_and_preserve_store_result(tmp_path,monkeypatch):
    from streamlit.testing.v1 import AppTest
    from ui_harness import result_frame
    db=connect(tmp_path/'profit.db');seed_categories(db);db.close();monkeypatch.setenv('OZON_PROFIT_DATA_DIR',str(tmp_path))
    app=AppTest.from_file('app.py',default_timeout=30).run()
    app.selectbox(key='overview_period').set_value('Свои даты').run()
    app.date_input(key='period_start').set_value(date(2026,12,1));app.date_input(key='period_end').set_value(date(2026,12,31)).run()
    app.selectbox(key='article_dashboard').set_value('кафф_кварц').run()
    assert result_frame(app).set_index('Артикул').loc['кафф_кварц',PER_SOLD_COLUMN]==9.25
    assert next(m.value for m in app.metric if m.label=='Чистая прибыль за проданную единицу')=='9,25 ₽'
    app.radio(key='result_view').set_value('По категориям').run();app.selectbox(key='category_dashboard').set_value('кафф').run()
    assert result_frame(app).set_index('Категория').loc['кафф',PER_SOLD_COLUMN]==79.9
    assert next(m.value for m in app.metric if m.label=='Чистая прибыль за проданную единицу')=='79,90 ₽'
    assert next(m.value for m in app.metric if m.label=='Чистая прибыль · предварительно')=='692,00 ₽'
    app.selectbox(key='category_dashboard').set_value('новинка').run()
    assert next(m.value for m in app.metric if m.label=='Чистая прибыль за проданную единицу')=='Нет данных'
    assert not app.exception
