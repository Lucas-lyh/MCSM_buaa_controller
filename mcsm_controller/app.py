from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from mcsm_controller.database import init_db
from mcsm_controller.routes import router


def create_app() -> FastAPI:
    app = FastAPI(title="MCSM Controller")
    init_db()
    app.mount("/static", StaticFiles(directory="mcsm_controller/static"), name="static")
    app.include_router(router)
    return app
