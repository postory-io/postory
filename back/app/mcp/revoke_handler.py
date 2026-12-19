"""RFC 7009 adapter for public clients (SDK requires an omitted secret).

Keep authentication and token ownership checks; own the request schema instead
of patching the SDK or changing request bodies behind its authenticator.
"""
from functools import partial

from mcp.server.auth.errors import stringify_pydantic_error
from mcp.server.auth.handlers.revoke import RevocationErrorResponse
from mcp.server.auth.json_response import PydanticJSONResponse
from mcp.server.auth.middleware.client_auth import AuthenticationError, ClientAuthenticator
from pydantic import BaseModel, ValidationError
from starlette.responses import Response


class RevocationRequest(BaseModel):
    token: str
    # Unknown hints are ignored, as RFC 7009 requires.
    token_type_hint: str | None = None
    client_id: str
    client_secret: str | None = None


class PostoryRevocationHandler:
    def __init__(self, provider):
        self.provider = provider
        self.authenticator = ClientAuthenticator(provider)

    async def handle(self, request):
        try:
            client = await self.authenticator.authenticate_request(request)
        except AuthenticationError as exc:
            return PydanticJSONResponse(status_code=401, headers={"Cache-Control": "no-store", "Pragma": "no-cache"}, content=RevocationErrorResponse(
                error="unauthorized_client", error_description=exc.message,
            ))
        try:
            body = RevocationRequest.model_validate(dict(await request.form()))
        except ValidationError as exc:
            return PydanticJSONResponse(status_code=400, headers={"Cache-Control": "no-store", "Pragma": "no-cache"}, content=RevocationErrorResponse(
                error="invalid_request", error_description=stringify_pydantic_error(exc),
            ))
        loaders = [self.provider.load_access_token,
                   partial(self.provider.load_refresh_token, client)]
        if body.token_type_hint == "refresh_token":
            loaders.reverse()
        for loader in loaders:
            token = await loader(body.token)
            if token is not None:
                if token.client_id == client.client_id:
                    await self.provider.revoke_token(token)
                break
        return Response(status_code=200, headers={
            "Cache-Control": "no-store", "Pragma": "no-cache",
        })
