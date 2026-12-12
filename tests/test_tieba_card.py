import unittest
from io import BytesIO
from unittest.mock import AsyncMock, patch
from PIL import Image
import test_delivery as host
from astrbot_plugin_p5x_feed.tieba_card import parse, render
from astrbot_plugin_p5x_feed.presentation import prepare

URL = "https://tiebapic.baidu.com/forum/pic/item/test.jpg"
DATA = {"post_list": [{"floor": 1, "author_id": 42, "content": [
    {"type": 0, "text": "前文"}, {"type": 3, "origin_src": URL, "cdn_src": URL+"?small"},
    {"type": 0, "text": "后文"}]}], "user_list": [{"id": "42", "name_show": "楼主昵称"}]}


def png():
    b = BytesIO()
    Image.new("RGB", (100, 160), "green").save(b, format="PNG")
    return b.getvalue()


class NativeTests(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = host.DeliveryTests.asyncSetUp
    asyncTearDown = host.DeliveryTests.asyncTearDown

    def test_order(self):
        p, _, blocks = parse(self.post, DATA, {})
        self.assertEqual(p.author, "楼主昵称")
        self.assertEqual(blocks, [("text", "前文"), ("image", [URL, URL+"?small"]), ("text", "后文")])

    def test_pages(self):
        pages, failures = render(self.post, {}, [("image", png())]*3, None, {})
        self.assertFalse(failures)
        self.assertEqual(len(pages), 2)
        for page in pages:
            with Image.open(BytesIO(page)) as img:
                self.assertEqual(img.width, 1080)
                self.assertLessEqual(img.height, 4600)

    async def test_real_nodes(self):
        s = self.plugin.sources
        s.tb = AsyncMock(return_value=DATA)
        s.session = object()
        with patch("astrbot_plugin_p5x_feed.tieba_card.load_image", new=AsyncMock(side_effect=[None, png()])):
            chain, _, layout = await prepare(self.context, s, "bot:GroupMessage:123", [self.post], "测试", {})
        nodes = chain.chain[0].nodes
        self.assertEqual(len(nodes), 3)
        self.assertEqual(len(nodes[1].content), 1)
        self.assertTrue(nodes[1].content[0].data.startswith(b"\xff\xd8"))
        self.assertEqual(nodes[2].content[0].text, self.post.url)
        self.assertEqual(len(layout["images"]), 1)

    async def test_fallback(self):
        s = self.plugin.sources
        s.tb = AsyncMock(side_effect=TimeoutError())
        self.post.images = [URL]
        s.session = object()
        with patch("astrbot_plugin_p5x_feed.tieba_card.load_image", new=AsyncMock(return_value=None)):
            _, _, layout = await prepare(self.context, s, "bot:GroupMessage:123", [self.post], "测试",
                                         {"include_links": False})
        self.assertEqual(layout["node_count"], 2)
        self.assertEqual(layout["images"], [])
        self.assertEqual(layout["cards"], [self.post.key])
