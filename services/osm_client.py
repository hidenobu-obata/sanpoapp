import asyncio
import logging
import math
from typing import Any, Dict, List, Optional, Tuple

import httpx

logger = logging.getLogger("furatto.osm")

USER_AGENT = "FurattoRouteApp/1.0 (https://github.com/furatto-route; contact=local)"

NOMINATIM_BASE = "https://nominatim.openstreetmap.org"

OVERPASS_ENDPOINTS = [
    "https://overpass.private.coffee/api/interpreter",
    "https://overpass-api.de/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
]

OSRM_FOOT_ENDPOINTS = [
    "https://routing.openstreetmap.de/routed-foot/route/v1/foot",
    "https://router.project-osrm.org/route/v1/foot",
]

OSRM_DRIVE_ENDPOINTS = [
    "https://routing.openstreetmap.de/routed-car/route/v1/driving",
    "https://router.project-osrm.org/route/v1/driving",
]

# カテゴリ別の OSM クエリ定義と日本語ラベル・滞在目安(分)
POI_CATEGORIES: Dict[str, Dict[str, Any]] = {
    "convenience": {
        "label": "コンビニ",
        "icon": "🏪",
        "stay_min": 5,
        "bright_bonus": 2.5,
        "queries": ['["shop"="convenience"]'],
    },
    "park": {
        "label": "公園",
        "icon": "🌳",
        "stay_min": 8,
        "bright_bonus": -1.5,
        "queries": ['["leisure"="park"]', '["leisure"="garden"]'],
    },
    "cafe": {
        "label": "カフェ",
        "icon": "☕",
        "stay_min": 15,
        "bright_bonus": 1.8,
        "queries": ['["amenity"="cafe"]'],
    },
    "toilets": {
        "label": "トイレ",
        "icon": "🚻",
        "stay_min": 4,
        "bright_bonus": 0.3,
        "queries": ['["amenity"="toilets"]'],
    },
    "bakery": {
        "label": "パン・スイーツ",
        "icon": "🥐",
        "stay_min": 8,
        "bright_bonus": 1.2,
        "queries": ['["shop"="bakery"]', '["shop"="pastry"]', '["shop"="confectionery"]'],
    },
    "shrine_temple": {
        "label": "神社・お寺",
        "icon": "⛩️",
        "stay_min": 8,
        "bright_bonus": -0.5,
        "queries": ['["amenity"="place_of_worship"]'],
    },
    "bookstore": {
        "label": "本屋",
        "icon": "📚",
        "stay_min": 12,
        "bright_bonus": 1.5,
        "queries": ['["shop"="books"]'],
    },
    "viewpoint": {
        "label": "景色・水辺",
        "icon": "🌅",
        "stay_min": 8,
        "bright_bonus": 0.0,
        "queries": ['["tourism"="viewpoint"]', '["tourism"="attraction"]'],
    },
}


def _headers() -> Dict[str, str]:
    return {
        "User-Agent": USER_AGENT,
        "Accept-Language": "ja,en;q=0.8",
    }


async def geocode(query: str, limit: int = 5) -> List[Dict[str, Any]]:
    """住所・駅名・スポット名から緯度経度を検索する"""
    params = {
        "q": query,
        "format": "jsonv2",
        "limit": limit,
        "addressdetails": 1,
        "countrycodes": "jp",
    }
    async with httpx.AsyncClient(timeout=10.0, headers=_headers()) as client:
        resp = await client.get(f"{NOMINATIM_BASE}/search", params=params)
        resp.raise_for_status()
        items = resp.json()

    results = []
    for item in items:
        results.append(
            {
                "lat": float(item["lat"]),
                "lon": float(item["lon"]),
                "display_name": item.get("display_name", query),
                "name": item.get("name") or item.get("display_name", "").split(",")[0],
            }
        )
    return results


