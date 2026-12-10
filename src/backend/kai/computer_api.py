"""Computer API: status, commands + history, jobs, files (A-CP3, A-CP6). These are the human's own actions."""
import io

from fastapi import APIRouter, File, Form, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, Field

from .api_util import A
from .errors import Validation


class RunBody(BaseModel):
    command: str
    cwd: str = ""
    timeout: float = Field(60, ge=1, le=600)


class JobBody(BaseModel):
    command: str
    cwd: str = ""
    timeout: float = Field(600, ge=1, le=600)
    interactive: bool = False


class InputBody(BaseModel):
    text: str


class WriteBody(BaseModel):
    path: str
    content: str = Field(max_length=2_000_000)


class PathBody(BaseModel):
    path: str


class InstallBody(BaseModel):
    packages: list[str]


def make_computer_api(c, audit) -> APIRouter:
    r = APIRouter()
    ws = c.ws

    @r.get("/api/computer/status")
    async def status():
        return await A(c).status()

    @r.post("/api/computer/run")
    async def run(b: RunBody):
        return await A(c).run(b.command, b.cwd, b.timeout)

    @r.get("/api/computer/history")
    async def history(limit: int = 50):
        return {"commands": await A(c).history(min(limit, 200))}

    @r.post("/api/computer/jobs")
    async def start_job(b: JobBody):
        return await A(c).start_job(b.command, b.cwd, b.timeout, b.interactive)

    @r.post("/api/computer/jobs/{jid}/input")
    async def job_input(jid: str, b: InputBody):
        return await A(c).write_job(jid, b.text)

    @r.get("/api/computer/jobs/{jid}")
    async def job(jid: str, since: int = 0):
        return await A(c).job_info(jid, since)

    @r.post("/api/computer/jobs/{jid}/stop")
    async def stop(jid: str):
        return await A(c).stop_job(jid)

    @r.post("/api/computer/install")
    async def install(b: InstallBody):
        return await A(c).install(b.packages)

    @r.get("/api/computer/files")
    async def files(path: str = ""):
        return {"path": path, "entries": await A(ws).alist(path), "used_bytes": await A(ws).aused_bytes(), "quota_bytes": ws.quota}

    @r.get("/api/computer/file")
    async def read(path: str):
        text, trunc = await A(ws).aread_text(path)
        return {"path": path, "content": text, "truncated": trunc}

    @r.put("/api/computer/file")
    async def write(b: WriteBody):
        await A(ws).awrite_text(b.path, b.content)
        await A(audit).record("user", "computer.write", b.path[:80], meta={"chars": len(b.content)})
        return {"path": b.path, "size": len(b.content.encode())}

    @r.post("/api/computer/mkdir")
    async def mkdir(b: PathBody):
        await A(ws).amkdir(b.path)
        return {"path": b.path}

    @r.delete("/api/computer/file")
    async def delete(path: str, recursive: bool = False):
        n = await A(ws).acount(path)
        await A(ws).adelete(path, recursive)
        await A(audit).record("user", "computer.delete", path[:80], meta={"files": n})
        return {"deleted": path, "files": n}

    @r.post("/api/computer/upload")
    async def upload(path: str = Form(""), file: UploadFile = File(...)):
        data = await file.read(50 * 1024 ** 2 + 1)
        if len(data) > 50 * 1024 ** 2:
            raise Validation("file is too large (max 50 MB)")
        name = (path.rstrip("/") + "/" if path else "") + (file.filename or "upload")
        await A(ws).awrite_bytes(name, data)
        await A(audit).record("user", "computer.upload", name[:80], meta={"bytes": len(data)})
        return {"path": name, "size": len(data)}

    @r.get("/api/computer/download")
    async def download(path: str):
        data, trunc = await A(ws).aread_bytes(path, limit=50 * 1024 ** 2)
        if trunc:
            raise Validation("file is too large to download (max 50 MB)")
        name = path.rsplit("/", 1)[-1] or "file"
        return Response(io.BytesIO(data).getvalue(), media_type="application/octet-stream",
                        headers={"Content-Disposition": f'attachment; filename="{name}"'})

    return r
