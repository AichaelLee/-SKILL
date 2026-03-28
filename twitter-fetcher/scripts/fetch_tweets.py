#!/usr/bin/env python3
"""
Twitter 推文抓取工具 - 使用 RapidAPI Twitter Search

支持两种模式:
1. 用户模式: 根据用户名抓取最近推文
2. 关键词模式: 根据关键词搜索推文

支持高级查询参数:
- 时间范围: --since / --until
- 语言过滤: --lang
- 互动量过滤: --min-faves / --min-retweets
- 内容过滤: --filter (images/videos/links/media)
- 排除内容: --exclude (replies/retweets)
- 仅认证用户: --verified
- 排序方式: --type (Latest/Top)

默认抓取 800 条推文，可通过 --max-tweets 参数调整 (建议范围 500-2000)
"""

import sys
import asyncio
import argparse
import json
import sqlite3
from datetime import datetime
from typing import Optional, List
import aiohttp

# ============================================================================
# 数据库配置
# ============================================================================

DATABASE_PATH = "/Users/limo/Documents/database/twitter_database.db"

# ============================================================================
# API 配置
# ============================================================================

RAPIDAPI_KEY = ""
RAPIDAPI_HOST = "twitter-api45.p.rapidapi.com"
API_BASE_URL = "https://twitter-api45.p.rapidapi.com"

MAX_RETRY = 3
RETRY_DELAY = 2
REQUEST_DELAY = 0.3  # 请求间隔，避免限流

# 全局 session
_global_session: Optional[aiohttp.ClientSession] = None


async def get_session() -> aiohttp.ClientSession:
    """获取或创建全局 aiohttp session"""
    global _global_session
    if _global_session is None or _global_session.closed:
        connector = aiohttp.TCPConnector(
            limit=10,
            limit_per_host=5,
            ttl_dns_cache=300,
        )
        _global_session = aiohttp.ClientSession(
            connector=connector,
            timeout=aiohttp.ClientTimeout(total=30)
        )
    return _global_session


async def close_session():
    """关闭全局 session"""
    global _global_session
    if _global_session and not _global_session.closed:
        await _global_session.close()
        _global_session = None


# ============================================================================
# 数据库操作函数
# ============================================================================

def save_tweets_to_db(tweets: List[dict], db_path: str = DATABASE_PATH) -> tuple:
    """
    保存推文到数据库

    :param tweets: 推文列表（包含 raw_json 字段）
    :param db_path: 数据库路径
    :return: (成功数, 重复数, 失败数)
    """
    if not tweets:
        return (0, 0, 0)

    conn = sqlite3.connect(db_path)
    cursor = conn.cursor()

    success_count = 0
    duplicate_count = 0
    error_count = 0

    for tweet in tweets:
        try:
            # 保存到 tweets 表
            cursor.execute('''
                INSERT OR IGNORE INTO tweets (
                    tweet_id, created_at, text, lang, source,
                    favorites, retweets, replies, quotes, bookmarks, views,
                    conversation_id, author_id, author_name, author_screen_name,
                    author_avatar, author_blue_verified,
                    has_media, media_count,
                    has_quoted, quoted_tweet_id, quoted_author_name, quoted_text,
                    hashtags, urls, user_mentions, is_pinned,
                    in_reply_to_status_id, in_reply_to_user_id, in_reply_to_screen_name,
                    author_created_at, author_description, author_followers_count,
                    author_favourites_count, author_friends_count, author_location,
                    author_url, author_cover_image, author_verified, media_urls
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ''', (
                tweet['tweet_id'],
                tweet['created_at'],
                tweet['text'],
                tweet['lang'],
                tweet['source'],
                tweet['favorites'],
                tweet['retweets'],
                tweet['replies'],
                tweet['quotes'],
                tweet['bookmarks'],
                tweet['views'],
                tweet['conversation_id'],
                tweet['author_id'],
                tweet['author_name'],
                tweet['author_screen_name'],
                tweet['author_avatar'],
                tweet['author_blue_verified'],
                tweet['has_media'],
                tweet['media_count'],
                tweet['has_quoted'],
                tweet['quoted_tweet_id'],
                tweet['quoted_author_name'],
                tweet['quoted_text'],
                tweet['hashtags'],
                tweet['urls'],
                tweet['user_mentions'],
                tweet['is_pinned'],
                tweet['in_reply_to_status_id'],
                tweet['in_reply_to_user_id'],
                tweet['in_reply_to_screen_name'],
                tweet['author_created_at'],
                tweet['author_description'],
                tweet['author_followers_count'],
                tweet['author_favourites_count'],
                tweet['author_friends_count'],
                tweet['author_location'],
                tweet['author_url'],
                tweet['author_cover_image'],
                tweet['author_verified'],
                tweet['media_urls'],
            ))

            # 保存到 raw_tweets 表
            cursor.execute('''
                INSERT OR IGNORE INTO raw_tweets (tweet_id, raw_json, is_pinned)
                VALUES (?, ?, ?)
            ''', (
                tweet['tweet_id'],
                tweet['raw_json'],
                tweet['is_pinned'],
            ))

            if cursor.rowcount > 0:
                success_count += 1
            else:
                duplicate_count += 1

        except sqlite3.Error as e:
            error_count += 1
            print(f"   数据库错误: {e}", flush=True)

    conn.commit()
    conn.close()

    return (success_count, duplicate_count, error_count)


