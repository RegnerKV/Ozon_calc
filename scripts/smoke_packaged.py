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


def seed_order_amounts(db):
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


def verify_order_amounts(page,folder):
    """Buyer-price total, tiered estimates, partial totals and unchanged actuals."""
    import json
    from copy import deepcopy
    from ozon_profit import ordered_amounts
    sidebar=page.get_by_test_id('stSidebar');sidebar.get_by_text('Обзор',exact=True).click()
    page.get_by_role('combobox',name=re.compile(r'Период$')).click()
    page.get_by_role('option',name='Свои даты',exact=True).click()
    expect(page.locator('.st-key-kpi_ordered_amount_low [data-testid="stMetricValue"]')).to_have_text('900,00 ₽',timeout=30000)
    expect(page.locator('.st-key-kpi_ordered_amount_high [data-testid="stMetricValue"]')).to_have_text('0,00 ₽')
    expect(page.locator('.st-key-kpi_ordered_amount_total [data-testid="stMetricValue"]')).to_have_text('900,00 ₽')
    assert page.get_by_role('heading',name='Если все оставшиеся товары выкупят',exact=True).count()==0
    db=connect(folder/'profit.db')
    before=[tuple(r) for r in db.execute('SELECT * FROM operations ORDER BY id')]
    costs=[tuple(r) for r in db.execute('SELECT * FROM costs ORDER BY sku,since')]
    snapshot=db.execute('SELECT id,payload FROM api_order_snapshots ORDER BY id DESC LIMIT 1').fetchone()
    orders=json.loads(snapshot[1]);template=next(p for p in orders if p['posting_number']=='open-forecast')
    for number,sku,quantity,buyer,seller,currency,scheme in [
        ('amount-boundary',5001,2,'300','600','RUB','fbs'),
        ('amount-above',5002,2,'300.01','600.02','RUB','fbs'),
        ('amount-foreign',5003,2,'20','1400','BYN','fbs'),
        ('amount-low-estimate',5006,2,None,'300','RUB','fbs'),
        ('amount-fbo',5004,1,None,'2000','RUB','fbo'),
        ('amount-unknown',5005,1,None,None,'RUB','fbs')]:
        p=deepcopy(template);p.update(posting_number=number,schema=scheme)
        p['products'][0].update(sku=sku,offer_id=number,quantity=quantity)
        f=p['forecast_data']['products'][0];f.update(product_id=sku,price=seller,customer_price={'amount':buyer,'currency':currency} if buyer is not None else None,currency_code='RUB')
        orders.append(p);db.execute('INSERT INTO api_postings VALUES(?,?,?,?)',(number,scheme,p['status'],json.dumps(p)))
    db.execute('UPDATE api_order_snapshots SET payload=? WHERE id=?',(json.dumps(orders),snapshot[0]))
    db.execute('CREATE TABLE IF NOT EXISTS order_price_details(posting TEXT,ozon_sku TEXT,payload TEXT NOT NULL,PRIMARY KEY(posting,ozon_sku))')
    db.execute('INSERT INTO order_price_details VALUES(?,?,?)',('amount-fbo','5004',json.dumps(dict(product_id=5004,customer_price=250,customer_currency_code='RUB',price=2000,currency_code='RUB'))));db.commit();db.close()
    sidebar.get_by_text('Товары',exact=True).click()
    expect(page.get_by_role('heading',name='Товары и себестоимость',exact=True)).to_be_visible(timeout=30000)
    expect(page.locator('[data-testid="stApp"][data-test-script-state="notRunning"]')).to_be_visible(timeout=30000)
    sidebar.get_by_text('Обзор',exact=True).click()
    page.get_by_role('combobox',name=re.compile(r'Период$')).click();page.get_by_role('option',name='Свои даты',exact=True).click()
    expect(page.locator('.st-key-kpi_ordered_amount_low [data-testid="stMetricValue"]')).to_have_text('2 248,00 ₽',timeout=30000)
    expect(page.locator('.st-key-kpi_ordered_amount_high [data-testid="stMetricValue"]')).to_have_text('2 000,02 ₽')
    expect(page.locator('.st-key-kpi_ordered_amount_total [data-testid="stMetricValue"]')).to_have_text('4 248,02 ₽')
    expect(page.get_by_text(re.compile('Это не все заказы: показана только собранная сумма'))).to_be_visible()
    expect(page.get_by_text(re.compile('2 шт. — предельная цена минус 17% соинвеста; 2 шт. — предельная цена минус 50% соинвеста'))).to_be_visible()
    expect(page.locator('.st-key-kpi_profit [data-testid="stMetricValue"]')).to_have_text('801,86 ₽')
    expect(page.locator('[data-testid="stApp"][data-test-script-state="notRunning"]')).to_be_visible(timeout=30000)
    panel=page.get_by_test_id('stExpander').filter(has=page.locator('summary',has_text='Состав суммы заказов и оценочные цены'))
    panel.locator('summary').click();expect(panel.get_by_test_id('stDataFrame')).to_be_visible()
    db=connect(folder/'profit.db');r=ordered_amounts.report(db,'2026-12-01','2026-12-02')
    assert r['priced']==15 and r['quantity']==16 and r['estimates']=={17:2,50:2} and not r['complete']
    assert [tuple(x) for x in db.execute('SELECT * FROM operations ORDER BY id')]==before
    assert [tuple(x) for x in db.execute('SELECT * FROM costs ORDER BY sku,since')]==costs
    db.close();page.locator('.st-key-kpi_ordered_amount_low').scroll_into_view_if_needed()
    page.screenshot(path=str(ROOT/'windows-order-amounts.png'),full_page=True)
    assert page.get_by_test_id('stException').count()==0


