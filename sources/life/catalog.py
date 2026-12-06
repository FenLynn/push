"""Small public-page parsers and provenance for the existing daily life snapshot."""
import re
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup


LIFE_FIELDS = {
    'box_real': 'boxReal', 'box_year': 'boxYear',
    'tv_list': 'tvList', 'show_list': 'showList',
    'douban_list': 'doubanList', 'douban_high_rate': 'doubanHighRate',
    'movie_new': 'movieNew', 'book_list': 'bookList',
    'book_monthly': 'bookMonthly', 'book_new': 'bookNew',
    'movie_showing': 'movieShowing', 'movie_soon': 'movieSoon',
    'tv_korean': 'tvKorean', 'tv_american': 'tvAmerican',
}

SOURCES = {
    'national-movie-ranking': ('产学研创新服务平台 · 票房', 'https://m.sme-gov.cn/dataset/movie.html'),
    'maoyan-yearly': ('猫眼专业版 · 年度票房', 'https://piaofang.maoyan.com/i/mdb/rank'),
    'maoyan-web-heat': ('猫眼专业版 · 热度', 'https://piaofang.maoyan.com/web-heat'),
    'endata': ('艺恩 · 经 AKShare', 'https://www.endata.com.cn/'),
    'movie_hot_gaia': ('豆瓣 · 热门电影', 'https://movie.douban.com/explore'),
    'movie_high_rate': ('豆瓣 · 高分电影', 'https://movie.douban.com/explore'),
    'movie_top250': ('豆瓣 · Top 250', 'https://movie.douban.com/top250'),
    'movie_new': ('豆瓣 · 新片榜', 'https://movie.douban.com/chart'),
    'tv_hot': ('豆瓣 · 热门剧集', 'https://m.douban.com/tv/'),
    'show_hot': ('豆瓣 · 热门综艺', 'https://m.douban.com/tv/'),
    'book_nonfiction': ('豆瓣 · 非虚构', 'https://m.douban.com/subject_collection/book_nonfiction'),
    'book_monthly': ('豆瓣 · 月度热门', 'https://book.douban.com/chart'),
    'book_new': ('豆瓣 · 新书速递', 'https://book.douban.com/latest'),
    'movie_showing': ('豆瓣 · 正在热映', 'https://m.douban.com/subject_collection/movie_showing'),
    'movie_soon': ('豆瓣 · 即将上映', 'https://m.douban.com/subject_collection/movie_soon'),
    'tv_korean': ('豆瓣 · 韩剧', 'https://m.douban.com/subject_collection/tv_korean'),
    'tv_american': ('豆瓣 · 英美剧', 'https://m.douban.com/subject_collection/tv_american'),
}

DEFAULT_SOURCE = dict(zip(LIFE_FIELDS.values(), [
    'national-movie-ranking', 'maoyan-yearly', 'tv_hot', 'show_hot',
    'movie_hot_gaia', 'movie_high_rate', 'movie_new', 'book_nonfiction',
    'book_monthly', 'book_new',
    'movie_showing', 'movie_soon', 'tv_korean', 'tv_american',
]))


def clean(value, limit=180):
    return re.sub(r'\s+', ' ', str(value or '')).strip()[:limit]


def public_url(value, base='https://book.douban.com/'):
    url = urljoin(base, str(value or '').strip()) if value else ''
    parsed = urlparse(url)
    if parsed.scheme != 'https' or parsed.username or parsed.password:
        return ''
    if parsed.hostname not in {'book.douban.com', 'movie.douban.com', 'm.douban.com', 'www.douban.com', 'piaofang.maoyan.com',
                               'www.netflix.com', 'www.tvmaze.com', 'schedule.kbs.co.kr', 'program.kbs.co.kr',
                               'schedule.imbc.com', 'program.imbc.com', 'v.qq.com', 'v.youku.com', 'www.iqiyi.com', 'www.iq.com', 'www.mgtv.com', 'tv.cctv.com', 'www.nielsenkorea.co.kr'}:
        return ''
    return url


