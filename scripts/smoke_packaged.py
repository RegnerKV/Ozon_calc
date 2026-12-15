"""Exercise the real bundled app on Windows using only fictional demo data."""
from pathlib import Path
import os
import queue
import re
import subprocess
import sys
import tempfile
import threading
import traceback
import time
import urllib.request

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from ozon_profit.core import connect,save_cost,import_operations,set_setting
from ozon_profit import credentials
from playwright.sync_api import sync_playwright,expect

expect.set_options(timeout=30000)


def launch(exe,env):
    process=subprocess.Popen([str(exe)],stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True,encoding='utf-8',errors='replace',env=env)
    output=queue.Queue();lines=[]
    def read():
        for line in process.stdout:
            output.put(line);lines.append(line)
    threading.Thread(target=read,daemon=True).start()
    deadline=time.monotonic()+120;url=None
    try:
        while time.monotonic()<deadline:
            if process.poll() is not None:raise RuntimeError('Bundled executable exited: '+''.join(lines)[-3000:])
            try:line=output.get(timeout=.5)
            except queue.Empty:continue
            match=re.search(r'Ozon Profit: (http://127\.0\.0\.1:\d+)',line)
            if match:url=match.group(1);break
        if not url:raise RuntimeError('Executable did not report local URL')
        opener=urllib.request.build_opener(urllib.request.ProxyHandler({}))
        while time.monotonic()<deadline:
            try:
                with opener.open(url+'/_stcore/health',timeout=2) as response:
                    if response.read()==b'ok':return process,url
            except OSError:time.sleep(.5)
        raise RuntimeError('Executable health endpoint failed')
    except BaseException:
        process.kill();process.wait();raise


def stop(process):
    if process.poll() is not None:return
    if os.name=='nt':
        subprocess.run(['taskkill','/PID',str(process.pid),'/T','/F'],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,check=False)
    else:process.terminate()
    try:process.wait(timeout=15)
    except subprocess.TimeoutExpired:process.kill();process.wait()


