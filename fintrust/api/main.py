"""FinTrust case-management REST API.

Run:  uvicorn fintrust.api.main:app --reload
Docs: http://localhost:8000/docs"""

from __future__ import annotations

from typing import Annotated, Literal

from fastapi import Depends, FastAPI, HTTPException, Path, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from .. import __version__
from ..config import get_settings
from ..genai.llm import gemini_enabled
from ..genai.rag import get_policy_index
from ..schemas import CaseCreate, Principal, ReviewDecisionIn, Role
from ..security import authenticate
from ..service import CaseService, ServiceError

app = FastAPI(
    title="FinTrust Bank - AI-Assisted Fraud Investigation API",
    version=__version__,
    description=(
        "Synthetic training system. Organises dispute evidence, recommends a review route and enforces a "
        "mandatory human decision gate. It never issues refunds, freezes accounts or makes fraud determinations."
    ),
)
bearer = HTTPBearer(auto_error=False)


@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Cache-Control"] = "no-store"
    response.headers["Referrer-Policy"] = "no-referrer"
    return response


@app.exception_handler(ServiceError)
async def service_error_handler(_: Request, exc: ServiceError):
    return JSONResponse(status_code=exc.status_code, content={"detail": exc.detail})


@app.exception_handler(RequestValidationError)
async def validation_error_handler(_: Request, exc: RequestValidationError):
    errors = [{"loc": e["loc"], "msg": e["msg"], "type": e["type"]} for e in exc.errors()]
    return JSONResponse(status_code=422, content={"detail": errors})


def current_principal(creds: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)]) -> Principal:
    principal = authenticate(creds.credentials if creds else None)
    if principal is None:
        raise HTTPException(status_code=401, detail="Invalid or missing bearer token",
                            headers={"WWW-Authenticate": "Bearer"})
    return principal


def service() -> CaseService:
    return CaseService()


User = Annotated[Principal, Depends(current_principal)]
Svc = Annotated[CaseService, Depends(service)]
CaseId = Annotated[str, Path(pattern=r"^BFS-FRD-\d{4,6}$")]


@app.get("/health")
def health():
    s = get_settings()
    return {
        "status": "ok",
        "version": __version__,
        "llm": "gemini" if gemini_enabled() else "offline-deterministic",
        "default_runtime": s.default_runtime,
        "synthetic_data_only": True,
    }


@app.get("/me")
def me(user: User):
    return user.model_dump(mode="json")


@app.post("/cases", status_code=201)
def create_case(payload: CaseCreate, user: User, svc: Svc):
    case = svc.create_case(payload, user)
    return svc.customer_view(case) if user.role == Role.CUSTOMER else svc.get_case(case["case_id"], user)


@app.get("/cases")
def list_cases(user: User, svc: Svc, status: str | None = Query(None, pattern=r"^[A-Z_]{3,40}$")):
    return svc.list_cases(user, status)


@app.get("/cases/{case_id}")
def get_case(case_id: CaseId, user: User, svc: Svc):
    return svc.get_case(case_id, user)


@app.post("/cases/{case_id}/investigate")
def investigate(case_id: CaseId, user: User, svc: Svc, runtime: Literal["langgraph", "adk"] = "langgraph"):
    return svc.investigate(case_id, runtime, user).model_dump(mode="json")


@app.get("/cases/{case_id}/report")
def get_report(case_id: CaseId, user: User, svc: Svc):
    case = svc.get_case(case_id, user)
    if user.role == Role.CUSTOMER:
        raise HTTPException(status_code=403, detail="Investigation reports are internal")
    if not case.get("report"):
        raise HTTPException(status_code=404, detail="No investigation report yet")
    return case["report"]


@app.get("/review-queue")
def review_queue(user: User, svc: Svc):
    return svc.review_queue(user)


@app.post("/cases/{case_id}/review")
def review(case_id: CaseId, decision: ReviewDecisionIn, user: User, svc: Svc):
    return svc.review(case_id, decision, user)


@app.get("/cases/{case_id}/audit")
def audit(case_id: CaseId, user: User, svc: Svc):
    return svc.audit_trail(case_id, user)


@app.get("/audit/verify")
def verify_audit(user: User, svc: Svc):
    return svc.verify_audit(user)


@app.get("/policies")
def policies(user: User):
    if user.role == Role.CUSTOMER:
        raise HTTPException(status_code=403, detail="Forbidden")
    index = get_policy_index()
    docs: dict[str, dict] = {}
    for c in index.chunks:
        d = docs.setdefault(c.doc_id, {"doc_id": c.doc_id, "title": c.title, "version": c.version, "sections": []})
        d["sections"].append({"chunk_id": c.chunk_id, "section": c.section})
    return {"backend": index.backend, "documents": list(docs.values())}
