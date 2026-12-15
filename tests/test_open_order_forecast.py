"""100% buyout preserves actual ledger, route pricing and physical quantities."""
from copy import deepcopy
from datetime import date
from decimal import Decimal as D
import json
from ozon_profit.core import connect,set_setting,calculate
from ozon_profit import unit_store,unit_plan,unit_multi
from ozon_profit.seller_api import init_tables,clean_posting,clean_finance
from ozon_profit.open_order_forecast import report
from ozon_profit import unit_plan_tariffs as rates
from test_unit_plan import sample
from test_december_finance import fixture

START='2026-12-01';END='2026-12-12'
CITY='Москва, МО и Дальние регионы'


def posting(number='pending',qty=1,status='delivering',dest='Красноярск',sku=987,article='demo'):
    return clean_posting(dict(posting_number=number,status=status,created_at='2026-12-10T00:00:00Z',in_process_at='2026-12-10T00:00:00Z',
        products=[dict(sku=sku,offer_id=article,quantity=qty,price=dict(amount='1200',currency='RUB'))],
        financial_data=dict(cluster_from=CITY,cluster_to=dest,products=[dict(product_id=sku,price=2000,customer_price=1200,customer_currency_code='RUB',currency_code='RUB',commission=dict(percent=35,currency='RUB'))])), 'fbo')


def setup(postings=None,actual=None):
    db=connect(':memory:');init_tables(db)
    data,cfg=sample();row=unit_multi.to_row(data);row.update({'Артикул':'demo','Предельная цена, ₽':2000,'Соинвест, %':40,'Себестоимость, ₽':300,'Схема':'FBO','Объём, л':.9})
    data=unit_multi.from_row(row,data);unit_store.save(db,unit_plan.freeze(data,cfg),since='2026-01-01')
    for key,value in [('api_start',START),('api_end',END),('api_last_success','2026-12-12T12:00:00Z'),('api_schemes','["fbo"]'),('tax_rate','4'),('tax_base','sales')]:set_setting(db,key,value)
    db.execute("INSERT INTO product_links VALUES('987','demo')")
    for p in postings or [posting()]:db.execute('INSERT INTO api_postings VALUES(?,?,?,?)',(p['posting_number'],'fbo',p['status'],json.dumps(p)))
    db.execute('INSERT INTO api_order_snapshots(start,end,payload,schemes) VALUES(?,?,?,?)',(START,END,json.dumps(postings if postings is not None else [posting()]),'fbo'))
    for item in actual or []:
        value=clean_finance(item,date.fromisoformat(item['date']),{'7':'Storage','8':'Acquiring','9':'Intake'})
        db.execute('INSERT INTO api_finance VALUES(?,?,?,?)',(value['id'],value['day'],value['amount'],json.dumps(value['payload'])))
    db.commit();return db


def fingerprint(db):
    return {table:[tuple(r) for r in db.execute('SELECT * FROM '+table+' ORDER BY 1')] for table in ('operations','costs','settings','api_finance','api_postings','unit_scenarios')}


def test_route_specific_profit_for_quantity_and_no_write_or_cancellation_multiplier():
    db=setup([posting(qty=3)]);before=fingerprint(db);r=report(db,START,END)
    assert r['pending_units']==r['covered_units']==3 and r['total'] is not None
    expected=rates.rate(rates.tier(D('.9')),CITY,'Красноярск',D(2000),'2026-12-10')
    assert r['rows'][0]['Прямая логистика по тарифу, ₽']==float(expected*3)
    assert r['rows'][0]['Откуда']==CITY and r['rows'][0]['Куда']=='Красноярск'
    # One 25 RUB last-mile cap for this posting, not 25 per item.
    # Co-invest 800 exceeds commission 700, but source floors + discounts and
    # premium conserve gross profit. Direct fee = route, acquiring 20, cost 300.
    gross=3*(D(2000)-700-20-expected-300-200)-25
    assert abs(r['total']-(gross-3*D(1200)*D('.04')))<D('.0000001')
    assert r['fact']==0 and r['addition']==r['total']
    assert fingerprint(db)==before


def test_route_changes_forecast_without_using_historical_average():
    local=report(setup([posting(dest=CITY)]),START,END)
    remote=report(setup(),START,END)
    assert remote['total']!=local['total']
    assert remote['rows'][0]['Прямая логистика, ₽']!=local['rows'][0]['Прямая логистика, ₽']


