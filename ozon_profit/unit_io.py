"""One editable table format for the UI, XLSX template, import and export."""
from io import BytesIO
from zipfile import ZipFile,BadZipFile
from functools import lru_cache
from openpyxl import Workbook,load_workbook
from openpyxl.styles import Font,PatternFill,Alignment
from openpyxl.worksheet.datavalidation import DataValidation
from openpyxl.utils import get_column_letter
import pandas as pd
from .unit_inputs import GROUPS,PERCENTS,BOOLS,OPTIONS,defaults
from .unit_economics import reference,calculate,dec,UnitError

ID='№ сценария';NAME='Название товара'
FIELDS=[key for _,keys in GROUPS for key in keys]
TEXT={'B','C','D','AB',*OPTIONS}
LISTS={'fbo_clusters':'Кластеры FBO','fbs_clusters':'Кластеры FBS','closed':'Закрытые кластеры'}
MAX_ROWS=5000


def label(key):
    if key=='B':return 'Артикул'
    if key=='P':return 'Себестоимость, ₽/шт.'
    name=reference()['headers'][key]
    return name+' · %' if key in PERCENTS else name


def weight_label(name):return 'Спрос: '+name+' · %'


@lru_cache(maxsize=1)
def columns():return [ID,label('B'),NAME]+[label(k) for k in FIELDS if k!='B']+list(LISTS.values())+[weight_label(n) for n in reference()['clusters']]


def blank(value):
    return value is None or isinstance(value,str) and not value.strip() or isinstance(value,float) and pd.isna(value)


def to_row(data,identifier=None):
    row={ID:identifier,NAME:data.get('name')}
    for key in FIELDS:
        value=data.get(key)
        row[label(key)]=None if value is None else float(dec(value)*100) if key in PERCENTS else float(value) if key not in TEXT|BOOLS else value
    for key,name in LISTS.items():row[name]='; '.join(data.get(key,[]))
    for name in reference()['clusters']:
        value=data.get('weights',{}).get(name,0)
        row[weight_label(name)]=float(dec(value)*100) if value is not None else None
    return row


def table(records):
    frame=pd.DataFrame([to_row(r['data'],r.get('id')) for r in records],columns=columns())
    # Explicit dtypes keep an initially empty editable table usable for entry.
    numeric=[ID]+[label(k) for k in FIELDS if k not in TEXT|BOOLS]+[weight_label(n) for n in reference()['clusters']]
    for name in numeric:frame[name]=pd.to_numeric(frame[name]).astype('float64')
    for key in BOOLS:frame[label(key)]=frame[label(key)].astype('boolean')
    return frame


def boolean(value):
    if isinstance(value,bool):return value
    if str(value).strip().lower() in ('да','true','1'):return True
    if str(value).strip().lower() in ('нет','false','0'):return False
    raise ValueError('Укажите Да / Нет.')


def from_rows(rows):
    parsed=[];errors=[];preset=to_row(defaults())
    for index,row in enumerate(rows,2):
        if blank(row.get(label('B'))):
            meaningful=False
            for key,value in row.items():
                if key not in columns() or blank(value):continue
                if key in {label(k) for k in BOOLS}:
                    try:value=boolean(value)
                    except ValueError:pass
                if value!=preset.get(key):meaningful=True
            if meaningful:errors.append(f'Строка {index}: укажите артикул.')
            continue
        try:
            data=defaults();identifier=None
            if not blank(row.get(ID)):
                value=dec(row[ID])
                if value<=0 or value!=value.to_integral_value():raise ValueError('№ сценария должен быть положительным целым числом.')
                identifier=int(value)
            if not blank(row.get(NAME)):data['name']=str(row[NAME]).strip()
            for key in FIELDS:
                name=label(key)
                if name not in row:continue  # Absent optional columns use explicit template presets.
                value=row[name]
                if blank(value):data[key]=None;continue
                if key in TEXT:data[key]=str(value).strip()
                elif key in BOOLS:data[key]=boolean(value)
                else:
                    value=dec(value)
                    if value<0:raise ValueError(name+': значение должно быть неотрицательным.')
                    if key in PERCENTS and value>100:raise ValueError(name+': укажите процент от 0 до 100.')
                    data[key]=float(value/100) if key in PERCENTS else float(value)
                if key in OPTIONS and data[key] not in OPTIONS[key]:raise ValueError(name+': неизвестный вариант. См. лист «Справка».')
            if len(data['B'])>120:raise ValueError('Артикул длиннее 120 символов.')
            for key,name in LISTS.items():
                if name not in row:continue
                value=row[name]
                names=[] if blank(value) else list(dict.fromkeys(n.strip() for n in str(value).replace('\n',';').split(';') if n.strip()))
                if any(n not in reference()['clusters'] for n in names):raise ValueError(name+': неизвестный кластер. Разделитель — точка с запятой.')
                data[key]=names
            for name in reference()['clusters']:
                key=weight_label(name)
                if key not in row:continue
                value=row[key]
                value=None if blank(value) else dec(value)
                if value is not None and not 0<=value<=100:raise ValueError(key+': укажите процент от 0 до 100.')
                data['weights'][name]=float(value/100) if value is not None else None
            parsed.append((identifier,data))
        except (ValueError,TypeError) as exc:errors.append(f'Строка {index}: {exc}')
    if errors:raise ValueError('\n'.join(errors[:30]))
    if not parsed:raise ValueError('В таблице нет товаров с артикулами.')
    if len(parsed)>MAX_ROWS:raise ValueError(f'За один раз можно загрузить до {MAX_ROWS} товаров.')
    return parsed


