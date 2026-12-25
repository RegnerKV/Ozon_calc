"""Amounts use historical buyer prices, units and explicit, visible approximations."""
from datetime import date
from decimal import Decimal as D
import json
import pytest
from ozon_profit import ordered_amounts as amounts,unit_store,unit_multi
from ozon_profit.core import connect,set_setting
from ozon_profit.seller_api import FBO_GET,ApiError
from test_open_order_forecast import setup,posting,START,END,fingerprint
from test_api import client,Response


def item(number='p',buyer='150',seller='200',qty=1,currency='RUB',article='demo',schema='fbs'):
    p=posting(number,qty=qty,article=article);p['schema']=schema
    f=p['forecast_data']['products'][0]
    f.update(customer_price={'amount':buyer,'currency':currency} if buyer is not None else None,price=seller,currency_code='RUB')
    return p


def database(items):
    db=setup(items)
    set_setting(db,'api_schemes','["fbo","fbs"]')
    db.execute("UPDATE api_order_snapshots SET schemes='fbo,fbs'")
    for p in items:db.execute('UPDATE api_postings SET schema=? WHERE posting_number=?',(p['schema'],p['posting_number']))
    db.commit();return db


def test_boundary_is_per_unit_not_posting_total_and_kopecks_have_no_gap():
    db=database([item('low',buyer='300',qty=3),item('high',buyer='300.01',qty=2),item('fraction',buyer='300.50')]);before=fingerprint(db)
    r=amounts.report(db,START,END)
    assert r['low']==900 and r['high']==D('900.52') and r['priced']==6
    assert r['complete'] and r['estimated']==0 and fingerprint(db)==before


def test_missing_foreign_zero_and_invalid_buyer_prices_use_half_seller_price():
    items=[item('missing',buyer=None,seller=600,qty=2),item('by',buyer='15',seller=1400,currency='BYN'),item('zero',buyer='0',seller=500),item('bad',buyer='NaN',seller=1000)]
    r=amounts.report(database(items),START,END)
    assert r['low']==850 and r['high']==1200 and r['estimated']==5 and r['complete']
    assert all('50%' in row['Источник цены'] for row in r['rows'])


def test_scalar_buyer_price_requires_ruble_currency_and_actual_price_wins_over_plan():
    p=item();p['forecast_data']['products'][0].update(customer_price='100',customer_currency_code='RUB')
    r=amounts.report(database([p]),START,END)
    assert r['low']==100 and r['estimated']==0  # saved unit price is 2000


def test_half_price_is_rounded_per_unit_before_quantity_and_band_selection():
    r=amounts.report(database([item(buyer=None,seller='600.01',qty=2)]),START,END)
    assert r['low']==0 and r['high']==D('600.02')
    assert r['rows'][0]['Цена покупателя / оценка, ₽']==D('300.01')


def test_missing_api_seller_price_uses_saved_unit_price_then_partial_sum():
    db=database([item('known',buyer='100'),item('plan',buyer=None,seller=None),item('unknown',buyer=None,seller=None,article='not-saved')])
    r=amounts.report(db,START,END)
    assert r['low']==100 and r['high']==1000 and r['priced']==2 and r['quantity']==3
    assert r['estimated']==1 and not r['complete']
    assert r['rows'][2]['Сумма, ₽'] is None


def test_no_prices_shows_zero_collected_with_incomplete_coverage_not_a_fake_complete_zero():
    db=database([item(buyer=None,seller=None,article='not-saved')]);r=amounts.report(db,START,END)
    assert r['low']==r['high']==0 and r['priced']==0 and r['quantity']==1 and not r['complete']
    empty=database([]);r=amounts.report(empty,START,END)
    assert r['low']==r['high']==0 and r['complete']


def test_no_snapshot_uses_cached_orders_and_marks_incomplete_scope():
    db=database([item(buyer='150')]);db.execute('DELETE FROM api_order_snapshots');db.commit()
    r=amounts.report(db,START,END)
    assert r['low']==150 and not r['complete'] and r['notes']


