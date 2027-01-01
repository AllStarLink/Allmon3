import json
import tempfile
import unittest
from pathlib import Path

from aiohttp.test_utils import make_mocked_request

from asl_allmon.allmon3_server import ServerWS
from asl_allmon.node_configs import ASLNodeConfigException, NodeConfigs


OWNER = """[1999]
host = localhost
user = test
pass = private
pollinterval = 0.5
multinodes = 1999,2000,2001,2002
"""


class PluginConfigTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.source = Path(directory.name, "allmon3.ini")

    def parse(self, contents, base="/allmon3/", filter_list=None):
        self.source.write_text(contents, encoding="utf-8")
        return NodeConfigs(self.source, filter_list, base)

    async def test_ordered_discovery_owner_and_members(self):
        contents = OWNER + """plugin.FIRST.location = both
plugin.Second.url = /weather/?units=metric&label=one%20two&label=two%25
plugin.first.url = plugins/first/index.html
plugin.second.location = before
[2001]
colocated_on = 1999
plugin.replacement.url = plugins/replace/
plugin.replacement.location = after
[2002]
colocated_on = 1999
plugins = off
"""
        for base in ("/", "/allmon3/"):
            with self.subTest(base=base):
                nodes = self.parse(contents, base)
                nodes.nodes[1999].monport = 16700
                nodes.nodes[1999].cmdport = 16701
                server = ServerWS(None, nodes, None)
                self.assertEqual(nodes.all_nodes[0], 1999)
                self.assertEqual(set(nodes.all_nodes), {1999, 2000, 2001, 2002})

                async def discover(member):
                    request = make_mocked_request("GET", f"/node/{member}/config")
                    return await server._ServerWS__proc_node(request)

                configurations = {}
                for node in nodes.all_nodes:
                    response = await discover(node)
                    self.assertEqual(response.status, 200)
                    config = json.loads(response.text)["SUCCESS"]
                    self.assertEqual(set(config), {"statport", "cmdport", "plugins", "pollSeconds"})
                    self.assertEqual((config["statport"], config["cmdport"], config["pollSeconds"]),
                                     (16700, 16701, 0.5))
                    configurations[node] = config["plugins"]
                self.assertEqual(configurations[1999], [
                    {"name": "first", "url": "plugins/first/index.html", "location": "both"},
                    {"name": "second", "url": "/weather/?units=metric&label=one%20two&label=two%25",
                     "location": "before"},
                ])
                self.assertEqual(configurations[2000], configurations[1999])
                self.assertEqual(configurations[2001], [
                    {"name": "replacement", "url": "plugins/replace/", "location": "after"},
                ])
                self.assertEqual(configurations[2002], [])
                self.assertEqual((await discover(9999)).status, 404)

    def test_single_monitored_node_does_not_create_a_colocated_command_route(self):
        nodes = self.parse(OWNER.replace("1999,2000,2001,2002", "2000"))
        self.assertEqual(nodes.all_nodes, [1999])
        self.assertEqual(nodes.colo_nodes, {})
        self.assertEqual(set(nodes.nodes[1999].node_mon_list), {2000})

    def test_obsolete_options_are_ignored_and_redacted(self):
        with self.assertLogs("asl_allmon.node_configs", "WARNING") as logs:
            nodes = self.parse(OWNER + """iframepre = https://legacy.invalid/path?private=1%20
[2000]
colocated_on = 1999
iframepost = other-private-value
""")
        self.assertEqual(nodes.plugins[2000], [])
        self.assertEqual(logs.output, [
            "WARNING:asl_allmon.node_configs:Obsolete node configuration [1999] iframepre ignored",
            "WARNING:asl_allmon.node_configs:Obsolete node configuration [2000] iframepost ignored",
        ])

    def test_invalid_definitions_reject_the_entire_candidate(self):
        for contents, key in (
            ("plugin.test.url = local.html\n", "plugin.test.location"),
            ("plugin.test.location = below\n", "plugin.test.location"),
            ("plugin.K.url = local.html\n", "plugin.K.url"),
            ("plugin.test.url = one\nplugin.TEST.url = two\n", "plugin.test.url"),
            ("plugins = off\nplugin.test.url = one\nplugin.test.location = after\n", "plugins"),
            ("[2000]\ncolocated_on = 9999\n", "colocated_on"),
            ("[2000]\n" + OWNER.split("\n", 1)[1].split("multinodes", 1)[0], "multinodes"),
            ("[2999]\nmultinodes = 2000\n", "multinodes"),
        ):
            with self.subTest(key=key):
                with self.assertRaises(ASLNodeConfigException) as error:
                    self.parse(OWNER + contents, filter_list=["1999"])
                self.assertTrue(str(error.exception).endswith(key))

    def test_invalid_urls_do_not_echo_values(self):
        for value in (
            "https:other", "//other/x", "?", "?key=value", "a#fragment",
            "../x", "%2e%2e/x", "a%2fb", "a%5Cb", "a\\b", "the%ZZpath",
            "a?%6Eode=1", "a?CMDPORT=1", "a?EmbedLoc=before", "a?x=%01",
            "a/%252e", "a?x=%250a", "a?x=%FF",
        ):
            with self.subTest(value=value):
                with self.assertRaises(ASLNodeConfigException) as error:
                    self.parse(OWNER + f"plugin.test.url = {value}\nplugin.test.location = after\n")
                self.assertEqual(str(error.exception), "Invalid node configuration [1999] plugin.test.url")