def _finish(book):
    for sheet in book:
        sheet.freeze_panes='C2';sheet.auto_filter.ref=sheet.dimensions
        for cell in sheet[1]:cell.font=Font(bold=True,color='FFFFFF');cell.fill=PatternFill('solid',fgColor='0956FF');cell.alignment=Alignment(wrap_text=True)
        sheet.row_dimensions[1].height=45
        for col in sheet.columns:
            sheet.column_dimensions[col[0].column_letter].width=min(max(len(str(col[0].value or ''))+2,18),38)
        for row in sheet:
            for cell in row:
                # Store seller articles literally, including leading =, + and zeros.
                if isinstance(cell.value,str):cell.data_type='s'
    output=BytesIO();book.save(output);return output.getvalue()


def _help(book):
    sheet=book.create_sheet('Справка');sheet.append(['Параметр','Как заполнять'])
    for row in [
        ['Формат','Один товар / сценарий — одна строка на листе «Товары». Артикулы вводите текстом, чтобы сохранить начальные нули.'],
        ['Сохранение','Пустой №: новый товар либо обновление единственного сценария с этим артикулом. Несколько сценариев одного артикула: используйте № из выгрузки. Повторная загрузка обновляет записи.'],
        ['Проценты','Вводите 7 для 7%, 100 для 100%. Обычные Excel-ячейки вида 7% также поддерживаются.'],
        ['Пустые поля','Пустое значение не означает ноль. Незавершённый расчёт сохранится как черновик с причиной.'],
        ['Себестоимость','Число в «Себестоимость, ₽/шт.» автоматически обновит стоимость товара по артикулу с выбранной в приложении даты. Пустая ячейка не изменяет текущую стоимость.'],
        ['Кластеры','Названия перечисляйте через точку с запятой. Запятые входят в некоторые названия.'],
        ['Доли спроса','Начальные доли — пример из исходного шаблона, не история вашего магазина. Задайте свои.'],
        ['Результаты','Листы результатов содержат сохранённые значения расчёта. При загрузке используется только лист «Товары» и всё рассчитывается заново.'],
        ['Формулы','Приложение не выполняет формулы Excel. Нужны значения или сохранённые Excel результаты формул.'],
        ['Тарифы',reference()['version']+'; снимок из исходного файла, без автоматического обновления API.'],
    ]:sheet.append(row)
    for key,options in OPTIONS.items():sheet.append([label(key),' / '.join(options)])
    sheet.append([label('AB'),' / '.join(sorted({row[0] for row in reference()['cross']}))])
    sheet.append(['Категория / тип','Можно указать вручную. Если справочник не содержит комиссию, задайте ручную комиссию FBO / FBS.'])
    sheet.append(['Доступные кластеры','; '.join(reference()['clusters'])])


def template():
    book=Workbook();sheet=book.active;sheet.title='Товары';names=columns();sheet.append(names)
    preset=to_row(defaults())
    for _ in range(100):sheet.append([preset.get(n) for n in names])
    for key in BOOLS:
        validation=DataValidation(type='list',formula1='"Да,Нет"',allow_blank=True);sheet.add_data_validation(validation)
        col=get_column_letter(names.index(label(key))+1);validation.add(f'{col}2:{col}{MAX_ROWS+1}')
    for row in sheet.iter_rows(min_row=2):
        row[1].number_format='@'
        for cell in row:
            if isinstance(cell.value,bool):cell.value='Да' if cell.value else 'Нет'
    _help(book);return _finish(book)