def verify_compact(page,temp):
    from openpyxl import load_workbook
    from ozon_profit import unit_multi as multi
    sidebar=page.get_by_test_id('stSidebar')
    sidebar.get_by_text('Юнит-экономика',exact=True).click()
    expect(page.get_by_role('heading',name='Юнит-экономика',exact=True)).to_be_visible()
    # Set explicit planning assumptions through the packaged UI; no sales history.
    def choose(label,option):
        field=page.get_by_test_id('stSelectbox').filter(has=page.get_by_text(label,exact=True))
        expect(field).to_have_count(1)
        field.locator('[data-baseweb="select"]').click()
        page.get_by_role('option',name=option,exact=True).click()
        expect(field).to_have_count(1)
        expect(field).to_contain_text(option)
    choose('Налоговая система плана','УСН Доходы − расходы')
    page.get_by_label('Ставка налога плана, %',exact=True).fill('15');page.get_by_label('Ставка налога плана, %',exact=True).press('Enter')
    choose('Форма бизнеса','ООО')
    page.get_by_text('Других расходов, кроме заполненных, нет',exact=True).click()
    shipping=page.get_by_test_id('stExpander').filter(has=page.locator('summary',has_text='Логистика и поставки'));shipping.locator('summary').click()
    page.get_by_text('Ввести ставки за заказ вручную',exact=True).click()
    for label,value in [('Прямая логистика за заказ, ₽','40'),('Обратная логистика за невыкуп, ₽','30'),('Кросс-докинг на штуку, ₽','18.75')]:
        page.get_by_label(label,exact=True).fill(value);page.get_by_label(label,exact=True).press('Enter')
    choose('Точка сдачи FBS','СЦ — самоприёмка')
    panel=page.get_by_test_id('stExpander').filter(has_text='Excel: загрузить или скачать')
    panel.locator('summary').click()
    with page.expect_download() as downloaded:
        page.get_by_role('button',name='Скачать шаблон мульти-артикул',exact=True).click()
    target=temp/'multi-template.xlsx';downloaded.value.save_as(target)
    book=load_workbook(target);sheet=book['Шаблон']
    assert [c.value for c in sheet[1]]==multi.headers() and sheet.max_column==36
    assert len(sheet.data_validations.dataValidation)==5
    assert book['Справочник'].sheet_state=='veryHidden'
    assert book['Справочник комиссий'].max_row==9309
    for rule in sheet.data_validations.dataValidation:
        assert rule.formula1.lstrip('=') in book.defined_names and rule.showDropDown is False
    rows=[{'Артикул':'demo','Предельная цена, ₽':1000,'Соинвест, %':50,'Себестоимость, ₽':100,
           'Схема':'FBO ПВЗ','Приёмка FBO':'Бесплатная','Доупаковка':'Коробка M (45 ₽)','НДС, %':'5%','Fashion':'Да','Комиссия, %':20,'Объём, л':1,'Вес, кг':0.3,'В коробке, шт':70,'Выкуп, %':80,'ДРР на заказ, %':10,'% с доупаковкой':45,'Доля в продажах, %':100,'Продажи/мес':100},
          {'Артикул':'new-simple','Предельная цена, ₽':200,'Соинвест, %':25,'Себестоимость, ₽':50,
           'Схема':'FBS','Приёмка FBO':'Платная','Доупаковка':'Нет (0 ₽)','НДС, %':'0%','Fashion':'Нет','Комиссия, %':23,'Объём, л':1,'Вес, кг':0.3,'Выкуп, %':80,'ДРР на заказ, %':0,'Доля в продажах, %':100,'Продажи/мес':100},
          {'Себестоимость, ₽':62}]
    for i,values in enumerate(rows,2):
        for j,name in enumerate(multi.headers(),1):sheet.cell(i,j).value=values.get(name)
    filled=temp/'multi-filled.xlsx';book.save(filled)
    panel.locator('input[type="file"]').set_input_files(filled)
    expect(page.get_by_text('Есть строки без артикула: 1. Они не будут записаны. Дополните их отдельно; остальные товары можно сохранить.',exact=True)).to_be_visible()
    for repeat in range(2):
        if repeat:
            page.get_by_label('Эквайринг, %',exact=True).fill('2');page.get_by_label('Эквайринг, %',exact=True).press('Enter')
            expect(page.get_by_text('Сохранено товаров: 2. Себестоимость обновлена с выбранной даты. Без артикула осталось строк: 1.',exact=True)).not_to_be_visible(timeout=30000)
            expect(page.locator('[data-testid="stApp"][data-test-script-state="notRunning"]')).to_be_visible(timeout=30000)
        page.get_by_role('button',name='Сохранить 2 товаров из файла',exact=True).click()
        expect(page.get_by_text('Сохранено товаров: 2. Себестоимость обновлена с выбранной даты. Без артикула осталось строк: 1.',exact=True)).to_be_visible()
        expect(page.locator('[data-testid="stApp"][data-test-script-state="notRunning"]')).to_be_visible(timeout=30000)
        if repeat:
            from ozon_profit import unit_store
            live=connect(temp/'profit.db')
            assert all(r['data']['_plan_settings']['acquiring_pct']==2 for r in unit_store.list_scenarios(live));live.close()
            page.get_by_label('Эквайринг, %',exact=True).fill('1');page.get_by_label('Эквайринг, %',exact=True).press('Enter')
            expect(page.get_by_text('Сохранено товаров: 2. Себестоимость обновлена с выбранной даты. Без артикула осталось строк: 1.',exact=True)).not_to_be_visible(timeout=30000)
            expect(page.locator('[data-testid="stApp"][data-test-script-state="notRunning"]')).to_be_visible(timeout=30000)
            page.get_by_role('button',name='Сохранить 2 товаров из файла',exact=True).click()
            expect(page.get_by_text('Сохранено товаров: 2. Себестоимость обновлена с выбранной даты. Без артикула осталось строк: 1.',exact=True)).to_be_visible()
            expect(page.locator('[data-testid="stApp"][data-test-script-state="notRunning"]')).to_be_visible(timeout=30000)
    with page.expect_download() as downloaded:
        page.get_by_role('button',name='Выгрузить юнит-экономику в Excel',exact=True).click()
    output=temp/'multi-export.xlsx';downloaded.value.save_as(output)
    exported=load_workbook(output,data_only=True)['Шаблон']
    saved=[dict(zip(multi.headers(),r)) for r in exported.iter_rows(min_row=2,values_only=True) if r[0]]
    assert len(saved)==2
    for actual,expected in zip(saved,rows):
        assert all(actual[k]==v for k,v in expected.items())
    pnl=load_workbook(output,data_only=True)['P&L']
    demo={r[1]:r for r in pnl.iter_rows(min_row=2,values_only=True) if r[0]=='demo'}
    assert demo['Комиссия Ozon'][2]==-170 and demo['Комиссия Ozon'][3]==-1.7
    assert demo['Реклама'][2]==-125
    assert abs(demo['Прибыль до налогов'][2]-479.9375)<.00001
    assert demo['Чистая прибыль'][2] is not None
    selector=page.get_by_test_id('stSelectbox').filter(has_text='Сохранённый план')
    selector.locator('[data-baseweb="select"]').click()
    page.get_by_role('option',name='demo · вариант 1',exact=True).click()
    expect(page.get_by_role('textbox',name='Артикул',exact=True)).to_have_value('demo',timeout=30000)
    # The original choice widgets must also exist in the packaged interface.
    scheme=page.get_by_test_id('stSelectbox').filter(has_text=re.compile(r'^Схема'))
    expect(scheme).to_contain_text('FBO ПВЗ')
    for title in ('Упаковка и продвижение','Расходы и документы','Продажи и остатки'):
        page.get_by_test_id('stExpander').filter(has=page.locator('summary',has_text=title)).locator('summary').click()
    for name,value in [('Приёмка FBO','Бесплатная'),('Доупаковка','Коробка M (45 ₽)'),('НДС, %','5%'),('Fashion','Да')]:
        widget=page.get_by_test_id('stSelectbox').filter(has=page.get_by_text(name,exact=True))
        expect(widget).to_contain_text(value)
    expect(page.get_by_role('heading',name='P&L на единицу товара',exact=True)).to_be_visible()
    page.get_by_label('Комиссия, %',exact=True).fill('30');page.get_by_label('Комиссия, %',exact=True).press('Enter')
    with page.expect_download() as downloaded:
        page.get_by_role('button',name='Скачать расчёт этого товара',exact=True).click()
    edited=temp/'unit-edited.xlsx';downloaded.value.save_as(edited)
    pnl=load_workbook(edited,data_only=True)['P&L'];pnlrows={r[1]:r for r in pnl.iter_rows(min_row=2,values_only=True)}
    assert pnlrows['Комиссия Ozon'][2]==-270
    assert abs(pnlrows['Прибыль до налогов'][2]-379.9375)<.00001
    page.get_by_role('button',name='Сохранить план',exact=True).click()
    expect(page.get_by_text('План сохранён. Параметры, тарифы и результат зафиксированы.',exact=True)).to_be_visible()
    page.screenshot(path=str(ROOT/'windows-unit.png'),full_page=True)
    page.get_by_test_id('stRadio').filter(has_text='Формат работы').get_by_text('Таблица товаров',exact=True).click()
    expect(page.get_by_role('button',name='Сохранить планы товаров',exact=True)).to_be_visible()
    assert page.get_by_test_id('stException').count()==0
    expect(page.get_by_role('heading',name='Плановые показатели',exact=True)).to_be_visible(timeout=30000)
    expect(page.locator('[data-testid="stApp"][data-test-script-state="notRunning"]')).to_be_visible(timeout=30000)
    page.get_by_test_id('stDataFrame').last.scroll_into_view_if_needed()
    page.screenshot(path=str(ROOT/'windows-unit-table.png'),full_page=True)
    sidebar.get_by_text('План / факт',exact=True).click()
    expect(page.get_by_role('heading',name='План / факт юнит-экономики',exact=True)).to_be_visible()
    with page.expect_download() as downloaded:
        page.get_by_role('button',name='Скачать сравнение Excel',exact=True).click()
    output=temp/'comparison.xlsx';downloaded.value.save_as(output)
    comparison=load_workbook(output,data_only=True)['План и факт']
    assert comparison['B3'].value==500 and comparison['C3'].value==780.95
    fact_rows={r[0]:r for r in comparison.iter_rows(min_row=3,values_only=True)}
    assert fact_rows['Логистика общая'][2]==-78.14
    assert fact_rows['Логистика прямая'][2] is None
    assert abs(fact_rows['Прочее'][2]-239.26)<.00001
    assert 'Налог / резерв' in fact_rows and 'Хранение' in fact_rows
    assert page.get_by_test_id('stException').count()==0
    page.screenshot(path=str(ROOT/'windows-unit-comparison.png'),full_page=True)
    # Repair conditions from Excel while deliberately stale core values remain untouched.
    from ozon_profit import unit_plan_import as repair
    repair_book=load_workbook(edited)
    repair_book.create_sheet(repair.MARKER)['A1']=repair.RESTORE_TAG
    sheet=repair_book['Шаблон'];sheet['C2']=9999;sheet['D2']=1;sheet['E2']=999
    for row in repair_book['Условия плана'].iter_rows(min_row=2):
        if row[1].value=='Ставка прямой логистики':row[2].value=44
    repair_file=temp/'repair-conditions.xlsx';repair_book.save(repair_file)
    live=connect(temp/'profit.db');cost_before=[tuple(r) for r in live.execute('SELECT * FROM costs ORDER BY sku,since')];live.close()
    sidebar.get_by_text('Юнит-экономика',exact=True).click()
    panel=page.get_by_test_id('stExpander').filter(has_text='Excel: загрузить или скачать')
    panel.locator('summary').click()
    panel.locator('input[type="file"]').set_input_files(repair_file)
    expect(page.get_by_role('button',name='Восстановить условия 1 товаров',exact=True)).to_be_visible(timeout=30000)
    page.get_by_role('button',name='Восстановить условия 1 товаров',exact=True).click()
    expect(page.get_by_text('Восстановлены условия товаров: 1. Цены, соинвест, себестоимость и история стоимости сохранены.',exact=True)).to_be_visible()
    expect(page.locator('[data-testid="stApp"][data-test-script-state="notRunning"]')).to_be_visible(timeout=30000)
    with page.expect_download() as downloaded:
        page.get_by_role('button',name='Выгрузить юнит-экономику в Excel',exact=True).click()
    repaired=temp/'repaired-export.xlsx';downloaded.value.save_as(repaired)
    checked=load_workbook(repaired,data_only=True)
    target=next(r for r in checked['Шаблон'].iter_rows(min_row=2,values_only=True) if r[0]=='demo')
    assert target[2]==1000 and target[3]==50 and target[4]==100 and target[7]==30
    row=next(r for r in checked['P&L'].iter_rows(min_row=2,values_only=True) if r[0]=='demo' and r[1]=='Логистика прямая')
    assert row[2]==-55
    live=connect(temp/'profit.db');assert [tuple(r) for r in live.execute('SELECT * FROM costs ORDER BY sku,since')]==cost_before;live.close()



