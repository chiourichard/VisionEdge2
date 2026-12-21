"""Synthetic UI fixture; starts no camera."""
from structured_flow_test import StructuredTests
import visionedge_server as ve
import server as base
import cv2
from pathlib import Path
t=StructuredTests();t.setUp()
inner=t.switch([t.case('接頭 X','detail1',[t.check(1,'接頭 X 細節')]),t.case('接頭 Y','bad',[t.check(0,'接頭 Y 細節')])],name='辨識局部接頭')
t.save([t.switch([t.case('產品 A','A',[t.check(0,'A 前置檢查'),inner]),t.case('產品 B','B',[t.check(2,'B 專屬檢查')]),t.case('已知免檢產品','C',[t.bypass()])],name='辨識產品外觀')])
other=t.client.post('/api/products',json={'serial':'shared-library'}).json['id']
with base.get_db() as db:
    db.executemany('''INSERT INTO regions(product_id,label,x,y,w,h,threshold,search_margin,template_b64)
                      SELECT ?,?,x,y,w,h,threshold,search_margin,template_b64 FROM regions WHERE id=?''',
                   [(other,'detail1',t.f.ids['detail1'])]+
                   [(other,f'bulk-{i:04d}',t.f.ids['detail2']) for i in range(1200)])
ve.EDGE.config_path=t.f.root/'edge.ini'
out=Path(__file__).resolve().parent.parent
for name in ('a','b','c','good','full','empty'):cv2.imwrite(str(out/('test_'+name+'.png')),getattr(t.f,name))
for i in range(12):cv2.imwrite(str(out/('sequence_%02d.png'%i)),t.f.good if i<6 else t.f.full)
ve.EDGE.cfg.product_id=1
ve.EDGE.active_revision=42
ve.EDGE.score_review.capture(ve.EDGE,[],[dict(id=k,name='Step '+str(k),logic_mode='ANY',**{'pass':True},items=[dict(label='Sample '+str(i),score=.849999 if i==0 else .35 if i==9 else .94,threshold=.85,sample_role='NG' if i==9 else 'OK',matched=0<i<9) for i in range(10)]) for k in range(1,101)],None)
ve.app.run(host='127.0.0.1',port=8828,threaded=True,use_reloader=False)

