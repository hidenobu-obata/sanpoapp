from contextlib import asynccontextmanager
import logging
from pathlib import Path
from typing import Any, AsyncIterator, Dict, List, Optional

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from services import favorites_db, osm_client, route_engine

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("furatto.app")

BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    favorites_db.init_db()
    yield


app = FastAPI(
    title="ふらっとルート (Furatto Route)",
    description="距離・時間・次の予定に合わせて、毎回ちがう散歩・ドライブ寄り道ルートを提案するWebアプリ",
    version="1.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


class RouteRequest(BaseModel):
    start_lat: float = Field(..., ge=-90, le=90)
    start_lon: float = Field(..., ge=-180, le=180)
    start_label: str = "自宅（スタート）"
    is_loop: bool = True
    end_lat: Optional[float] = Field(default=None, ge=-90, le=90)
    end_lon: Optional[float] = Field(default=None, ge=-180, le=180)
    end_label: str = "自宅（ゴール）"
    transport: str = Field(default="walk", pattern="^(walk|drive)$")
    mode: str = Field(default="distance", pattern="^(distance|duration|until_time)$")
    target_distance_km: Optional[float] = Field(default=1.0, gt=0.1, le=150.0)
    target_duration_min: Optional[int] = Field(default=30, ge=5, le=480)
    until_time: Optional[str] = None
    current_time_iso: Optional[str] = None
    buffer_min: int = Field(default=10, ge=0, le=90)
    categories: List[str] = Field(default_factory=list)
    prefer_major_roads: bool = False
    bright_night: bool = False
    quiet_streets: bool = False
    include_stay_time: bool = True
    exclude_bearings: List[float] = Field(default_factory=list)


class FavoriteCreateRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    memo: str = Field(default="", max_length=500)
    transport: str = Field(..., pattern="^(walk|drive)$")
    distance_km: float = Field(..., gt=0)
    duration_min: int = Field(..., ge=1)
    start_label: str = ""
    end_label: str = ""
    is_loop: bool = True
    tags: List[str] = Field(default_factory=list)
    route_data: Dict[str, Any]


@app.get("/", include_in_schema=False)
def serve_index() -> FileResponse:
    return FileResponse(str(STATIC_DIR / "index.html"))


@app.get("/api/health")
def health_check() -> Dict[str, str]:
    return {"status": "ok", "app": "furatto-route"}


@app.get("/api/categories")
def get_categories() -> List[Dict[str, Any]]:
    return [
        {
            "key": k,
            "label": v["label"],
            "icon": v["icon"],
            "stay_min": v["stay_min"],
        }
        for k, v in osm_client.POI_CATEGORIES.items()
    ]


@app.get("/api/geocode")
async def api_geocode(q: str = Query(..., min_length=1, max_length=120)) -> Dict[str, Any]:
    try:
        results = await osm_client.geocode(q)
        return {"results": results}
    except Exception as exc:
        logger.warning("Geocode error: %s", exc)
        raise HTTPException(status_code=502, detail="住所・場所の検索に失敗しました。時間をおいて再度お試しください。")


@app.get("/api/reverse-geocode")
async def api_reverse_geocode(
    lat: float = Query(..., ge=-90, le=90),
    lon: float = Query(..., ge=-180, le=180),
) -> Dict[str, Any]:
    return await osm_client.reverse_geocode(lat, lon)


@app.post("/api/route/generate")
async def api_generate_route(req: RouteRequest) -> Dict[str, Any]:
    try:
        result = await route_engine.generate_random_route(req.model_dump())
        return result
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        logger.exception("Route generation failed: %s", exc)
        raise HTTPException(status_code=500, detail="ルートの生成中にエラーが発生しました。もう一度お試しください。")


@app.get("/api/favorites")
def api_list_favorites() -> Dict[str, Any]:
    return {"favorites": favorites_db.list_favorites()}


@app.post("/api/favorites")
def api_create_favorite(req: FavoriteCreateRequest) -> Dict[str, Any]:
    saved = favorites_db.create_favorite(req.model_dump())
    return {"favorite": saved}


@app.delete("/api/favorites/{fav_id}")
def api_delete_favorite(fav_id: int) -> Dict[str, Any]:
    deleted = favorites_db.delete_favorite(fav_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="指定されたお気に入りが見つかりません。")
    return {"deleted": True, "id": fav_id}