def seed_forecast_orders(db):
    """Synthetic example: one sale, three open units, two cancelled units."""
    import json
    from ozon_profit.seller_api import clean_posting
    from ozon_profit.core import save_cost
    save_cost(db,'new-simple','Synthetic open-order item','2026-01-01','50')
    city='Москва, МО и Дальние регионы';orders=[]
    for number,sku,article,qty,status in [('one',987,'demo',1,'delivered'),('open-forecast',4242,'new-simple',3,'delivering'),('forecast-cancelled',4242,'new-simple',2,'cancelled')]:
        p=clean_posting(dict(posting_number=number,status=status,created_at='2026-12-02T00:00:00Z',in_process_at='2026-12-02T00:00:00Z',
            products=[dict(sku=sku,offer_id=article,quantity=qty,price=dict(amount='150',currency='RUB'))],
            financial_data=dict(cluster_from=city,cluster_to='Красноярск',products=[dict(product_id=sku,price=200,customer_price=150,currency_code='RUB',customer_currency_code='RUB',commission_percent=23)])), 'fbs')
        orders.append(p);db.execute('INSERT OR REPLACE INTO api_postings VALUES(?,?,?,?)',(number,'fbs',status,json.dumps(p)))
    db.execute("INSERT OR REPLACE INTO product_links VALUES('4242','new-simple')")
    db.execute('INSERT INTO api_order_snapshots(start,end,payload,schemes) VALUES(?,?,?,?)',('2026-12-01','2026-12-04',json.dumps(orders),'fbo,fbs'));db.commit()


