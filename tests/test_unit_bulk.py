from copy import deepcopy
from io import BytesIO
from datetime import date
import sqlite3
import pytest
from openpyxl import load_workbook,Workbook
from ozon_profit.core import connect,save_cost,import_operations
from ozon_profit import unit_io as io,unit_store as store
from ozon_profit.unit_inputs import examples,defaults
from ozon_profit.unit_economics import calculate


def book_bytes(book):
    buf=BytesIO();book.save(buf);return buf.getvalue()


def excel_rows(rows):
    book=Workbook();sheet=book.active;sheet.title='Товары';names=io.columns();sheet.append(names)
    for row in rows:sheet.append([row.get(n) for n in names])
    return book


def test_template_is_blank_fillable_and_supports_hundreds_of_products():
    book=load_workbook(BytesIO(io.template()));sheet=book['Товары'];names=io.columns()
    assert sheet.max_row==101 and sheet.freeze_panes=='C2'
    assert io.NAME in names and len(names)==84
    assert sheet['B2'].number_format=='@'
    with pytest.raises(ValueError,match='нет товаров'):io.read_excel(io.template())
    data=examples()[0]
    for i in range(150):
        data['B']=f'{i:05d}'
        row=io.to_row(data)
        for col,name in enumerate(names,1):sheet.cell(i+2,col).value=row.get(name)
    read=io.read_excel(book_bytes(book))
    assert len(read)==150 and read[0][1]['B']=='00000'
    assert all(calculate(d)['values']['EE']>0 for _,d in read)


@pytest.mark.parametrize('mode',['Всего','На заказ','На продажу'])
def test_mass_excel_roundtrip_recalculates_all_examples(mode):
    records=[{'id':i+1,'data':d} for i,d in enumerate(examples())]
    exported=io.export_many(records,mode)
    parsed=io.read_excel(exported)
    assert len(parsed)==3
    for (identifier,data),record in zip(parsed,records):
        assert identifier==record['id'] and data['B']==record['data']['B']
        assert calculate(data,mode)['values']['EE']==calculate(record['data'],mode)['values']['EE']
    book=load_workbook(BytesIO(exported),data_only=False)
    assert {'Товары','Результаты','Статьи расчёта','Справка'}<=set(book.sheetnames)
    assert book['Результаты'].max_row==4


def test_percentage_cells_are_read_by_excel_format_not_guessed():
    row=io.to_row(examples()[0]);book=excel_rows([row]);sheet=book['Товары']
    col=io.columns().index(io.label('DW'))+1
    sheet.cell(2,col).value=.07;sheet.cell(2,col).number_format='0.00%'
    assert io.read_excel(book_bytes(book))[0][1]['DW']==.07
    sheet.cell(2,col).value=7;sheet.cell(2,col).number_format='General'
    assert io.read_excel(book_bytes(book))[0][1]['DW']==.07


def test_blanks_stay_absent_and_never_erase_costs_or_create_false_profit(tmp_path):
    db=connect(tmp_path/'p.db');save_cost(db,'draft','Real name','2026-01-01','50')
    row={io.label('B'):'draft',io.label('P'):None,io.label('M'):None}
    parsed=io.from_rows([row]);store.save_many(db,parsed,'2026-12-01')
    record=store.list_scenarios(db)[0]
    assert record['data']['P'] is None
    frame=io.results([record]);assert frame.iloc[0]['Статус']=='Черновик'
    assert frame.iloc[0]['Прибыль, ₽'] is None
    assert db.execute('SELECT amount FROM costs').fetchone()[0]=='50'
    assert db.execute('SELECT name FROM products').fetchone()[0]=='Real name'


@pytest.mark.parametrize('change,reason',[
    ({io.label('B'):None,io.label('P'):17},'укажите артикул'),
    ({io.label('P'):-1},'неотрицательным'),
    ({io.label('R'):101},'от 0 до 100'),
    ({io.label('AC'):'unknown'},'неизвестный вариант'),
    ({io.LISTS['fbo_clusters']:'unknown'},'неизвестный кластер'),
    ({io.label('AF'):'maybe'},'Да / Нет'),
    ({io.ID:1.5},'целым'),
    ({io.label('Q'):'NaN'},'конечное число'),
])
def test_invalid_cells_block_import(change,reason):
    row=io.to_row(examples()[0]);row.update(change)
    with pytest.raises(ValueError,match=reason):io.read_excel(book_bytes(excel_rows([row])))


def test_formula_without_cached_value_and_excel_errors_are_rejected():
    row=io.to_row(examples()[0]);row[io.label('P')]='=100+20'
    with pytest.raises(ValueError,match='нет сохранённого результата'):io.read_excel(book_bytes(excel_rows([row])))
    row[io.label('P')]='#DIV/0!'
    with pytest.raises(ValueError,match='ошибка Excel'):io.read_excel(book_bytes(excel_rows([row])))


def test_literal_articles_stay_text_in_export_and_reimport():
    data=examples()[0];data['B']='=ARTICLE';data['name']='=not-a-formula'
    exported=io.export_many([{'data':data}]);book=load_workbook(BytesIO(exported))
    assert book['Товары']['B2'].data_type=='s'
    assert book['Товары']['C2'].data_type=='s'
    assert io.read_excel(exported)[0][1]['B']=='=ARTICLE'


