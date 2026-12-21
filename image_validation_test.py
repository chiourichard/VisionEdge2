import tempfile,threading,sqlite3
from pathlib import Path
from types import SimpleNamespace
import numpy as np,cv2
import server as base
from studio_api import register

def main():
 with tempfile.TemporaryDirectory() as td:
  base.DB_PATH=str(Path(td)/'db.sqlite');base.init_db();base.init_stream_schema();base.vc.ensure_runtime_revision(base.DB_PATH)
  edge=SimpleNamespace(_method=lambda:cv2.TM_CCOEFF_NORMED)
  register(base.app,base,edge);c=base.app.test_client()
  pid=c.post('/api/products',json={'serial':'IMAGE-TEST'}).json['id']
  rng=np.random.default_rng(23);a=rng.integers(0,255,(100,140,3),dtype=np.uint8);b=rng.integers(0,255,a.shape,dtype=np.uint8)
  c.post(f'/api/products/{pid}/regions',json={'image_b64':base.cv2_to_b64(a),'regions':[dict(label='A',x=20,y=20,w=24,h=24,threshold=.95,search_margin=5)]})
  rid=c.get(f'/api/products/{pid}/regions').json[0]['id'];url=f'/api/products/{pid}/label-library/{rid}/image-test'
  db=base.get_db();before=''.join(db.iterdump());db.close()
  ok=c.post(url,json={'image_b64':base.cv2_to_b64(a)});assert ok.status_code==200,ok.json
  assert ok.json['result']['pass'] and ok.json['result']['match_loc']==[20,20]
  bad=c.post(url,json={'image_b64':base.cv2_to_b64(b)});assert bad.status_code==200 and not bad.json['result']['pass']
  shifted=b.copy();shifted[60:84,70:94]=a[20:44,20:44]
  assert not c.post(url,json={'image_b64':base.cv2_to_b64(shifted)}).json['result']['pass'],'Margin must constrain search'
  assert c.post(url,json={'image_b64':base.cv2_to_b64(a[:70])}).status_code==400
  assert c.post(url,json={'image_b64':'not image'}).status_code==400
  assert c.post(url.replace(f'/products/{pid}/', '/products/999/'),json={'image_b64':base.cv2_to_b64(a)}).status_code==404
  db=base.get_db();assert ''.join(db.iterdump())==before,'Diagnostics must not mutate labels, rules or history';db.close()
  db=base.get_db();db.execute('UPDATE regions SET template_b64=? WHERE id=?',(base.cv2_to_b64(np.zeros((24,24,3),dtype=np.uint8)),rid));db.commit();db.close()
  assert c.post(url,json={'image_b64':base.cv2_to_b64(a)}).status_code==400,'Flat templates must not report a misleading perfect match'
 print('IMAGE_VALIDATION PASS: camera-free match/mismatch, position margin, size/input/ownership checks, database unchanged')
if __name__=='__main__':main()