def verify_four_sections(page):
    sidebar=page.get_by_test_id('stSidebar')
    for label in ('Обзор','Товары','План продаж','Настройки'):
        expect(sidebar.get_by_text(label,exact=True)).to_be_visible()
    assert sidebar.get_by_text('Юнит-экономика',exact=True).count()==0
    assert sidebar.get_by_text('План / факт',exact=True).count()==0


def seed_archived_units(db):
    import json
    from ozon_profit import unit_store
    unit_store.init(db)
    for article,price in [('demo',1000),('new-simple',200)]:
        data=dict(B=article,N=price,P=999,I=.5,archived_fixture='kept')
        db.execute('INSERT INTO unit_scenarios(sku,payload) VALUES(?,?)',(article,json.dumps(data)))
    db.commit()


def verify_archived_units(db):
    import json
    records=[(r[0],json.loads(r[1])) for r in db.execute('SELECT sku,payload FROM unit_scenarios ORDER BY id')]
    assert {sku for sku,data in records}=={'demo','new-simple'} and len(records)==2
    assert all(data['P']==999 and data['archived_fixture']=='kept' for sku,data in records)
    assert db.execute("SELECT amount FROM costs WHERE sku='demo' ORDER BY since DESC").fetchone()[0]=='100'
    assert not db.execute("SELECT 1 FROM operations WHERE id LIKE 'open-forecast%'").fetchone()


def choose_december(page,end='31.12.2026'):
    page.get_by_test_id('stSidebar').get_by_text('Обзор',exact=True).click()
    page.get_by_role('combobox',name=re.compile(r'Период$')).click()
    page.get_by_role('option',name='Свои даты',exact=True).click()
    for label,value in [('С','01.12.2026'),('По',end)]:
        widget=page.get_by_test_id('stDateInput').filter(has=page.get_by_text(label,exact=True)).locator('input')
        widget.fill(value);widget.press('Enter')
    page.get_by_role('heading',name='Ваша прибыль — на одном экране',exact=True).click()
    expect(page.locator('[data-testid="stApp"][data-test-script-state="notRunning"]')).to_be_visible(timeout=30000)