def test_sold_and_cancelled_units_not_forecast_again_but_actuals_remain():
    sold=posting('one',status='delivered');cancelled=posting('cancelled',qty=3,status='cancelled')
    db=setup([sold,cancelled,posting(qty=2)],[fixture()])
    r=report(db,START,END)
    assert r['pending_units']==2 and r['covered_units']==2
    assert len(r['rows'])==1 and r['rows'][0]['Отправление']=='pending'
    assert r['total']==r['fact']+r['addition']
    assert r['fact']>0


def precharge(value='-10',identifier=2):
    return dict(accrual_id=identifier,date='2026-12-11',accrued_category='POSTING',unit_number='pending',total_amount=dict(amount=value,currency='RUB'),
        posting=dict(delivery_schema='FBO',products=[dict(sku=987,delivery=dict(total_accrued=dict(amount=value,currency='RUB')))]))


def test_previously_booked_delivery_not_charged_twice_and_no_fact_change():
    plain=report(setup(),START,END)
    db=setup(actual=[precharge()]);before=fingerprint(db);r=report(db,START,END)
    assert r['fact']==-10 and r['addition']==plain['addition']+10
    assert r['total']==plain['total'] and fingerprint(db)==before


def test_unknown_route_missing_volume_or_cost_blocks_full_total_not_zero():
    for missing in ('route','volume','cost','price'):
        db=setup();saved=unit_store.list_scenarios(db)[0];data=saved['data']
        if missing=='route':
            p=posting(dest='UNKNOWN');db.execute('UPDATE api_order_snapshots SET payload=?',(json.dumps([p]),))
        if missing=='volume':
            row=unit_multi.to_row(data);row['Объём, л']=None;data=unit_multi.from_row(row,data)
            db.execute('UPDATE unit_scenarios SET payload=?',(json.dumps(data),))
        if missing=='cost':db.execute('DELETE FROM costs')
        if missing=='price':
            p=posting();p['forecast_data']['products'][0].pop('price');db.execute('UPDATE api_order_snapshots SET payload=?',(json.dumps([p]),))
            data=unit_multi.from_row({**unit_multi.to_row(data),'Предельная цена, ₽':None},data);db.execute('UPDATE unit_scenarios SET payload=?',(json.dumps(data),))
        db.commit();r=report(db,START,END)
        assert r['total'] is None and r['addition'] is None and r['covered_units']==0,(missing,r)
        assert r['rows'][0]['Что проверить']


def test_confirmed_no_pending_orders_is_actual_profit_but_missing_snapshot_unknown():
    db=setup([posting('one',status='delivered')],[fixture()]);r=report(db,START,END)
    assert r['pending_units']==0 and r['addition']==0 and r['total']==r['fact']
    db.execute('DELETE FROM api_order_snapshots');db.commit();r=report(db,START,END)
    assert r['pending_units'] is None and r['total'] is None


def test_delivery_before_financial_sale_is_still_forecast_and_old_metadata_requests_update():
    r=report(setup([posting(status='delivered')]),START,END)
    assert r['pending_units']==1 and r['total'] is not None
    p=posting();p.pop('forecast_data');r=report(setup([p]),START,END)
    assert r['total'] is None and 'Обновить' in r['rows'][0]['Что проверить']


def test_split_container_is_not_an_order_and_children_keep_root_period():
    root=posting('root',qty=9,status='cancelled_from_split_pending')
    child=posting(qty=2);child.update(parent_posting_number='root',order_created_at='2026-12-15T00:00:00Z')
    r=report(setup([root,child]),START,END)
    assert r['pending_units']==2 and r['covered_units']==2 and len(r['rows'])==1


def test_partially_sold_multi_quantity_only_remaining_units_are_added():
    actual=fixture();actual['unit_number']='pending'
    db=setup([posting(qty=3)],[actual]);r=report(db,START,END)
    assert r['pending_units']==2 and r['covered_units']==2 and r['total'] is not None
    assert r['rows'][0]['К выкупу, шт.']==2


def test_different_products_share_one_posting_cap_and_duplicate_lines_consolidate():
    p=posting(qty=1);p['products'].append({**p['products'][0],'quantity':2})
    r=report(setup([p]),START,END)
    assert r['pending_units']==3 and r['covered_units']==3 and len(r['rows'])==1
    assert r['total']==report(setup([posting(qty=3)]),START,END)['total']


def test_returned_sale_is_never_forecast_as_a_new_unit():
    sale=fixture();ret=fixture('2026-12-03',returned=True);ret['accrual_id']=2
    r=report(setup([posting('one',status='delivered'),posting()],[sale,ret]),START,END)
    assert r['pending_units']==1 and r['covered_units']==1 and len(r['rows'])==1


