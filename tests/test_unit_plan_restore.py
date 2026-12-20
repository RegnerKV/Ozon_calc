from ui_harness import archived_unit_app
"""Missing logistics recovery preserves live inputs and historical costs."""
from copy import deepcopy
from io import BytesIO
from openpyxl import load_workbook
import pytest
from streamlit.testing.v1 import AppTest
from ozon_profit import unit_plan as plan,unit_multi as fields,unit_plan_feedback as feedback
from ozon_profit import unit_plan_import as repair,unit_plan_export as exported,unit_simple_io as files,unit_store as store,unit_plan_tariffs as tariff
from ozon_profit.core import connect
from test_unit_plan import sample


def recovery():
    data,cfg=sample()
    cfg.update(supply_mode='pallet',logistics_mode='manual',forward_tariff=40,reverse_tariff=30,crossdock_unit=18.75,
        manual_volume_tier=0,manual_volume=1,manual_price_band=1,manual_scheme='FBO',
        manual_supply_mode='box',manual_supply_channel='sc',rate_source='Source workbook · Scheme 1')
    cfg['manual_volume_tier']=tariff.tier(fields.to_row(data)['Объём, л'])
    cfg['manual_volume']=fields.to_row(data)['Объём, л'];cfg['manual_scheme']=fields.to_row(data)['Схема']
    cfg['manual_supply_mode']=cfg['supply_mode'];cfg['manual_supply_channel']=cfg['supply_channel']
    cfg['manual_pallet_liters']=fields.to_row(data)['На палете, л']
    data['_plan_extras']={'storage_month':0}
    return plan.freeze(data,cfg)


def test_conditions_only_restore_preserves_core_tax_names_and_cost_history(tmp_path):
    incoming=recovery();data,cfg=sample();cfg.update(tax_rate=6,acquiring_pct=2)
    row=fields.to_row(data);row.update({'Предельная цена, ₽':2500,'Соинвест, %':25,'Себестоимость, ₽':229,'Продажи/мес':None})
    current=fields.from_row(row,data);current['name']='Current name';current['_plan_settings']=cfg
    current['_plan_extras']={'storage_month':None}
    db=connect(tmp_path/'profit.db');identifier=store.save(db,current,since='2026-01-01')
    db.execute('INSERT INTO costs VALUES(?,?,?,?,?)',(data['B'],'2027-01-01','300',0,'future cost'));db.commit()
    before=[tuple(r) for r in db.execute('SELECT * FROM costs ORDER BY since')]
    result=repair.restore(current,incoming)
    assert all(result[k]==current[k] for k in ('B','N','I','P','name'))
    assert result['_plan_settings']['acquiring_pct']==2 and result['_plan_settings']['tax_rate']==6
    assert result['_plan_settings']['forward_tariff']==40
    assert fields.to_row(result)['Продажи/мес']==fields.to_row(incoming)['Продажи/мес']
    assert result['_plan_extras']['storage_month']==0
    store.save_many(db,[(identifier,plan.freeze(result,result['_plan_settings']))],'2026-12-10',sync_costs=False)
    assert [tuple(r) for r in db.execute('SELECT * FROM costs ORDER BY since')]==before
    saved=store.list_scenarios(db)[0]['data'];assert saved['N']==2500 and saved['P']==229


def test_recovery_does_not_invent_missing_prices_or_erase_existing_rates():
    current=recovery();current=fields.from_row({**fields.to_row(current),'Предельная цена, ₽':None},current)
    incoming=recovery();incoming['_plan_settings']['forward_tariff']=None
    incoming['_plan_extras']['storage_month']=None
    result=repair.restore(current,incoming)
    assert result['N'] is None
    assert result['_plan_settings']['forward_tariff']==40
    assert result['_plan_extras']['storage_month']==0
    assert plan.evaluate(result)['values']['profit'] is None


