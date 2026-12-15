"""Forecast cost reserve, group propagation and averaging without ledger changes."""
from copy import deepcopy
from datetime import date
from decimal import Decimal as D
import json
import pytest
from ozon_profit import unit_groups,unit_multi,unit_store,unit_plan,forecast_inputs,forecast_expenses
from ozon_profit.core import set_setting
from ozon_profit.seller_api import clean_finance
from ozon_profit.open_order_forecast import report,_history
from test_open_order_forecast import setup,posting,START,END,fingerprint


def operation(db,identifier,kind,amount,quantity=0,article='demo',number='pending',day='2026-12-10',label=None):
    def m(v):return dict(amount=str(v),currency='RUB')
    raw=dict(accrual_id=1000+db.execute('SELECT count(*) FROM api_finance').fetchone()[0],date=day,accrued_category='POSTING' if number else 'NON_ITEM',unit_number=number,total_amount=m(amount))
    if kind=='sale':
        c=dict(sale_amount=m(amount),sale_price=m(D(str(amount))/quantity),seller_price=m(D(str(amount))/quantity),commission=m(0),bonus=m(0),coinvestment=m(0))
        raw['posting']=dict(delivery_schema='FBO',products=[dict(sku=987,quantity=quantity,commission=c)])
    elif kind=='commission_refund':raw['posting']=dict(delivery_schema='FBO',products=[dict(sku=987,commission=dict(commission=m(amount)))])
    else:
        fee=dict(type_id=1,accrued=m(amount))
        if number:raw['posting']=dict(delivery_schema='FBO',products=[dict(sku=987,delivery=dict(services=[fee]))])
        else:raw['non_item_fee']=fee
    label=label or ('Реклама' if kind=='advertising' else 'Прочие услуги')
    row=clean_finance(raw,date.fromisoformat(day),{'1':label})
    db.execute('INSERT INTO api_finance VALUES(?,?,?,?)',(row['id'],row['day'],row['amount'],json.dumps(row['payload'])));db.commit()


def cuff_plan(db,article='кафф_образец',cost=25):
    source=unit_store.list_scenarios(db)[0]['data']
    row={**unit_multi.to_row(source),'Артикул':article,'Объём, л':.1,'Вес, кг':.1,'Себестоимость, ₽':cost}
    unit_store.save(db,unit_plan.freeze(unit_multi.from_row(row,source),source['_plan_settings']),since='2026-01-01')


def test_cuff_defaults_are_from_supplied_template_and_only_apply_to_prefix():
    db=setup()
    data,filled=unit_groups.fill(db,'кафф_новый')
    assert unit_multi.to_row(data)['Объём, л']==.1
    assert unit_multi.to_row(data)['Вес, кг']==.1
    assert unit_groups.fill(db,'подвеска_кафф')[1]==[]
    explicit=unit_multi.from_row({'Артикул':'КАФФ-новый','Объём, л':.3,'Предельная цена, ₽':1234})
    result,_=unit_groups.fill(db,'КАФФ-новый',explicit)
    assert unit_multi.to_row(result)['Объём, л']==.3 and result['N']==1234


def test_group_sync_creates_visible_unit_plans_is_idempotent_and_preserves_cost_history():
    db=setup();cuff_plan(db)
    db.execute("INSERT INTO products VALUES('кафф_новый','новый')")
    db.execute("INSERT INTO costs VALUES('кафф_новый','2026-01-01','30',0,'existing')");db.commit()
    before=[tuple(r) for r in db.execute('SELECT * FROM costs ORDER BY sku,since')]
    assert unit_groups.sync(db,END)==1
    assert unit_groups.sync(db,END)==0
    plan=next(r['data'] for r in unit_store.list_scenarios(db) if r['sku']=='кафф_новый')
    assert plan['P']==30 and plan['E']==.1 and plan['F']==.1
    assert plan['_plan_values']['profit'] is not None
    assert [tuple(r) for r in db.execute('SELECT * FROM costs ORDER BY sku,since')]==before


def test_group_mean_cost_does_not_drift_from_inherited_rows():
    db=setup();cuff_plan(db,cost=20);cuff_plan(db,'кафф_другой',cost=30)
    db.execute("INSERT INTO products VALUES('кафф_новый','новый')");db.commit()
    assert unit_groups.common(db)[0]['Себестоимость, ₽']==25
    unit_groups.sync(db,END)
    assert unit_groups.common(db)[0]['Себестоимость, ₽']==25
    assert unit_groups.sync(db,END)==0


def test_new_cuff_uses_common_cost_only_in_memory_and_calculates_without_own_plan():
    db=setup([posting(article='кафф_новый',sku=988)]);cuff_plan(db)
    before=fingerprint(db);result=report(db,START,END)
    assert result['covered_units']==1 and result['total'] is not None
    assert result['rows'][0]['Себестоимость, ₽']==25
    assert 'только для прогноза' in result['rows'][0]['Что проверить']
    assert fingerprint(db)==before
    assert not db.execute("SELECT 1 FROM costs WHERE sku='кафф_новый'").fetchone()


