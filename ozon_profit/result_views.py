"""Rows for the two result views, with unknown finance kept distinct from zero."""
from .core import rub
from .romi import ratio

NUMBERS=('Продано, шт.','Возвраты, шт.','Итог, шт.','Реализация, ₽','Себестоимость, ₽','Налоги, ₽',
         'Расходы на Ozon без рекламы, %','Реклама, ₽','ДРР, %','ROMI, %')


def line(identifier,counts,p,*,category=False,name='',romi=None,advertising_known=True):
    profit='Чистая прибыль, ₽' if category else 'Чистая прибыль по артикулу, ₽'
    row={'Категория' if category else 'Артикул':identifier}
    if not category:row['Изделие']=name or (p.get('name') if p else '') or identifier
    row.update({'Заказано, шт.':counts['total'],'Продано, шт.':None,'Отменено, шт.':counts['cancelled']})
    row.update({field:None for field in (*NUMBERS,profit)})
    if p is None:return row
    row.update({'Продано, шт.':float(p['sold_quantity']),'Возвраты, шт.':float(p['returned_quantity']),'Итог, шт.':float(p['quantity']),
        'Реализация, ₽':float(rub(p['revenue'])),'Себестоимость, ₽':float(rub(p['costs'])),'Налоги, ₽':float(rub(p['tax'])),
        'Расходы на Ozon без рекламы, %':float(p['marketplace_percent']) if p['marketplace_percent'] is not None else None,
        profit:float(rub(p['profit'])) if not p['blocked'] else None,
        'Реклама, ₽':float(rub(p['advertising'])) if advertising_known else None,
        'ДРР, %':float(p['drr']) if p['drr'] is not None else None,'ROMI, %':float(romi) if romi is not None else None})
    return row


def category_romi(p,allowed):
    return ratio(p['profit'],p['advertising']) if p and not p['blocked'] and allowed else None
