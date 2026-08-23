from contextlib import asynccontextmanager
from pathlib import Path
import os
import time


def create_app():
    try:
        from fastapi import FastAPI, APIRouter, HTTPException
        from fastapi.responses import FileResponse, JSONResponse
    except Exception as exc:
        raise RuntimeError("FastAPI is required for gradscope.server. Install fastapi.") from exc
    from .storage import Storage
    from .api import include_routes
    from .config import get_config
    from .repositories import get_identity_repository, get_run_repository, get_tenant_repository
    import os
    from .auth import authenticate, authenticate_session, is_legacy_admin_key
    from .rate_limit import RateLimiter, RateLimitExceeded, RateLimitBackendUnavailable
    from .audit import record as audit_record

    static_dir = Path(__file__).with_name("static")
    legacy_api_key = os.environ.get("GRADSCOPE_API_KEY")
    auth_required = bool(os.environ.get("GRADSCOPE_ADMIN_API_KEY") or legacy_api_key or os.environ.get("GRADSCOPE_REQUIRE_AUTH", "").lower() in {"1", "true", "yes"})
    rate_limiter = RateLimiter.from_environment()

    @asynccontextmanager
    async def lifespan(app):
        repository = get_run_repository()
        identity_repository = get_identity_repository()
        tenant_repository = get_tenant_repository()
        app.state.run_repository = repository
        if os.environ.get("GRADSCOPE_DB_BACKEND", "sqlite").lower() == "sqlite":
            Storage.recover_incomplete_runs()
        yield
        if os.environ.get("GRADSCOPE_DB_BACKEND", "sqlite").lower() == "sqlite":
            Storage.close()
        elif hasattr(repository, "database"):
            repository.database.close()
        if hasattr(identity_repository, "database") and identity_repository.database is not getattr(repository, "database", None):
            identity_repository.database.close()
        if hasattr(tenant_repository, "database") and tenant_repository.database not in {getattr(repository, "database", None), getattr(identity_repository, "database", None)}:
            tenant_repository.database.close()

    async def security_middleware(request, call_next):
        supplied_key = request.headers.get("x-gradscope-api-key")
        client_ip = request.client.host if request.client else None
        user = authenticate(supplied_key, client_ip) or authenticate_session(request.cookies.get("gradscope_session"))
        if user and user.get("kind") == "session" and os.environ.get("GRADSCOPE_DB_BACKEND", "sqlite").lower() == "postgres":
            from .repositories import get_security_repository
            if not get_security_repository().user_ip_allowed(user["user_id"], request.client.host if request.client else ""):
                user = None
        if is_legacy_admin_key(supplied_key):
            user = {"user_id": "admin", "username": "admin", "role": "admin"}
        request.state.user = user
        request.state.auth_required = auth_required
        public_claim = request.url.path.endswith("/invitations/claim")
        public_saml = request.url.path in {"/auth/enterprise/saml/login", "/auth/enterprise/saml/acs", "/auth/enterprise/saml/metadata"}
        public_event_ingestion = request.url.path.startswith("/api/v1/projects/") and request.url.path.endswith("/envelope")
        if auth_required and user is None and request.url.path not in {"/healthz", "/readyz", "/app.css", "/app.js"} and not public_claim and not public_saml and not public_event_ingestion:
            audit_record("auth.failure", metadata={"path": request.url.path}, ip_address=request.client.host if request.client else None, user_agent=request.headers.get("user-agent"))
            return JSONResponse({"detail": "unauthorized"}, status_code=401)
        if supplied_key and user:
            audit_record("auth.api_key_accepted", actor_id=user.get("user_id"), organization_id=user.get("org_id"), resource_type="api_key", resource_id=user.get("key_id"), metadata={"kind": user.get("kind", "user"), "path": request.url.path}, ip_address=request.client.host if request.client else None, user_agent=request.headers.get("user-agent"))
        if request.url.path in {"/healthz", "/readyz"}:
            return await call_next(request)
        cfg = get_config()
        client = request.client.host if request.client else "unknown"
        identity = user.get("user_id") if user else "anonymous"
        if user is None and auth_required and request.url.path not in {"/healthz", "/readyz"} and not public_claim and not public_saml and not public_event_ingestion:
            bucket_key, limit, window = f"auth:{client}", 10, 60
        elif user and user.get("kind") == "service":
            bucket_key, limit, window = f"service:{identity}:{client}", 100000, 60
        elif request.url.path.startswith("/auth") or request.url.path.startswith("/organizations"):
            bucket_key, limit, window = f"admin:{identity}:{client}", 60, 60
        elif request.url.path.startswith("/export") or "export" in request.url.path:
            bucket_key, limit, window = f"export:{identity}", 20, 60
        else:
            bucket_key, limit, window = f"api:{identity}:{client}", cfg.api_rate_limit, cfg.api_rate_window_seconds
        try:
            remaining, retry_after = rate_limiter.check(bucket_key, limit, window)
        except RateLimitBackendUnavailable:
            return JSONResponse({"detail": "rate limit backend unavailable"}, status_code=503)
        except RateLimitExceeded as exc:
            return JSONResponse({"detail": "rate limit exceeded"}, status_code=429, headers={"Retry-After": str(exc.retry_after)})
        response = await call_next(request)
        response.headers["X-RateLimit-Remaining"] = str(remaining)
        response.headers["X-RateLimit-Limit"] = str(limit)
        return response

    app = FastAPI(title="GradScope", version="0.1.0", lifespan=lifespan)
    from fastapi.staticfiles import StaticFiles
    app.mount("/js", StaticFiles(directory=static_dir / "js"), name="static-js")
    app.mount("/features", StaticFiles(directory=static_dir / "features"), name="static-features")
    from .middleware import install_request_context, install_security_headers, install_error_handling
    install_error_handling(app)
    install_security_headers(app)
    install_request_context(app)
    app.middleware("http")(security_middleware)

    @app.get("/healthz")
    async def healthz():
        return {"status": "ok"}

    @app.get("/readyz")
    async def readyz():
        if os.environ.get("GRADSCOPE_DB_BACKEND", "sqlite").lower() == "postgres":
            health = app.state.run_repository.database.health()
        else:
            health = Storage.health()
        health["rate_limit_backend"] = rate_limiter.backend
        health["rate_limit_ready"] = rate_limiter.ready
        if not rate_limiter.ready:
            health["ready"] = False
            health["status"] = "degraded"
            health["rate_limit_error"] = rate_limiter.error
        return JSONResponse(health, status_code=200 if health["ready"] else 503)

    @app.get("/metrics")
    async def metrics():
        return Storage.metrics()

    @app.get("/", response_class=FileResponse)
    async def index():
        return FileResponse(static_dir / "index.html", media_type="text/html")

    @app.get("/app.css", response_class=FileResponse)
    async def app_css():
        return FileResponse(static_dir / "app.css", media_type="text/css")

    @app.get("/app.js", response_class=FileResponse)
    async def app_js():
        return FileResponse(static_dir / "app.js", media_type="application/javascript")

    include_routes(app, APIRouter, HTTPException)
    return app


def serve(host: str = "127.0.0.1", port: int = 8000):  # pragma: no cover
    try:
        import uvicorn
    except Exception as exc:
        raise RuntimeError("uvicorn is required for gradscope.server. Install uvicorn.") from exc
    uvicorn.run(create_app(), host=host, port=port)