# ============================================================================
# API 请求函数
# ============================================================================

async def search_tweets(
    query: str,
    search_type: str = "Latest",
    cursor: str = ""
) -> Optional[dict]:
    """
    搜索推文
    :param query: 搜索查询（用户名或关键词）
    :param search_type: 搜索类型 (Top/Latest)
    :param cursor: 分页游标
    :return: API 响应
    """
    if not RAPIDAPI_KEY:
        print("错误: 请设置 RAPIDAPI_KEY 环境变量", flush=True)
        sys.exit(1)

    url = f"{API_BASE_URL}/search.php"
    headers = {
        "x-rapidapi-key": RAPIDAPI_KEY,
        "x-rapidapi-host": RAPIDAPI_HOST
    }
    params = {
        "query": query,
        "search_type": search_type,
    }
    if cursor:
        params["cursor"] = cursor

    session = await get_session()

    for attempt in range(MAX_RETRY):
        try:
            async with session.get(url, headers=headers, params=params) as response:
                if response.status == 200:
                    return await response.json()
                elif response.status == 429:
                    wait_time = 3 * (attempt + 1)
                    print(f"   限流，等待 {wait_time} 秒...", flush=True)
                    await asyncio.sleep(wait_time)
                else:
                    print(f"   API 返回状态码: {response.status}", flush=True)
                    if attempt < MAX_RETRY - 1:
                        await asyncio.sleep(RETRY_DELAY)
        except Exception as e:
            print(f"   请求失败: {e}", flush=True)
            if attempt < MAX_RETRY - 1:
                await asyncio.sleep(RETRY_DELAY)

    return None


def parse_twitter_date(date_str: str) -> str:
    """
    将 Twitter 日期格式转换为 ISO 格式

    :param date_str: Twitter 格式日期 (如 "Fri Apr 01 00:00:01 +0000 2022")
    :return: ISO 格式日期 (如 "2022-04-01 00:00:01")
    """
    if not date_str:
        return ""
    try:
        dt = datetime.strptime(date_str, "%a %b %d %H:%M:%S %z %Y")
        return dt.strftime("%Y-%m-%d %H:%M:%S")
    except ValueError:
        return date_str  # 如果已经是其他格式，保持不变