def test_future_cost_entry_is_not_replaced_by_a_group_average_for_an_earlier_date():
    db=setup([posting(article='кафф_новый',sku=988)]);cuff_plan(db)
    db.execute("INSERT INTO products VALUES('кафф_новый','новый')")
    db.execute("INSERT INTO costs VALUES('кафф_новый','2027-01-01','99',0,'future')");db.commit()
    assert report(db,START,END)['total'] is None


@pytest.mark.parametrize('flag',[True,'true'])
def test_buyout_is_an_explicit_optional_ordinary_tariff_assumption(flag):
    plain=report(setup(),START,END)
    p=posting(qty=2);p['products'][0]['is_marketplace_buyout']=flag
    db=setup([p]);before=fingerprint(db);result=report(db,START,END)
    assert result['total'] is not None and result['approximate_buyout_units']==2
    assert 'не среднее фактических' in result['rows'][0]['Что проверить']
    assert fingerprint(db)==before
    forecast_inputs.save(db,dict(fbs_point='pvz',acquiring_pct=1,lastmile_pct=.7,approximate_buyout=False),[])
    assert report(db,START,END)['total'] is None


def test_ads_are_exactly_ten_percent_of_seller_price_and_all_costs_reconcile():
    db=setup([posting(qty=3)]);before=fingerprint(db);r=report(db,START,END);line=r['rows'][0]
    assert line['Реклама — резерв 10%, ₽']==600  # 2000 * 3 * 10%, not buyer price 1200
    assert line['Комиссия после соинвеста, ₽']>0
    assert line['Прибыль при выкупе, ₽ (оценка)']==pytest.approx(line['Ожидается до налога, ₽']-line['Налоговый резерв, ₽'])
    assert fingerprint(db)==before


@pytest.mark.parametrize('already',[80,250])
def test_posted_ads_are_not_charged_twice_or_refunded_by_a_smaller_forecast(already):
    plain=report(setup(),START,END)
    db=setup();operation(db,'paid-ads','advertising',-already)
    before=fingerprint(db);r=report(db,START,END)
    assert r['total']==plain['total']-max(0,already-200)
    assert r['rows'][0]['Реклама — резерв 10%, ₽']==max(already,200)
    assert fingerprint(db)==before


def test_shared_ads_credit_is_labelled_and_does_not_charge_paid_budget_twice():
    plain=report(setup(),START,END)
    db=setup();operation(db,'shared-ads','advertising',-80,article='',number='')
    r=report(db,START,END)
    assert r['fact']==-80 and r['total']==plain['total']
    assert r['rows'][0]['Уже учтено общих расходов (оценка), ₽']==80
    assert 'оценочно по количеству' in r['rows'][0]['Что проверить']


def test_partial_coverage_does_not_allocate_unknown_units_ads_to_known_units():
    db=setup([posting(),posting('unknown',dest='UNKNOWN')])
    operation(db,'shared-ads','advertising',-80,article='',number='')
    r=report(db,START,END)
    assert r['total'] is None and r['covered_units']==1
    assert r['rows'][0]['Уже учтено общих расходов (оценка), ₽']==40


def test_direct_and_shared_paid_ads_cannot_become_an_assumed_refund():
    plain=report(setup(),START,END)
    db=setup();operation(db,'direct','advertising',-250);operation(db,'shared','advertising',-80,article='',number='')
    r=report(db,START,END)
    assert r['rows'][0]['Реклама — резерв 10%, ₽']==330
    assert r['total']==plain['total']-130


def test_shared_advertising_above_ten_percent_is_kept_in_full():
    plain=report(setup(),START,END)
    db=setup();operation(db,'shared','advertising',-300,article='',number='')
    r=report(db,START,END)
    assert r['rows'][0]['Реклама — резерв 10%, ₽']==300
    assert r['total']==plain['total']-100


def test_auxiliary_expenses_use_completed_sku_mean_and_preserve_pending_precharges():
    db=setup();operation(db,'sold','sale',2400,quantity=2,number='sold')
    operation(db,'storage','service',-40,number='sold')
    # Unclassified services belong in other, not in commission or logistics.
    operation(db,'precharged','service',-5)
    before=fingerprint(db);r=report(db,START,END)
    assert r['total'] is not None
    assert r['rows'][0]['Прочие расходы (оценка), ₽']==20
    assert 'среднее артикула' in r['rows'][0]['Что проверить']
    assert fingerprint(db)==before
    db2=setup();operation(db2,'sold','sale',2400,quantity=2,number='sold');operation(db2,'storage','service',-40,number='sold')
    assert r['total']==report(db2,START,END)['total']