def test_partial_coverage_does_not_present_known_subset_as_full_forecast():
    r=report(setup([posting(),posting('missing',dest='UNKNOWN')]),START,END)
    assert r['pending_units']==2 and r['covered_units']==1
    assert r['total'] is None and r['addition'] is None and r['partial_addition'] is not None


def test_loss_making_order_is_not_clamped_into_a_maximum_or_zero():
    db=setup();db.execute("UPDATE costs SET amount='3000'");db.commit()
    r=report(db,START,END)
    assert r['total']<0 and r['addition']<0


def test_net_tax_reserve_uses_store_level_clamp_and_keeps_booked_cost_once():
    db=setup(actual=[precharge('-3000')]);set_setting(db,'tax_base','net')
    empty=setup();set_setting(empty,'tax_base','net')
    r=report(db,START,END);plain=report(empty,START,END)
    assert r['fact']==-3000 and r['total']==plain['total']


def test_explicit_acquiring_precharge_is_replaced_but_storage_remains_in_fact():
    for type_id in (7,8):
        item=dict(accrual_id=3,date='2026-12-11',accrued_category='ITEM',unit_number='pending',total_amount=dict(amount='-5',currency='RUB'),
            item_fees=dict(fees=[dict(sku=987,fees=[dict(type_id=type_id,accrued=dict(amount='-5',currency='RUB'))])]))
        # ITEM charges lack an order link by contract; they must stay in actuals,
        # and are never arbitrarily assigned to this new customer order.
        db=setup(actual=[item]);plain=report(setup(),START,END);r=report(db,START,END)
        assert r['total']==plain['total']-5


def test_forecast_panel_shows_actual_separately_and_counts_quantities(tmp_path,monkeypatch):
    from streamlit.testing.v1 import AppTest
    source=setup([posting(qty=3),posting('one',status='delivered')],[fixture()])
    expected=report(source,START,END)
    target=connect(tmp_path/'profit.db');source.backup(target);source.close();target.close()
    monkeypatch.setenv('OZON_PROFIT_DATA_DIR',str(tmp_path))
    app=AppTest.from_file('app.py',default_timeout=30).run()
    app.selectbox(key='overview_period').set_value('Свои даты').run()
    app.date_input(key='period_start').set_value(date.fromisoformat(START))
    app.date_input(key='period_end').set_value(date.fromisoformat(END)).run()
    assert not app.exception
    from ozon_profit.presentation import cash
    assert next(m.value for m in app.metric if m.label=='Прогноз прибыли при 100% выкупе')==cash(expected['total'])
    assert next(m.value for m in app.metric if m.label=='Чистая прибыль · предварительно')==cash(expected['fact'])
    assert next(m.value for m in app.metric if m.label=='Осталось выкупить / учесть, шт.')=='3 шт.'
    frame=next(d.value for d in app.dataframe if 'Отправление' in d.value.columns)
    assert len(frame)==1 and frame.iloc[0]['К выкупу, шт.']=='3'
    assert app.sidebar.radio[0].options==['Обзор','Товары','План продаж','Юнит-экономика','План / факт','Настройки']


def test_fbs_multi_unit_acceptance_and_sorting_are_once_per_posting():
    fbo=report(setup([posting(qty=3)]),START,END)
    for point,extra in [('pvz',17),('sc_trust',10)]:
        p=posting(qty=3);p['schema']='fbs';db=setup([p])
        set_setting(db,'api_schemes','["fbs"]');db.execute("UPDATE api_order_snapshots SET schemes='fbs'")
        saved=unit_store.list_scenarios(db)[0];data=saved['data'];data=unit_multi.from_row({**unit_multi.to_row(data),'Схема':'FBS'},data)
        data['_plan_settings']['fbs_point']=point
        db.execute('UPDATE unit_scenarios SET payload=?',(json.dumps(data),));db.commit()
        r=report(db,START,END)
        assert r['pending_units']==3 and r['covered_units']==3
        assert abs(r['total']-(fbo['total']-extra))<D('.000001'),(point,r)


def test_known_components_of_precharged_delivery_are_replaced_selectively():
    for type_id,replaced in [(7,False),(8,True)]:
        value=precharge('-5');value['posting']['products'][0]['delivery']['services']=[dict(type_id=type_id,accrued=dict(amount='-5',currency='RUB'))]
        plain=report(setup(),START,END);db=setup(actual=[value]);r=report(db,START,END)
        assert r['total']==plain['total']-(0 if replaced else 5)