def verify_forecast(page):
    from decimal import Decimal as D
    from ozon_profit import unit_plan_tariffs as tariffs
    from ozon_profit.presentation import cash
    page.get_by_test_id('stSidebar').get_by_text('Обзор',exact=True).click()
    page.get_by_role('combobox',name=re.compile(r'Период$')).click()
    page.get_by_role('option',name='Свои даты',exact=True).click()
    expect(page.locator('.st-key-kpi_open_forecast_pending [data-testid="stMetricValue"]')).to_have_text('3 шт.',timeout=30000)
    expected=D('801.862')+3*(D('74.6')-tariffs.rate(tariffs.tier(D(1)),'Москва, МО и Дальние регионы','Красноярск',D(200),'2026-12-02'))
    expect(page.locator('.st-key-kpi_open_forecast_total [data-testid="stMetricValue"]')).to_have_text(cash(expected),timeout=30000)
    expect(page.locator('.st-key-kpi_profit [data-testid="stMetricValue"]')).to_have_text('801,86 ₽')
    panel=page.get_by_test_id('stExpander').filter(has=page.locator('summary',has_text='Заказы, маршруты и условия прогноза'))
    panel.locator('summary').click()
    expect(panel.get_by_test_id('stDataFrame')).to_be_visible()
    page.locator('.st-key-kpi_open_forecast_total').scroll_into_view_if_needed()
    page.screenshot(path=str(ROOT/'windows-order-forecast.png'),full_page=True)
    assert page.get_by_test_id('stException').count()==0


def verify_forecast_without_plan(page,folder):
    """Owner's missing-FBS case: no unit scenario, declared API dimensions."""
    import json
    from decimal import Decimal as D
    from ozon_profit.core import save_cost
    from ozon_profit.presentation import cash
    from ozon_profit.forecast_inputs import dimensions
    from ozon_profit import unit_plan_tariffs as tariffs
    db=connect(folder/'profit.db')
    snapshot=db.execute('SELECT id,payload FROM api_order_snapshots ORDER BY id DESC LIMIT 1').fetchone()
    orders=json.loads(snapshot[1]);p=json.loads(json.dumps(next(q for q in orders if q['posting_number']=='open-forecast')))
    p['posting_number']='forecast-without-plan';p['products'][0].update(sku=4343,offer_id='without-plan',quantity=1)
    p['forecast_data']['products'][0]['product_id']=4343;orders.append(p)
    save_cost(db,'without-plan','Synthetic item without unit scenario','2026-01-01','50')
    db.execute("INSERT OR REPLACE INTO product_links VALUES('4343','without-plan')")
    db.execute('INSERT INTO api_postings VALUES(?,?,?,?)',(p['posting_number'],'fbs',p['status'],json.dumps(p)))
    db.execute('UPDATE api_order_snapshots SET payload=? WHERE id=?',(json.dumps(orders),snapshot[0]))
    db.execute('CREATE TABLE IF NOT EXISTS forecast_dimensions(article TEXT PRIMARY KEY,payload TEXT NOT NULL,updated TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)')
    value=dimensions(dict(depth=10,height=10,width=9,dimension_unit='cm',weight=200,weight_unit='g'))
    db.execute('INSERT INTO forecast_dimensions(article,payload) VALUES(?,?)',('without-plan',json.dumps(value)))
    db.commit();before=[tuple(r) for r in db.execute('SELECT * FROM operations ORDER BY id')];db.close()
    sidebar=page.get_by_test_id('stSidebar');sidebar.get_by_text('Товары',exact=True).click()
    expect(page.get_by_role('heading',name='Товары и себестоимость',exact=True)).to_be_visible(timeout=30000)
    expect(page.locator('[data-testid="stApp"][data-test-script-state="notRunning"]')).to_be_visible(timeout=30000)
    sidebar.get_by_text('Обзор',exact=True).click()
    page.get_by_role('combobox',name=re.compile(r'Период$')).click();page.get_by_role('option',name='Свои даты',exact=True).click()
    fare=tariffs.rate(tariffs.tier(D(1)),'Москва, МО и Дальние регионы','Красноярск',D(200),'2026-12-02')
    expected=D('801.862')+3*(D('74.6')-fare)+(D('74.6')-fare-17)
    expect(page.locator('.st-key-kpi_open_forecast_pending [data-testid="stMetricValue"]')).to_have_text('4 шт.',timeout=30000)
    expect(page.locator('.st-key-kpi_open_forecast_total [data-testid="stMetricValue"]')).to_have_text(cash(expected),timeout=30000)
    expect(page.locator('.st-key-kpi_profit [data-testid="stMetricValue"]')).to_have_text('801,86 ₽')
    expect(page.locator('[data-testid="stApp"][data-test-script-state="notRunning"]')).to_be_visible(timeout=30000)
    config=page.get_by_test_id('stExpander').filter(has=page.locator('summary',has_text='Параметры прогноза: FBS'))
    expect(config.get_by_test_id('stSelectbox').filter(has_text='Точка сдачи FBS для незаполненных планов')).to_contain_text('ПВЗ / ППЗ')
    db=connect(folder/'profit.db')
    assert [tuple(r) for r in db.execute('SELECT * FROM operations ORDER BY id')]==before
    assert db.execute('SELECT count(*) FROM unit_scenarios WHERE sku=?',('without-plan',)).fetchone()[0]==0
    db.close()
    page.locator('.st-key-kpi_open_forecast_total').scroll_into_view_if_needed();page.screenshot(path=str(ROOT/'windows-order-forecast.png'),full_page=True)
    assert page.get_by_test_id('stException').count()==0