def test_recovered_rates_cannot_silently_follow_price_or_volume_into_another_band():
    data=recovery();cfg=data['_plan_settings'];row=fields.to_row(data)
    assert plan.evaluate(data)['values']['profit'] is not None
    for changes,label in [({'Предельная цена, ₽':300},'порог 300'),({'Объём, л':100},'диапазон объёма'),({'На палете, л':1000},'заполнение паллеты'),({'Объём, л':row['Объём, л']+.001},'объём:')]:
        changed=fields.from_row({**row,**changes},data);result=plan.evaluate(changed)
        assert result['values']['profit'] is None
        assert any(label in r for r in result['reasons'])
    ordinary={k:v for k,v in cfg.items() if not k.startswith('manual_')}
    assert plan.evaluate(fields.from_row({**row,'Предельная цена, ₽':300},data),ordinary)['values']['forward'] is not None


def test_repair_file_marker_and_source_metadata_roundtrip_without_changing_normal_template():
    data=recovery();book=load_workbook(BytesIO(exported.export([{'data':data}])))
    book.create_sheet(repair.MARKER)['A1']=repair.RESTORE_TAG
    out=BytesIO();book.save(out);parsed=files.scan(out.getvalue())
    assert parsed['restore_only'] and parsed['items'][0][1]['_plan_settings']==data['_plan_settings']
    assert not files.scan(files.template([{'data':data}]))['restore_only']
    assert len(book['Шаблон'].data_validations.dataValidation)==5


def test_shared_changes_patch_saved_rates_and_missing_logistics_has_actionable_reason():
    first=recovery();second=deepcopy(first);second['_plan_settings']['forward_tariff']=80
    cfg=deepcopy(first['_plan_settings']);changed={**cfg,'tax_rate':6}
    delta=feedback.changed_conditions(cfg,changed)
    assert feedback.conditions_for(second,changed,delta,'changes')['forward_tariff']==80
    assert feedback.conditions_for(second,changed,delta,'changes')['tax_rate']==6
    assert feedback.conditions_for(second,changed,delta,'saved')['tax_rate']==cfg['tax_rate']
    assert feedback.conditions_for(second,changed,delta,'all')['forward_tariff']==40
    result=plan.evaluate(first,{**cfg,'logistics_mode':'clusters','shares':{},'warehouses':[]})
    summary=feedback.summary(first,result)
    assert list(summary)[:3]==['Артикул','Чистая прибыль','Что заполнить']
    assert summary['Чистая прибыль'] is None
    assert summary['Что заполнить'] and 'Укажите Логистика общая' not in summary['Что заполнить']


def test_table_common_edit_recalculates_saved_plans_without_writing_until_save(tmp_path,monkeypatch):
    monkeypatch.setenv('OZON_PROFIT_DATA_DIR',str(tmp_path))
    db=connect(tmp_path/'profit.db');first=recovery();store.save(db,first)
    app=archived_unit_app().run()
    app.sidebar.radio[0].set_value('Юнит-экономика').run()
    app.radio(key='simple_mode').set_value('Таблица товаров').run()
    old=store.list_scenarios(db)[0]['data']
    table=next(d for d in app.dataframe if 'Что заполнить' in d.value.columns)
    assert list(table.value.columns)[:3]==['Артикул','Чистая прибыль','Что заполнить']
    base=table.value['Эквайринг'][0]
    app.number_input(key='plan_cfg_None_0_acq').set_value(2.).run()
    assert not app.exception
    table=next(d for d in app.dataframe if 'Что заполнить' in d.value.columns)
    assert table.value['Эквайринг'][0]==base*2
    assert store.list_scenarios(db)[0]['data']==old
    app.button(key='simple_save_all').click().run();assert not app.exception
    saved=store.list_scenarios(db)[0]['data']
    assert saved['_plan_settings']['acquiring_pct']==2
    assert saved['_plan_settings']['forward_tariff']==40


def test_incomplete_cluster_profile_cannot_wipe_manual_rates_or_target_another_article():
    current=recovery();data,cfg=sample();cfg.update(shares={},warehouses=[])
    data['_plan_settings']=cfg
    result=repair.restore(current,data)
    assert result['_plan_settings']['logistics_mode']=='manual'
    assert result['_plan_settings']['forward_tariff']==40
    with pytest.raises(ValueError,match='другому артикулу'):
        repair.restore(current,{**data,'B':'other'})