async def reverse_geocode(lat: float, lon: float) -> Dict[str, Any]:
    """緯度経度から日本語の住所・地名を取得する"""
    params = {
        "lat": lat,
        "lon": lon,
        "format": "jsonv2",
        "zoom": 16,
        "addressdetails": 1,
    }
    try:
        async with httpx.AsyncClient(timeout=8.0, headers=_headers()) as client:
            resp = await client.get(f"{NOMINATIM_BASE}/reverse", params=params)
            resp.raise_for_status()
            data = resp.json()
        addr = data.get("address", {})
        parts = [
            addr.get("province") or addr.get("state") or "",
            addr.get("city") or addr.get("town") or addr.get("village") or "",
            addr.get("suburb") or addr.get("city_district") or addr.get("quarter") or "",
            addr.get("neighbourhood") or addr.get("road") or "",
        ]
        short_label = "".join([p for p in parts if p]) or data.get("display_name", f"{lat:.4f}, {lon:.4f}")
        return {
            "lat": lat,
            "lon": lon,
            "label": short_label,
            "display_name": data.get("display_name", short_label),
        }
    except Exception as exc:
        logger.warning("Reverse geocode failed: %s", exc)
        return {
            "lat": lat,
            "lon": lon,
            "label": f"{lat:.4f}, {lon:.4f}",
            "display_name": f"{lat:.4f}, {lon:.4f}",
        }


def _classify_poi_element(tags: Dict[str, str], requested_categories: List[str]) -> Optional[str]:
    shop = tags.get("shop", "")
    amenity = tags.get("amenity", "")
    leisure = tags.get("leisure", "")
    tourism = tags.get("tourism", "")

    if shop == "convenience" and "convenience" in requested_categories:
        return "convenience"
    if leisure in ("park", "garden") and "park" in requested_categories:
        return "park"
    if amenity == "cafe" and "cafe" in requested_categories:
        return "cafe"
    if amenity == "toilets" and "toilets" in requested_categories:
        return "toilets"
    if shop in ("bakery", "pastry", "confectionery") and "bakery" in requested_categories:
        return "bakery"
    if amenity == "place_of_worship" and "shrine_temple" in requested_categories:
        return "shrine_temple"
    if shop == "books" and "bookstore" in requested_categories:
        return "bookstore"
    if tourism in ("viewpoint", "attraction") and "viewpoint" in requested_categories:
        return "viewpoint"
    return None


def _compute_bbox(center_lat: float, center_lon: float, radius_m: int) -> str:
    """Overpass API で高速に動作する bbox (south,west,north,east) を計算する"""
    d_lat = radius_m / 111320.0
    cos_lat = max(0.2, math.cos(math.radians(center_lat)))
    d_lon = radius_m / (111320.0 * cos_lat)
    s = center_lat - d_lat
    n = center_lat + d_lat
    w = center_lon - d_lon
    e = center_lon + d_lon
    return f"{s:.5f},{w:.5f},{n:.5f},{e:.5f}"


async def _query_overpass_single(
    client: httpx.AsyncClient, endpoint: str, overpass_ql: str
) -> Optional[Dict[str, Any]]:
    try:
        resp = await client.post(endpoint, data={"data": overpass_ql})
        if resp.status_code == 200:
            text = resp.text.strip()
            if text.startswith("{"):
                parsed = resp.json()
                if "elements" in parsed:
                    return parsed
        logger.warning("Overpass %s returned %s", endpoint, resp.status_code)
    except Exception as exc:
        logger.warning("Overpass %s error: %s", endpoint, exc)
    return None


async def _fetch_overpass_parallel(overpass_ql: str) -> Optional[Dict[str, Any]]:
    """複数 Overpass ミラーへ並列問い合わせし、最初に成功した結果を即採用する"""
    async with httpx.AsyncClient(timeout=6.0, headers=_headers()) as client:
        tasks = [
            asyncio.create_task(_query_overpass_single(client, ep, overpass_ql))
            for ep in OVERPASS_ENDPOINTS
        ]
        pending = set(tasks)
        result: Optional[Dict[str, Any]] = None
        try:
            while pending:
                done, pending = await asyncio.wait(
                    pending, return_when=asyncio.FIRST_COMPLETED
                )
                for t in done:
                    val = t.result()
                    if val is not None:
                        result = val
                        break
                if result is not None:
                    break
        finally:
            for p in pending:
                p.cancel()
        return result


