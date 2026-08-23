import uuid

def install_request_context(app):
    @app.middleware("http")
    async def request_context(request, call_next):
        request.state.request_id = request.headers.get("x-request-id") or "req_" + uuid.uuid4().hex[:24]
        request.state.client_ip = request.client.host if request.client else None
        response = await call_next(request)
        response.headers["X-Request-ID"] = request.state.request_id
        return response