def verify_cuff_buyout_costs(page,folder):
    """Owner-confirmed group, explicit Ozon buyout assumption and 10% ad reserve."""
    import json
    from decimal import Decimal as D
    from ozon_profit import unit_store,unit_multi,unit_plan,unit_plan_tariffs as tariffs
    from ozon_profit.presentation import cash
    db=connect(folder/'profit.db')
    source=next(r['data'] for r in unit_store.list_scenarios(db) if r['sku']=='new-simple')
    row={**unit_multi.to_row(source),'Артикул':'кафф_образец','Схема':'FBO','Объём, л':.1,'Вес, кг':.1}
    unit_store.save(db,unit_plan.freeze(unit_multi.from_row(row,source),source['_plan_settings']),since='2026-01-01')
    snapshot=db.execute('SELECT id,payload FROM api_order_snapshots ORDER BY id DESC LIMIT 1').fetchone()
    orders=json.loads(snapshot[1]);p=json.loads(json.dumps(next(q for q in orders if q['posting_number']=='open-forecast')))
    p['posting_number']='forecast-cuff-buyout';p['products'][0].update(sku=4545,offer_id='кафф_новый',quantity=2,is_marketplace_buyout=True)
    p['forecast_data']['products'][0]['product_id']=4545;p['forecast_data']['cluster_to_name']='Беларусь';p['forecast_data']['cluster_to']='Беларусь'
    orders.append(p);db.execute("INSERT OR REPLACE INTO product_links VALUES('4545','кафф_новый')")
    db.execute('INSERT INTO api_postings VALUES(?,?,?,?)',(p['posting_number'],'fbs',p['status'],json.dumps(p)))
    db.execute('UPDATE api_order_snapshots SET payload=? WHERE id=?',(json.dumps(orders),snapshot[0]));db.commit()
    before=[tuple(r) for r in db.execute('SELECT * FROM operations ORDER BY id')];costs=[tuple(r) for r in db.execute('SELECT * FROM costs ORDER BY sku,since')];db.close()
    sidebar=page.get_by_test_id('stSidebar');sidebar.get_by_text('Товары',exact=True).click()
    expect(page.get_by_role('heading',name='Товары и себестоимость',exact=True)).to_be_visible(timeout=30000)
    expect(page.locator('[data-testid="stApp"][data-test-script-state="notRunning"]')).to_be_visible(timeout=30000)
    sidebar.get_by_text('Обзор',exact=True).click()
    page.get_by_role('combobox',name=re.compile(r'Период$')).click();page.get_by_role('option',name='Свои даты',exact=True).click()
    city='Москва, МО и Дальние регионы'
    fare=tariffs.rate(tariffs.tier(D(1)),city,'Красноярск',D(200),'2026-12-02')
    belarus=tariffs.rate(tariffs.tier(D('.1')),city,'Беларусь',D(200),'2026-12-02')
    expected=D('801.862')+4*(D('74.6')-fare)-17+2*(D('74.6')-belarus)-17
    expect(page.locator('.st-key-kpi_open_forecast_total [data-testid="stMetricValue"]')).to_have_text(cash(expected),timeout=30000)
    expect(page.locator('.st-key-kpi_open_forecast_pending [data-testid="stMetricValue"]')).to_have_text('6 шт.')
    expect(page.get_by_text(re.compile('В расчёт включён выкуп Ozon, 2 шт'))).to_be_visible()
    expect(page.locator('.st-key-kpi_profit [data-testid="stMetricValue"]')).to_have_text('801,86 ₽')
    panel=page.get_by_test_id('stExpander').filter(has=page.locator('summary',has_text='Какие расходы учтены в прогнозе'))
    panel.locator('summary').click();expect(panel.get_by_test_id('stTable')).to_be_visible()
    db=connect(folder/'profit.db')
    saved=next(r['data'] for r in unit_store.list_scenarios(db) if r['sku']=='кафф_новый')
    assert saved['E']==.1 and saved['F']==.1 and saved['P']==50
    assert [tuple(r) for r in db.execute('SELECT * FROM operations ORDER BY id')]==before
    assert [tuple(r) for r in db.execute('SELECT * FROM costs ORDER BY sku,since')]==costs
    db.close();page.locator('.st-key-kpi_open_forecast_total').scroll_into_view_if_needed()
    page.screenshot(path=str(ROOT/'windows-order-forecast.png'),full_page=True)
    assert page.get_by_test_id('stException').count()==0


