import unittest

from dsh_lua.api import ApplicationError
from dsh_lua.host.model_http import responses_endpoint


class ResponsesEndpointTest(unittest.TestCase):
    def test_joins_origin_and_existing_v1(self):
        origin = "http://127.0.0.1:11434"
        self.assertEqual(responses_endpoint(origin), origin + "/v1/responses")
        self.assertEqual(responses_endpoint(origin + "/v1"), origin + "/v1/responses")
        self.assertEqual(responses_endpoint(origin + "/v1/"), origin + "/v1/responses")
        self.assertEqual(responses_endpoint(origin + "/anthropic"), origin + "/anthropic/v1/responses")

    def test_rejects_query_and_non_loopback_http(self):
        with self.assertRaises(ApplicationError) as query:
            responses_endpoint("http://127.0.0.1:11434?x=1")
        self.assertEqual(query.exception.code, "invalid_endpoint")
        with self.assertRaises(ApplicationError) as remote:
            responses_endpoint("http://example.invalid")
        self.assertEqual(remote.exception.code, "invalid_endpoint")
        with self.assertRaises(ApplicationError) as missing:
            responses_endpoint(None)
        self.assertEqual(missing.exception.code, "invalid_endpoint")
