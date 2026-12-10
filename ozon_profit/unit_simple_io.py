"""Four manual inputs; existing 84-column and external multi-item formats remain readable."""
from io import BytesIO
from zipfile import ZipFile,BadZipFile
from openpyxl import Workbook,load_workbook
from . import unit_io
from .unit_economics import dec
from .unit_simple import MANUAL,buyer_price,parameters

HEADERS=list(MANUAL.values())


def template(records=()):
    book=Workbook();sheet=book.active;sheet.title='Товары';sheet.append(HEADERS)
    for record in records:
        data=parameters(record.get('data',record))
        sheet.append([data.get('B'),data.get('N'),float(dec(data['I'])*100) if data.get('I') is not None else None,data.get('P')])
    if not records:
        for _ in range(50):sheet.append([None]*4)
    for row in sheet.iter_rows(min_row=2):row[0].number_format='@'
    help_sheet=book.create_sheet('Как заполнить');help_sheet.append(['Поле','Описание'])
    for row in [
        ['Артикул','Точный артикул продавца из Ozon. Название дашборд подставит из каталога.'],
        ['Предельная цена, ₽','Ваша плановая цена до соинвеста.'],
        ['Соинвест, %','Вводите 50 для 50%. Цена покупателя вычисляется автоматически: предельная × (1 − соинвест / 100).'],
        ['Себестоимость, ₽','Ваша стоимость одной штуки. Пустое поле не обнуляет текущую стоимость товара.'],
        ['Автоматически','Исторические комиссии и расходы берутся из загруженных данных Ozon по артикулу; в плане это оценка по выбранной истории, не обещание будущего тарифа.'],
        ['Если нет данных','Пустые поля сохраняются как отсутствующие. Для новых товаров без истории дополнительные плановые расходы можно задать в дашборде.'],
        ['Сохранение','После загрузки выберите дату действия себестоимости. Обновление выполняется по артикулу.'],
    ]:help_sheet.append(row)
    return unit_io._finish(book)


def scan(content):
    if len(content)>10*1024*1024:raise ValueError('Размер Excel-файла должен быть до 10 МБ.')
    try:
        with ZipFile(BytesIO(content)) as z:
            if sum(v.file_size for v in z.infolist())>60*1024*1024:raise ValueError('Слишком большой распакованный файл.')
        book=load_workbook(BytesIO(content),read_only=True,data_only=False)
        cached=load_workbook(BytesIO(content),read_only=True,data_only=True)
    except (OSError,BadZipFile,KeyError) as exc:raise ValueError('Не удалось открыть XLSX.') from exc
    try:
        name='Товары' if 'Товары' in book.sheetnames else 'Шаблон' if 'Шаблон' in book.sheetnames else None
        if name is None:raise ValueError('Нужен лист «Товары» или «Шаблон».')
        sheet=book[name]
        if sheet.max_row>5001 or sheet.max_column>150:raise ValueError('Поддерживается до 5000 строк товаров и 150 столбцов.')
        headers=[str(c.value or '').strip() for c in next(sheet.iter_rows(max_row=1))]
        if headers.count('Артикул')!=1:raise ValueError('Должен быть один столбец «Артикул».')
        legacy='Себестоимость, ₽/шт.' in headers
        external='Схема' in headers and 'Предельная цена, ₽' in headers
        recognized=[h for h in headers if h in HEADERS or h in unit_io.columns()]
        if len(recognized)!=len(set(recognized)):raise ValueError('Повторяющиеся заголовки столбцов.')
        items=[];orphans=[];errors=[]
        for line,(source,cache) in enumerate(zip(sheet.iter_rows(min_row=2),cached[name].iter_rows(min_row=2)),2):
            row={};percent={unit_io.label(k) for k in unit_io.PERCENTS}|{'Соинвест, %','Выкуп, %','ДРР на заказ, %'}|{unit_io.weight_label(c) for c in unit_io.reference()['clusters']}
            for h,c,v in zip(headers,source,cache):
                value=v.value if c.data_type=='f' else c.value
                if c.data_type=='f' and value is None:errors.append(f'Строка {line}, {h}: у формулы нет сохранённого значения.')
                if c.data_type=='e' or v.data_type=='e':errors.append(f'Строка {line}, {h}: ошибка Excel.')
                if h in percent and value is not None and '%' in c.number_format:value=float(dec(value)*100)
                row[h]=value
            if not row.get('Артикул'):
                meaningful=any(not unit_io.blank(v) for v in row.values())
                if legacy:
                    try:unit_io.from_rows([row])
                    except ValueError as exc:meaningful='укажите артикул' in str(exc)
                if meaningful:orphans.append({'Строка Excel':line,**row})
                continue
            if external and str(row['Артикул']).startswith('▼') and all(unit_io.blank(v) for k,v in row.items() if k!='Артикул'):continue
            try:
                if legacy:
                    identifier,data=unit_io.from_rows([row])[0]
                else:
                    identifier=None;data={'B':str(row['Артикул']).strip()}
                    for key,label in MANUAL.items():
                        if key=='B':continue
                        value=row.get(label)
                        data[key]=None if unit_io.blank(value) else float(dec(str(value).strip().rstrip('%'))/(100 if key=='I' else 1))
                    if row.get('Название товара'):data['name']=str(row['Название товара'])
                    if external:
                        data['_source_inputs']={k:v for k,v in row.items() if v is not None}
                        if not unit_io.blank(row.get('Выкуп, %')):data['_unit_buyout']=float(dec(row['Выкуп, %'])/100)
                        if not unit_io.blank(row.get('ДРР на заказ, %')):data['_unit_ad_order_pct']=float(dec(row['ДРР на заказ, %'])/100)
                if len(data['B'])>120:raise ValueError('Артикул длиннее 120 символов.')
                if data.get('P') is not None and dec(data['P'])<0:raise ValueError('Себестоимость не может быть отрицательной.')
                buyer_price(data)
                if legacy and data.get('CX') is not None and data.get('T') is not None:
                    data['_unit_ad_order_pct']=data['CX'];data['_unit_buyout']=data['T']
                items.append((identifier,data))
            except (ValueError,TypeError) as exc:errors.append(f'Строка {line}: {exc}')
        if errors:raise ValueError('\n'.join(errors[:30]))
        if not items:raise ValueError('Нет строк с артикулами.')
        return dict(items=items,orphans=orphans)
    finally:book.close();cached.close()


def orphan_file(rows):
    book=Workbook();sheet=book.active;sheet.title='Товары'
    headers=list(dict.fromkeys(k for row in rows for k in row));sheet.append(headers)
    for row in rows:sheet.append([row.get(k) for k in headers])
    return unit_io._finish(book)
