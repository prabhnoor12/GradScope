import logging
from fastapi.responses import JSONResponse

logger=logging.getLogger("gradscope.request")

def install_error_handling(app):
    @app.middleware("http")
    async def safe_errors(request, call_next):
        try: return await call_next(request)
        except Exception:
            request_id=getattr(request.state,"request_id",None)
            logger.exception("request_failed request_id=%s path=%s",request_id,request.url.path)
            return JSONResponse({"detail":"internal server error","request_id":request_id},status_code=500,headers={"X-Request-ID":request_id or ""})
