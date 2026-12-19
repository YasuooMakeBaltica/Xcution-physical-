"""Tools the model can call. Every file path is checked against the allowed folders."""

from __future__ import annotations

import asyncio
import difflib
import json
import os
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

import httpx
from bs4 import BeautifulSoup

MAX_READ_CHARS = 20_000
MAX_DOWNLOAD_BYTES = 500 * 1024 * 1024
HTTP_TIMEOUT = 30
USER_AGENT = "Mozilla/5.0 (X11; Linux x86_64) Xcution/1.0"


class ToolError(Exception):
    pass


# ---------------------------------------------------------------- path safety

def resolve_in_folders(raw: str, folders: list[str]) -> Path:
    """Turn a path from the model into an absolute path inside an allowed folder, or raise."""
    if not folders:
        raise ToolError("No folders are allowed yet. Ask the user to add one in the sidebar.")
    p = Path(os.path.expanduser(raw))
    if not p.is_absolute():
        p = Path(folders[0]) / p
    # resolve() follows symlinks, so a link pointing outside is caught too
    resolved = p.resolve(strict=False)
    for f in folders:
        root = Path(f).resolve()
        if resolved == root or root in resolved.parents:
            return resolved
    raise ToolError(f"'{raw}' is outside the allowed folders: {', '.join(folders)}")


def _rel(p: Path) -> str:
    home = Path.home()
    try:
        return "~/" + str(p.relative_to(home))
    except ValueError:
        return str(p)


# ---------------------------------------------------------------- tool registry

@dataclass
class Tool:
    name: str
    group: str            # sidebar switch this tool belongs to
    needs_approval: bool  # True for anything that changes something
    description: str
    parameters: dict
    run: Callable[..., Any]
    preview: Callable[..., str] | None = None

    def schema(self) -> dict:
        return {"type": "function", "function": {
            "name": self.name, "description": self.description, "parameters": self.parameters}}


TOOL_GROUPS = {
    "read": "Read files",
    "write": "Write files",
    "delete": "Delete files",
    "search": "Web search",
    "web": "Read web pages",
    "download": "Downloads",
    "api": "API calls",
    "shell": "Shell commands",
}

DEFAULT_ENABLED = {g: True for g in TOOL_GROUPS} | {"shell": False}


def _obj(props: dict, required: list[str]) -> dict:
    return {"type": "object", "properties": props, "required": required}


S = {"type": "string"}


# ---- read

def list_dir(ctx, path: str = ".") -> str:
    p = resolve_in_folders(path, ctx.folders)
    if not p.is_dir():
        raise ToolError(f"Not a folder: {_rel(p)}")
    rows = []
    for child in sorted(p.iterdir(), key=lambda c: (not c.is_dir(), c.name.lower()))[:500]:
        if child.is_dir():
            rows.append(f"[dir]  {child.name}/")
        else:
            rows.append(f"[file] {child.name}  ({child.stat().st_size} bytes)")
    return f"{_rel(p)}:\n" + ("\n".join(rows) or "(empty)")


def read_file(ctx, path: str) -> str:
    p = resolve_in_folders(path, ctx.folders)
    if not p.is_file():
        raise ToolError(f"Not a file: {_rel(p)}")
    data = p.read_bytes()[: MAX_READ_CHARS * 4]
    if b"\x00" in data[:8000]:
        return f"{_rel(p)} looks like a binary file ({p.stat().st_size} bytes); not shown."
    text = data.decode("utf-8", errors="replace")
    if len(text) > MAX_READ_CHARS:
        text = text[:MAX_READ_CHARS] + f"\n… (cut off, file is {p.stat().st_size} bytes)"
    return text


def search_files(ctx, pattern: str, folder: str = ".", contains: str = "") -> str:
    root = resolve_in_folders(folder, ctx.folders)
    hits = []
    for p in root.rglob(pattern or "*"):
        if len(hits) >= 200:
            break
        try:
            p.resolve().relative_to(root)
        except ValueError:
            continue  # skip symlinks leading out
        if not p.is_file():
            continue
        if contains:
            try:
                if contains.lower() not in p.read_text(errors="ignore").lower():
                    continue
            except OSError:
                continue
        hits.append(_rel(p))
    return "\n".join(hits) or "No matches."


# ---- write / delete

