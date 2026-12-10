"""Exact multi-item input schema; older formats stay import-compatible."""
from io import BytesIO
from zipfile import ZipFile,BadZipFile
from openpyxl import load_workbook
from . import unit_io
from .unit_economics import dec
from .unit_simple import MANUAL,buyer_price

from . import unit_multi as multi
from pathlib import Path
from functools import lru_cache
import gzip

HEADERS=multi.headers()


@lru_cache(maxsize=1)
def _source_template():
    return gzip.decompress((Path(__file__).with_name('unit_data')/'multi_template.xlsx.gz').read_bytes())


def template(records=()):
    book=load_workbook(BytesIO(_source_template()))
    sheet=book['Шаблон']
    for index,record in enumerate(records,2):
        data=record.get('data',record);row=multi.to_row(data)
        for column,header in enumerate(HEADERS,1):
            cell=sheet.cell(index,column);value=row.get(header)
            cell.value=value
            if isinstance(value,str):cell.data_type='s'
        sheet.cell(index,1).number_format='@'
    output=BytesIO();book.save(output);return output.getvalue()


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
        external=(name=='Шаблон' or 'Схема' in headers) and 'Предельная цена, ₽' in headers
        recognized=[h for h in headers if h in HEADERS or h in unit_io.columns()]
        if len(recognized)!=len(set(recognized)):raise ValueError('Повторяющиеся заголовки столбцов.')
        from .unit_plan_export import imported_settings
        conditions=imported_settings(book)
        items=[];orphans=[];errors=[]
        for line,(source,cache) in enumerate(zip(sheet.iter_rows(min_row=2),cached[name].iter_rows(min_row=2)),2):
            row={};percent={unit_io.label(k) for k in unit_io.PERCENTS}|multi.PERCENT|{unit_io.weight_label(c) for c in unit_io.reference()['clusters']}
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
                        data=multi.from_row(row,data)
                if len(data['B'])>120:raise ValueError('Артикул длиннее 120 символов.')
                if data.get('P') is not None and dec(data['P'])<0:raise ValueError('Себестоимость не может быть отрицательной.')
                buyer_price(data)
                if legacy and data.get('CX') is not None and data.get('T') is not None:
                    data['_unit_ad_order_pct']=data['CX'];data['_unit_buyout']=data['T']
                if data['B'] in conditions:
                    cfg,extras=conditions[data['B']];data['_plan_settings']=cfg;data['_plan_extras']=extras
                items.append((identifier,data))
            except (ValueError,TypeError) as exc:errors.append(f'Строка {line}: {exc}')
        if errors:raise ValueError('\n'.join(errors[:30]))
        if not items:raise ValueError('Нет строк с артикулами.')
        from .unit_plan_import import restore_only
        return dict(items=items,orphans=orphans,restore_only=restore_only(book))
    finally:book.close();cached.close()


def orphan_file(rows):
    records=[]
    for row in rows:
        data={}
        for key,label in MANUAL.items():
            value=row.get(label)
            if key=='P' and value is None:value=row.get('Себестоимость, ₽/шт.')
            if key=='I' and value is None:value=row.get('% соинвестирования · %')
            data[key]=None if unit_io.blank(value) else float(dec(value)/100) if key=='I' else value
        if 'Схема' in row:data['_source_inputs']={k:row.get(k) for k in HEADERS}
        records.append({'data':data})
    return template(records)
