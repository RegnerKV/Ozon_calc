"""The supplied multi-article workbook is the input contract, including choices."""
from io import BytesIO
import json
from openpyxl import load_workbook,Workbook
import pytest
from streamlit.testing.v1 import AppTest
from ozon_profit import unit_multi as multi,unit_simple_io as files,unit_store as store
from ozon_profit.core import connect


EXPECTED=['Артикул','Схема','Предельная цена, ₽','Соинвест, %','Себестоимость, ₽','Объём, л','Приёмка FBO','Комиссия, %','Вес, кг','Доупаковка','% с доупаковкой','В коробке, шт','На палете, л','Выкуп, %','ДРР на заказ, %','НДС, %','Доля в продажах, %','Прочие+косвен./мес, ₽','Расходы на артикул/мес, ₽','Расходы с НДС 22%/мес, ₽','Расходы с НДС 10%/мес, ₽','Расходы с НДС 7%/мес, ₽','Расходы с НДС 5%/мес, ₽','Расходы без НДС/мес, ₽','Себест. с НДС 22%, ₽/шт','Себест. с НДС 10%, ₽/шт','Себест. с НДС 7%, ₽/шт','Себест. с НДС 5%, ₽/шт','Себест. без НДС, ₽/шт','Себест. без док-тов, ₽/шт','Прочие без док-тов, ₽/мес','На артикул без док-тов, ₽/мес','Взносы фикс./год, ₽','Продажи/мес','Остаток, шт.','Fashion']
OPTIONS={'Схема':['FBO','FBO ПВЗ','FBS'],'Приёмка FBO':['Платная','Бесплатная'],'Доупаковка':['Нет (0 ₽)','Сейф-пакет (15 ₽)','Коробка XS (25 ₽)','Коробка S (30 ₽)','Коробка M (45 ₽)','Коробка L (50 ₽)','Коробка XL (80 ₽)'],'НДС, %':['0%','5%','7%','10%','22%'],'Fashion':['Да','Нет']}


def encoded(book):
    out=BytesIO();book.save(out);return out.getvalue()


def full_row():
    row={h:(i+.125 if h not in multi.PERCENT else i+.25) for i,h in enumerate(EXPECTED)}
    row.update({'Артикул':'full-sku','Предельная цена, ₽':1234.56,'Соинвест, %':42.5,'Себестоимость, ₽':0,'Схема':'FBO ПВЗ','Приёмка FBO':'Бесплатная','Доупаковка':'Сейф-пакет (15 ₽)','НДС, %':'22%','Fashion':'Да'})
    return row


def test_exact_workbook_contract_and_all_original_dropdowns():
    book=load_workbook(BytesIO(files.template()))
    assert book.sheetnames==['Шаблон','Справочник','Справочник комиссий']
    sheet=book['Шаблон'];assert [c.value for c in sheet[1]]==EXPECTED==multi.headers()
    assert all(c.value is None for row in sheet.iter_rows(min_row=2) for c in row)
    assert not sheet.merged_cells.ranges and book['Справочник'].sheet_state=='veryHidden'
    assert book['Справочник комиссий'].max_row==9309
    assert multi.choices()==OPTIONS
    rules=sheet.data_validations.dataValidation;assert len(rules)==5
    seen={}
    for rule in rules:
        assert rule.type=='list' and rule.showDropDown is False and rule.allow_blank
        lookup=book.defined_names[rule.formula1.lstrip('=')]
        name,coords=list(lookup.destinations)[0]
        values=[c.value for row in book[name][coords] for c in row]
        col=next(col for col in range(1,37) if f'{sheet.cell(2,col).column_letter}2' in rule)
        assert f'{sheet.cell(5001,col).column_letter}5001' in rule
        seen[EXPECTED[col-1]]=values
    assert seen==OPTIONS


def test_all_36_values_survive_excel_database_restart_and_export(tmp_path):
    row=full_row();data=multi.from_row(row)
    scanned=files.scan(files.template([{'data':data}]))['items']
    assert scanned[0][1]['_source_inputs']==row
    db=connect(tmp_path/'profit.db');store.save_many(db,scanned,'2026-12-10');db.close()
    db=connect(tmp_path/'profit.db');saved=store.list_scenarios(db)
    assert saved[0]['data']['_source_inputs']==row
    again=files.scan(files.template(saved))['items'][0][1]
    assert again['_source_inputs']==row and again['P']==0
    assert db.execute('SELECT amount FROM costs WHERE sku=?',('full-sku',)).fetchone()[0]=='0.0'
    db.close()


