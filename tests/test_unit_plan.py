"""Independent website oracles and invariants of the new planning P&L."""
from copy import deepcopy
from decimal import Decimal as D
from pathlib import Path
import json
from io import BytesIO
from openpyxl import load_workbook
import pytest
from ozon_profit import unit_plan as plan,unit_multi as fields,unit_plan_export as exported,unit_simple_io as files,unit_store as store,unit_pnl
from ozon_profit.unit_actual import report
from ozon_profit.core import connect
from test_december_finance import fixture,stage

CASES=json.loads(Path(__file__).with_name('fixtures').joinpath('unit_plan_oracles.json').read_text(encoding='utf-8'))


def sample():return fields.from_row(CASES[0]['row']),deepcopy(CASES[0]['settings'])


@pytest.mark.parametrize('case',CASES,ids=[c['name'] for c in CASES])
def test_independent_site_oracle(case):
    data=fields.from_row(case['row']);r=plan.evaluate(data,case['settings']);v=r['values'];expected=case['expected']
    assert r['reasons']==[]
    pairs={'buyerPrice':r['meta']['buyer'],'commission':-v['commission'],'acquiring':-v['acquiring'],
        'logNoIntake':-v['logistics_total']+v['intake'],'intakeFee':-v['intake'],'adsPerBuyout':-v['advertising'],
        'tax':-v['tax']-v['vat'],'crossdock':-v['crossdock'],'totalExpenses':-v['expense_total'],
        'netProfit':v['profit'],'margin':r['metrics']['margin'],'roi':r['metrics']['roi'],'profitMonth':r['metrics']['profit_month']}
    for key,value in pairs.items():assert abs(value-D(str(expected[key])))<D('.00001'),(case['name'],key,value,expected[key])
    assert abs(r['settled']['profit']-v['profit'])<D('.0000001')
    assert v['expense_total']==sum((v[k] for k in plan.EXPENSE_KEYS),D(0))
    assert v['logistics_total']==sum((v[k] for k in plan.LOG_KEYS),D(0))
    assert v['profit']==v['revenue']+v['expense_total']+v['vat']+v['tax']


def test_does_not_read_shop_history_and_missing_inputs_never_become_zero(monkeypatch):
    import ozon_profit.unit_actual as actual
    monkeypatch.setattr(actual,'report',lambda *a,**k:pytest.fail('Planning accessed actual history'))
    data,cfg=sample();r=plan.evaluate(data,cfg);assert r['values']['profit'] is not None
    missing=fields.from_row({**fields.to_row(data),'Комиссия, %':None},data)
    empty=plan.evaluate(missing,cfg);assert empty['values']['commission'] is None and empty['values']['profit'] is None
    cfg['no_other_expenses']=False
    data['_plan_extras']={'storage_month':None}
    assert plan.evaluate(data,cfg)['values']['storage'] is None


def test_commission_volume_expenses_storage_and_tax_fields_drive_calculation():
    data,cfg=sample();base=plan.evaluate(data,cfg);row=fields.to_row(data)
    changed=plan.evaluate(fields.from_row({**row,'Комиссия, %':30},data),cfg)
    assert changed['values']['commission']!=base['values']['commission']
    volume=plan.evaluate(fields.from_row({**row,'Объём, л':8},data),cfg)
    assert volume['values']['forward']!=base['values']['forward']
    expense=plan.evaluate(fields.from_row({**row,'Прочие+косвен./мес, ₽':10000},data),cfg)
    assert expense['values']['other']==-20
    data['_plan_extras']={'storage_month':1000};storage=plan.evaluate(data,cfg)
    assert storage['values']['storage']==-10
    vat=plan.evaluate(fields.from_row({**row,'НДС, %':'7%'},data),cfg)
    assert vat['values']['vat']!=base['values']['vat']


def test_frozen_plan_survives_actual_period_changes_and_settings_changes(tmp_path):
    data,cfg=sample();saved=plan.freeze(data,cfg);before=deepcopy(plan.snapshot(saved))
    db=connect(tmp_path/'profit.db');store.save(db,saved,since='2026-12-10');db.close()
    cfg['acquiring_pct']=9
    db=connect(tmp_path/'profit.db');loaded=store.list_scenarios(db)[0]['data'];db.close()
    actualdb=stage([fixture()])
    unit_pnl.comparison(loaded,report(actualdb,'2026-12-01','2026-12-04','demo'))
    assert plan.snapshot(loaded)==before
    assert loaded['_plan_settings']['acquiring_pct']==1
    assert plan.evaluate(loaded,cfg)['values']['acquiring']!=before['values']['acquiring']