def read_excel(content):
    if len(content)>10*1024*1024:raise ValueError('Размер Excel-файла должен быть до 10 МБ.')
    try:
        with ZipFile(BytesIO(content)) as archive:
            if sum(i.file_size for i in archive.infolist())>60*1024*1024:raise ValueError('Слишком большой распакованный Excel-файл.')
        formulas=load_workbook(BytesIO(content),read_only=True,data_only=False)
        values=load_workbook(BytesIO(content),read_only=True,data_only=True)
    except (BadZipFile,KeyError,OSError) as exc:raise ValueError('Не удалось открыть XLSX. Скачайте шаблон приложения.') from exc
    try:
        if 'Товары' not in formulas.sheetnames:raise ValueError('Нужен лист «Товары». Скачайте шаблон приложения.')
        sheet=formulas['Товары'];cached=values['Товары']
        if sheet.max_row>MAX_ROWS+1 or sheet.max_column>150:raise ValueError(f'В файле должно быть до {MAX_ROWS} строк товаров и до 150 столбцов.')
        header=[str(c.value).strip() if c.value is not None else '' for c in next(sheet.iter_rows(max_row=1))]
        if label('B') not in header:raise ValueError('В листе «Товары» нет столбца «Артикул».')
        used=[h for h in header if h in columns()]
        if len(used)!=len(set(used)):raise ValueError('В заголовках есть повторяющиеся столбцы.')
        records=[];errors=[]
        cached_rows=cached.iter_rows(min_row=2)
        percent_labels={label(k) for k in PERCENTS}|{weight_label(n) for n in reference()['clusters']}
        for line,(source_row,cached_row) in enumerate(zip(sheet.iter_rows(min_row=2),cached_rows),2):
            record={}
            for name,cell,cache in zip(header,source_row,cached_row):
                if name not in columns():continue
                value=cell.value
                if cell.data_type=='f':
                    value=cache.value
                    if value is None:errors.append(f'Строка {line}, {name}: у формулы нет сохранённого результата. Вставьте значение.')
                if cell.data_type=='e' or cache.data_type=='e':errors.append(f'Строка {line}, {name}: ошибка Excel.')
                if name==label('B') and value is not None and not isinstance(value,str):
                    if isinstance(value,(int,float)) and float(value).is_integer():value=str(int(value))
                if name in percent_labels and value is not None and '%' in cell.number_format:
                    value=float(dec(value)*100)
                record[name]=value
            records.append(record)
        if errors:raise ValueError('\n'.join(errors[:30]))
        return from_rows(records)
    finally:formulas.close();values.close()


RESULTS={'O':'Предельная цена, ₽','AO':'Заказы FBO, шт.','BH':'Заказы FBS, шт.','AP':'Выкупы FBO, шт.','BI':'Выкупы FBS, шт.','AQ':'Обратно FBO, шт.','BJ':'Обратно FBS, шт.','Z':'Выручка, ₽','AL':'Кросс-докинг, ₽','BO':'Логистика, ₽','CU':'Комиссии, ₽','CY':'Реклама, ₽','DP':'Себестоимость выкупов, ₽','DS':'Расходы, ₽','EB':'Налоги, ₽','EE':'Прибыль, ₽','EF':'Маржа, %','EG':'ROI, %'}


def results(records,mode='Всего'):
    rows=[]
    for record in records:
        data=record['data'];row={ID:record.get('id'),'Артикул':data.get('B'),NAME:data.get('name'),label('P'):data.get('P'),'Режим':mode}
        try:
            result=calculate(data,mode);v=result['values']
            for key,name in RESULTS.items():row[name]=float(v[key]*100 if key in ('EF','EG') else v[key]) if v[key] is not None else None
            row['Статус']='Рассчитан';row['Примечание']=' '.join(result['expanded_reference'])
        except UnitError as exc:
            for name in RESULTS.values():row[name]=None
            row['Статус']='Черновик';row['Примечание']=str(exc)
        rows.append(row)
    return pd.DataFrame(rows)


def export_many(records,mode='Всего'):
    book=Workbook();sheet=book.active;sheet.title='Товары';names=columns();sheet.append(names)
    for record in records:
        row=to_row(record['data'],record.get('id'));sheet.append([row.get(n) for n in names])
    frame=results(records,mode);result_sheet=book.create_sheet('Результаты')
    result_sheet.append(list(frame.columns))
    for row in frame.itertuples(index=False,name=None):result_sheet.append([None if blank(v) else v for v in row])
    detail=book.create_sheet('Статьи расчёта');detail.append([ID,'Артикул','Показатель','Значение','Режим'])
    for record in records:
        try:
            for key,value in calculate(record['data'],mode)['values'].items():
                detail.append([record.get('id'),record['data']['B'],reference()['headers'].get(key,key),float(value) if value is not None else None,mode])
        except UnitError:continue
    for cell in sheet['B'][1:]:cell.number_format='@'
    _help(book);return _finish(book)
