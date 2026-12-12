"""Read-only live acceptance; does not collect history or write any KV key."""
import json
import re
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from bs4 import BeautifulSoup
from dotenv import load_dotenv
from core.chengdu_public import chengdu_relay_config
from core.chengdu_land import LandClient, LIST, CONTENT, notice_meta


def verify(client):
    if not client.relay:
        raise ValueError('Existing CHENGDU_RELAY_SECRET required; no direct source substitution')
    base, secret = client.relay
    session = client.session()
    for method, resource in [('GET','list'),('POST','list'),('GET','detail?id=14133')]:
        response = session.request(method,base+'/chengdu-land/'+resource,
            timeout=(8,15),allow_redirects=False)
        if response.status_code != 403:
            raise ValueError('Land unauthenticated guard mismatch; stop before any KV publication')
    for method, resource, expected in [('GET','detail?id=../bad',400),
            ('GET','detail?id=14133&url=https://example.com',400),('DELETE','list',405)]:
        response = session.request(method,base+'/chengdu-land/'+resource,
            headers={'X-Crawler-Secret':secret},timeout=(8,15),allow_redirects=False)
        if response.status_code != expected:
            raise ValueError('Land path/method guard mismatch; reviewed Caddy hot reload required')
    soup = BeautifulSoup(client.request(LIST),'html.parser')
    data = {x['name']:x.get('value','') for x in soup.select('input[name]')}
    if '__VIEWSTATE' not in data: raise ValueError('Official public query form missing')
    data.pop('btnChangePage',None)
    data.update(PageSize='50',PageIndex='1',displaytypeval='2',btnSearch='')
    soup = BeautifulSoup(client.request(LIST,data),'html.parser')
    if not soup.select('.list-row [onclick]') or not soup.select_one('#TotalRecords'):
        raise ValueError('Official form POST did not return the public result list')
    _, title, date, _ = notice_meta(client.request(CONTENT+'14133'))
    if '出让' not in title: raise ValueError('Original official notice title mismatch')
    return {'verified':True,'transport':'existing-vps-caddy','storageWrites':0,
        'publicResultNotices':int(soup.select_one('#TotalRecords')['value']),
        'originalNoticeDate':date,'resources':['list GET/form POST','detail GET'],
        'credentials':'existing secret; not printed'}


if __name__ == '__main__':
    load_dotenv(Path(__file__).resolve().parents[1]/'.env')
    print(json.dumps(verify(LandClient()),ensure_ascii=False))