def parse_tweet(tweet: dict, raw_json: dict = None) -> dict:
    """
    解析单条推文数据，提取数据库所需的所有字段

    :param tweet: 推文数据
    :param raw_json: 原始 JSON 数据（用于保存到 raw_tweets 表）
    :return: 解析后的推文字典
    """
    author = tweet.get('author') or tweet.get('user_info') or {}

    # 处理引用推文
    quoted = tweet.get('quoted') or {}
    quoted_author = quoted.get('author') or {}
    has_quoted = bool(quoted.get('tweet_id'))

    # 提取 hashtags, urls, user_mentions（转为 JSON 字符串存储）
    entities = tweet.get('entities') or {}
    hashtags = entities.get('hashtags', [])
    urls = entities.get('urls', [])
    user_mentions = entities.get('user_mentions', [])

    # 如果没有 entities，尝试从其他位置获取
    if not hashtags:
        hashtags = tweet.get('hashtags', [])
    if not urls:
        urls = tweet.get('urls', [])

    media = tweet.get('media', {})

    # 提取媒体 URLs（图片、视频等）
    media_urls = []

    # 情况1: media 是字典，键是媒体类型（photo, video 等）
    # 例如: {"photo": [{"media_url_https": "..."}, ...]}
    if isinstance(media, dict):
        for media_type, media_list in media.items():
            if isinstance(media_list, list):
                for m in media_list:
                    if isinstance(m, dict):
                        media_url = m.get('media_url_https') or m.get('media_url', '')
                        if media_url and media_url not in media_urls:
                            media_urls.append(media_url)
    # 情况2: media 是列表
    elif isinstance(media, list):
        for m in media:
            if isinstance(m, dict):
                media_url = m.get('media_url_https') or m.get('media_url', '')
                if media_url and media_url not in media_urls:
                    media_urls.append(media_url)

    # 情况3: 从 entities.media 获取（更完整的信息）
    entities_media = entities.get('media', [])
    if isinstance(entities_media, list):
        for m in entities_media:
            if isinstance(m, dict):
                media_url = m.get('media_url_https') or m.get('media_url', '')
                if media_url and media_url not in media_urls:
                    media_urls.append(media_url)
                # 视频可能有 video_info
                video_info = m.get('video_info', {})
                variants = video_info.get('variants', [])
                # 找最高比特率的 mp4
                best_video = None
                best_bitrate = 0
                for v in variants:
                    if v.get('content_type') == 'video/mp4' and v.get('url'):
                        bitrate = v.get('bitrate', 0) or 0
                        if bitrate > best_bitrate:
                            best_bitrate = bitrate
                            best_video = v.get('url')
                if best_video and best_video not in media_urls:
                    media_urls.append(best_video)

    return {
        'tweet_id': tweet.get('tweet_id', ''),
        'created_at': parse_twitter_date(tweet.get('created_at', '')),
        'text': tweet.get('text', ''),
        'lang': tweet.get('lang', ''),
        'source': tweet.get('source', ''),
        'favorites': tweet.get('favorites', 0) or 0,
        'retweets': tweet.get('retweets', 0) or 0,
        'replies': tweet.get('replies', 0) or 0,
        'quotes': tweet.get('quotes', 0) or 0,
        'bookmarks': tweet.get('bookmarks', 0) or 0,
        'views': str(tweet.get('views', '')) if tweet.get('views') else '',
        'conversation_id': tweet.get('conversation_id', ''),
        'author_id': author.get('id', '') or author.get('rest_id', ''),
        'author_name': author.get('name', ''),
        'author_screen_name': author.get('screen_name', '') or tweet.get('screen_name', ''),
        'author_avatar': author.get('avatar', ''),
        'author_blue_verified': author.get('blue_verified', False) or author.get('is_blue_verified', False),
        'has_media': len(media_urls) > 0,
        'media_count': len(media_urls),
        'has_quoted': has_quoted,
        'quoted_tweet_id': quoted.get('tweet_id', ''),
        'quoted_author_name': quoted_author.get('name', ''),
        'quoted_text': quoted.get('text', ''),
        'hashtags': json.dumps(hashtags, ensure_ascii=False) if hashtags else '[]',
        'urls': json.dumps(urls, ensure_ascii=False) if urls else '[]',
        'user_mentions': json.dumps(user_mentions, ensure_ascii=False) if user_mentions else '[]',
        'is_pinned': tweet.get('is_pinned', False),
        # 回复相关字段
        'in_reply_to_status_id': tweet.get('in_reply_to_status_id', '') or tweet.get('in_reply_to_status_id_str', '') or '',
        'in_reply_to_user_id': tweet.get('in_reply_to_user_id', '') or tweet.get('in_reply_to_user_id_str', '') or '',
        'in_reply_to_screen_name': tweet.get('in_reply_to_screen_name', '') or '',
        # 作者详细信息
        'author_created_at': parse_twitter_date(author.get('created_at', '')),
        'author_description': author.get('description', '') or '',
        'author_followers_count': author.get('followers_count', 0) or author.get('sub_count', 0) or 0,
        'author_favourites_count': author.get('favourites_count', 0) or author.get('favorites_count', 0) or 0,
        'author_friends_count': author.get('friends_count', 0) or author.get('following_count', 0) or 0,
        'author_location': author.get('location', '') or '',
        'author_url': author.get('url', '') or '',
        'author_cover_image': author.get('profile_banner_url', '') or author.get('cover_image', '') or author.get('header_image', '') or '',
        'author_verified': author.get('verified', False) or False,
        # 媒体 URLs
        'media_urls': json.dumps(media_urls, ensure_ascii=False) if media_urls else '[]',
        'raw_json': json.dumps(raw_json or tweet, ensure_ascii=False),
    }