def verify_persisted_forecast_units(db):
    from ozon_profit import unit_store
    records=unit_store.list_scenarios(db)
    assert db.execute("SELECT count(*) FROM operations WHERE id LIKE 'open-forecast%'").fetchone()[0]==0
    assert {r['sku'] for r in records}=={'demo','new-simple','кафф_образец','кафф_новый'}
    assert len(records)==4
    cuff=next(r['data'] for r in records if r['sku']=='кафф_новый')
    assert cuff['E']==.1 and cuff['F']==.1 and cuff['P']==50
    assert cuff['_cuff_group_filled']
    assert not db.execute("SELECT 1 FROM costs WHERE sku='кафф_новый'").fetchone()
    assert records[0]['data']['_source_inputs']['Схема']=='FBO ПВЗ'
    assert records[0]['data']['_source_inputs']['Fashion']=='Да'
    assert records[0]['data']['_source_inputs']['Комиссия, %']==30
    assert records[0]['data']['_plan_model']=='tariff-plan-2026-12-v1'
    assert records[0]['data']['_plan_values']['profit'] is not None
    assert records[1]['data']['_source_inputs']['Доупаковка']=='Нет (0 ₽)'
    for sku,cost in [('demo',100),('new-simple',50)]:
        assert float(db.execute('SELECT amount FROM costs WHERE sku=? ORDER BY since DESC',(sku,)).fetchone()[0])==cost