def verify_pinned_scroll(page,columns):
    """Observe real pinned headers through repeated horizontal scrolls."""
    frame=next(f for f in page.frames if '/component/st_aggrid.' in f.url)
    for width in (1280,1600):
        page.set_viewport_size(dict(width=width,height=1200))
        samples=frame.evaluate('''async()=>{
            const scroller=document.querySelector('.ag-body-horizontal-scroll-viewport');
            const samples=[];
            for(let i=0;i<24;i++){
                scroller.scrollLeft=i%2?99999:0;
                await new Promise(resolve=>setTimeout(resolve,80));
                samples.push(Array.from(document.querySelectorAll('.ag-pinned-left-header .ag-header-cell')).map(e=>[e.getAttribute('col-id'),Math.round(e.getBoundingClientRect().x),Math.round(e.getBoundingClientRect().width)]));
            }
            return samples;
        }''')
        for sample in samples:
            assert [col[0] for col in sample]==columns,repr(samples)
            assert sample==samples[0],repr(samples)
    return frame


def verify_result_categories(page,folder,reopened=False):
    import json
    from ozon_profit.core import get_setting
    choose_december(page)
    expect(page.locator('.st-key-kpi_profit [data-testid="stMetricValue"]')).to_have_text('692,00 ₽')
    grid=page.frame_locator('iframe[title="st_aggrid.AgGrid.agGrid"]')
    def saved(view,column,pinned,width=None):
        for _ in range(100):
            db=connect(folder/'profit.db');state=json.loads(get_setting(db,'dashboard_columns_v1:'+view,'[]'));db.close()
            if any(row['colId']==column and row['pinned']==pinned and (width is None or abs(row.get('width',0)-width)<1) for row in state):return
            time.sleep(.1)
        raise AssertionError('Column state was not saved: '+repr((view,column,pinned,state)))
    if not reopened:
        for column in ('Артикул','Заказано, шт.','Продано, шт.'):
            grid.get_by_role('button',name='Закрепить слева: '+column,exact=True).click()
            expect(grid.locator('.ag-pinned-left-header [col-id="'+column+'"]')).to_be_visible();saved('products',column,'left')
        verify_pinned_scroll(page,['Артикул','Заказано, шт.','Продано, шт.'])
        expect(grid.locator('.ag-center-cols-container [row-id="0"] [col-id="Чистая прибыль за единицу, ₽"]')).to_have_text('9,25')
        expect(page.locator('.st-key-kpi_article_sold_unit_profit [data-testid="stMetricValue"]')).to_have_text('9,25 ₽')
        column=grid.locator('.ag-pinned-left-header [col-id="Заказано, шт."]')
        original_width=column.bounding_box()['width'];handle=column.locator('.ag-header-cell-resize').bounding_box()
        x=handle['x']+handle['width']/2;y=handle['y']+handle['height']/2
        page.mouse.move(x,y);page.mouse.down();page.mouse.move(x+35,y,steps=6);page.mouse.up()
        saved('products','Заказано, шт.','left',original_width+35)
        verify_pinned_scroll(page,['Артикул','Заказано, шт.','Продано, шт.'])
        page.get_by_text('По категориям',exact=True).click()
        page.get_by_role('combobox',name=re.compile(r'Посмотреть категорию$')).click()
        page.get_by_role('option',name='кафф',exact=True).click()
        for key,value in [('ordered','12 шт.'),('sold','5 шт.'),('cancelled','2 шт.'),('returned','1 шт.'),('profit','399,50 ₽'),('costs','150,00 ₽'),('sold_unit_profit','79,90 ₽')]:
            expect(page.locator('.st-key-kpi_category_'+key+' [data-testid="stMetricValue"]')).to_have_text(value)
        grid.get_by_role('button',name='Закрепить слева: Заказано, шт.',exact=True).click()
        expect(grid.locator('.ag-pinned-left-header [col-id="Заказано, шт."]')).to_be_visible();saved('categories','Заказано, шт.','left')
        expect(grid.locator('.ag-pinned-left-cols-container [row-id="0"] [col-id="Заказано, шт."]')).to_have_text('12')
        for column in ('Категория','Продано, шт.'):
            grid.get_by_role('button',name='Закрепить слева: '+column,exact=True).click();saved('categories',column,'left')
        verify_pinned_scroll(page,['Категория','Заказано, шт.','Продано, шт.'])
        expect(grid.locator('.ag-center-cols-container [row-id="0"] [col-id="Чистая прибыль за единицу, ₽"]')).to_have_text('79,9')
        page.reload();expect(page.get_by_role('heading',name='Ваша прибыль — на одном экране')).to_be_visible(timeout=90000);choose_december(page)
        expect(page.get_by_role('heading',name='Результат по категориям')).to_be_visible()
        expect(grid.locator('.ag-pinned-left-header [col-id="Заказано, шт."]')).to_be_visible()
        verify_pinned_scroll(page,['Категория','Заказано, шт.','Продано, шт.'])
        page.get_by_text('По товарам',exact=True).click();expect(grid.locator('.ag-pinned-left-header [col-id="Артикул"]')).to_be_visible()
        assert abs(grid.locator('.ag-pinned-left-header [col-id="Заказано, шт."]').bounding_box()['width']-(original_width+35))<1
        page.get_by_test_id('stSidebar').get_by_text('Товары',exact=True).click()
        expect(page.get_by_role('heading',name='Товары и себестоимость')).to_be_visible();choose_december(page)
        expect(grid.locator('.ag-pinned-left-header [col-id="Артикул"]')).to_be_visible()
        page.get_by_text('По категориям',exact=True).click()
        page.get_by_role('combobox',name=re.compile(r'Посмотреть категорию$')).click();page.get_by_role('option',name='новинка',exact=True).click()
        expect(page.locator('.st-key-kpi_category_ordered [data-testid="stMetricValue"]')).to_have_text('2 шт.')
        expect(page.locator('.st-key-kpi_category_sold [data-testid="stMetricValue"]')).to_have_text('Нет данных')
        expect(page.locator('.st-key-kpi_category_sold_unit_profit [data-testid="stMetricValue"]')).to_have_text('Нет данных')
        page.get_by_role('combobox',name=re.compile(r'Посмотреть категорию$')).click();page.get_by_role('option',name='кафф',exact=True).click()
        page.locator('iframe[title="st_aggrid.AgGrid.agGrid"]').scroll_into_view_if_needed()
        page.screenshot(path=str(ROOT/'windows-categories.png'),full_page=True)
    else:
        expect(page.get_by_role('heading',name='Результат по категориям')).to_be_visible()
        expect(grid.locator('.ag-pinned-left-header [col-id="Заказано, шт."]')).to_be_visible()
        verify_pinned_scroll(page,['Категория','Заказано, шт.','Продано, шт.'])
        grid.get_by_role('button',name='Открепить: Заказано, шт.',exact=True).click();saved('categories','Заказано, шт.',None)
        page.reload();expect(page.get_by_role('heading',name='Ваша прибыль — на одном экране')).to_be_visible(timeout=90000);choose_december(page)
        expect(grid.locator('.ag-pinned-left-header [col-id="Заказано, шт."]')).to_have_count(0)
    assert page.get_by_test_id('stException').count()==0