async def _fallback_pois_via_nominatim(
    center_lat: float,
    center_lon: float,
    radius_m: int,
    categories: List[str],
) -> List[Dict[str, Any]]:
    """Overpass API 全ミラー混雑時の保険として Nominatim viewbox で周辺POIを取得する"""
    d_lat = radius_m / 111320.0
    cos_lat = max(0.2, math.cos(math.radians(center_lat)))
    d_lon = radius_m / (111320.0 * cos_lat)
    viewbox = f"{center_lon - d_lon:.5f},{center_lat + d_lat:.5f},{center_lon + d_lon:.5f},{center_lat - d_lat:.5f}"

    pois: List[Dict[str, Any]] = []
    seen = set()
    async with httpx.AsyncClient(timeout=7.0, headers=_headers()) as client:
        for cat in categories[:3]:
            meta = POI_CATEGORIES.get(cat)
            if not meta:
                continue
            try:
                resp = await client.get(
                    f"{NOMINATIM_BASE}/search",
                    params={
                        "q": meta["label"],
                        "format": "jsonv2",
                        "viewbox": viewbox,
                        "bounded": 1,
                        "limit": 6,
                    },
                )
                if resp.status_code != 200:
                    continue
                for item in resp.json():
                    lat = float(item["lat"])
                    lon = float(item["lon"])
                    key = (round(lat, 4), round(lon, 4))
                    if key in seen:
                        continue
                    seen.add(key)
                    name = item.get("name") or item.get("display_name", "").split(",")[0] or meta["label"]
                    pois.append(
                        {
                            "id": f"nom_{item.get('place_id', len(pois))}",
                            "lat": lat,
                            "lon": lon,
                            "name": name,
                            "category": cat,
                            "category_label": meta["label"],
                            "icon": meta["icon"],
                            "stay_min": meta["stay_min"],
                            "user_requested": True,
                            "is_24h": cat == "convenience",
                            "is_lit": cat in ("convenience", "cafe"),
                            "bright_bonus": meta["bright_bonus"],
                        }
                    )
            except Exception as exc:
                logger.warning("Nominatim fallback failed for %s: %s", cat, exc)
    return pois


