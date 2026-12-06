"""Life Source - 娱乐风向标 (Life V2)"""
import datetime as dt
import json
import re
import time
from sources.base import BaseSource
from core import Message, ContentType
from core.template import TemplateEngine
from core.dashboard_snapshot import export_dashboard_snapshot, load_dashboard_snapshot
from sources.life.catalog import LIFE_FIELDS, source_info, parse_book_page, parse_movie_chart, public_url, box_in_yi, image_url
from sources.life.details import enrich_lists
from sources.life.netflix import collect_netflix
from sources.life.schedule import collect_schedule
from sources.life.drama_details import enrich_schedule
from sources.life.rankings import collect_rankings
from sources.life.metrics import collect_audience, attach_metrics
from sources.life.ratings import enrich_ratings

class LifeSource(BaseSource):
    """娱乐数据源 (电影/电视剧/综艺)"""
    def __init__(self, topic='me', **kwargs):
        super().__init__(**kwargs)
        self.topic = topic
        self.template = TemplateEngine()
    
    def run(self) -> Message:
        payload = self.collect_snapshot()
        export_dashboard_snapshot('life', payload)
        data = {local: payload.get(remote, []) for local, remote in LIFE_FIELDS.items()}
        
        # Render HTML
        html = self.template.render('life.html', {
            'title': '娱乐风向标',
            'date': time.strftime("%Y-%m-%d %H:%M:%S", time.localtime()),
            'box_real': data.get('box_real', []),
            'box_year': data.get('box_year', []),
            'tv_list': data.get('tv_list', []),
            'show_list': data.get('show_list', []),
            'douban_list': data.get('douban_list', []),
            'douban_high_rate': data.get('douban_high_rate', []),
            'book_list': data.get('book_list', [])
        })
        
        # Minify
        html = html.replace('\n', '').replace('  ', '')
        
        return Message(
            title=f'娱乐风向标({time.strftime("%m-%d", time.localtime())})', 
            content=html, 
            type=ContentType.HTML, 
            tags=['life', 'movie', self.topic]
        )

    def collect_snapshot(self):
        """Collect once; the normal push job and snapshot-only verification share it."""
        data, source_status = self._reuse_recent_snapshot(self._get_combined_data())
        previous = getattr(self, '_previous_life_payload', {})
        extra, extra_status = collect_rankings(previous)
        data.update(extra)
        source_status.update(extra_status)
        data = enrich_lists(data, getattr(self, '_previous_life_payload', {}))
        payload = {remote: data.get(local, []) for local, remote in LIFE_FIELDS.items()}
        payload.update({key: data[key] for key in extra})
        # Keep optional daily collectors independent; failures preserve their own source times.
        netflix, netflix_status = collect_netflix(previous)
        schedule, schedule_status = collect_schedule(previous)
        schedule = enrich_schedule(schedule, previous)
        payload.update(netflix)
        payload['tvSchedule'] = schedule
        payload['audience'] = collect_audience(previous)
        source_status.update(netflix_status)
        source_status['tvSchedule'] = schedule_status
        payload.update({
            'schemaVersion': 2,
            'sourceStatus': source_status,
            'summary': {f'{key}Count': len(items) for key, items in payload.items() if isinstance(items, list)},
        })
        payload['summary'].update({
            'tvCount': len(payload['tvList']), 'showCount': len(payload['showList']),
            'movieCount': len(payload['doubanList']), 'bookCount': len(payload['bookList']),
        })
        return attach_metrics(enrich_ratings(payload, previous))
    
    def _reuse_recent_snapshot(self, data):
        """Keep the last good list when a daily upstream briefly fails."""
        previous = load_dashboard_snapshot('life') or {}
        previous_payload = previous.get('payload') if isinstance(previous.get('payload'), dict) else {}
        self._previous_life_payload = previous_payload
        previous_status = previous_payload.get('sourceStatus') if isinstance(previous_payload.get('sourceStatus'), dict) else {}
        previous_generated_at = str(previous.get('generatedAt') or '')
        now = dt.datetime.now(dt.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
        status = {}

        for local_key, snapshot_key in LIFE_FIELDS.items():
            current_items = data.get(local_key) if isinstance(data.get(local_key), list) else []
            if current_items:
                status[snapshot_key] = {**source_info(snapshot_key, current_items), 'state': 'fresh', 'updatedAt': now, 'attemptedAt': now}
                continue

            previous_items = previous_payload.get(snapshot_key)
            last_status = previous_status.get(snapshot_key) if isinstance(previous_status.get(snapshot_key), dict) else {}
            # Age the actual successful fetch, never the most recent republished envelope.
            updated_at = str(last_status.get('updatedAt') or previous_generated_at)
            max_age_days = 14 if snapshot_key in ('boxYear', 'bookMonthly') else 3
            if isinstance(previous_items, list) and previous_items and self._snapshot_age_days(updated_at) <= max_age_days:
                data[local_key] = previous_items
                status[snapshot_key] = {
                    **source_info(snapshot_key, previous_items), **last_status,
                    'state': 'cached', 'updatedAt': updated_at, 'attemptedAt': now,
                }
            else:
                data[local_key] = []
                status[snapshot_key] = {**source_info(snapshot_key, []), 'state': 'unavailable', 'updatedAt': '', 'attemptedAt': now}
        return data, status

    @staticmethod
    def _snapshot_age_days(generated_at):
        try:
            value = dt.datetime.fromisoformat(str(generated_at).replace('Z', '+00:00'))
            now = dt.datetime.now(dt.timezone.utc)
            return max(0, (now - value.astimezone(dt.timezone.utc)).total_seconds() / 86400)
        except (TypeError, ValueError):
            return float('inf')

    def _get_combined_data(self):
        return {
            'box_real': self._get_movie_realtime(),
            'box_year': self._get_movie_yearly(),
            'tv_list': self._get_tv_hot(),
            'show_list': self._get_show_hot(),
            'douban_list': self._get_douban_hot(),
            'douban_high_rate': self._get_douban_high_rate(),
            'book_list': self._get_douban_book(),
            'movie_new': self._get_catalog_page('movie_new', 'https://movie.douban.com/chart'),
            'book_monthly': self._get_catalog_page('book_monthly', 'https://book.douban.com/chart'),
            'book_new': self._get_catalog_page('book_new', 'https://book.douban.com/latest'),
            **{key: self._get_douban_collection(key, 'https://m.douban.com/')
               for key in ('movie_showing', 'movie_soon', 'tv_korean', 'tv_american')},
        }
    
    def _get_movie_realtime(self):
        """实时票房 Top 10"""
        public_items = self._get_public_movie_daily()
        if public_items:
            return public_items
        try:
            import akshare as ak
            df = ak.movie_boxoffice_realtime()
            df = df.head(10)
            res = []
            for _, row in df.iterrows():
                res.append({
                    'name': row['影片名称'],
                    'box': f"{int(float(row['实时票房']))}", # 万
                    'share': str(row['票房占比']).replace('%', ''),
                    'total': f"{round(float(row['累计票房'])/10000, 2)}", # 亿
                    'totalUnit': '亿元', 'boxUnit': '万元',
                    'days': row['上映天数'], 'source': 'endata',
                })
            return res
        except Exception as e:
            print(f"[Life] Movie Realtime Error: {e}")
            return []  # A film recommendation list is not a box-office ranking.

    def _get_public_movie_daily(self):
        """Read the public nationwide daily movie ranking page."""
        try:
            import requests
            from bs4 import BeautifulSoup

            response = requests.get(
                'https://m.sme-gov.cn/dataset/movie.html',
                headers={'User-Agent': 'Mozilla/5.0'},
                timeout=10,
            )
            response.raise_for_status()
            soup = BeautifulSoup(response.content, 'html.parser')
            date_node = soup.select_one('.ysph_head .time')
            date_match = re.search(r'\d{4}-\d{2}-\d{2}', date_node.get_text()) if date_node else None
            data_date = date_match.group(0) if date_match else ''
            items = []
            for title_node in soup.select('h5.tit_h5')[:10]:
                metrics = ' '.join(
                    node.get_text(' ', strip=True)
                    for node in title_node.parent.select('.list_fr_cnt_ct')
                )
                current_match = re.search(r'(?<!累计)票房\s*[:：]\s*([\d.]+)', metrics)
                total_match = re.search(r'累计票房\s*[:：]\s*([\d.]+)', metrics)
                if not current_match:
                    continue
                items.append({
                    'name': title_node.get_text(' ', strip=True),
                    'box': current_match.group(1),
                    'share': '',
                    'total': total_match.group(1) if total_match else '',
                    'totalUnit': '万元', 'boxUnit': '万元',
                    'days': '',
                    'source': 'national-movie-ranking',
                    'dataDate': data_date,
                })
            return items
        except Exception as exc:
            print(f"[Life] Public Movie Daily Error: {exc}")
            return []

    def _get_movie_yearly(self):
        """年度票房 Top 10"""
        public_items = self._get_maoyan_movie_yearly()
        if public_items:
            return public_items
        try:
            import akshare as ak
            df = ak.movie_boxoffice_yearly(time.strftime("%Y%m%d", time.localtime()))
            df = df.head(10)
            res = []
            for _, row in df.iterrows():
                res.append({
                    'name': row['影片名称'],
                    'box': f"{round(float(row['总票房'])/10000, 2)}", # 亿
                    'avg': int(float(row['平均票价'])),
                    'date': str(row['上映日期']).replace(str(time.localtime().tm_year)+'-', ''),
                    'source': 'endata',
                })
            return res
        except Exception as e:
            print(f"[Life] Movie Yearly Error: {e}")
            return []

    def _get_maoyan_movie_yearly(self):
        """Read the current-year chart embedded in Maoyan's public page."""
        try:
            import requests

            year = time.strftime("%Y", time.localtime())
            response = requests.get(
                "https://piaofang.maoyan.com/i/mdb/rank",
                params={"type": 0, "target": year},
                headers={"User-Agent": "Mozilla/5.0"},
                timeout=12,
            )
            response.raise_for_status()
            response.encoding = "utf-8"
            match = re.search(r'"list":(\[.*?\]),"majorTitle"', response.text, re.S)
            if not match:
                return []
            items = json.loads(match.group(1))
            result = []
            for item in items[:10]:
                name = str(item.get("movieName") or "").strip()
                if not name:
                    continue
                box_value = box_in_yi(item.get('boxInfo'))
                if not box_value:
                    continue
                result.append({
                    "name": name,
                    "box": box_value,
                    "avg": item.get("avgViewBoxDesc") or "",
                    "date": str(item.get("releaseInfo") or ""),
                    "source": "maoyan-yearly",
                    "url": public_url(f"https://piaofang.maoyan.com/movie/{item.get('movieId')}") if str(item.get('movieId', '')).isdigit() else '',
                })
            return result
        except Exception as exc:
            print(f"[Life] Maoyan Yearly Error: {exc}")
            return []

    def _get_tv_hot(self):
        """热播剧集 Top 10"""
        public_items = self._get_maoyan_web_heat(0)
        if public_items:
            return public_items
        try:
            import akshare as ak
            df = ak.video_tv() 
            df = df.sort_values(by='用户热度', ascending=False).head(10)
            res = []
            for _, row in df.iterrows():
                res.append({
                    'name': row['名称'],
                    'type': row['类型'],
                    'hot': int(row['用户热度']),
                    'rate': row['好评度'], 'source': 'endata',
                })
            return res or self._get_douban_collection('tv_hot', 'https://m.douban.com/tv/')
        except Exception as e:
            print(f"[Life] TV Error: {e}")
            return self._get_douban_collection('tv_hot', 'https://m.douban.com/tv/')

    def _get_show_hot(self):
        """热门综艺 Top 10"""
        public_items = self._get_maoyan_web_heat(2)
        if public_items:
            return public_items
        try:
            import akshare as ak
            df = ak.video_variety_show()
            df = df.sort_values(by='用户热度', ascending=False).head(10)
            res = []
            for _, row in df.iterrows():
                res.append({
                    'name': row['名称'],
                    'type': row['类型'],
                    'hot': int(row['用户热度']),
                    'rate': row['好评度'], 'source': 'endata',
                })
            return res or self._get_douban_collection('show_hot', 'https://m.douban.com/tv/')
        except Exception as e:
            print(f"[Life] Show Error: {e}")
            return self._get_douban_collection('show_hot', 'https://m.douban.com/tv/')

    def _get_maoyan_web_heat(self, series_type):
        """Read Maoyan's public web-heat JSON for series or variety shows."""
        try:
            import requests

            response = requests.get(
                "https://piaofang.maoyan.com/dashboard/webHeatData",
                params={
                    "seriesType": series_type,
                    "platformType": "",
                    "showDate": 2,
                    "dateType": 0,
                    "rankType": 0,
                    "limit": 10,
                },
                headers={
                    "User-Agent": "Mozilla/5.0",
                    "Referer": "https://piaofang.maoyan.com/web-heat",
                },
                timeout=12,
            )
            response.raise_for_status()
            payload = response.json()
            data_list = payload.get("dataList") if isinstance(payload, dict) else {}
            items = data_list.get("list") if isinstance(data_list, dict) else []
            result = []
            for item in (items or [])[:10]:
                info = item.get("seriesInfo") if isinstance(item, dict) else {}
                info = info if isinstance(info, dict) else {}
                name = str(info.get("name") or "").strip()
                if not name:
                    continue
                details = [
                    str(info.get("platformDesc") or "").strip(),
                    str(info.get("releaseInfo") or "").strip(),
                ]
                result.append({
                    "name": name,
                    "hot": item.get("currHeatDesc") or item.get("currHeat") or "",
                    "rate": "",
                    "type": " · ".join(part for part in details if part),
                    "source": "maoyan-web-heat",
                })
            if result:
                return result
        except Exception as exc:
            print(f"[Life] Maoyan Web Heat Error: {exc}")
        if series_type == 0:
            try:
                import requests
                from bs4 import BeautifulSoup
                response = requests.get('https://piaofang.maoyan.com/web-heat', headers={'User-Agent':'Mozilla/5.0'}, timeout=8)
                response.raise_for_status(); response.encoding='utf-8'
                result=[]
                for row in BeautifulSoup(response.text,'html.parser').select('tr.body-row')[:10]:
                    title=row.select_one('.video-name'); heat=row.select_one('.heat-num'); detail=row.select_one('.web-info')
                    if title and heat and re.fullmatch(r'\d+(?:\.\d+)?',heat.get_text(strip=True)):
                        result.append({'name':title.get_text(strip=True),'hot':heat.get_text(strip=True),'rate':'','type':detail.get_text(' ',strip=True) if detail else '', 'source':'maoyan-web-heat'})
                return result
            except (requests.RequestException,ValueError,TypeError):
                return []
        return []

    def _get_douban_collection(self, collection, referer):
        """Read a public Douban mobile collection as an independent fallback."""
        try:
            import requests
            url = f"https://m.douban.com/rexxar/api/v2/subject_collection/{collection}/items?start=0&count=10"
            headers = {"User-Agent": "Mozilla/5.0", "Referer": referer}
            response = requests.get(url, headers=headers, timeout=10)
            response.raise_for_status()
            response.encoding = 'utf-8'
            items = response.json().get('subject_collection_items', [])
            return [{
                'name': item.get('title'),
                'rate': (item.get('rating') or {}).get('value') or '暂无',
                'type': '豆瓣榜单',
                'id': str(item.get('id') or ''),
                'url': public_url(item.get('url') or (f"https://book.douban.com/subject/{item.get('id')}/" if collection.startswith('book') else f"https://movie.douban.com/subject/{item.get('id')}/")),
                'source': collection,
                'detail': str(item.get('card_subtitle') or '')[:180],
                'ratingCount': (item.get('rating') or {}).get('count') or '',
                'image': image_url((item.get('cover') or {}).get('url')),
                'year': str(item.get('year') or ''),
                'originalName': str(item.get('original_title') or '')[:180],
                'releaseDate': str(item.get('release_date') or '')[:40],
            } for item in items[:10] if item.get('title')]
        except Exception as e:
            print(f"[Life] Douban collection {collection} Error: {e}")
            return []

    def _get_douban_hot(self):
        """热门新片 Top 10"""
        try:
            import requests
            url = "https://movie.douban.com/j/search_subjects?type=movie&tag=%E7%83%AD%E9%97%A8&sort=recommend&page_limit=10&page_start=0"
            headers = {
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
                "Referer": "https://movie.douban.com/explore"
            }
            r = requests.get(url, headers=headers, timeout=10)
            if r.status_code == 200:
                data = r.json()
                res = []
                for item in data.get('subjects', [])[:10]:
                    res.append({
                        'name': item.get('title'),
                        'rate': item.get('rate'),
                        'is_new': item.get('is_new', False),
                        'id': str(item.get('id') or ''), 'url': public_url(item.get('url')),
                        'source': 'movie_hot_gaia',
                        'image': image_url(item.get('cover')),
                    })
                return res
            return self._get_douban_collection('movie_hot_gaia', 'https://m.douban.com/movie/')
        except Exception as e:
            print(f"[Life] Douban Error: {e}")
            return self._get_douban_collection('movie_hot_gaia', 'https://m.douban.com/movie/')

    def _get_douban_high_rate(self):
        """豆瓣高分 Top 10"""
        try:
            import requests
            url = "https://movie.douban.com/j/search_subjects?type=movie&tag=%E8%B1%86%E7%93%A3%E9%AB%98%E5%88%86&sort=recommend&page_limit=10&page_start=0"
            headers = {
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
                "Referer": "https://movie.douban.com/explore"
            }
            r = requests.get(url, headers=headers, timeout=10)
            if r.status_code == 200:
                data = r.json()
                res = []
                for item in data.get('subjects', [])[:10]:
                    res.append({
                        'name': item.get('title'),
                        'rate': item.get('rate'),
                        'is_new': item.get('is_new', False),
                        'id': str(item.get('id') or ''), 'url': public_url(item.get('url')),
                        'source': 'movie_high_rate',
                        'image': image_url(item.get('cover')),
                    })
                return res
            return self._get_douban_collection('movie_top250', 'https://m.douban.com/movie/')
        except Exception as e:
            print(f"[Life] Douban High Rate Error: {e}")
            return self._get_douban_collection('movie_top250', 'https://m.douban.com/movie/')

    def _get_douban_book(self):
        """豆瓣非虚构类好书榜 Top 10"""
        return self._get_douban_collection('book_nonfiction', 'https://m.douban.com/book/')

    def _get_catalog_page(self, kind, url):
        try:
            import requests
            response = requests.get(url, headers={'User-Agent': 'Mozilla/5.0'}, timeout=12)
            response.raise_for_status()
            response.encoding = 'utf-8'
            return parse_movie_chart(response.text) if kind == 'movie_new' else parse_book_page(response.text, kind)
        except Exception as exc:
            self.logger.warning('Life catalog %s unavailable: %s', kind, type(exc).__name__)
            return []
