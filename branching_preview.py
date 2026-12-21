"""Local synthetic-data UI verification server; no hardware is started."""
from conditional_flow_test import RoutingTests
import visionedge_server as ve
import cv2
from pathlib import Path
import os
test=RoutingTests();test.setUp()
for branch,name in zip(test.data['routing']['branches'],['外觀條件 A','外觀條件 B','已知免檢外觀']):branch['name']=name
for step,name in zip(test.data['steps'],['細節檢查 1','細節檢查 2','另一組細節檢查']):step['name']=name
test.save()
ve.EDGE.config_path=test.root/'edge.ini'
out=Path(__file__).resolve().parent.parent
for name in ('a','b','c','full','empty'):
    cv2.imwrite(str(out/('test_'+name+'.png')),getattr(test,name))
print('PREVIEW_PRODUCT='+str(test.pid),flush=True)
ve.app.run(host='127.0.0.1',port=int(os.environ.get('BRANCH_PREVIEW_PORT','8817')),threaded=True,use_reloader=False)