def _write_preview(ctx, path: str, content: str, append: bool = False) -> str:
    p = resolve_in_folders(path, ctx.folders)
    old = p.read_text(errors="replace") if p.is_file() else ""
    new = old + content if append else content
    if not old:
        head = f"Create {_rel(p)} (new file, {len(new.splitlines())} lines)"
    else:
        head = f"{'Append to' if append else 'Overwrite'} {_rel(p)}"
    diff = difflib.unified_diff(old.splitlines(), new.splitlines(), lineterm="", n=2)
    body = "\n".join(list(diff)[2:][:300])
    return head + "\n" + body


def write_file(ctx, path: str, content: str, append: bool = False) -> str:
    p = resolve_in_folders(path, ctx.folders)
    p.parent.mkdir(parents=True, exist_ok=True)
    with open(p, "a" if append else "w", encoding="utf-8") as f:
        f.write(content)
    return f"Wrote {len(content)} characters to {_rel(p)}"


def make_folder(ctx, path: str) -> str:
    p = resolve_in_folders(path, ctx.folders)
    p.mkdir(parents=True, exist_ok=True)
    return f"Created folder {_rel(p)}"


def move_path(ctx, source: str, destination: str) -> str:
    s = resolve_in_folders(source, ctx.folders)
    d = resolve_in_folders(destination, ctx.folders)
    if not s.exists():
        raise ToolError(f"Does not exist: {_rel(s)}")
    d.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(s), str(d))
    return f"Moved {_rel(s)} -> {_rel(d)}"


def _delete_preview(ctx, path: str) -> str:
    p = resolve_in_folders(path, ctx.folders)
    if p.is_dir():
        count = sum(1 for _ in p.rglob("*"))
        return f"Delete FOLDER {_rel(p)} and everything inside ({count} items)"
    return f"Delete file {_rel(p)}"


def delete_path(ctx, path: str) -> str:
    p = resolve_in_folders(path, ctx.folders)
    if any(p == Path(f).resolve() for f in ctx.folders):
        raise ToolError("Refusing to delete an allowed folder itself.")
    if p.is_dir():
        shutil.rmtree(p)
    elif p.exists():
        p.unlink()
    else:
        raise ToolError(f"Does not exist: {_rel(p)}")
    return f"Deleted {_rel(p)}"


# ---- internet

def web_search(ctx, query: str, max_results: int = 8) -> str:
    try:
        from ddgs import DDGS
    except ImportError:  # older package name
        from duckduckgo_search import DDGS
    results = DDGS().text(query, max_results=max(1, min(int(max_results), 20)))
    if not results:
        return "No results."
    return "\n\n".join(f"{r.get('title')}\n{r.get('href')}\n{r.get('body')}" for r in results)


async def read_page(ctx, url: str) -> str:
    async with httpx.AsyncClient(follow_redirects=True, timeout=HTTP_TIMEOUT,
                                 headers={"User-Agent": USER_AGENT}) as c:
        r = await c.get(url)
    ctype = r.headers.get("content-type", "")
    if "html" in ctype:
        soup = BeautifulSoup(r.text, "html.parser")
        for t in soup(["script", "style", "noscript", "svg"]):
            t.decompose()
        text = "\n".join(line.strip() for line in soup.get_text("\n").splitlines() if line.strip())
    else:
        text = r.text
    if len(text) > MAX_READ_CHARS:
        text = text[:MAX_READ_CHARS] + "\n… (cut off)"
    return f"[{r.status_code}] {r.url}\n\n{text}"


async def download_file(ctx, url: str, save_as: str) -> str:
    p = resolve_in_folders(save_as, ctx.folders)
    p.parent.mkdir(parents=True, exist_ok=True)
    size = 0
    async with httpx.AsyncClient(follow_redirects=True, timeout=HTTP_TIMEOUT,
                                 headers={"User-Agent": USER_AGENT}) as c:
        async with c.stream("GET", url) as r:
            r.raise_for_status()
            with open(p, "wb") as f:
                async for chunk in r.aiter_bytes():
                    size += len(chunk)
                    if size > MAX_DOWNLOAD_BYTES:
                        f.close()
                        p.unlink(missing_ok=True)
                        raise ToolError("Download is bigger than the 500 MB limit; stopped.")
                    f.write(chunk)
    return f"Downloaded {size} bytes to {_rel(p)}"


