"""Self-hosted administrator settings. Never serialize the submitted credential."""

import os
from urllib.parse import urlsplit

from fastapi import HTTPException, Request

from ..infrastructure.site_model import Update
from .journal import require
from .storage import identity, is_admin


def register(app, store, token, models):
    def authorize(db, req):
        owner = identity(db, token(req))["owner"]
        require(is_admin(db, owner), "仅管理员可配置本站模型", 403)

    @app.get("/api/site-model")
    async def settings(req: Request):
        with store.connection() as db:
            authorize(db, req)
        return models.status()

    @app.api_route("/api/site-model", methods=["PUT", "DELETE"])
    async def change(req: Request):
        with store.connection() as db:
            authorize(db, req)
        require(models.source != "environment", "请在服务器环境中修改模型配置", 409)
        value = None
        if req.method == "PUT":
            origin = urlsplit(os.getenv("DAYBITES_PUBLIC_ORIGIN") or str(req.base_url))
            require(
                origin.scheme == "https"
                or origin.hostname in {"localhost", "127.0.0.1", "::1"},
                "请通过 HTTPS 或本机地址配置密钥",
                403,
            )
            require(
                req.headers.get("content-type", "").split(";")[0] == "application/json"
            )
            body = await req.body()
            require(len(body) <= 8192, "配置过长", 413)
            value = Update.model_validate_json(body)
            require(value.provider in models.available_providers, "本站未启用此服务商", 400)
        with store.transaction() as db:
            authorize(db, req)
            try:
                models.write(db, value)
            except (OSError, ValueError):
                raise HTTPException(503, "无法保存密钥，请检查服务器凭据配置") from None
        models.current = value
        models.source = "saved" if value else "none"
        return models.status()