def image_url(value):
    """Keep upstream image URLs only; never copy image bytes into snapshots."""
    value = str(value or '').strip()
    if value.startswith('//'):
        value = 'https:' + value
    parsed = urlparse(value)
    host = (parsed.hostname or '').lower()
    return value if parsed.scheme == 'https' and not parsed.username and not parsed.password and (
        host.endswith('.doubanio.com') or host.endswith('.showstart.com') or host.endswith('.meituan.net')
        or host in {'dnm.nflximg.net', 'occ-0-0.nflxso.net', 'static.tvmaze.com', 'img.imbc.com'}
    ) else ''


def source_info(key, items):
    first = next((item for item in items if isinstance(item, dict)), {})
    source = first.get('source') or DEFAULT_SOURCE.get(key, '')
    label, url = SOURCES.get(source, ('', ''))
    result = {'source': source, 'sourceLabel': label, 'sourceUrl': url}
    for field in ('period', 'dataDate'):
        if first.get(field):
            result[field] = clean(first[field])
    return result


def parse_book_page(html, kind):
    soup = BeautifulSoup(html, 'html.parser')
    heading = soup.select_one('#content h1')
    period = clean(heading.get_text(' ', strip=True)) if heading and kind == 'book_monthly' else ''
    year = soup.select_one('.date-selector-panel .year-section .year')
    if period and year:
        period = f'{clean(year.get_text())}年{period}'
    result = []
    seen = set()
    for row in soup.select('.chart-dashed-list li.media')[:30]:
        link = row.select_one('h2 a[href]')
        if not link:
            continue
        url = public_url(link.get('href'))
        name = clean(link.get_text(' ', strip=True))
        if not name or not re.search(r'/subject/\d+/', url) or url in seen:
            continue
        seen.add(url)
        abstract = row.select_one('.subject-abstract')
        rating = row.select_one('.subject-rating .font-small')
        count = row.select_one('.subject-rating .ml8')
        details = clean(abstract.get_text(' ', strip=True)) if abstract else ''
        tags = [clean(tag.get_text(' ', strip=True)) for tag in row.select('.subject-tags .tag')]
        cover = row.select_one('img[src]')
        result.append({
            'id': re.search(r'/subject/(\d+)/', url).group(1),
            'name': name, 'url': url, 'source': kind, 'period': period,
            'author': details.split(' / ')[0], 'detail': details,
            'category': next((tag for tag in tags if '上榜' not in tag), ''),
            'rate': clean(rating.get_text()) if rating else '',
            'ratingCount': re.sub(r'\D', '', count.get_text()) if count else '',
            'image': image_url(cover.get('src')) if cover else '',
        })
    return result[:20]


def parse_movie_chart(html):
    soup = BeautifulSoup(html, 'html.parser')
    result = []
    for row in soup.select('#content .article tr.item')[:10]:
        link = row.select_one('a.nbg[href]')
        if not link:
            continue
        url = public_url(link.get('href'), 'https://movie.douban.com/')
        name = clean(link.get('title'))
        if not name or not re.search(r'/subject/\d+/', url):
            continue
        rating = row.select_one('.rating_nums')
        count = row.select_one('.star .pl')
        detail = row.select_one('.pl2 p')
        cover = row.select_one('img[src]')
        result.append({
            'id': re.search(r'/subject/(\d+)/', url).group(1),
            'name': name, 'url': url, 'source': 'movie_new',
            'rate': clean(rating.get_text()) if rating else '',
            'ratingCount': re.sub(r'\D', '', count.get_text()) if count else '',
            'detail': clean(detail.get_text(' ', strip=True)) if detail else '',
            'image': image_url(cover.get('src')) if cover else '',
        })
    return result


def box_in_yi(value):
    text = str(value or '').replace(',', '').strip()
    match = re.search(r'([\d.]+)\s*(亿|万)', text)
    if not match:
        return ''
    number = float(match.group(1)) / (10000 if match.group(2) == '万' else 1)
    return f'{number:.4f}'.rstrip('0').rstrip('.')
