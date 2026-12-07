"""Independent oracles from the supplied workbook, plus missing-reference behavior."""
from decimal import Decimal as D
from io import BytesIO
import sqlite3
import pytest
from openpyxl import load_workbook
from ozon_profit.unit_economics import calculate,reference,distribute,_route,UnitError
from ozon_profit.unit_ui import examples,compare_examples,export
from ozon_profit import unit_store


@pytest.mark.parametrize('index',[0,1,2])
def test_original_workbook_cached_outputs(index):
    data=examples()[index];actual=calculate(data)['values']
    # Cached outputs are independent Excel results, never calculator inputs.
    checked=0
    for key,expected in data['expected'].items():
        if expected is not None and key in actual:
            tolerance=D('.00001') if abs(expected)<1 else D('.005')
            assert abs(actual[key]-D(str(expected)))<tolerance,(key,actual[key],expected)
            checked+=1
    assert checked>=60


@pytest.mark.parametrize('mode,divisor',[('На заказ',1000),('На продажу',650)])
def test_unit_modes_normalize_money_but_keep_physical_counts(mode,divisor):
    data=examples()[1];total=calculate(data)['values'];v=calculate(data,mode)['values']
    for key in ['Z','Y','AL','BO','BB','BC','BR','BY','CD','CE','CI','CP','CU','CY','DC','DG','DM','DP','DS','DZ','EA','EB','EE']:
        assert abs(v[key]*divisor-total[key])<D('1e-18'),key
    assert v['AO']==total['AO'] and v['AP']==total['AP']
    assert v['EG']==pytest.approx(total['EG'])


def test_complete_tables_reach_far_beyond_original_truncated_ranges():
    r=reference()
    assert len(r['commissions'])==9308 and len(r['routes'])==36464
    data=examples()[0];data.update(C='POS-терминал OZON',D='POS-терминал')
    assert calculate(data)['values']['J']==D('.1')
    # The last route is thousands of rows beyond the Google formula's row 1000.
    assert _route('Узбекистан','Туркменистан',D(1000),D(500),r)==D(12733)
    assert _route('Узбекистан','Туркменистан',D(1000),D(200),r)==D(12733)
    assert set(compare_examples()['Проверка'])=={'Совпадает'}


def test_cluster_allocation_conserves_integer_counts():
    weights={'a':D('.22'),'b':D('.11'),'c':D('.34')}
    for n in range(1,100):
        rows=distribute(D(n),weights,['a','b','c'])
        assert sum(rows.values())==n
        assert all(v>=0 and v==v.to_integral_value() for v in rows.values())
    assert distribute(D(0),{},['a'])=={'a':0}
    with pytest.raises(UnitError):distribute(D(1),{},['a'])


@pytest.mark.parametrize('changes,reason',[
    ({'B':None},'артикул'),({'M':None,'N':None},'Предельная цена'),
    ({'I':1},'меньше 100'),({'I':1.01},'от 0 до 100'),
    ({'Q':1.5},'целым'),({'Q':0},'положительным'),({'E':0},'Объём'),
    ({'DW':None},'Налоговая ставка'),({'fbo_clusters':[]},'кластеры'),
    ({'C':'unknown','D':'unknown'},'Не найдена комиссия'),
    ({'E':50001},'Нет тарифа логистики'),({'weights':{'Ростов':None}},'доли кластеров'),
    ({'weights':{'Ростов':float('nan')}},'конечное число'),
    ({'weights':{}},'положительные доли'),
    ({'AB':'unknown'},'Нет тарифа кросс-докинга'),
])
def test_missing_or_invalid_values_never_become_free_expenses(changes,reason):
    data=examples()[0];data.update(changes)
    with pytest.raises(UnitError,match=reason):calculate(data)


def test_missing_route_even_with_valid_prices_is_not_zero():
    with pytest.raises(UnitError,match='Нет тарифа логистики'):
        _route('not a cluster','Ростов',D(4),D(5750),reference())