async def fetch_tweets(
    query: str,
    max_tweets: int = 800,
    search_type: str = "Latest",
    is_user: bool = False
) -> List[dict]:
    """
    抓取推文（简化版，内部构建查询）

    :param query: 搜索查询或用户名
    :param max_tweets: 最大推文数量
    :param search_type: 搜索类型
    :param is_user: 是否为用户模式
    :return: 推文列表
    """
    # 构建查询
    if is_user:
        username = query.lstrip('@')
        search_query = f"from:{username}"
        display_name = f"@{username}"
    else:
        search_query = query
        display_name = query

    return await fetch_tweets_with_query(
        search_query=search_query,
        max_tweets=max_tweets,
        search_type=search_type,
        display_name=display_name,
        save_per_page=True
    )


async def fetch_tweets_with_query(
    search_query: str,
    max_tweets: int = 800,
    search_type: str = "Latest",
    display_name: str = "",
    save_per_page: bool = True
) -> List[dict]:
    """
    使用完整查询字符串抓取推文

    :param search_query: 完整的搜索查询字符串（支持高级操作符）
    :param max_tweets: 最大推文数量
    :param search_type: 搜索类型 (Latest/Top)
    :param display_name: 用于显示的名称
    :param save_per_page: 是否每页保存一次到数据库
    :return: 推文列表
    """
    print(f"正在抓取: {display_name or search_query}", flush=True)
    print(f"模式: 每页实时保存到数据库", flush=True)

    all_tweets = []
    seen_ids = set()
    cursor = ""
    page = 0
    empty_pages = 0
    max_empty_pages = 3  # 连续空页数阈值

    # 累计保存统计
    total_saved = 0
    total_duplicates = 0

    while len(all_tweets) < max_tweets:
        page += 1
        result = await search_tweets(search_query, search_type, cursor)

        if not result:
            print(f"   第 {page} 页: 请求失败", flush=True)
            empty_pages += 1
            if empty_pages >= max_empty_pages:
                print("连续多次请求失败，停止抓取", flush=True)
                break
            continue

        timeline = result.get("timeline", [])
        tweets_in_page = []

        for item in timeline:
            if item.get("type") == "tweet":
                tweet_id = item.get("tweet_id")
                if tweet_id and tweet_id not in seen_ids:
                    seen_ids.add(tweet_id)
                    tweets_in_page.append(parse_tweet(item, raw_json=item))

        if tweets_in_page:
            all_tweets.extend(tweets_in_page)
            empty_pages = 0

            # 每页实时保存到数据库
            if save_per_page:
                saved, dupes, errors = save_tweets_to_db(tweets_in_page)
                total_saved += saved
                total_duplicates += dupes
                print(f"   第 {page} 页: +{len(tweets_in_page)} 条 → 保存 {saved} 条, 跳过 {dupes} 条 (累计采集 {len(all_tweets)} 条, 入库 {total_saved} 条)", flush=True)
            else:
                print(f"   第 {page} 页: +{len(tweets_in_page)} 条 (累计 {len(all_tweets)} 条)", flush=True)
        else:
            empty_pages += 1
            print(f"   第 {page} 页: 0 条推文", flush=True)
            if empty_pages >= max_empty_pages:
                print("连续多页无新推文，停止抓取", flush=True)
                break

        # 检查是否还有下一页
        next_cursor = result.get("next_cursor", "")
        if not next_cursor or next_cursor == cursor:
            print("已到达最后一页", flush=True)
            break
        cursor = next_cursor

        # 避免请求过快
        await asyncio.sleep(REQUEST_DELAY)

    # 输出最终统计
    if save_per_page:
        print(f"\n采集完成统计:", flush=True)
        print(f"  - 总采集: {len(all_tweets)} 条", flush=True)
        print(f"  - 新入库: {total_saved} 条", flush=True)
        print(f"  - 重复跳过: {total_duplicates} 条", flush=True)

    # 截取到目标数量
    return all_tweets[:max_tweets]


