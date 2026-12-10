"""Restore known planning conditions without overwriting live prices or costs."""
from copy import deepcopy
from . import unit_multi as fields,unit_plan as plan

MARKER='Восстановление условий'
RESTORE_TAG='conditions_only'
SHIPPING_KEYS={'logistics_mode','forward_tariff','reverse_tariff','crossdock_unit','supply_mode','supply_channel','supply_zone',
 'shares','warehouses','fbs_origin','fbs_point','returns_to_ozon','manual_volume_tier','manual_volume','manual_price_band','manual_scheme',
 'manual_supply_mode','manual_supply_channel','manual_supply_zone','manual_pallet_liters','rate_source'}


def restore_only(book):return MARKER in book.sheetnames and book[MARKER]['A1'].value==RESTORE_TAG


def restore(current,incoming):
    if current.get('B')!=incoming.get('B'):raise ValueError('Условия относятся к другому артикулу: '+str(incoming.get('B')))
    row=fields.to_row(current);provided=fields.to_row(incoming)
    for key in fields.headers():
        if key in fields.CORE:continue
        if fields.blank(row[key]) and not fields.blank(provided[key]):row[key]=provided[key]
    merged=fields.from_row(row,deepcopy(current))
    cfg=deepcopy(current.get('_plan_settings') or incoming.get('_plan_settings') or {})
    source=incoming.get('_plan_settings') or {}
    # Missing rates in a repair file cannot erase already configured shipping.
    available=source.get('logistics_mode')=='manual' and source.get('forward_tariff') is not None and source.get('reverse_tariff') is not None
    if source.get('logistics_mode')=='clusters':
        preview=plan.evaluate(incoming,source)['values']
        available=preview['forward'] is not None and preview['reverse'] is not None
    if available:
        for key in SHIPPING_KEYS:
            if key in source:cfg[key]=deepcopy(source[key])
    merged['_plan_settings']=cfg
    extras=deepcopy(current.get('_plan_extras') or {})
    for key,value in (incoming.get('_plan_extras') or {}).items():
        if extras.get(key) is None and value is not None:extras[key]=value
    merged['_plan_extras']=extras
    return merged