def test_cancellations_and_marketplace_buyouts_are_included_like_ordered_units():
    a=item('cancelled',qty=3);a['status']='cancelled'
    b=item('buyout',buyer='20',currency='BYN',seller=1000);b['products'][0]['is_marketplace_buyout']=True
    r=amounts.report(database([a,b]),START,END)
    assert r['low']==450 and r['high']==500 and r['quantity']==4 and r['complete']


def test_splits_use_root_date_containers_are_not_items_and_regular_parent_is_a_remainder():
    container=item('root',qty=20);container['status']='cancelled_from_split_pending'
    child=item('child',qty=2);child.update(parent_posting_number='root',order_created_at='2026-12-15T00:00:00Z')
    r=amounts.report(database([container,child]),START,END)
    assert r['low']==300 and r['quantity']==2
    container['status']='delivering';container['products'][0]['quantity']=1
    r=amounts.report(database([container,child]),START,END)
    assert r['low']==450 and r['quantity']==3


def test_bad_split_date_or_composition_does_not_hide_unrelated_orders():
    split=item('split',qty=50);split['status']='cancelled_from_split_pending'
    bad=item('date');bad['order_created_at']='bad'
    invalid=item('qty');invalid['products'][0]['quantity']=None
    r=amounts.report(database([item('good'),split,bad,invalid]),START,END)
    assert r['low']==150 and not r['complete'] and len(r['notes'])==3


def test_latest_snapshot_and_empty_snapshot_cannot_resurrect_stale_orders():
    db=database([item('old',qty=10)])
    db.execute('INSERT INTO api_order_snapshots(start,end,payload,schemes) VALUES(?,?,?,?)',(START,END,json.dumps([item('new')]),'fbo,fbs'));db.commit()
    r=amounts.report(db,START,END)
    assert r['low']==150 and r['quantity']==1
    db.execute('INSERT INTO api_order_snapshots(start,end,payload,schemes) VALUES(?,?,?,?)',(START,END,'[]','fbo,fbs'));db.commit()
    r=amounts.report(db,START,END);assert r['low']==0 and r['quantity']==0 and r['complete']


def test_overlapping_snapshots_count_latest_complete_split_group_once():
    root=item('root',qty=20);db=database([root])
    root['status']='cancelled_from_split_pending';child=item('child',qty=2);child['parent_posting_number']='root'
    db.execute('INSERT INTO api_order_snapshots(start,end,payload,schemes) VALUES(?,?,?,?)',(START,END,json.dumps([root,child]),'fbo,fbs'));db.commit()
    assert amounts.report(db,START,END)['low']==300


def test_fbo_details_have_correct_endpoint_currency_and_no_private_fields():
    raw=dict(posting_number='fbo-one',financial_data=dict(products=[dict(product_id=987,customer_price=150,customer_currency_code='RUB',price=200,currency_code='RUB')]),customer={'name':'PRIVATE'})
    api,session,_=client([Response({'result':raw})]);rows=api.fbo_price_details('fbo-one')
    assert session.calls[0][0].endswith(FBO_GET)
    assert session.calls[0][1]['json']['with']['financial_data'] is True
    assert rows[0]['customer_price']==150 and 'PRIVATE' not in json.dumps(rows)


def test_decimal_api_prices_survive_transport_and_are_not_replaced_by_the_estimate():
    raw=dict(posting_number='fbo-one',financial_data=dict(products=[dict(product_id=987,customer_price=D('299.95'),customer_currency_code='RUB',price=D('800.10'),currency_code='RUB')]))
    db=database([item('fbo-one',buyer=None,qty=3,schema='fbo')]);api,_,_=client([Response({'result':raw})])
    assert amounts.refresh_prices(db,api)==(1,0)
    result=amounts.report(db,START,END)
    assert result['low']==D('899.85') and result['estimated']==0