@pytest.mark.parametrize('name',list(OPTIONS))
def test_invalid_dropdown_choice_blocks_import_with_row_and_field(name):
    book=load_workbook(BytesIO(files.template()));sheet=book['Шаблон'];row=full_row();row[name]='unsupported'
    for i,h in enumerate(EXPECTED,1):sheet.cell(2,i).value=row[h]
    with pytest.raises(ValueError,match='Строка 2') as exc:files.scan(encoded(book))
    assert name in str(exc.value)


def test_excel_percent_formats_and_zero_are_distinct_from_missing():
    book=load_workbook(BytesIO(files.template()));sheet=book['Шаблон']
    sheet['A2']='percent';sheet['C2']=1000;sheet['D2']=.4;sheet['D2'].number_format='0%'
    sheet['P2']=.05;sheet['P2'].number_format='0%';sheet['AI2']=0
    data=files.scan(encoded(book))['items'][0][1];row=data['_source_inputs']
    assert row['Соинвест, %']==40 and row['НДС, %']=='5%' and row['Остаток, шт.']==0
    assert row['Выкуп, %'] is None and data['P'] is None
    cleared=multi.from_row({'Артикул':'percent'},data)
    assert multi.to_row(cleared)=={h:'percent' if h=='Артикул' else None for h in EXPECTED}


def test_legacy_mapping_only_uses_known_values_and_converts_units():
    row=multi.to_row({'B':'old','N':1000,'I':.5,'P':229,'R':1,'E':2,'F':.1,'G':50,'H':100,'T':.8,'J':.22,'CX':.1,'BX':.1,'DX':.05,'BU':'Коробка M','Q':500,'name':'not-an-extra-column'})
    assert row['Объём, л']==2 and row['На палете, л']==200 and row['Комиссия, %']==22
    assert row['НДС, %']=='5%' and row['Доупаковка']=='Коробка M (45 ₽)'
    assert row['% с доупаковкой']==50 and row['ДРР на заказ, %']==10
    assert row['Продажи/мес'] is None and row['Приёмка FBO'] is None and row['Fashion'] is None
    assert list(row)==EXPECTED


def test_card_and_bulk_editor_use_identical_choices_and_persist_them(tmp_path,monkeypatch):
    monkeypatch.setenv('OZON_PROFIT_DATA_DIR',str(tmp_path))
    app=AppTest.from_file('app.py',default_timeout=30).run()
    app.sidebar.radio[0].set_value('Юнит-экономика').run()
    for field,options in OPTIONS.items():
        widget=next(w for w in app.selectbox if w.label==field)
        assert widget.options==options and widget.value is None
        widget.set_value(options[-1])
    app.text_input(key='simple_None_0_B').set_value('choices').run()
    app.button(key='simple_save').click().run();assert not app.exception
    app.radio(key='simple_mode').set_value('Таблица товаров').run()
    editor=next(d for d in app.dataframe if 'Артикул' in d.value.columns and '_id' in d.value.columns);config=json.loads(editor.proto.columns)
    for field,options in OPTIONS.items():
        assert config[field]['type_config']['options']==options
    # Edit the grid: all five list fields and numeric zero must reach storage.
    edited={field:values[0] for field,values in OPTIONS.items()};edited['Себестоимость, ₽']=0
    app.session_state['simple_grid_1']={'edited_rows':{0:edited},'added_rows':[],'deleted_rows':[]}
    app.button(key='simple_save_all').click().run();assert not app.exception
    reopened=AppTest.from_file('app.py',default_timeout=30).run()
    reopened.sidebar.radio[0].set_value('Юнит-экономика').run()
    reopened.selectbox(key='simple_selected').set_value(1).run()
    for field,values in OPTIONS.items():assert next(w for w in reopened.selectbox if w.label==field).value==values[0]
    db=connect(tmp_path/'profit.db');saved=store.list_scenarios(db)
    assert len(saved)==1 and saved[0]['data']['P']==0
    assert all(saved[0]['data']['_source_inputs'][h]==v for h,v in edited.items());db.close()
