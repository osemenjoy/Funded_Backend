from fastapi import APIRouter, Depends

from app.modules.auth.dependencies import get_current_admin
from app.modules.funding.admin_router import router as funding_router
from app.modules.professors.admin_router import router as professors_router
from app.modules.universities.admin_router import router as universities_router
from app.modules.verification.admin_router import router as verification_router

router = APIRouter(dependencies=[Depends(get_current_admin)])
router.include_router(universities_router, prefix="/universities", tags=["admin: universities"])
router.include_router(funding_router, tags=["admin: funding"])
router.include_router(professors_router, prefix="/professors", tags=["admin: professors"])
router.include_router(verification_router, tags=["admin: verification"])