def test_price_priority_and_commission_bands_and_manual_rate():
    data=examples()[0];data.update(N=99999)
    assert calculate(data)['values']['O']==5750  # Buyer price wins, as in the sheet.
    data.update(M=None,N=100,I=0)
    row=reference()['commission_index'][data['C'],data['D']]
    for price,band in [(100,0),(D('100.01'),1),(300,1),(D('300.01'),2)]:
        data['N']=price;assert calculate(data)['values']['J']==D(str(row[3+band]))
    data.update(C='new category',D='new type',J=.18,L=None)
    v=calculate(data)['values']
    assert v['J']==D('.18')
    assert v['K'] is None and v['L'] is None  # Unknown informational/unused rates stay absent.
    assert v['CT']==0  # No FBS orders: its commission amount is known to be zero.


def test_unused_scheme_buyout_may_be_empty_and_zero_sales_have_no_margin():
    data=examples()[0];data['U']=None;data['H']=None
    assert calculate(data)['values']['EE']>0
    data['T']=0
    v=calculate(data)['values'];assert v['Z']==0 and v['EF'] is None and v['EG'] is None
    with pytest.raises(UnitError,match='Нет выкупов'):calculate(data,'На продажу')


def test_shipping_adjustment_and_manual_commission_and_penalty_caps():
    data=examples()[2];data.update(AW=True,AV='0-6 часов')
    assert calculate(data)['values']['L']==D('.515')
    data['AV']='17,5 часов и более'
    assert calculate(data)['values']['L']==D('.55')
    data.update(L=.2,AV=None)
    assert calculate(data)['values']['L']==D('.2')
    data.update(L=None)
    with pytest.raises(UnitError,match='время отгрузки'):calculate(data)
    data.update(AV='0-6 часов',AW=False,M=None,N=100000,AZ=.1,BA=.1,AX='Больше 20%')
    v=calculate(data)['values'];assert v['BB']==-200000 and v['BC']==-400000
    per=calculate(data,'На заказ')['values']
    assert per['BM']==v['BM'] and per['BO']*1000==v['BO']


def test_income_expense_minimum_tax_and_vat_deduction():
    data=examples()[0];data.update(DU='Доход - расход',DV='Доход - расход',P=100000,DW=.15,DY=1)
    v=calculate(data)['values'];assert v['EA']==0
    assert v['DZ']==-(v['Z']-v['Y'])*D('.01')
    assert v['EE']<0


def test_scenario_roundtrip_edit_copy_delete_isolated_from_actual_ledger(tmp_path):
    from ozon_profit.core import connect,import_operations
    path=tmp_path/'unit.db';db=connect(path)
    import_operations(db,b'unit-store-fixture','synthetic.xlsx',[dict(id='a',day='2026-12-01',kind='service',amount='-123.45')])
    before=[tuple(r) for r in db.execute('SELECT * FROM operations')]
    tables={r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    data=examples()[0];data.pop('expected');identifier=unit_store.save(db,data)
    data['B']='new article';unit_store.save(db,data,identifier)
    copy_id=unit_store.save(db,data);assert copy_id!=identifier
    db.close();db=sqlite3.connect(path)
    rows=unit_store.list_scenarios(db);assert len(rows)==2
    assert rows[0]['sku']=='new article' and calculate(rows[0]['data'])['values']['EE']>0
    assert [tuple(r) for r in db.execute('SELECT * FROM operations')]==before
    assert db.execute('SELECT amount FROM costs WHERE sku=?',('new article',)).fetchone()[0]=='860.0'
    assert {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}==tables|{'unit_scenarios','sqlite_sequence'}
    unit_store.remove(db,identifier)
    with pytest.raises(ValueError,match='удалён'):unit_store.save(db,data,identifier)
    assert len(unit_store.list_scenarios(db))==1
    with pytest.raises(ValueError):unit_store.save(db,{'B':' '})
    db.close()


def test_excel_export_is_a_snapshot_and_does_not_execute_sku_formulas():
    data=examples()[0];data['B']='=HYPERLINK("https://example.com")'
    result=calculate(data)
    book=load_workbook(BytesIO(export(data,result)),data_only=False)
    assert book['Расчёт']['B3'].data_type=='s'
    assert book['Расчёт']['B3'].value==data['B']
    assert book['Маршруты'].max_row>10