async def api_call(ctx, url: str, method: str = "GET", headers: str = "", body: str = "") -> str:
    hdrs = {"User-Agent": USER_AGENT}
    if headers:
        try:
            hdrs.update(json.loads(headers))
        except json.JSONDecodeError:
            raise ToolError("headers must be a JSON object string, e.g. {\"Accept\": \"application/json\"}")
    async with httpx.AsyncClient(follow_redirects=True, timeout=HTTP_TIMEOUT) as c:
        r = await c.request(method.upper(), url, headers=hdrs, content=body.encode() if body else None)
    text = r.text
    if len(text) > MAX_READ_CHARS:
        text = text[:MAX_READ_CHARS] + "\n… (cut off)"
    return f"HTTP {r.status_code}\n{text}"


def _api_preview(ctx, url: str, method: str = "GET", headers: str = "", body: str = "") -> str:
    out = f"{method.upper()} {url}"
    if headers:
        out += f"\nHeaders: {headers}"
    if body:
        out += f"\nBody:\n{body[:3000]}"
    return out


# ---- shell

async def run_shell(ctx, command: str, folder: str = ".", timeout: int = 120) -> str:
    cwd = resolve_in_folders(folder, ctx.folders)
    if not cwd.is_dir():
        raise ToolError(f"Not a folder: {_rel(cwd)}")
    proc = await asyncio.create_subprocess_exec(
        "bash", "-c", command, cwd=str(cwd),
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
    try:
        out, _ = await asyncio.wait_for(proc.communicate(), timeout=max(1, min(int(timeout), 600)))
    except asyncio.TimeoutError:
        proc.kill()
        raise ToolError(f"Command timed out after {timeout}s and was stopped.")
    text = out.decode(errors="replace")
    if len(text) > MAX_READ_CHARS:
        text = text[-MAX_READ_CHARS:]
    return f"exit code {proc.returncode}\n{text}"


def _shell_preview(ctx, command: str, folder: str = ".", timeout: int = 120) -> str:
    cwd = resolve_in_folders(folder, ctx.folders)
    return f"In {_rel(cwd)} run:\n$ {command}"


# ---------------------------------------------------------------- list

TOOLS: dict[str, Tool] = {t.name: t for t in [
    Tool("list_dir", "read", False, "List files and folders in a folder.",
         _obj({"path": S | {"description": "Folder path"}}, []), list_dir),
    Tool("read_file", "read", False, "Read a text file.",
         _obj({"path": S}, ["path"]), read_file),
    Tool("search_files", "read", False,
         "Find files by glob pattern (e.g. '*.py'), optionally only those whose text contains a string.",
         _obj({"pattern": S, "folder": S, "contains": S}, ["pattern"]), search_files),
    Tool("write_file", "write", True, "Create or overwrite a text file (or append with append=true).",
         _obj({"path": S, "content": S, "append": {"type": "boolean"}}, ["path", "content"]),
         write_file, _write_preview),
    Tool("make_folder", "write", True, "Create a folder.",
         _obj({"path": S}, ["path"]), make_folder,
         lambda ctx, path: f"Create folder {_rel(resolve_in_folders(path, ctx.folders))}"),
    Tool("move_path", "write", True, "Move or rename a file or folder.",
         _obj({"source": S, "destination": S}, ["source", "destination"]), move_path,
         lambda ctx, source, destination:
             f"Move {_rel(resolve_in_folders(source, ctx.folders))} -> "
             f"{_rel(resolve_in_folders(destination, ctx.folders))}"),
    Tool("delete_path", "delete", True, "Delete a file or folder.",
         _obj({"path": S}, ["path"]), delete_path, _delete_preview),
    Tool("web_search", "search", False, "Search the web (DuckDuckGo). Returns titles, links and snippets.",
         _obj({"query": S, "max_results": {"type": "integer"}}, ["query"]), web_search),
    Tool("read_page", "web", False, "Fetch a web page and return its readable text.",
         _obj({"url": S}, ["url"]), read_page),
    Tool("download_file", "download", True, "Download a file from a URL into an allowed folder.",
         _obj({"url": S, "save_as": S | {"description": "Destination file path"}}, ["url", "save_as"]),
         download_file,
         lambda ctx, url, save_as: f"Download {url}\n-> {_rel(resolve_in_folders(save_as, ctx.folders))}"),
    Tool("api_call", "api", True,
         "Make an HTTP request to any API. headers is a JSON object string; body is raw text/JSON.",
         _obj({"url": S, "method": S, "headers": S, "body": S}, ["url"]), api_call, _api_preview),
    Tool("run_shell", "shell", True,
         "Run a bash command. It starts inside an allowed folder.",
         _obj({"command": S, "folder": S, "timeout": {"type": "integer"}}, ["command"]),
         run_shell, _shell_preview),
]}
