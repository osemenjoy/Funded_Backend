from fastapi import APIRouter, Depends

from app.modules.auth.dependencies import get_current_admin

router = APIRouter(dependencies=[Depends(get_current_admin)])
