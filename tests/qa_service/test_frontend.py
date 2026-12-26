import asyncio

import httpx

from qa_service.api import app


def test_chat_page_and_static_files():
    async def check():
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://qa"
        ) as client:
            page = await client.get("/")
            assert page.status_code == 200
            assert page.headers["cache-control"] == "no-cache"
            assert 'src="/ui/js/app.js?v=sse"' in page.text
            script = await client.get("/ui/js/app.js?v=sse")
            assert script.headers["cache-control"] == "no-cache"
            assert "refreshAnalytics" in script.text
            cached = await client.get(
                "/ui/js/app.js?v=sse",
                headers={"If-None-Match": script.headers["etag"]},
            )
            assert cached.status_code == 304
            assert cached.headers["cache-control"] == "no-cache"
            for path in (
                "js/app.js",
                "js/api.js",
                "js/chat.js",
                "js/citations.js",
                "js/upload.js",
                "js/progress.js",
                "css/upload.css",
                "css/styles.css",
                "css/chat.css",
                "assets/logo.svg",
            ):
                assert (await client.get("/ui/" + path)).status_code == 200
            assert (await client.get("/ui/qa_service/api.py")).status_code == 404
            assert (
                await client.post("/api/chat", json={"question": ""})
            ).status_code == 422

    asyncio.run(check())
