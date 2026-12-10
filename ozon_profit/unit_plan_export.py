"""Human-readable plan inputs, settings and P&L snapshots in XLSX."""
from io import BytesIO
from openpyxl import load_workbook
from . import unit_simple_io as files,unit_plan as plan
from .unit_io import _finish

SETTING_LABELS={
'as_of':'Тарифы на дату','acquiring_pct':'Эквайринг, %','lastmile_pct':'Доставка до места выдачи, %',
 'tax_system':'Налоговая система','tax_rate':'Ставка налога, %','legal':'Форма бизнеса','has_staff':'Есть сотрудники',
 'no_other_expenses':'Других расходов нет','coinvest_mode':'Зачёт соинвеста','logistics_mode':'Режим логистики',
 'fbs_origin':'Кластер отгрузки FBS','fbs_point':'Точка сдачи FBS','returns_to_ozon':'Возвраты на Ozon',
 'fbs_hours':'Время отгрузки FBS','fbs_index':'Индекс ошибок FBS','fbs_late_pct':'Доля опозданий, %',
 'old_speed_pct':'Прежняя скидка FBS, п.п.','supply_mode':'Способ поставки','supply_channel':'Канал сдачи',
 'supply_zone':'Тарифная зона сдачи','deferral_days':'Отсрочка, дней','fashion_program':'Программа Fashion',
 'forward_tariff':'Ставка прямой логистики','reverse_tariff':'Ставка обратной логистики','crossdock_unit':'Кросс-докинг на штуку',
 'category':'Категория комиссии','ip_variable_pct':'Переменные взносы, %',
 'rate_source':'Источник плановых ставок','manual_volume_tier':'Диапазон объёма исходных ставок','manual_volume':'Объём исходного кросс-докинга, л',
 'manual_price_band':'Ценовой диапазон исходных ставок','manual_scheme':'Схема исходных ставок','manual_supply_mode':'Исходный способ поставки','manual_supply_channel':'Исходный канал сдачи','manual_supply_zone':'Исходная тарифная зона сдачи','manual_pallet_liters':'Исходное заполнение паллеты, л'}


def export(records):
    book=load_workbook(BytesIO(files.template(records)))
    settings=book.create_sheet('Условия плана');settings.append(['Артикул','Параметр','Значение'])
    sheet=book.create_sheet('P&L');sheet.append(['Артикул','Статья','До зачёта соинвеста, ₽/шт.','После зачёта соинвеста, ₽/шт.','% от предельной цены'])
    for record in records:
        data=record.get('data',record);sku=data['B'];cfg=data.get('_plan_settings') or {};result=plan.snapshot(data)
        if cfg:
            for key,label in SETTING_LABELS.items():
                if key in cfg:settings.append([sku,label,cfg.get(key)])
        for cluster,value in (cfg.get('shares') or {}).items():settings.append([sku,'Доля: '+cluster,value])
        for cluster in cfg.get('warehouses') or []:settings.append([sku,'Склад: '+cluster,True])
        if cfg:settings.append([sku,'Хранение в месяц, ₽',(data.get('_plan_extras') or {}).get('storage_month')])
        price=result['values'].get('revenue')
        for key,label in plan.LABELS.items():
            v=result['values'].get(key);net=result['settled'].get(key)
            sheet.append([sku,label,float(v) if v is not None else None,float(net) if net is not None else None,float((abs(v) if key in plan.EXPENSE_KEYS or key in ('logistics_total','expense_total','vat','tax') else v)/price*100) if v is not None and price else None])
        for text in result['reasons']:sheet.append([sku,'Что уточнить: '+text])
    return _finish(book)


def imported_settings(book):
    if 'Условия плана' not in book.sheetnames:return {}
    sheet=book['Условия плана']
    if sheet.max_row>500000 or sheet.max_column>3:raise ValueError('Слишком большой лист условий плана.')
    reverse={v:k for k,v in SETTING_LABELS.items()};out={}
    for line,row in enumerate(sheet.iter_rows(min_row=2,values_only=True),2):
        sku,param,value=(list(row)+[None]*3)[:3]
        if not sku:continue
        sku=str(sku).strip();cfg,extras=out.setdefault(sku,({'shares':{},'warehouses':[]},{}))
        if any(c.data_type=='f' for c in sheet[line]):raise ValueError('Условия плана должны содержать значения, без формул.')
        if param in reverse:
            key=reverse[param]
            if key in ('has_staff','no_other_expenses','fashion_program','returns_to_ozon'):
                from .unit_io import boolean
                value=boolean(value)
            if key=='as_of' and hasattr(value,'isoformat'):value=value.date().isoformat() if hasattr(value,'hour') else value.isoformat()
            cfg[key]=value
        elif isinstance(param,str) and param.startswith('Доля: '):cfg.setdefault('shares',{})[param[6:]]=value
        elif isinstance(param,str) and param.startswith('Склад: '):
            if value:cfg.setdefault('warehouses',[]).append(param[7:])
        elif param=='Хранение в месяц, ₽':extras['storage_month']=value
        else:raise ValueError('Неизвестный параметр плана в строке '+str(line)+': '+str(param))
    return out