def test_an_already_paid_different_expense_does_not_replace_another_category_budget():
    db=setup();operation(db,'sold','sale',2400,quantity=2,number='sold');operation(db,'other','service',-40,number='sold')
    plain=report(db,START,END)
    operation(db,'paid-storage','service',-40,label='Хранение')
    r=report(db,START,END)
    assert r['rows'][0]['Прочие расходы (оценка), ₽']==60  # 20 other + 40 paid storage
    assert 'Хранение: 40.00' in r['rows'][0]['Состав прочих расходов']
    assert r['total']==plain['total']-40


def test_no_history_or_declared_reserve_is_unknown_and_explicit_zero_is_allowed():
    db=setup();db.execute('DELETE FROM unit_scenarios');db.commit()
    forecast_inputs.save(db,dict(fbs_point='pvz',acquiring_pct=1,lastmile_pct=.7),[{'Артикул':'demo','Объём, л':.9,'Вес, кг':.2}])
    assert 'Нет завершённых продаж' in report(db,START,END)['rows'][0]['Что проверить']
    forecast_inputs.save(db,dict(fbs_point='pvz',acquiring_pct=1,lastmile_pct=.7,extra_unit=0),[])
    assert report(db,START,END)['total'] is not None


def test_commission_refund_does_not_reduce_the_average_of_other_services():
    db=setup();operation(db,'sold','sale',2400,quantity=2,number='sold');operation(db,'service','service',-40,number='sold')
    operation(db,'refund','commission_refund',20,number='sold')
    stats=forecast_expenses.sample(db,_history(db,START,END),END)
    values,_=forecast_expenses.quote(stats,'demo','FBO',{})
    assert values['services']==20


def test_december_mean_does_not_use_old_rule_charges_or_assume_future_refunds():
    db=setup();operation(db,'old-sale','sale',1000,quantity=1,number='old',day='2026-11-30')
    operation(db,'old-fee','service',-1000,number='old',day='2026-11-30')
    operation(db,'new-sale','sale',1000,quantity=1,number='new');operation(db,'refund','service_refund',20,number='new')
    stats=forecast_expenses.sample(db,_history(db,START,END),END)
    result,note=forecast_expenses.quote(stats,'demo','FBO',{})
    assert result=={} and stats['units']==1 and stats['start']=='2026-12-01'


@pytest.mark.parametrize('label,category',[('Хранение','storage'),('Штраф','fines'),('Кросс-докинг','crossdock'),('Упаковка','packing'),('Приёмка','intake'),('Прочие услуги','services')])
def test_each_auxiliary_category_has_an_observed_mean_and_a_store_fallback(label,category):
    db=setup();operation(db,'sold','sale',2400,quantity=2,number='sold');operation(db,'fee','service',-40,number='sold',label=label)
    stats=forecast_expenses.sample(db,_history(db,START,END),END)
    own,_=forecast_expenses.quote(stats,'demo','FBO',{})
    new,_=forecast_expenses.quote(stats,'new','FBO',{})
    assert own[category]==20 and new[category]==20
    if category=='intake':assert category not in forecast_expenses.quote(stats,'new','FBS',{})[0]


def test_ui_discloses_buyout_and_costs_and_allows_disabling_the_assumption(tmp_path,monkeypatch):
    from streamlit.testing.v1 import AppTest
    from ozon_profit.core import connect
    p=posting(article='кафф_новый',sku=988);p['products'][0]['is_marketplace_buyout']=True
    db=setup([p]);cuff_plan(db);set_setting(db,'unit_cost_sync_v1','1')
    target=connect(tmp_path/'profit.db');db.backup(target);db.close();target.close()
    monkeypatch.setenv('OZON_PROFIT_DATA_DIR',str(tmp_path))
    app=AppTest.from_file('app.py',default_timeout=30).run()
    app.selectbox(key='overview_period').set_value('Свои даты').run()
    app.date_input(key='period_start').set_value(date.fromisoformat(START));app.date_input(key='period_end').set_value(date.fromisoformat(END)).run()
    assert not app.exception
    assert any('В расчёт включён выкуп Ozon, 1 шт.' in w.value for w in app.warning)
    frame=next(d.value for d in app.dataframe if 'Отправление' in d.value.columns)
    assert frame.iloc[0]['Реклама — резерв 10%, ₽']=='200,00 ₽'
    assert frame.iloc[0]['Комиссия после соинвеста, ₽']!='Нет данных'
    app.checkbox(key='forecast_approximate_buyout').set_value(False)
    next(b for b in app.button if b.label=='Сохранить параметры прогноза').click().run()
    assert not app.exception
    assert next(m.value for m in app.metric if m.label=='Прогноз прибыли при 100% выкупе')=='Недостаточно данных'
    stored=connect(tmp_path/'profit.db');assert not stored.execute("SELECT 1 FROM costs WHERE sku='кафф_новый'").fetchone();stored.close()