def verify_manual_costs(page,folder):
    import json
    from decimal import Decimal as D
    from ozon_profit.core import calculate
    verify_four_sections(page)
    db=connect(folder/'profit.db')
    before=[tuple(r) for r in db.execute('SELECT * FROM operations ORDER BY id')]
    archive=[tuple(r) for r in db.execute('SELECT * FROM unit_scenarios ORDER BY id')]
    assert all(r[0]=='25' for r in db.execute("SELECT amount FROM costs WHERE since='2026-12-10'"))
    db.close()
    page.get_by_test_id('stSidebar').get_by_text('Товары',exact=True).click()
    panel=page.get_by_test_id('stExpander').filter(has=page.locator('summary',has_text='Добавить товар вручную'))
    panel.locator('summary').click()
    for sku in ('кафф_рыба','кафф_юнит'):
        panel.get_by_label('Артикул Ozon',exact=True).fill(sku)
        panel.get_by_label('Название изделия',exact=True).fill(sku)
        panel.get_by_label('Стоимость с упаковкой, ₽',exact=True).fill('30')
        date_input=panel.get_by_test_id('stDateInput').get_by_role('textbox')
        date_input.fill('01.12.2026');date_input.press('Enter')
        panel.get_by_role('button',name='Сохранить',exact=True).click()
        expect(panel.get_by_text('Товар сохранён',exact=True)).to_be_visible()
        expect(page.locator('[data-testid="stApp"][data-test-script-state="notRunning"]')).to_be_visible(timeout=30000)
    choose_december(page)
    expect(page.locator('.st-key-kpi_costs [data-testid="stMetricValue"]')).to_have_text('120,00 ₽',timeout=30000)
    expect(page.locator('.st-key-kpi_profit [data-testid="stMetricValue"]')).to_have_text('264,00 ₽')
    db=connect(folder/'profit.db')
    assert calculate(db,'2026-11-30','2026-11-30')['costs']==D(50)
    assert all(r[0]=='30' for r in db.execute("SELECT amount FROM costs WHERE since>='2026-12-01'"))
    assert [tuple(r) for r in db.execute('SELECT * FROM operations ORDER BY id')]==before
    assert [tuple(r) for r in db.execute('SELECT * FROM unit_scenarios ORDER BY id')]==archive
    assert not db.execute("SELECT 1 FROM settings WHERE key='unit_cost_sync_v1'").fetchone()
    db.close();page.locator('.st-key-kpi_costs').scroll_into_view_if_needed();page.screenshot(path=str(ROOT/'windows-costs.png'),full_page=True)
    assert page.get_by_test_id('stException').count()==0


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
            verify_four_sections(page)
            sidebar.get_by_text('Настройки',exact=True).click()
            expect(page.get_by_text('Подключён · ключ сохранён и подхватывается автоматически',exact=True)).to_be_visible()
            page.screenshot(path=str(ROOT/'windows-smoke.png'),full_page=True)
            assert page.get_by_test_id('stException').count()==0
            browser.close()
    finally:stop(process)
    db=connect(path)
    assert db.execute('SELECT count(DISTINCT sku) FROM costs').fetchone()[0]==1
    assert not db.execute("SELECT 1 FROM sqlite_master WHERE name='unit_scenarios'").fetchone()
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
            verify_four_sections(page)
            assert page.get_by_test_id('stException').count()==0
            browser.close()
    finally:stop(process)
    # A separate December database exercises the new API projection in the .exe.
    sys.path.insert(0,str(ROOT/'tests'))
    from test_december_finance import stage,fixture
    source=stage([fixture()]);seed_order_amounts(source)
    december=Path(tempfile.mkdtemp(prefix='ozon-december-'))
    db=connect(december/'profit.db');source.backup(db);source.close()
    set_setting(db,'api_on_start','0');set_setting(db,'api_interval','0');seed_archived_units(db);db.close()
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
            verify_order_amounts(page,december)
            browser.close()
    finally:stop(process)
    from ozon_profit import unit_store
    db=connect(december/'profit.db');records=unit_store.list_scenarios(db)
    verify_archived_units(db)
    db.close()
    # Reopen the real executable: the source choices and costs must survive.
    process,url=launch(exe,dec_env)
    try:
        with sync_playwright() as p:
            browser=p.chromium.launch();page=browser.new_page()
            page.goto(url)
            expect(page.get_by_role('heading',name='Ваша прибыль — на одном экране')).to_be_visible(timeout=90000)
            verify_four_sections(page)
            choose_december(page,'04.12.2026')
            expect(page.locator('.st-key-kpi_costs [data-testid="stMetricValue"]')).to_have_text('100,00 ₽')
            assert page.get_by_test_id('stException').count()==0
            browser.close()
    finally:stop(process)
    # Manual product corrections must override later dates and survive reopen.
    from test_product_costs import seed as seed_manual_costs
    cost_folder=Path(tempfile.mkdtemp(prefix='ozon-costs-'))
    db=connect(cost_folder/'profit.db');seed_manual_costs(db)
    set_setting(db,'api_on_start','0');set_setting(db,'api_interval','0');db.close()
    cost_env=dict(env,OZON_PROFIT_DATA_DIR=str(cost_folder))
    process,url=launch(exe,cost_env)
    try:
        with sync_playwright() as p:
            browser=p.chromium.launch();page=browser.new_page(viewport={'width':1440,'height':1100});page.goto(url)
            expect(page.get_by_role('heading',name='Ваша прибыль — на одном экране')).to_be_visible(timeout=90000)
            verify_manual_costs(page,cost_folder);browser.close()
    finally:stop(process)
    process,url=launch(exe,cost_env)
    try:
        with sync_playwright() as p:
            browser=p.chromium.launch();page=browser.new_page();page.goto(url)
            expect(page.get_by_role('heading',name='Ваша прибыль — на одном экране')).to_be_visible(timeout=90000)
            choose_december(page)
            expect(page.locator('.st-key-kpi_costs [data-testid="stMetricValue"]')).to_have_text('120,00 ₽')
            expect(page.locator('.st-key-kpi_profit [data-testid="stMetricValue"]')).to_have_text('264,00 ₽')
            verify_four_sections(page);browser.close()
    finally:stop(process)
    # Category totals and actual grid events must work in the bundled frontend.
    from test_category_metrics import seed_categories
    category_folder=Path(tempfile.mkdtemp(prefix='ozon-categories-'))
    db=connect(category_folder/'profit.db');seed_categories(db)
    category_operations=[tuple(r) for r in db.execute('SELECT * FROM operations ORDER BY id')]
    category_costs=[tuple(r) for r in db.execute('SELECT * FROM costs ORDER BY sku,since')];db.close()
    category_env=dict(env,OZON_PROFIT_DATA_DIR=str(category_folder))
    for reopened in (False,True):
        process,url=launch(exe,category_env)
        try:
            with sync_playwright() as p:
                browser=p.chromium.launch();page=browser.new_page(viewport={'width':1600,'height':1200});page.goto(url)
                expect(page.get_by_role('heading',name='Ваша прибыль — на одном экране')).to_be_visible(timeout=90000)
                verify_result_categories(page,category_folder,reopened);browser.close()
        finally:stop(process)
    db=connect(category_folder/'profit.db')
    assert [tuple(r) for r in db.execute('SELECT * FROM operations ORDER BY id')]==category_operations
    assert [tuple(r) for r in db.execute('SELECT * FROM costs ORDER BY sku,since')]==category_costs
    db.close()
    print('Bundled categories: unchanged store profit, profit per sold unit, multiple stable pins during horizontal scrolling at two widths, manual width and pin/unpin persistence after refresh, navigation and EXE restart verified.')
    print('Bundled product cost correction: December 30 RUB, old November 25 RUB, unchanged operations and archived unit data, restart verified.')
    print('Bundled December API components: revenue, units, profit and service recalculation verified.')
    print('Bundled app: all four screens, DPAPI credential reload, single instance sales plan persistence, buyer-price bands and estimates, archived unit preservation and manual product cost synchronization verified.')

if __name__=='__main__':
    try:
        main()
        summary=os.environ.get('GITHUB_STEP_SUMMARY')
        if summary:Path(summary).write_text('## Windows packaged app verified\n\nAll four screens, DPAPI reload, single instance, and persisted sales plan and unit scenario passed. Synthetic data only.\n',encoding='utf-8')
    except Exception:
        summary=os.environ.get('GITHUB_STEP_SUMMARY')
        if summary:Path(summary).write_text('## Windows packaged app failed\n\n```text\n'+traceback.format_exc()+'\n```\n',encoding='utf-8')
        raise