async def fetch_pois_and_roads(
    center_lat: float,
    center_lon: float,
    radius_m: int,
    categories: List[str],
    need_major_roads: bool = False,
    need_lit_roads: bool = False,
) -> Dict[str, List[Dict[str, Any]]]:
    """
    Overpass API（複数ミラー並列レース）で指定範囲(bbox)内の寄り道POIと大通りアンカーを高速取得する。
    万一 Overpass が全滅した場合は Nominatim viewbox フォールバックでPOIを補完する。
    """
    radius_m = max(300, min(radius_m, 15000))
    valid_cats = [c for c in categories if c in POI_CATEGORIES]

    # 夜間モードで大通りや明るい施設が欲しい場合はコンビニも自動で補助候補に含める
    query_cats = list(valid_cats)
    if need_lit_roads and "convenience" not in query_cats:
        query_cats.append("convenience")

    bbox = _compute_bbox(center_lat, center_lon, radius_m)
    clauses: List[str] = []
    for cat in query_cats:
        for q in POI_CATEGORIES[cat]["queries"]:
            if cat == "park":
                clauses.append(f"nw{q}({bbox});")
            else:
                clauses.append(f"node{q}({bbox});")

    if need_major_roads or need_lit_roads:
        clauses.append(f'way["highway"="primary"]({bbox});')
        clauses.append(f'way["highway"="secondary"]({bbox});')
        if radius_m <= 2500:
            clauses.append(f'way["highway"="tertiary"]({bbox});')

    if not clauses:
        return {"pois": [], "road_anchors": []}

    overpass_ql = (
        "[out:json][timeout:5];\n"
        "(\n"
        + "\n".join(f"  {c}" for c in clauses)
        + "\n);\n"
        "out center 100;\n"
    )

    data = await _fetch_overpass_parallel(overpass_ql)

    if not data:
        fallback_pois = await _fallback_pois_via_nominatim(
            center_lat, center_lon, radius_m, valid_cats or query_cats
        )
        return {"pois": fallback_pois, "road_anchors": []}

    pois: List[Dict[str, Any]] = []
    road_anchors: List[Dict[str, Any]] = []
    seen_coords = set()

    for elem in data.get("elements", []):
        tags = elem.get("tags", {})
        lat = elem.get("lat")
        lon = elem.get("lon")
        if lat is None or lon is None:
            center = elem.get("center")
            if not center:
                continue
            lat = center.get("lat")
            lon = center.get("lon")
        if lat is None or lon is None:
            continue

        coord_key = (round(float(lat), 4), round(float(lon), 4))
        if coord_key in seen_coords:
            continue
        seen_coords.add(coord_key)

        highway = tags.get("highway")
        if highway and not tags.get("shop") and not tags.get("amenity") and not tags.get("leisure"):
            is_lit = tags.get("lit") == "yes"
            is_major = highway in ("primary", "secondary", "tertiary", "trunk")
            if is_major or is_lit:
                road_anchors.append(
                    {
                        "lat": float(lat),
                        "lon": float(lon),
                        "name": tags.get("name") or ("明るい通り" if is_lit else "大通り"),
                        "highway": highway,
                        "is_lit": is_lit,
                        "is_major": is_major,
                    }
                )
            continue

        cat = _classify_poi_element(tags, query_cats)
        if not cat:
            continue

        meta = POI_CATEGORIES[cat]
        poi_name = (
            tags.get("name:ja")
            or tags.get("name")
            or tags.get("brand:ja")
            or tags.get("brand")
            or meta["label"]
        )
        pois.append(
            {
                "id": f"{elem.get('type', 'n')}_{elem.get('id', 0)}",
                "lat": float(lat),
                "lon": float(lon),
                "name": poi_name,
                "category": cat,
                "category_label": meta["label"],
                "icon": meta["icon"],
                "stay_min": meta["stay_min"],
                "user_requested": cat in valid_cats,
                "is_24h": "24/7" in tags.get("opening_hours", ""),
                "is_lit": tags.get("lit") == "yes" or cat == "convenience",
                "bright_bonus": meta["bright_bonus"],
            }
        )

    return {"pois": pois, "road_anchors": road_anchors}


async def fetch_osrm_route(
    coords: List[Tuple[float, float]],
    transport: str = "walk",
) -> Optional[Dict[str, Any]]:
    """
    OSRM API から実際の道路に沿ったルート（GeoJSON + 距離 + 所要時間 + ステップ案内）を取得する。
    coords は [(lat, lon), ...] のリスト。
    """
    if len(coords) < 2:
        return None

    coord_str = ";".join(f"{lon:.6f},{lat:.6f}" for lat, lon in coords)
    endpoints = OSRM_DRIVE_ENDPOINTS if transport == "drive" else OSRM_FOOT_ENDPOINTS
    params = {
        "overview": "full",
        "geometries": "geojson",
        "steps": "true",
    }

    async with httpx.AsyncClient(timeout=14.0, headers=_headers()) as client:
        for base in endpoints:
            url = f"{base}/{coord_str}"
            try:
                resp = await client.get(url, params=params)
                if resp.status_code == 200:
                    payload = resp.json()
                    if payload.get("code") == "Ok" and payload.get("routes"):
                        route = payload["routes"][0]
                        route["_provider"] = base
                        return route
                logger.warning("OSRM %s returned status=%s", base, resp.status_code)
            except Exception as exc:
                logger.warning("OSRM %s error: %s", base, exc)
                await asyncio.sleep(0.2)
                continue

    return None
