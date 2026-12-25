"""Read-only results with column pinning persisted in the existing local database."""
import json
import pandas as pd
from .core import get_setting,set_setting

PREFIX='dashboard_columns_v1:'
COMPACT='dashboard_compact_columns_v2:'


def column_width(name):
    if name=='Артикул':return 190
    if name=='Изделие':return 210
    if name=='Категория':return 135
    if 'шт.' in name:return 110
    if name in ('ДРР, %','ROMI, %'):return 100
    if 'Расходы на Ozon' in name:return 180
    if 'Чистая прибыль' in name:return 170
    return 135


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


def compact_state(db,view,columns):
    state=saved_state(db,view,columns)
    if get_setting(db,COMPACT+view)!='1':
        # Compact existing wide layouts once, retaining pinning and column order.
        if state:
            state=[{**row,'width':column_width(row['colId'])} for row in state]
            save_state(db,view,state,columns)
        set_setting(db,COMPACT+view,'1')
    return state


def render(db,lines,view):
    from st_aggrid import AgGrid,JsCode
    frame=pd.DataFrame(lines)
    # This header uses the free community column-pinning API; no licensed modules.
    header=JsCode('''class ResultHeader {
      init(p) {
        this.p=p;this.root=document.createElement('div');
        this.root.style.cssText='display:flex;align-items:center;gap:6px;width:100%;height:100%';
        const label=document.createElement('button');label.textContent=p.displayName;
        label.style.cssText='border:0;background:none;color:inherit;text-align:left;white-space:normal;flex:1;min-width:0;cursor:pointer;font:inherit;line-height:1.2;overflow:hidden;display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical';
        label.title='Сортировать: '+p.displayName;
        label.onclick=e=>p.progressSort(e.shiftKey);this.root.appendChild(label);
        this.pin=document.createElement('button');this.pin.textContent='⌖';
        this.pin.style.cssText='border:0;border-radius:4px;padding:3px 4px;cursor:pointer;font-size:17px;flex-shrink:0';
        this.pin.onclick=e=>{e.stopPropagation();p.api.setColumnsPinned([p.column.getColId()],p.column.isPinned()?null:'left');p.api.dispatchEvent({type:'ozonLayoutChanged',api:p.api});};
        this.update=()=>{const pinned=!!p.column.isPinned();this.pin.setAttribute('aria-label',(pinned?'Открепить: ':'Закрепить слева: ')+p.displayName);this.pin.title=this.pin.getAttribute('aria-label');this.pin.style.color=pinned?'#0956ff':'#67758a';};
        this.update();p.column.addEventListener('pinnedChanged',this.update);this.root.appendChild(this.pin);
      }
      getGui(){return this.root;}
      destroy(){this.p.column.removeEventListener('pinnedChanged',this.update);}
    }''')
    number=JsCode("function(p){return p.value==null || !Number.isFinite(Number(p.value))?'—':Number(p.value).toLocaleString('ru-RU',{maximumFractionDigits:2});}")
    state=compact_state(db,view,list(frame.columns))
    definitions=[]
    for name in frame.columns:
        numeric=name not in ('Артикул','Изделие','Категория')
        col=dict(field=name,colId=name,headerName=name,initialWidth=column_width(name))
        if numeric:col.update(type='numericColumn',valueFormatter=number)
        definitions.append(col)
    # Restore only when a grid mounts. Echoing columns_state back on every
    # Streamlit rerun reapplies stale pin sets and creates a feedback loop.
    restore=JsCode('function(p){const state='+json.dumps(state or [],ensure_ascii=True)+';if(state.length)p.api.applyColumnState({state:state,applyOrder:true});}')
    options=dict(columnDefs=definitions,suppressFieldDotNotation=True,rowHeight=35,headerHeight=58,
        defaultColDef=dict(resizable=True,sortable=True,filter=False,editable=False,minWidth=85,headerComponent=header),
        onGridReady=restore,processUnpinnedColumns=JsCode('function(){return [];}'),
        maintainColumnOrder=True,suppressMovableColumns=False,animateRows=False,localeText=dict(noRowsToShow='Нет данных'))
    response=AgGrid(frame,gridOptions=options,key='result_grid_'+view,height=min(540,115+35*len(frame)),
        enable_enterprise_modules=False,allow_unsafe_jscode=True,
        update_on=['ozonLayoutChanged',('columnMoved',300),('columnResized',300)],data_return_mode='CUSTOM',
        should_grid_return=JsCode("function(p){const e=p.eventData;return p.streamlitRerunEventTriggerName==='ozonLayoutChanged'||((e.source==='uiColumnMoved'||e.source==='uiColumnResized'||e.source==='autosizeColumnHeader')&&e.finished===true);}"),
        custom_jscode_for_grid_return=JsCode('function(p){return {columns:p.eventData.api.getColumnState()};}'),
        server_sync_strategy='server_wins',use_json_serialization=True,theme='streamlit',show_toolbar=True)
    save_state(db,view,response.get('columns'),list(frame.columns))