def build_search_query(
    base_query: str,
    is_user: bool = False,
    since: str = None,
    until: str = None,
    lang: str = None,
    min_faves: int = None,
    min_retweets: int = None,
    filters: List[str] = None,
    excludes: List[str] = None,
    verified: bool = False
) -> str:
    """
    构建 Twitter 高级搜索查询字符串

    :param base_query: 基础查询（关键词或用户名）
    :param is_user: 是否为用户模式
    :param since: 开始日期 (YYYY-MM-DD)
    :param until: 结束日期 (YYYY-MM-DD)
    :param lang: 语言代码
    :param min_faves: 最少点赞数
    :param min_retweets: 最少转推数
    :param filters: 内容过滤列表 (images, videos, links)
    :param excludes: 排除内容列表 (replies, retweets)
    :param verified: 仅认证用户
    :return: 构建好的查询字符串
    """
    parts = []

    # 基础查询
    if is_user:
        username = base_query.lstrip('@')
        parts.append(f"from:{username}")
    else:
        parts.append(base_query)

    # 时间范围
    if since:
        parts.append(f"since:{since}")
    if until:
        parts.append(f"until:{until}")

    # 语言过滤
    if lang:
        parts.append(f"lang:{lang}")

    # 互动量过滤
    if min_faves:
        parts.append(f"min_faves:{min_faves}")
    if min_retweets:
        parts.append(f"min_retweets:{min_retweets}")

    # 内容过滤
    if filters:
        for f in filters:
            if f == 'images':
                parts.append("filter:images")
            elif f == 'videos':
                parts.append("filter:videos")
            elif f == 'links':
                parts.append("filter:links")
            elif f == 'media':
                parts.append("filter:media")

    # 排除内容
    if excludes:
        for e in excludes:
            if e == 'replies':
                parts.append("-filter:replies")
            elif e == 'retweets':
                parts.append("-filter:retweets")

    # 仅认证用户
    if verified:
        parts.append("filter:verified")

    return " ".join(parts)


