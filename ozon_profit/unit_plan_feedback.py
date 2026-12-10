"""Actionable missing-input messages and explicit bulk preview conditions."""
from copy import deepcopy
from . import unit_plan as plan


def input_issues(result):
    messages=result.get('reasons',[])
    derived={'Укажите '+label+'.' for label in plan.LABELS.values()}
    roots=[m for m in messages if not m.startswith('Не хватает параметров') and m not in derived and m!='Ожидалось конечное число.']
    return list(dict.fromkeys(roots or messages[:1]))


def changed_conditions(before,after):
    return {k:deepcopy(after.get(k)) for k in before.keys()|after.keys() if k!='category' and before.get(k)!=after.get(k)}


def conditions_for(data,current,changes,mode):
    if mode=='all':return deepcopy(current)
    result=deepcopy(data.get('_plan_settings') or current)
    if mode=='changes':result.update(deepcopy(changes))
    if result.get('logistics_mode')!='manual':
        for k in ('manual_volume_tier','manual_volume','manual_price_band','manual_scheme','manual_supply_mode','manual_supply_channel','manual_supply_zone','manual_pallet_liters','rate_source'):result.pop(k,None)
    return result


def summary(data,result):
    values=result['values']
    return {'Артикул':data['B'],'Чистая прибыль':float(values['profit']) if values['profit'] is not None else None,
        'Что заполнить':'; '.join(input_issues(result)) or 'Рассчитано',
        **{label:float(values[key]) if values[key] is not None else None for key,label in plan.LABELS.items() if key!='profit'}}