def test_bulk_save_cost_override_history_upsert_and_names(tmp_path):
    db=connect(tmp_path/'p.db')
    save_cost(db,'A','Existing title','2026-01-01','10')
    save_cost(db,'A','Existing title','2026-12-05','20')
    a=examples()[0];a.update(B='A',P=123.45)
    b=examples()[1];b.update(B='B',P=78,name='New title')
    ids=store.save_many(db,[(None,a),(None,b)],'2026-12-01')
    assert len(ids)==2
    assert db.execute("SELECT amount FROM costs WHERE sku='A' AND since='2026-01-01'").fetchone()[0]=='10'
    assert db.execute("SELECT amount FROM costs WHERE sku='A' AND since='2026-12-05'").fetchone()[0]=='123.45'
    assert db.execute("SELECT name FROM products WHERE sku='A'").fetchone()[0]=='Existing title'
    assert db.execute("SELECT name FROM products WHERE sku='B'").fetchone()[0]=='New title'
    assert store.save_many(db,[(None,a),(None,b)],'2026-12-01')==ids
    assert len(store.list_scenarios(db))==2
    records=store.list_scenarios(db)
    assert store.save_many(db,io.read_excel(io.export_many(records)),'2026-12-01')==ids
    assert len(store.list_scenarios(db))==2
    a['P']=0;store.save(db,a,ids[0],'2026-12-01')
    assert db.execute("SELECT amount FROM costs WHERE sku='A' ORDER BY since DESC").fetchone()[0]=='0'


def test_conflicts_unknown_ids_duplicate_rows_and_invalid_cost_are_atomic(tmp_path):
    db=connect(tmp_path/'p.db');data=examples()[0];data['B']='A'
    one=store.save(db,data,since='2026-12-01');two=store.save(db,data,since='2026-12-01')
    before=[tuple(r) for r in db.execute('SELECT * FROM unit_scenarios')]
    other=deepcopy(data);other['P']=999
    batches=[[(None,data)],[(one,data),(two,other)],[(one,data),(one,data)],[(999,data)],[(one,{**data,'B':'B'})],[(None,{**data,'B':'C'}),(None,{**data,'B':'D','P':-1})]]
    for batch in batches:
        with pytest.raises(ValueError):store.save_many(db,batch,'2026-12-01')
        assert [tuple(r) for r in db.execute('SELECT * FROM unit_scenarios')]==before
        assert db.execute("SELECT amount FROM costs WHERE sku='A'").fetchone()[0]=='860.0'
    with pytest.raises(ValueError):store.save_many(db,[(None,{**data,'B':'C'})]*2,'2026-12-01')


def test_cost_write_failure_rolls_back_all_scenarios(tmp_path):
    db=connect(tmp_path/'p.db');store.init(db)
    db.execute("CREATE TRIGGER reject_cost BEFORE INSERT ON costs WHEN NEW.sku='B' BEGIN SELECT RAISE(ABORT,'rejected'); END")
    data=examples()[0]
    with pytest.raises(sqlite3.IntegrityError):store.save_many(db,[(None,{**data,'B':'A'}),(None,{**data,'B':'B'})],'2026-12-01')
    assert store.list_scenarios(db)==[] and db.execute('SELECT count(*) FROM products').fetchone()[0]==0


def test_existing_scenarios_migrate_once_latest_valid_cost_wins(tmp_path,monkeypatch):
    import json
    db=connect(tmp_path/'p.db');store.init(db);save_cost(db,'A','A name','2026-01-01','10')
    for cost in [20,30,None]:db.execute('INSERT INTO unit_scenarios(sku,payload) VALUES(?,?)',('A',json.dumps({'B':'A','P':cost})))
    db.commit();monkeypatch.setattr(store,'today',lambda:date(2026,12,7))
    store.sync_existing(db)
    assert db.execute("SELECT amount FROM costs WHERE sku='A' ORDER BY since DESC").fetchone()[0]=='30'
    save_cost(db,'A','A name','2026-12-07','99');store.sync_existing(db)
    assert db.execute("SELECT amount FROM costs WHERE sku='A' ORDER BY since DESC").fetchone()[0]=='99'
    assert db.execute("SELECT amount FROM costs WHERE sku='A' AND since='2026-01-01'").fetchone()[0]=='10'


def test_cost_sync_changes_actual_cogs_from_effective_date_without_changing_operations(tmp_path):
    from ozon_profit.core import calculate as actual
    db=connect(tmp_path/'p.db');save_cost(db,'A','Actual A','2026-01-01','10')
    import_operations(db,b'actual-unit-fixture','synthetic.xlsx',[
        dict(id='before',day='2026-11-30',kind='sale',sku='A',qty=2,amount=100),
        dict(id='after',day='2026-12-01',kind='sale',sku='A',qty=2,amount=100),
    ])
    baseline=[tuple(r) for r in db.execute('SELECT * FROM operations ORDER BY id')]
    data=examples()[0];data.update(B='A',P=25)
    store.save_many(db,[(None,data)],'2026-12-01')
    assert actual(db,'2026-11-30','2026-11-30')['costs']==20
    assert actual(db,'2026-12-01','2026-12-01')['costs']==50
    assert actual(db,'2026-12-01','2026-12-01')['profit']==46
    assert [tuple(r) for r in db.execute('SELECT * FROM operations ORDER BY id')]==baseline
