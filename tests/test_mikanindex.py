import importlib.util
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from pyquery import PyQuery


class MikanIndexTest(TestCase):
    def setUp(self):
        # Exercise the plugin without starting Flask, Redis or the scheduler.
        class Spider:
            def setparam(self, indexer, keyword):
                self.keyword = keyword
                self.fields = indexer.fields
                self.list = {"selector": "legacy"}

        class Client:
            def search(self, seq, idx, word, filters, media, source):
                return word

        modules = patch.dict(sys.modules, {
            "app.plugins.modules._base": SimpleNamespace(_IPluginModule=object),
            "app.indexer.client._spider": SimpleNamespace(TorrentSpider=Spider),
            "app.indexer.client.builtin": SimpleNamespace(BuiltinIndexer=Client),
        })
        modules.start()
        self.addCleanup(modules.stop)
        path = Path(__file__).resolve().parents[1] / "app/plugins/modules/mikanindex.py"
        spec = importlib.util.spec_from_file_location("mikanindex", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        self.plugin = module.MikanIndex()
        self.plugin.info = Mock()
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.plugin.get_data_path = lambda: folder.name
        self.client = Client()
        self.spider = Spider()
        self.site = SimpleNamespace(id="mikanani", domain="https://mikanime.tv/", fields={})
        self.plugin.init_config()
        self.addCleanup(self.plugin.stop_service)

    def test_search_and_classic(self):
        episode = ('<td><a class="magnet-link-wrap" href="/Home/Episode/test">标题</a>'
                   '<a class="js-magnet" data-clipboard-text="magnet:?test"></a></td>')
        for keyword, prefix, suffix in [
            ("标题", "<td><input type=checkbox></td>", "<td>日期</td>"),
            ("标题", "", "<td>日期</td>"),
            (None, '<td>日期</td><td><a class="magnet-link-wrap" href="/Home/PublishGroup/1">组</a></td>', ""),
        ]:
            with self.subTest(prefix=prefix):
                row_class = "js-search-results-row" if keyword else ""
                html = (f'<div class="episode-table"><table class="tbl-border"><tbody><tr class="{row_class}">'
                        f'{prefix}{episode}<td>300 MB</td>{suffix}<td></td><td></td></tr></tbody></table></div>')
                self.spider.setparam(self.site, keyword)
                for base in ("", "https://mikanani.me"):
                    doc = PyQuery(html)
                    if base:
                        doc.make_links_absolute(base + "/")
                    row = doc(self.spider.list["selector"])
                    self.assertEqual(len(row), 1)
                    data = {}
                    for key, rule in self.spider.fields.items():
                        item = row(rule["selector"]).clone()
                        data[key] = item.attr(rule["attribute"]) if "attribute" in rule else item.text()
                    self.assertEqual(data, dict(title="标题", details=base + "/Home/Episode/test",
                                                download="magnet:?test", size="300 MB", date_added="日期"))
                self.assertEqual(self.site.fields, {})

    def test_check_is_opt_in_and_only_runs_once(self):
        self.assertIsNone(self.plugin._check)
        self.site.name, self.site.pri = "mikan1", 1
        client = Mock()
        client.get_indexers.return_value = [self.site]
        client.search.return_value = [SimpleNamespace(enclosure="example")]
        check = Path(self.plugin.get_data_path()) / "check-once.txt"
        check.write_text("测试番组", encoding="utf-8")
        with patch.dict(sys.modules, {
            "app.indexer.client.builtin": SimpleNamespace(BuiltinIndexer=lambda: client),
            "app.utils.types": SimpleNamespace(SearchType=SimpleNamespace(PLUGIN="plugin")),
        }):
            self.plugin._check_once(check)
            self.plugin._check_once(check)
        client.search.assert_called_once_with(99, self.site, "测试番组", {"site": ["mikan1"]}, None, "plugin")
        self.assertFalse(check.exists())

    def test_scope_and_uninstall(self):
        media = SimpleNamespace(cn_name="中文名", en_name="Title", keyword=None)

        def query():
            return self.client.search(1, self.site, "Title", {}, media, None)

        self.plugin.init_config()
        self.assertEqual(query(), "中文名")
        media.en_name, media.tmdb_id = None, "42"
        self.assertEqual(query(), "中文名")
        media.keyword = "Title"
        self.assertEqual(query(), "Title")
        media.keyword = None
        self.site.domain = "https://example.org/"
        self.spider.setparam(self.site, "Title")
        self.assertEqual(self.spider.list["selector"], "legacy")
        self.assertEqual(query(), "Title")
        self.site.domain = "https://mikanani.me/"
        self.plugin.stop_service()
        self.assertEqual(query(), "Title")