def main():
    exe=ROOT/'dist'/'OzonProfit'/'OzonProfit.exe'
    temp=Path(tempfile.mkdtemp(prefix='ozon-packaged-'))
    path=temp/'profit.db';db=connect(path)
    save_cost(db,'demo','Демо изделие','2026-01-01','12.345')
    import_operations(db,b'fictional-fixture','synthetic.xlsx',[
        dict(id='sale',day='2026-08-01',kind='sale',amount=1000,qty=2,sku='demo',name='Демо изделие'),
        dict(id='fee',day='2026-08-01',kind='commission',amount=-100,qty=0,sku='demo'),
        dict(id='ad',day='2026-08-01',kind='advertising',amount=-50,qty=0,sku=''),
        dict(id='other',day='2026-08-01',kind='service',amount=-20,qty=0,sku=''),
    ])
    from ozon_profit.ad_observations import save as save_ads
    save_ads(db,dict(article='demo',start='2026-08-01',end='2026-08-01',source='diagnostic_v3',
        updated='synthetic',listing_complete=True,eligible=2,received=1,complete=False,jobs=[],
        reports=[dict(campaign='Synthetic report',payment='unknown',rows=[dict(day='2026-08-01',
            clicks='17',toCart='2',expense=None,orders='1',modelOrders=None,views=None)])]))
    import json
    from ozon_profit.seller_api import init_tables
    init_tables(db)
    db.execute('INSERT INTO api_order_snapshots(start,end,payload) VALUES(?,?,?)',('2026-08-01','2026-08-01',json.dumps([
        dict(posting_number='demo-one',status='delivered',order_created_at='2026-08-01T00:00:00Z',products=[dict(offer_id='demo',quantity=1)]),
        dict(posting_number='demo-split-one',parent_posting_number='demo-one',status='delivered',order_created_at='2026-08-01T00:00:00Z',products=[dict(offer_id='demo',quantity=2)]),
        dict(posting_number='demo-split-two',parent_posting_number='demo-one',status='cancelled',order_created_at='2026-08-01T00:00:00Z',products=[dict(offer_id='demo',quantity=1)])])))
    set_setting(db,'tax_base','sales');set_setting(db,'api_on_start','0');set_setting(db,'api_interval','0');db.close()
    env=dict(os.environ,OZON_PROFIT_DATA_DIR=str(temp),OZON_PROFIT_NO_BROWSER='1',PYTHONIOENCODING='utf-8')
    # Windows DPAPI in the same runner identity; no real key or API request.
    credentials.save('123','synthetic-key-not-real',temp/'seller.credentials')
    process,url=launch(exe,env)
    try:
        second=subprocess.run([str(exe)],env=env,timeout=30,capture_output=True)
        if second.returncode:raise RuntimeError('Second launch failed')
        with sync_playwright() as p:
            browser=p.chromium.launch()
            page=browser.new_page(viewport={'width':1440,'height':1100})
            page.goto(url)
            expect(page.get_by_role('heading',name='Ваша прибыль — на одном экране')).to_be_visible(timeout=90000)
            page.get_by_role('combobox',name=re.compile(r'Период$')).click()
            page.get_by_role('option',name='Свои даты',exact=True).click()
            expect(page.get_by_text('765,31 ₽',exact=True).first).to_be_visible()
            expect(page.locator('.st-key-kpi_profit [data-testid="stMetric"]')).to_have_css('background-color','rgb(212, 232, 216)')
            expect(page.get_by_test_id('stSidebar').get_by_text('ХОЧУ! Цацки',exact=True)).to_be_visible()
            expect(page.get_by_test_id('stSidebar').locator('img').first).to_be_visible()
            assert page.request.get(url+'/app/static/fonts/Unbounded.ttf').status==200
            assert page.request.get(url+'/app/static/fonts/Manrope.ttf').status==200

            page.get_by_test_id('stSelectbox').filter(has_text='Динамика').locator('[data-baseweb="select"]').click()
            page.get_by_role('option',name='Реализация покупателям',exact=True).click()
            assert page.get_by_test_id('stException').count()==0
            expect(page.locator('table.ozon-expenses')).to_be_visible()
            page.locator('table.ozon-expenses summary').filter(has_text='Реклама').click()
            expect(page.locator('table.ozon-expenses .child').first).to_be_visible()
            expect(page.get_by_text('Чистая прибыль по артикулу',exact=True)).to_be_visible()
            metrics=page.get_by_test_id('stMetric')
            expect(metrics.filter(has_text=re.compile(r'^Заказано, шт\.')).get_by_test_id('stMetricValue')).to_have_text('4 шт.')
            expect(metrics.filter(has_text=re.compile(r'^Отменено, шт\.')).get_by_test_id('stMetricValue')).to_have_text('1 шт.')
            expect(metrics.filter(has_text=re.compile(r'^ДРР относительно предельной цены')).get_by_test_id('stMetricValue')).to_have_text('Нет данных')
            expect(page.locator('.st-key-kpi_sold_units [data-testid="stMetricValue"]')).to_have_text('2 шт.')
            expect(page.locator('.st-key-kpi_article_sold [data-testid="stMetricValue"]')).to_have_text('2 шт.')
            expect(page.locator('.st-key-kpi_marketplace [data-testid="stMetricValue"]')).to_have_text('12,00 %')
            expect(page.locator('.st-key-kpi_article_marketplace [data-testid="stMetricValue"]')).to_have_text('12,00 %')
            assert page.get_by_role('combobox',name=re.compile(r'Общие расходы по товарам$')).count()==0
            expect(page.get_by_test_id('stExpander').filter(has_text='Рекламные показатели товара · отдельно от финансов')).to_have_count(0)
            for key in ('ordered_units','cancelled_units','article_ordered','article_cancelled'):
                expect(page.locator('.st-key-kpi_'+key+' [data-testid="stMetric"]')).to_have_css('background-color','rgb(242, 243, 245)')
            expect(page.locator('.st-key-kpi_article_ordered [data-testid="stMetricValue"]')).to_have_text('4 шт.')
            expect(page.locator('.st-key-kpi_article_cancelled [data-testid="stMetricValue"]')).to_have_text('1 шт.')
            expect(page.locator('.st-key-kpi_article_limit_drr [data-testid="stMetricValue"]')).to_have_text('Нет данных')
            expect(page.locator('.st-key-kpi_romi [data-testid="stMetricValue"]')).to_have_text('1530,62 %')
            expect(page.locator('.st-key-kpi_article_romi [data-testid="stMetricValue"]')).to_have_text('1530,62 %')
            page.screenshot(path=str(ROOT/'windows-dashboard.png'),full_page=True)
            assert page.get_by_test_id('stSidebar').get_by_text('Реклама',exact=True).count()==0
            sidebar=page.get_by_test_id('stSidebar')
            sidebar.get_by_text('Товары',exact=True).click()
            expect(page.get_by_role('heading',name='Товары и себестоимость')).to_be_visible()
            sidebar.get_by_text('План продаж',exact=True).click()
            page.get_by_role('button',name='Добавить в план',exact=True).click()
            expect(page.get_by_text('Прогноз чистой прибыли',exact=True)).to_be_visible()
            page.get_by_label('Бюджет рекламы с оплатой за клик на весь период, ₽',exact=True).fill('500')
            page.get_by_label('Бюджет рекламы с оплатой за клик на весь период, ₽',exact=True).press('Enter')
            expect(page.get_by_text('18 382,75 ₽',exact=True)).to_be_visible()
            expect(page.get_by_text('Продвижение за заказы',exact=True)).to_be_visible()
            expect(page.get_by_role('heading',name='Полный расчёт прибыли',exact=True)).to_be_visible()
            sidebar.get_by_text('Юнит-экономика',exact=True).click()
            expect(page.get_by_role('heading',name='Юнит-экономика',exact=True)).to_be_visible()
            expect(page.get_by_role('textbox',name='Артикул',exact=True)).to_be_visible()
            expect(page.get_by_text('Подробный калькулятор',exact=True)).to_have_count(0)
            sidebar.get_by_text('План / факт',exact=True).click()
            expect(page.get_by_role('heading',name='План / факт юнит-экономики',exact=True)).to_be_visible()
            sidebar.get_by_text('Настройки',exact=True).click()
            expect(page.get_by_text('Подключён · ключ сохранён и подхватывается автоматически',exact=True)).to_be_visible()
            page.screenshot(path=str(ROOT/'windows-smoke.png'),full_page=True)
            assert page.get_by_test_id('stException').count()==0
            browser.close()
    finally:stop(process)
    db=connect(path)
    assert db.execute('SELECT count(DISTINCT sku) FROM costs').fetchone()[0]==1
    assert db.execute('SELECT count(*) FROM unit_scenarios').fetchone()[0]==0
    assert db.execute('SELECT payload FROM sales_plans WHERE id=1').fetchone()
    db.close()
    process,url=launch(exe,env)
    try:
        with sync_playwright() as p:
            browser=p.chromium.launch();page=browser.new_page()
            page.goto(url)
            expect(page.get_by_role('heading',name='Ваша прибыль — на одном экране')).to_be_visible(timeout=90000)
            page.get_by_test_id('stSidebar').get_by_text('План продаж',exact=True).click()
            expect(page.get_by_text('Прогноз чистой прибыли',exact=True)).to_be_visible()
            expect(page.get_by_label('Бюджет рекламы с оплатой за клик на весь период, ₽',exact=True)).to_have_value(re.compile(r'^500(?:\.0+)?$'))
            page.get_by_test_id('stSidebar').get_by_text('Юнит-экономика',exact=True).click()
            expect(page.get_by_role('heading',name='Юнит-экономика',exact=True)).to_be_visible()
            expect(page.get_by_role('textbox',name='Артикул',exact=True)).to_have_value('')
            assert page.get_by_test_id('stException').count()==0
            browser.close()
    finally:stop(process)
    # A separate December database exercises the new API projection in the .exe.
    sys.path.insert(0,str(ROOT/'tests'))
    from test_december_finance import stage,fixture
    source=stage([fixture()]);seed_forecast_orders(source)
    december=Path(tempfile.mkdtemp(prefix='ozon-december-'))
    db=connect(december/'profit.db');source.backup(db);source.close()
    set_setting(db,'api_on_start','0');set_setting(db,'api_interval','0');db.close()
    dec_env=dict(env,OZON_PROFIT_DATA_DIR=str(december))
    process,url=launch(exe,dec_env)
    try:
        with sync_playwright() as p:
            browser=p.chromium.launch();page=browser.new_page()
            page.goto(url)
            expect(page.get_by_role('heading',name='Ваша прибыль — на одном экране')).to_be_visible(timeout=90000)
            page.get_by_role('combobox',name=re.compile(r'Период$')).click()
            page.get_by_role('option',name='Свои даты',exact=True).click()
            expect(page.locator('.st-key-kpi_sold_units [data-testid="stMetricValue"]')).to_have_text('1 шт.')
            expect(page.locator('.st-key-kpi_revenue [data-testid="stMetricValue"]')).to_have_text('780,95 ₽')
            expect(page.locator('.st-key-kpi_profit [data-testid="stMetricValue"]')).to_have_text('801,86 ₽')
            expect(page.locator('table.ozon-expenses').get_by_text('Пересчёт стоимости услуг Ozon',exact=True)).to_be_visible()
            assert page.get_by_test_id('stException').count()==0
            page.screenshot(path=str(ROOT/'windows-december.png'),full_page=True)
            verify_compact(page,december)
            verify_forecast(page)
            verify_forecast_without_plan(page,december)
            verify_cuff_buyout_costs(page,december)
            browser.close()
    finally:stop(process)
    from ozon_profit import unit_store
    db=connect(december/'profit.db');records=unit_store.list_scenarios(db)
    verify_persisted_forecast_units(db)
    db.close()
    # Reopen the real executable: the source choices and costs must survive.
    process,url=launch(exe,dec_env)
    try:
        with sync_playwright() as p:
            browser=p.chromium.launch();page=browser.new_page()
            page.goto(url)
            expect(page.get_by_role('heading',name='Ваша прибыль — на одном экране')).to_be_visible(timeout=90000)
            page.get_by_test_id('stSidebar').get_by_text('Юнит-экономика',exact=True).click()
            selector=page.get_by_test_id('stSelectbox').filter(has_text='Сохранённый план')
            selector.locator('[data-baseweb="select"]').click()
            page.get_by_role('option',name='demo · вариант 1',exact=True).click()
            expect(page.get_by_role('textbox',name='Артикул',exact=True)).to_have_value('demo')
            scheme=page.get_by_test_id('stSelectbox').filter(has=page.get_by_text('Схема',exact=True))
            expect(scheme).to_contain_text('FBO ПВЗ')
            expect(page.get_by_label('Себестоимость, ₽',exact=True)).to_have_value(re.compile(r'^100(?:\.0+)?$'))
            assert page.get_by_test_id('stException').count()==0
            browser.close()
    finally:stop(process)
    print('Bundled December API components: revenue, units, profit and service recalculation verified.')
    print('Bundled app: all six screens, DPAPI credential reload, single instance and plan and unit scenario persistence, independent tariff planning, P&L recalculation, 36-field Excel roundtrip, five dropdown lists, persisted plan conditions and article cost synchronization verified.')

if __name__=='__main__':
    try:
        main()
        summary=os.environ.get('GITHUB_STEP_SUMMARY')
        if summary:Path(summary).write_text('## Windows packaged app verified\n\nAll six screens, DPAPI reload, single instance, and persisted sales plan and unit scenario passed. Synthetic data only.\n',encoding='utf-8')
    except Exception:
        summary=os.environ.get('GITHUB_STEP_SUMMARY')
        if summary:Path(summary).write_text('## Windows packaged app failed\n\n```text\n'+traceback.format_exc()+'\n```\n',encoding='utf-8')
        raise
