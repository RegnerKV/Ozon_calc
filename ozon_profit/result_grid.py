"""Read-only results with column pinning persisted in the existing local database."""
import json
import pandas as pd
from .core import get_setting,set_setting

PREFIX='dashboard_columns_v1:'


def clean_state(state,columns):
    if not isinstance(state,list):return None
    result=[];seen=set()
    for row in state:
        if not isinstance(row,dict):return None
        name=row.get('colId')
        if name not in columns or name in seen:continue
        seen.add(name)
        item=dict(colId=name,pinned=row.get('pinned') if row.get('pinned') in ('left','right') else None)
        width=row.get('width')
        if isinstance(width,(int,float)) and not isinstance(width,bool) and 60<=width<=1200:item['width']=width
        result.append(item)
    return result


def saved_state(db,view,columns):
    try:state=json.loads(get_setting(db,PREFIX+view,'null'))
    except (ValueError,TypeError):return None
    return clean_state(state,columns)


def save_state(db,view,state,columns):
    state=clean_state(state,columns)
    if state is None or not state:return
    encoded=json.dumps(state,ensure_ascii=False,separators=(',',':'))
    if get_setting(db,PREFIX+view)!=encoded:set_setting(db,PREFIX+view,encoded)


def render(db,lines,view):
    from st_aggrid import AgGrid,JsCode
    frame=pd.DataFrame(lines)
    # This header uses the free community column-pinning API; no licensed modules.
    header=JsCode('''class ResultHeader {
      init(p) {
        this.p=p;this.root=document.createElement('div');
        this.root.style.cssText='display:flex;align-items:center;gap:6px;width:100%;height:100%';
        const label=document.createElement('button');label.textContent=p.displayName;
        label.style.cssText='border:0;background:none;color:inherit;text-align:left;white-space:normal;flex:1;cursor:pointer;font:inherit';
        label.title='Сортировать: '+p.displayName;
        label.onclick=e=>p.progressSort(e.shiftKey);this.root.appendChild(label);
        this.pin=document.createElement('button');this.pin.textContent='⌖';
        this.pin.style.cssText='border:0;border-radius:4px;padding:3px 6px;cursor:pointer;font-size:19px';
        this.pin.onclick=e=>{e.stopPropagation();p.api.setColumnsPinned([p.column.getColId()],p.column.isPinned()?null:'left');};
        this.update=()=>{const pinned=!!p.column.isPinned();this.pin.setAttribute('aria-label',(pinned?'Открепить: ':'Закрепить слева: ')+p.displayName);this.pin.title=this.pin.getAttribute('aria-label');this.pin.style.color=pinned?'#0956ff':'#67758a';};
        this.update();p.column.addEventListener('pinnedChanged',this.update);this.root.appendChild(this.pin);
      }
      getGui(){return this.root;}
      destroy(){this.p.column.removeEventListener('pinnedChanged',this.update);}
    }''')
    number=JsCode("function(p){return p.value==null || !Number.isFinite(Number(p.value))?'—':Number(p.value).toLocaleString('ru-RU',{maximumFractionDigits:2});}")
    state=saved_state(db,view,list(frame.columns))
    saved={row['colId']:row for row in state or []}
    order=list(saved)+[name for name in frame.columns if name not in saved]
    definitions=[]
    for name in order:
        numeric=name not in ('Артикул','Изделие','Категория')
        col=dict(field=name,colId=name,headerName=name,width=200 if numeric else 230)
        if name in saved:col.update({k:v for k,v in saved[name].items() if k!='colId'})
        if numeric:col.update(type='numericColumn',valueFormatter=number)
        definitions.append(col)
    options=dict(columnDefs=definitions,suppressFieldDotNotation=True,rowHeight=35,headerHeight=74,
        defaultColDef=dict(resizable=True,sortable=True,filter=False,editable=False,minWidth=100,headerComponent=header),
        suppressMovableColumns=False,animateRows=False,localeText=dict(noRowsToShow='Нет данных'))
    response=AgGrid(frame,gridOptions=options,key='result_grid_'+view,height=min(540,115+35*len(frame)),
        columns_state=state,enable_enterprise_modules=False,allow_unsafe_jscode=True,
        update_on=['columnPinned',('columnMoved',300),('columnResized',300)],data_return_mode='CUSTOM',
        custom_jscode_for_grid_return=JsCode('function(p){return {columns:p.eventData.api.getColumnState()};}'),
        server_sync_strategy='server_wins',use_json_serialization=True,theme='streamlit',show_toolbar=True)
    save_state(db,view,response.get('columns'),list(frame.columns))
