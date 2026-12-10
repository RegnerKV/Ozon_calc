from streamlit.testing.v1 import AppTest
from ozon_profit.core import connect
from ozon_profit import unit_store


def start(tmp_path,monkeypatch):
    monkeypatch.setenv('OZON_PROFIT_DATA_DIR',str(tmp_path))
    # Keep regression coverage for old saved models without exposing their inputs
    # in the current dashboard's source-template-only interface.
    app=AppTest.from_string("""
from ozon_profit.core import connect
from ozon_profit.unit_ui import legacy_page
db=connect()
try: legacy_page(db)
finally: db.close()
""",default_timeout=30).run()
    assert not app.exception
    return app


def field(app,key):
    return next(w for w in app.text_input if w.key.startswith('unit_edit_') and w.key.endswith('_'+key))


def number(app,key):
    return next(w for w in app.number_input if w.key.startswith('unit_edit_') and w.key.endswith('_'+key))


def profit(app):return next(m.value for m in app.metric if m.label=='Плановая прибыль')


def test_examples_are_opt_in_and_blank_scenario_has_no_profit(tmp_path,monkeypatch):
    app=start(tmp_path,monkeypatch)
    assert not app.metric
    db=connect(tmp_path/'profit.db');assert unit_store.list_scenarios(db)==[];db.close()
    field(app,'B').set_value('future SKU')
    app.button(key='unit_save').click().run()
    assert not app.exception and not app.metric
    db=connect(tmp_path/'profit.db');rows=unit_store.list_scenarios(db);db.close()
    assert len(rows)==1 and rows[0]['sku']=='future SKU'
    reopened=start(tmp_path,monkeypatch)
    reopened.selectbox(key='unit_selected').set_value(rows[0]['id']).run()
    assert field(reopened,'B').value=='future SKU' and not reopened.metric


def test_live_recalculation_save_edit_copy_restart_and_delete(tmp_path,monkeypatch):
    app=start(tmp_path,monkeypatch)
    app.button(key='unit_example').click().run()
    assert not app.exception
    assert profit(app)=='296 830,73 ₽'
    field(app,'B').set_value('NEW-ARTICLE')
    number(app,'M').set_value(2400).run()
    changed=profit(app);assert changed!='296 830,73 ₽'
    app.button(key='unit_save').click().run()
    assert not app.exception and app.selectbox(key='unit_selected').value==1
    assert profit(app)==changed
    app.button(key='unit_save').click().run()  # Saving again edits rather than duplicates.
    app.button(key='unit_copy').click().run()
    assert app.selectbox(key='unit_selected').value==2
    db=connect(tmp_path/'profit.db');assert len(unit_store.list_scenarios(db))==2;db.close()
    reopened=start(tmp_path,monkeypatch)
    reopened.selectbox(key='unit_selected').set_value(1).run()
    assert number(reopened,'M').value==2400 and profit(reopened)==changed
    # An empty required field must remove the former result immediately.
    number(reopened,'DW').set_value(None).run()
    assert not reopened.metric and not reopened.exception
    reopened.selectbox(key='unit_selected').set_value(2).run()
    assert profit(reopened)==changed
    assert reopened.button(key='unit_delete').disabled
    next(c for c in reopened.checkbox if c.label=='Подтверждаю удаление этого сценария').check().run()
    reopened.button(key='unit_delete').click().run()
    assert not reopened.exception and not reopened.metric
    assert reopened.selectbox(key='unit_selected').value is None
    db=connect(tmp_path/'profit.db');assert len(unit_store.list_scenarios(db))==1;db.close()


def test_explicit_workbook_comparison_reports_all_three_examples(tmp_path,monkeypatch):
    app=start(tmp_path,monkeypatch)
    app.button(key='unit_compare').click().run()
    assert not app.exception
    frame=next(f.value for f in app.dataframe if 'Проверка' in f.value.columns)
    assert len(frame)==24 and set(frame['Проверка'])=={'Совпадает'}


def test_mass_editor_adds_rows_updates_costs_and_views_all_products(tmp_path,monkeypatch):
    from ozon_profit import unit_io as io
    from ozon_profit.unit_inputs import examples
    app=start(tmp_path,monkeypatch)
    app.radio(key='unit_view').set_value('Таблица товаров').run()
    assert not app.exception
    rows=[]
    for index,data in enumerate(examples()[:2]):
        data['B']=f'MASS-{index}';data['P']=10+index
        rows.append(io.to_row(data))
    app.session_state['unit_bulk_editor_0']={'edited_rows':{},'added_rows':rows,'deleted_rows':[]}
    app.button(key='unit_bulk_save').click().run()
    assert not app.exception
    db=connect(tmp_path/'profit.db');records=unit_store.list_scenarios(db)
    assert len(records)==2
    assert {r[0]:r[1] for r in db.execute('SELECT sku,amount FROM costs')}=={'MASS-0':'10.0','MASS-1':'11.0'}
    frame=next(f.value for f in app.dataframe if 'Прибыль, ₽' in f.value.columns and 'Статус' in f.value.columns)
    assert len(frame)==2 and set(frame['Статус'])=={'Рассчитан'}
    app.session_state['unit_bulk_editor_1']={'edited_rows':{0:{io.label('P'):99.5}},'added_rows':[],'deleted_rows':[]}
    app.button(key='unit_bulk_save').click().run()
    assert not app.exception
    assert db.execute("SELECT amount FROM costs WHERE sku='MASS-0' ORDER BY since DESC").fetchone()[0]=='99.5'
    assert len(unit_store.list_scenarios(db))==2
    app.radio(key='unit_view').set_value('Один товар').run()
    app.selectbox(key='unit_selected').set_value(records[0]['id']).run()
    assert not app.exception and number(app,'P').value==99.5
    db.close()


def test_cost_scope_entire_history_is_an_explicit_choice(tmp_path,monkeypatch):
    from ozon_profit.core import save_cost
    db=connect(tmp_path/'profit.db');save_cost(db,'SCOPE','Name','2026-01-01','10');db.close()
    app=start(tmp_path,monkeypatch)
    assert app.radio(key='unit_cost_scope').value=='С выбранной даты'
    app.radio(key='unit_cost_scope').set_value('Ко всей истории товара').run()
    app.button(key='unit_example').click().run()
    field(app,'B').set_value('SCOPE');number(app,'P').set_value(25)
    app.button(key='unit_save').click().run()
    assert not app.exception
    db=connect(tmp_path/'profit.db')
    history=db.execute("SELECT since,amount FROM costs WHERE sku='SCOPE' ORDER BY since").fetchall()
    assert history[0]['since']=='0001-01-01' and all(float(r['amount'])==25 for r in history)
    db.close()
