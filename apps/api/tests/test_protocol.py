import json
import unittest
from unittest.mock import patch

import httpx

from app.model_client import complete
from app.schemas import Model


class ProtocolTest(unittest.IsolatedAsyncioTestCase):
    async def test_json_compat(self):
        sent = []

        def provider(request):
            self.assertEqual(request.url.path, "/v1/chat/completions")
            sent.append(json.loads(request.content))
            if len(sent) == 1:
                return httpx.Response(400, json={"error": "unsupported response_format"})
            result = {"patch": {"style": {"theme": "dark"}}}
            return httpx.Response(
                200, json={"choices": [{"message": {"content": json.dumps(result)}}]}
            )

        client = httpx.AsyncClient(transport=httpx.MockTransport(provider))
        model = Model(name="demo", model="test", baseUrl="http://localhost/v1/")
        with patch("app.model_client.httpx.AsyncClient", return_value=client):
            reply = await complete(model, [{"role": "user", "content": "return JSON"}])
        self.assertEqual(reply["patch"]["style"]["theme"], "dark")
        self.assertEqual(sent[0]["response_format"]["type"], "json_object")
        self.assertNotIn("response_format", sent[1])
