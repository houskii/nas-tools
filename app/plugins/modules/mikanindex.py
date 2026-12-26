"""NAS-Tools 3.4.1 compatibility for Mikan's search and Classic tables."""
from copy import deepcopy
from functools import wraps
from pathlib import Path
import re
from threading import Timer
from urllib.parse import urlsplit

from app.plugins.modules._base import _IPluginModule


def _is_mikan(indexer):
    return (getattr(indexer, "id", None) == "mikanani"
            and urlsplit(indexer.domain).hostname in {"mikanime.tv", "mikanani.me"})


def _fields(fields, search):
    # Classic includes a group link with the same CSS class as the episode.
    # Feapder normally resolves relative hrefs before handing HTML to PyQuery.
    title = 'a.magnet-link-wrap[href*="/Home/Episode/"]'
    updated = deepcopy(fields)
    updated.update({
        "title": {"selector": title},
        "details": {"selector": title, "attribute": "href"},
        "download": {"selector": "a.js-magnet[data-clipboard-text]",
                     "attribute": "data-clipboard-text"},
        "size": {"selector": "td:nth-last-child(4)" if search else "td:nth-child(4)"},
        "date_added": {"selector": "td:nth-last-child(3)" if search else "td:first-child"},
    })
    return updated


def _setparam(original):
    @wraps(original)
    def configure(spider, indexer, *args, **kwargs):
        result = original(spider, indexer, *args, **kwargs)
        if _is_mikan(indexer):
            search = bool(spider.keyword)
            spider.list = {"selector": "tr.js-search-results-row" if search else
                           "table.tbl-border tbody tr:has(a.js-magnet)"}
            spider.fields = _fields(spider.fields, search)
        return result
    return configure


def _search(original):
    @wraps(original)
    def search(client, order_seq, indexer, key_word, filter_args, match_media, in_from):
        # Only localize the automatically chosen English title. Respect manual keywords.
        if _is_mikan(indexer) and match_media and not getattr(match_media, "keyword", None):
            cn = getattr(match_media, "cn_name", None) or getattr(match_media, "title", "")
            en = getattr(match_media, "en_name", None)
            # Searcher may fetch the English translation separately from TMDB.
            translated = (not en and getattr(match_media, "tmdb_id", None)
                          and isinstance(key_word, str) and key_word.isascii())
            if cn and re.search(r"[\u4e00-\u9fff]", cn) and (key_word == en or translated):
                key_word = cn
        return original(client, order_seq, indexer, key_word, filter_args, match_media, in_from)
    return search


class MikanIndex(_IPluginModule):
    """Optional deployment check: MikanIndex/check-once.txt contains a single title."""
    module_name = "蜜柑索引修复"
    module_desc = "适配蜜柑搜索和列表页，自动搜索优先使用中文番名。"
    module_color = "#df7818"
    module_version = "1.1"
    module_author = "Local"
    module_config_prefix = "mikanindex_"
    auth_level = 2

    def __init__(self):
        self._hooks = []
        self._check = None

    @staticmethod
    def get_fields():
        return []

    def get_state(self):
        return bool(self._hooks)

    def init_config(self, config=None):
        from app.indexer.client._spider import TorrentSpider
        from app.indexer.client.builtin import BuiltinIndexer

        if self._hooks:
            return
        for cls, name, wrapper in ((TorrentSpider, "setparam", _setparam),
                                   (BuiltinIndexer, "search", _search)):
            original = getattr(cls, name)
            wrapped = wrapper(original)
            self._hooks.append((cls, name, original, wrapped))
            setattr(cls, name, wrapped)
        self.info("已启用蜜柑搜索和列表解析")
        # Wait until PluginManager has loaded all clients. No query on normal starts.
        check = Path(self.get_data_path()) / "check-once.txt"
        if check.is_file() and not check.is_symlink() and check.stat().st_size <= 256:
            self._check = Timer(10, self._check_once, args=(check,))
            self._check.daemon = True
            self._check.start()

    def _check_once(self, path):
        """Run the normal indexer and filters without downloading or replacing web results."""
        from app.indexer.client.builtin import BuiltinIndexer
        from app.utils.types import SearchType

        try:
            if path.is_symlink() or not path.is_file():
                return
            title = path.read_text(encoding="utf-8").strip()
            if not re.fullmatch(r"[\w .-]{1,80}", title):
                self.warn("跳过无效的检索测试标题")
                return
            path.unlink()
            client = BuiltinIndexer()
            site = next(s for s in client.get_indexers(check=True, public=False) if _is_mikan(s))
            results = client.search(100 - int(site.pri), site, title, {"site": [site.name]},
                                    None, SearchType.PLUGIN) or []
            linked = sum(bool(item.enclosure) for item in results)
            self.info(f"{site.name} 自检 {title}，有效 {len(results)}，带下载链接 {linked}")
        except Exception as exc:
            self.warn(f"检索自检失败 {type(exc).__name__}")

    def stop_service(self):
        if self._check:
            self._check.cancel()
            self._check = None
        while self._hooks:
            cls, name, original, wrapped = self._hooks.pop()
            if getattr(cls, name) is wrapped:
                setattr(cls, name, original)