def test_optional_fbo_enrichment_unblocks_actual_price_and_failure_keeps_finances_and_cache():
    db=database([item('fbo-one',buyer=None,schema='fbo')]);before=fingerprint(db)
    raw=dict(posting_number='fbo-one',financial_data=dict(products=[dict(product_id=987,customer_price=150,customer_currency_code='RUB',price=200,currency_code='RUB')]))
    api,session,_=client([Response({'result':raw})]);assert amounts.refresh_prices(db,api)==(1,0)
    r=amounts.report(db,START,END);assert r['low']==150 and r['estimated']==0
    assert fingerprint(db)==before
    api,session,_=client([]);assert amounts.refresh_prices(db,api)==(0,0) and not session.calls
    db2=database([item('fbo-one',buyer=None,schema='fbo')]);api,_,_=client([Response(status=403)])
    before=fingerprint(db2);assert amounts.refresh_prices(db2,api)==(0,1)
    assert amounts.report(db2,START,END)['low']==166 and fingerprint(db2)==before


def test_wrong_fbo_posting_response_cannot_supply_another_orders_price():
    api,_,_=client([Response({'result':{'posting_number':'other','financial_data':{'products':[]}}})])
    with pytest.raises(ApiError):api.fbo_price_details('fbo-one')


def test_money_cards_survive_financial_errors_and_show_partial_and_estimated_notes(tmp_path,monkeypatch):
    from streamlit.testing.v1 import AppTest
    items=[item('low',buyer='300',qty=2),item('fallback',buyer='5',currency='BYN',seller=1000),item('unknown',buyer=None,seller=None,article='not-saved')]
    db=database(items)
    # A financial reconciliation error must not suppress independent order sums.
    db.execute('INSERT INTO api_finance VALUES(?,?,?,?)',('accrual:bad',START,'123',json.dumps({'operation_type':'UNSPECIFIED'})));db.commit()
    target=connect(tmp_path/'profit.db');db.backup(target);db.close();target.close()
    monkeypatch.setenv('OZON_PROFIT_DATA_DIR',str(tmp_path))
    app=AppTest.from_file('app.py',default_timeout=30).run()
    app.selectbox(key='overview_period').set_value('Свои даты').run()
    app.date_input(key='period_start').set_value(date.fromisoformat(START));app.date_input(key='period_end').set_value(date.fromisoformat(END)).run()
    assert not app.exception
    assert next(m.value for m in app.metric if m.label=='Сумма заказов: до 300 ₽ включительно')=='600,00 ₽'
    assert next(m.value for m in app.metric if m.label=='Сумма заказов: свыше 300 ₽')=='500,00 ₽'
    assert next(m.value for m in app.metric if m.label=='Общая сумма заказов')=='1 100,00 ₽'
    assert any('Это не все заказы' in w.value for w in app.warning)
    assert any('50% соинвеста' in w.value for w in app.info)
    assert not any('Прогноз прибыли' in m.label for m in app.metric)


@pytest.mark.parametrize('seller,expected,rate',[('299.99','248.99',17),('300','249.00',17),('300.01','150.01',50),('600','300.00',50),('600.01','300.01',50)])
def test_estimate_tier_uses_pre_coinvest_price_rounds_each_unit_and_total_is_sum(seller,expected,rate):
    db=database([item(buyer=None,seller=seller,qty=3)])
    before=fingerprint(db);r=amounts.report(db,START,END)
    assert r['rows'][0]['Цена покупателя / оценка, ₽']==D(expected)
    assert r['total']==r['low']+r['high']==D(expected)*3
    assert r['estimates'][rate]==3 and r['estimated']==3 and r['complete']
    assert f'{rate}% соинвеста' in r['rows'][0]['Источник цены']
    assert fingerprint(db)==before


def test_actual_buyer_prices_win_over_both_estimation_tiers_and_partial_total_is_visible():
    r=amounts.report(database([item('actual-low',buyer='100',seller=300),item('actual-high',buyer='650',seller=1000),
                            item('missing-low',buyer=None,seller=300,qty=2),item('foreign-low',buyer='5',currency='BYN',seller=200),
                            item('missing-high',buyer=None,seller=1400),item('no-price',buyer=None,seller=None,article='not-saved')]),START,END)
    assert r['low']==764 and r['high']==1350 and r['total']==2114
    assert r['estimates']=={17:3,50:1} and r['priced']==6 and r['quantity']==7 and not r['complete']
