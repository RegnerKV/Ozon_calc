from streamlit.testing.v1 import AppTest


def result_frame(app):
    import json
    import pandas as pd
    grid=next(e for e in app.get('component_instance') if e.proto.component_name=='st_aggrid.AgGrid.agGrid')
    rows=json.loads(grid.proto.json_args)['gridOptions']['rowData']
    if isinstance(rows,str):rows=json.loads(rows)
    return pd.DataFrame(rows).drop(columns=['::auto_unique_id::'],errors='ignore')


def technical_app(kind='api'):
    module,function=('ozon_profit.api_ui','connection_ui') if kind=='api' else ('ozon_profit.import_ui','native_import')
    return AppTest.from_string(f'''import streamlit as st
from ozon_profit.core import connect
from ozon_profit.seller_api import init_tables
from {module} import {function}
st.set_page_config(layout='wide')
db=connect()
init_tables(db)
{function}(db)
db.close()
''',default_timeout=20)


def archived_unit_app():
    """Exercise retained calculator components without exposing them in the app."""
    return AppTest.from_string('''import streamlit as st
from ozon_profit.core import connect
from ozon_profit.seller_api import init_tables
from ozon_profit.ui_pages import ensure_profit
st.set_page_config(layout='wide')
db=connect();init_tables(db);ensure_profit(db)
page=st.sidebar.radio('Архивный раздел',['Юнит-экономика','План / факт'])
if page=='Юнит-экономика':
    from ozon_profit.unit_ui import page as show
else:
    from ozon_profit.unit_compare_ui import page as show
show(db)
db.close()
'''.encode('ascii','backslashreplace').decode('ascii'),default_timeout=30)
