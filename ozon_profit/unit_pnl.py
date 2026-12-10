"""One visible P&L contract for planning and comparison; ledger stays read-only."""
from decimal import Decimal as D
from . import unit_plan as plan
from .unit_economics import dec


def actual_values(actual):
    out={key:None for key in plan.LABELS};source=actual['values']
    if not actual['rows']:return out
    for key in ('revenue','commission','acquiring','forward','intake','lastmile','reverse','return_processing','sorting','packing','advertising','costs','crossdock','storage','tax'):
        out[key]=source.get(key)
    logkeys={'logistics',*plan.LOG_KEYS}
    own=actual['rows']
    # The generic logistics total is known even if the API did not split it.
    logrows=[r['amount'] for r in own if r['category'] in logkeys]
    if logrows:out['logistics_total']=sum(logrows,D(0))
    elif all(source.get(k)==0 for k in ('logistics',*plan.LOG_KEYS)):out['logistics_total']=D(0)
    known={'revenue','commission','acquiring',*logkeys,'advertising','crossdock','storage'}
    other=[r for r in own if r['category'] not in known]
    out['other']=sum((r['amount'] for r in other),D(0)) if other or actual.get('coverage_confirmed') else None
    if out['costs'] is not None:
        expenses=sum((r['amount'] for r in own if r['category']!='revenue'),D(0))+out['costs']
        out['expense_total']=expenses
        if out['revenue'] is not None:out['profit_before_tax']=out['revenue']+expenses
    out['profit']=source.get('profit')
    if actual['shared']:out['expense_total']=out['profit_before_tax']=out['profit']=None
    return out


def comparison(planned,actual,period=False):
    frozen=plan.snapshot(planned);pv=frozen['settled'];fv=actual_values(actual);net=actual['units']
    cfg=planned.get('_plan_settings') or {}
    # External contributions and VAT are not identifiable Ozon cash debits.
    # Never present the ledger's partial result as a fully comparable profit.
    outside=any(pv.get(k) not in (None,0) for k in ('ins_fixed','ins_variable','vat'))
    if outside or planned.get('_plan_extras',{}).get('storage_external'):
        fv['profit']=None
    if pv.get('other') is not None:
        gross_other=(frozen.get('values') or {}).get('other')
        if gross_other not in (None,0):fv['profit']=None
    pscale=net if period and net is not None and net>0 else None if period else D(1)
    fscale=D(1) if period else net if net is not None and net>0 else None
    rows=[]
    for key,label in plan.LABELS.items():
        if key=='revenue':label='Цена покупателя'
        if key=='tax':label='Налог / резерв'
        if key=='expense_total':label='Расходы и корректировки, нетто'
        p=pv.get(key);f=fv.get(key)
        rows.append(dict(key=key,Статья=label,План=p*pscale if p is not None and pscale is not None else None,
            Факт=f/fscale if f is not None and fscale is not None else None))
    return rows,frozen