def test_excel_roundtrip_preserves_all_conditions_routes_storage_and_source_lists():
    data,cfg=sample();cfg['coinvest_mode']='new';data['_plan_extras']={'storage_month':12.5}
    saved=plan.freeze(data,cfg);blob=exported.export([{'data':saved}]);book=load_workbook(BytesIO(blob))
    assert book['P&L'].max_row==len(plan.LABELS)+1
    assert len(book['Шаблон'].data_validations.dataValidation)==5
    parsed=files.scan(blob)['items'][0][1]
    assert parsed['_plan_settings']==cfg
    assert parsed['_plan_extras']==data['_plan_extras']
    assert plan.freeze(parsed,parsed['_plan_settings'])['_plan_values']==saved['_plan_values']


def test_actual_categories_unknown_fees_other_and_logistics_no_double_count():
    db=stage([fixture()]);before=[tuple(r) for r in db.execute('SELECT * FROM operations')]
    actual=report(db,'2026-12-01','2026-12-04','demo');v=unit_pnl.actual_values(actual)
    assert v['logistics_total']==D('-78.14')
    assert v['forward'] is None
    assert v['other']==D('231.45')+D('7.81')
    assert v['expense_total']+v['revenue']+v['tax']==actual['values']['profit']
    assert [tuple(r) for r in db.execute('SELECT * FROM operations')]==before
    assert set(v)==set(plan.LABELS)


def test_same_rows_for_plan_actual_returns_and_unknown_article_expenses():
    data,cfg=sample();data['B']='demo';data=plan.freeze(data,cfg)
    db=stage([fixture(returned=True)]);actual=report(db,'2026-12-01','2026-12-04','demo')
    rows,_=unit_pnl.comparison(data,actual)
    assert [r['key'] for r in rows]==list(plan.LABELS)
    assert all(r['Факт'] is None for r in rows)
    rows,_=unit_pnl.comparison(data,actual,True)
    assert all(r['План'] is None for r in rows)
    assert next(r['Факт'] for r in rows if r['key']=='revenue')==D('-780.95')


def test_old_history_snapshots_are_never_used_as_tariff_plans():
    old={'B':'sku','N':1000,'I':.3,'P':100,'_unit_model':'history-unit-v1','_unit_basis':{'covered':True,'buyer':'100','values':{'commission':'-10'}}}
    result=plan.snapshot(old)
    assert all(v is None for v in result['settled'].values())
    assert result['reasons']


def test_invalid_settings_and_external_costs_are_rejected_without_writing():
    data,cfg=sample()
    with pytest.raises(ValueError,match='дату'):plan.freeze(data,{'as_of':None})
    with pytest.raises(ValueError):plan.freeze(data,{**cfg,'no_other_expenses':'Нет'})
    data['_plan_extras']={'storage_month':-1}
    with pytest.raises(ValueError,match='Хранение'):plan.freeze(data,cfg)
    data.pop('_plan_extras')
    wrong=plan.evaluate(data,{**cfg,'tax_system':'none'})
    assert wrong['values']['vat'] is None and wrong['values']['profit'] is None


def test_unallocated_shop_expenses_never_become_article_other():
    db=stage([fixture()])
    raw={'operation_type':'NON_ITEM','non_item_fee':{'type_name':'unknown-shop-charge','accrued':{'amount':'-10','currency':'RUB'}}}
    db.execute('INSERT INTO api_finance VALUES(?,?,?,?)',('accrual:unknown','2026-12-03','-10',json.dumps(raw)));db.commit()
    actual=report(db,'2026-12-01','2026-12-04','demo');v=unit_pnl.actual_values(actual)
    assert len(actual['shared'])==1
    assert v['other']==D('239.26')  # the unknown shop charge is excluded
    assert v['profit'] is None and v['expense_total'] is None


def test_manual_crossdock_excludes_partner_fee_from_coinvest_discount():
    data,cfg=sample();cfg.update(coinvest_mode='new',logistics_mode='manual',forward_tariff=40,reverse_tariff=30,crossdock_unit=18.75,supply_mode='box',supply_channel='pvz')
    result=plan.evaluate(data,cfg)
    assert result['reasons']==[]
    partner=D(55)/D(70)
    assert result['meta']['supply'][1]==partner
    assert -result['settled']['crossdock']>=partner
    assert abs(result['settled']['profit']-result['values']['profit'])<D('.00001')


def test_rounded_cluster_shares_are_normalized_without_inventing_missing_demand():
    data,cfg=sample();city='Москва, МО и Дальние регионы'
    expected=plan.evaluate(data,cfg)['values']
    rounded=plan.evaluate(data,{**cfg,'shares':{city:99.99}})
    assert rounded['values']==expected
    incomplete=plan.evaluate(data,{**cfg,'shares':{city:80}})
    assert incomplete['values']['forward'] is None and incomplete['values']['profit'] is None
    assert any('100%' in text for text in incomplete['reasons'])