async def main():
    parser = argparse.ArgumentParser(
        description="Twitter 推文抓取工具 - 数据自动保存到数据库",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=f"""
数据库路径: {DATABASE_PATH}

示例:
  # 抓取用户最近推文（自动保存到数据库）
  python fetch_tweets.py -u elonmusk

  # 抓取用户最近 500 条推文
  python fetch_tweets.py -u elonmusk --max-tweets 500

  # 搜索关键词
  python fetch_tweets.py -k "AI agent" --max-tweets 500

  # 搜索热门推文（而非最新）
  python fetch_tweets.py -k "ChatGPT" --type Top

  # 带时间范围
  python fetch_tweets.py -k "AI" --since 2024-01-01 --until 2024-06-30

  # 带互动量过滤
  python fetch_tweets.py -k "ChatGPT" --min-faves 100 --type Top

  # 多重过滤
  python fetch_tweets.py -k "AI" --filter images --exclude replies --lang en
        """
    )

    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument('-u', '--user', help='Twitter 用户名（不含 @）')
    group.add_argument('-k', '--keyword', help='搜索关键词')

    parser.add_argument('--max-tweets', type=int, default=800,
                        help='最大推文数量（默认: 800）')
    parser.add_argument('--type', choices=['Latest', 'Top'], default='Latest',
                        help='搜索类型（默认: Latest）')

    # 时间范围参数
    parser.add_argument('--since', type=str, default=None,
                        help='开始日期 (YYYY-MM-DD)')
    parser.add_argument('--until', type=str, default=None,
                        help='结束日期 (YYYY-MM-DD)')

    # 语言过滤
    parser.add_argument('--lang', type=str, default=None,
                        help='语言代码 (zh/en/ja 等)')

    # 互动量过滤
    parser.add_argument('--min-faves', type=int, default=None,
                        help='最少点赞数')
    parser.add_argument('--min-retweets', type=int, default=None,
                        help='最少转推数')

    # 内容过滤
    parser.add_argument('--filter', action='append', dest='filters',
                        choices=['images', 'videos', 'links', 'media'],
                        help='内容过滤 (可多次使用)')

    # 排除内容
    parser.add_argument('--exclude', action='append', dest='excludes',
                        choices=['replies', 'retweets'],
                        help='排除内容 (可多次使用)')

    # 仅认证用户
    parser.add_argument('--verified', action='store_true',
                        help='仅获取认证用户推文')

    args = parser.parse_args()

    try:
        # 构建高级搜索查询
        base_query = args.user if args.user else args.keyword
        is_user = args.user is not None

        search_query = build_search_query(
            base_query=base_query,
            is_user=is_user,
            since=args.since,
            until=args.until,
            lang=args.lang,
            min_faves=args.min_faves,
            min_retweets=args.min_retweets,
            filters=args.filters,
            excludes=args.excludes,
            verified=args.verified
        )

        # 显示查询信息
        print(f"查询条件: {search_query}", flush=True)
        print(f"排序方式: {args.type}", flush=True)
        print(f"目标数量: {args.max_tweets} 条", flush=True)
        print("-" * 50, flush=True)

        tweets = await fetch_tweets_with_query(
            search_query=search_query,
            max_tweets=args.max_tweets,
            search_type=args.type,
            display_name=f"@{args.user}" if args.user else args.keyword,
            save_per_page=True  # 每页实时保存
        )

        print("-" * 50, flush=True)
        print(f"抓取完成! 共 {len(tweets)} 条推文", flush=True)

        # 统计信息
        if tweets:
            total_favorites = sum(t.get('favorites', 0) or 0 for t in tweets)
            total_retweets = sum(t.get('retweets', 0) or 0 for t in tweets)
            print(f"总点赞: {total_favorites:,}", flush=True)
            print(f"总转推: {total_retweets:,}", flush=True)

        # 数据已在每页实时保存，这里只显示数据库路径
        if tweets:
            print(f"\n数据库路径: {DATABASE_PATH}", flush=True)

            # 打印示例推文
            print("\n示例推文（前3条）:", flush=True)
            for i, tweet in enumerate(tweets[:3], 1):
                print(f"\n{i}. @{tweet['author_screen_name']}", flush=True)
                text = tweet['text'][:100] + "..." if len(tweet['text']) > 100 else tweet['text']
                print(f"   {text}", flush=True)
                print(f"   {tweet['favorites']} 赞 | {tweet['retweets']} 转", flush=True)

        return tweets

    finally:
        await close_session()


if __name__ == "__main__":
    asyncio.run(main())
