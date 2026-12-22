"""Download a document through a remote Chromium session."""
import asyncio
import base64
from contextlib import suppress
from urllib.parse import urljoin, urlsplit

from playwright.async_api import Error, async_playwright


def allowed_url(url, hosts):
    target = urlsplit(url)
    return (target.scheme in {"http", "https"} and target.hostname in hosts
            and target.username is None and target.password is None)


async def browser_fetch(endpoint, url, hosts, max_bytes):
    async with asyncio.timeout(12), async_playwright() as playwright:
        browser = await playwright.chromium.connect(endpoint, timeout=3000)
        try:
            page = await browser.new_page()
            cdp = await page.context.new_cdp_session(page)
            result = asyncio.get_running_loop().create_future()

            async def receive(event):
                request_id = event["requestId"]
                try:
                    status = event.get("responseStatusCode")
                    final_url = event["request"]["url"]
                    headers = {header["name"].lower(): header["value"]
                               for header in event.get("responseHeaders", [])}
                    if status in {301, 302, 303, 307, 308} and "location" in headers:
                        if not allowed_url(urljoin(final_url, headers["location"]), hosts):
                            raise ValueError("Browser redirect host is not configured")
                        await cdp.send("Fetch.continueResponse", {"requestId": request_id})
                        return
                    if status != 200:
                        raise ValueError(f"Browser HTTP {status or 'request failed'}")
                    stream = (await cdp.send("Fetch.takeResponseBodyAsStream",
                                             {"requestId": request_id}))["stream"]
                    body = bytearray()
                    try:
                        while True:
                            chunk = await cdp.send("IO.read", {"handle": stream, "size": 65536})
                            data = chunk["data"]
                            body.extend(base64.b64decode(data) if chunk.get("base64Encoded") else data.encode())
                            if len(body) > max_bytes:
                                raise ValueError("Browser download exceeds 25 MiB")
                            if chunk["eof"]:
                                break
                    finally:
                        await cdp.send("IO.close", {"handle": stream})
                    if not result.done():
                        result.set_result((body, headers.get("content-type", "").lower(), final_url))
                except Exception as error:
                    if not result.done():
                        result.set_exception(error)
                with suppress(Error):
                    await cdp.send("Fetch.failRequest", {"requestId": request_id, "errorReason": "Aborted"})

            cdp.on("Fetch.requestPaused", receive)
            await cdp.send("Fetch.enable", {"patterns": [{"resourceType": "Document", "requestStage": "Response"}]})
            try:
                await page.goto(url, timeout=10000)
            except Error:
                if not result.done():
                    raise
            return result.result()
        finally:
            await browser.close()
