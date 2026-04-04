"""A scripted WMS endpoint for webhook tests."""

from __future__ import annotations

import json

import httpx

from cartwright.wms import DELIVERY_HEADER, WebhookSender

URL = "https://wms.example.com/hooks/cartwright"
SECRET = "whsec-test"


class Receiver:
    """Answers from a script, repeating the last answer, and remembers every request."""

    def __init__(self, *answers: int | Exception) -> None:
        self.answers = list(answers)
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        answer = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        if isinstance(answer, Exception):
            raise answer
        return httpx.Response(answer)

    def seen(self) -> list[str]:
        """Delivery ids in the order the requests came in."""
        return [request.headers[DELIVERY_HEADER] for request in self.requests]

    def states(self) -> list[str]:
        """The task state each request reported."""
        return [json.loads(request.content)["task"]["state"] for request in self.requests]


def sender_for(receiver: Receiver) -> WebhookSender:
    client = httpx.AsyncClient(transport=httpx.MockTransport(receiver))
    return WebhookSender(URL, SECRET, client=client)
