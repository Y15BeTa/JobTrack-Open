"""Local workspace routes. Data access stays in src/store/."""
from __future__ import annotations

import json
import sqlite3
import threading
from datetime import datetime
from pathlib import Path

from fastapi import Depends, HTTPException, Request
from fastapi.responses import JSONResponse, Response

from src.store.workspace import collect, ConflictError, export_workspace, history, save_job_round, save_record, save_taxonomy, delete_job_round, state

_write_lock = threading.Lock()


def backup_database(engine):
    """SQLite online backup includes ALL tables; works with active WAL."""
    path = engine.url.database
    if engine.dialect.name != "sqlite" or not path or path == ":memory:":
        raise ValueError("完整备份仅用于文件型 SQLite 数据库")
    source = Path(path).resolve()
    backup_dir = source.parent / "backups"
    backup_dir.mkdir(exist_ok=True)
    target = backup_dir / ("jobtrack-" + datetime.now().strftime("%Y%m%d-%H%M%S-%f") + ".db")
    with sqlite3.connect(source) as src, sqlite3.connect(target) as dest:
        src.backup(dest)
    return target


def install_workspace(app, engine, get_db, templates, is_local_admin):
    def guard(request, write=False):
        if not is_local_admin(request):
            raise HTTPException(403, "工作台仅开放给本机访问")
        if write:
            if request.headers.get("x-jobtrack-request") != "workspace":
                raise HTTPException(403, "请从工作台执行此操作")
            origin = request.headers.get("origin")
            if origin and origin != str(request.base_url).rstrip("/"):
                raise HTTPException(403, "不接受跨站写入")

    @app.get("/workspace")
    def workspace_page(request: Request):
        guard(request)
        return templates.TemplateResponse(request, "workspace.html", {})

    @app.get("/api/workspace/health")
    def workspace_health():
        return {"app": "JobTrack", "workspace": 1}

    @app.get("/api/workspace/data")
    def workspace_data(request: Request, db=Depends(get_db)):
        guard(request)
        return state(db)

    @app.post("/api/workspace/save/{entity}")
    async def workspace_save(entity: str, request: Request, db=Depends(get_db)):
        guard(request, True)
        body = await request.json()
        if not isinstance(body, dict):
            raise HTTPException(422, "请求格式错误")
        try:
            with _write_lock:
                return save_record(db, entity, body.get("data"), body.get("id"), body.get("revision"), reviewed=body.get("reviewed"))
        except ConflictError as exc:
            db.rollback()
            raise HTTPException(409, str(exc)) from exc
        except (ValueError, TypeError) as exc:
            db.rollback()
            raise HTTPException(422, str(exc)) from exc

    @app.post("/api/workspace/round/save")
    async def workspace_round_save(request: Request, db=Depends(get_db)):
        guard(request, True)
        body = await request.json()
        if not isinstance(body, dict):
            raise HTTPException(422, "请求格式错误")
        try:
            with _write_lock:
                return save_job_round(db, body.get("data"), body.get("id"))
        except (ValueError, TypeError) as exc:
            db.rollback()
            raise HTTPException(422, str(exc)) from exc

    @app.post("/api/workspace/round/delete")
    async def workspace_round_delete(request: Request, db=Depends(get_db)):
        guard(request, True)
        body = await request.json()
        if not isinstance(body, dict):
            raise HTTPException(422, "请求格式错误")
        try:
            with _write_lock:
                return delete_job_round(db, body.get("id"))
        except (ValueError, TypeError) as exc:
            db.rollback()
            raise HTTPException(422, str(exc)) from exc

    @app.post('/api/workspace/collect/{row_id}')
    async def collect_opportunity(row_id: int, request: Request, db=Depends(get_db)):
        guard(request, True)
        try:
            with _write_lock:
                return collect(db, row_id, request.query_params.get('key'))
        except LookupError as exc:
            raise HTTPException(404, str(exc)) from exc
        except ConflictError as exc:
            raise HTTPException(409, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc

    @app.post("/api/workspace/taxonomy")
    async def workspace_taxonomy(request: Request, db=Depends(get_db)):
        guard(request, True)
        values = await request.json()
        try:
            with _write_lock:
                save_taxonomy(db, values)
            return {"ok": True}
        except ValueError as exc:
            db.rollback()
            raise HTTPException(422, str(exc)) from exc

    @app.get("/api/workspace/history/{entity}/{record_id}")
    def workspace_history(entity: str, record_id: int, request: Request, db=Depends(get_db)):
        guard(request)
        return history(db, entity, record_id)

    @app.get("/api/workspace/export.json")
    def workspace_export(request: Request, db=Depends(get_db)):
        guard(request)
        content = json.dumps(export_workspace(db), ensure_ascii=False, indent=2)
        return Response(content, media_type="application/json", headers={"Content-Disposition": 'attachment; filename="jobtrack-workspace.json"', "Cache-Control": "no-store"})

    @app.post("/api/workspace/backup")
    def workspace_backup(request: Request):
        guard(request, True)
        try:
            with _write_lock:
                target = backup_database(engine)
            return JSONResponse({"ok": True, "filename": target.name, "location": "data/backups/"})
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
