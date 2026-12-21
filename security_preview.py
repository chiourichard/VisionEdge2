"""Loopback-only browser-test fixture; never included in deployment packages."""
import os
os.environ['VISIONEDGE_ALLOW_HTTP']='1'
import visionedge_server as web
web.SECURITY.user('browser-admin','Browser-admin-2026!','admin')
web.SECURITY.user('browser-operator','Browser-operator-2026!','operator')
try:
    web.app.run(host='127.0.0.1',port=18880,threaded=True,use_reloader=False)
finally:
    web.SECURITY.disable('browser-admin');web.SECURITY.disable('browser-operator');web.ARCHIVE.close()
