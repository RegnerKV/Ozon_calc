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
    sidebar=page.get_by_test_id('stSidebar')
    sidebar.get_by_text('Юнит-экономика',exact=True).click()
    expect(page.get_by_role('heading',name='Юнит-экономика',exact=True)).to_be_visible()
    panel=page.get_by_test_id('stExpander').filter(has_text='Excel: загрузить или скачать')
    panel.locator('summary').click()
    with page.expect_download() as downloaded:
        page.get_by_role('button',name='Скачать простой шаблон',exact=True).click()
    target=temp/'simple-template.xlsx';downloaded.value.save_as(target)
    book=load_workbook(target);sheet=book['Товары']
    assert sheet.max_column==4
    assert [c.value for c in sheet[1]]==['Артикул','Предельная цена, ₽','Соинвест, %','Себестоимость, ₽']
    for i,values in enumerate([['demo',1000,50,100],['new-simple',200,25,50],[None,None,None,62]],2):
        for j,value in enumerate(values,1):sheet.cell(i,j).value=value
    filled=temp/'simple-filled.xlsx';book.save(filled)
    panel.locator('input[type="file"]').set_input_files(filled)
    expect(page.get_by_text('Есть строки без артикула: 1. Они не будут записаны. Дополните их отдельно; остальные товары можно сохранить.',exact=True)).to_be_visible()
    page.get_by_role('button',name='Сохранить 2 товаров из файла',exact=True).click()
    expect(page.get_by_text('Сохранено товаров: 2. Себестоимость обновлена с выбранной даты. Без артикула осталось строк: 1.',exact=True)).to_be_visible()
    sidebar.get_by_text('План / факт',exact=True).click()
    expect(page.get_by_role('heading',name='План / факт юнит-экономики',exact=True)).to_be_visible()
    with page.expect_download() as downloaded:
        page.get_by_role('button',name='Скачать сравнение Excel',exact=True).click()
    output=temp/'comparison.xlsx';downloaded.value.save_as(output)
    comparison=load_workbook(output,data_only=True)['План и факт']
    assert comparison['B3'].value==500 and comparison['C3'].value==780.95
    assert page.get_by_test_id('stException').count()==0
    page.screenshot(path=str(ROOT/'windows-unit-comparison.png'),full_page=True)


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
            page.get_by_text('Свои даты',exact=True).click()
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
            page.get_by_text('Подробный калькулятор',exact=True).click()
            expect(page.locator('.st-key-kpi_unit_profit')).to_have_count(0)
            page.get_by_role('button',name='Открыть пример шаблона',exact=True).click()
            expect(page.locator('.st-key-kpi_unit_profit [data-testid="stMetricValue"]')).to_have_text('296 830,73 ₽')
            expect(page.locator('.st-key-kpi_unit_roi [data-testid="stMetricValue"]')).to_have_text('53,10 %')
            article=page.get_by_role('textbox',name='Артикул (вписываем вручную)',exact=True)
            article.fill('unit-demo');article.press('Enter')
            page.get_by_role('button',name='Сохранить товар',exact=True).click()
            expect(page.get_by_text('Сохранён сценарий №1',exact=True)).to_be_visible()
            page.screenshot(path=str(ROOT/'windows-unit.png'),full_page=True)
            # Download the app's template, fill two rows and import through the EXE.
            from io import BytesIO
            from openpyxl import load_workbook
            from ozon_profit import unit_io
            from ozon_profit.unit_inputs import examples as unit_examples
            excel=page.get_by_test_id('stExpander').filter(has_text='Excel: шаблон, загрузка и выгрузка')
            excel.locator('summary').click()
            with page.expect_download() as downloaded:
                page.get_by_role('button',name='Скачать Excel-шаблон',exact=True).click()
            template_path=temp/'unit-template.xlsx';downloaded.value.save_as(template_path)
            book=load_workbook(template_path);sheet=book['Товары'];names=unit_io.columns()
            for index,data in enumerate(unit_examples()[:2],2):
                data.update(B='unit-bulk-'+str(index),P=index*11.11)
                row=unit_io.to_row(data)
                for column,name in enumerate(names,1):sheet.cell(index,column).value=row.get(name)
            import_path=temp/'unit-filled.xlsx';book.save(import_path)
            excel.locator('input[type="file"]').set_input_files(import_path)
            expect(page.get_by_text(re.compile(r'^К загрузке: 2 товаров'))).to_be_visible()
            page.get_by_role('button',name='Загрузить товары из Excel',exact=True).click()
            expect(page.get_by_text('Сохранено товаров / сценариев: 2. Указанная себестоимость обновлена в «Товарах».',exact=True)).to_be_visible()
            # Reimport updates the same articles instead of duplicating them.
            page.get_by_role('button',name='Загрузить товары из Excel',exact=True).click()
            page.get_by_test_id('stRadio').filter(has_text='Добавление и просмотр').get_by_text('Таблица товаров',exact=True).click()
            expect(page.get_by_role('heading',name='Юнит-экономика по всем товарам',exact=True)).to_be_visible()
            with page.expect_download() as downloaded:
                page.get_by_role('button',name='Выгрузить юнит-экономику в Excel',exact=True).click()
            export_path=temp/'unit-all.xlsx';downloaded.value.save_as(export_path)
            output=load_workbook(export_path,data_only=True)
            assert output['Товары'].max_row==4 and output['Результаты'].max_row==4
            assert {output['Товары'].cell(i,2).value for i in range(2,5)}=={'unit-demo','unit-bulk-2','unit-bulk-3'}
            page.screenshot(path=str(ROOT/'windows-unit-table.png'),full_page=True)
            sidebar.get_by_text('Настройки',exact=True).click()
            expect(page.get_by_text('Подключён · ключ сохранён и подхватывается автоматически',exact=True)).to_be_visible()
            page.screenshot(path=str(ROOT/'windows-smoke.png'),full_page=True)
            assert page.get_by_test_id('stException').count()==0
            browser.close()
    finally:stop(process)
    db=connect(path)
    assert db.execute('SELECT count(DISTINCT sku) FROM costs').fetchone()[0]==4
    assert db.execute('SELECT count(*) FROM unit_scenarios').fetchone()[0]==3
    assert db.execute("SELECT amount FROM costs WHERE sku='unit-bulk-2' ORDER BY since DESC").fetchone()[0]=='22.22'
    assert db.execute('SELECT payload FROM sales_plans WHERE id=1').fetchone()
    assert db.execute('SELECT sku FROM unit_scenarios WHERE id=1').fetchone()[0]=='unit-demo'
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
            page.get_by_text('Подробный калькулятор',exact=True).click()
            page.get_by_test_id('stSelectbox').filter(has_text='Сохранённый товар / сценарий').locator('[data-baseweb="select"]').click()
            page.get_by_role('option',name='unit-demo · №1',exact=True).click()
            expect(page.get_by_role('textbox',name='Артикул (вписываем вручную)',exact=True)).to_have_value('unit-demo')
            expect(page.locator('.st-key-kpi_unit_profit [data-testid="stMetricValue"]')).to_have_text('296 830,73 ₽')
            # Clearing a required saved value must remove the old result.
            tax=page.get_by_label('Налоговая ставка · %',exact=True)
            page.get_by_test_id('stExpander').filter(has_text='Налог и НДС — плановые предположения').locator('summary').click()
            tax.fill('');tax.press('Enter')
            expect(page.locator('.st-key-kpi_unit_profit')).to_have_count(0)
            assert page.get_by_test_id('stException').count()==0
            browser.close()
    finally:stop(process)
    # A separate December database exercises the new API projection in the .exe.
    sys.path.insert(0,str(ROOT/'tests'))
    from test_december_finance import stage,fixture
    source=stage([fixture()])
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
            page.get_by_text('Свои даты',exact=True).click()
            expect(page.locator('.st-key-kpi_sold_units [data-testid="stMetricValue"]')).to_have_text('1 шт.')
            expect(page.locator('.st-key-kpi_revenue [data-testid="stMetricValue"]')).to_have_text('780,95 ₽')
            expect(page.locator('.st-key-kpi_profit [data-testid="stMetricValue"]')).to_have_text('801,86 ₽')
            expect(page.locator('table.ozon-expenses').get_by_text('Пересчёт стоимости услуг Ozon',exact=True)).to_be_visible()
            assert page.get_by_test_id('stException').count()==0
            page.screenshot(path=str(ROOT/'windows-december.png'),full_page=True)
            verify_compact(page,temp)
            browser.close()
    finally:stop(process)
    print('Bundled December API components: revenue, units, profit and service recalculation verified.')
    print('Bundled app: all six screens, DPAPI credential reload, single instance and plan and unit scenario persistence, Excel roundtrip and article cost synchronization verified.')

if __name__=='__main__':
    try:
        main()
        summary=os.environ.get('GITHUB_STEP_SUMMARY')
        if summary:Path(summary).write_text('## Windows packaged app verified\n\nAll six screens, DPAPI reload, single instance, and persisted sales plan and unit scenario passed. Synthetic data only.\n',encoding='utf-8')
    except Exception:
        summary=os.environ.get('GITHUB_STEP_SUMMARY')
        if summary:Path(summary).write_text('## Windows packaged app failed\n\n```text\n'+traceback.format_exc()+'\n```\n',encoding='utf-8')
        raise
