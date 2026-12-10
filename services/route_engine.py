import math
import random
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlencode

from .osm_client import POI_CATEGORIES, fetch_osrm_route, fetch_pois_and_roads

JST = timezone(timedelta(hours=9))
EARTH_RADIUS_KM = 6371.0088

# 平均移動速度 (km/h)
WALK_SPEED_KMH = 4.5
DRIVE_SPEED_KMH = 28.0

DIRECTION_NAMES = [
    (22.5, "北"),
    (67.5, "北東"),
    (112.5, "東"),
    (157.5, "南東"),
    (202.5, "南"),
    (247.5, "南西"),
    (292.5, "西"),
    (337.5, "北西"),
    (360.1, "北"),
]


def bearing_to_japanese(bearing_deg: float) -> str:
    b = bearing_deg % 360.0
    for limit, name in DIRECTION_NAMES:
        if b < limit:
            return name
    return "北"


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    rlat1, rlon1, rlat2, rlon2 = map(math.radians, (lat1, lon1, lat2, lon2))
    dlat = rlat2 - rlat1
    dlon = rlon2 - rlon1
    a = (
        math.sin(dlat / 2.0) ** 2
        + math.cos(rlat1) * math.cos(rlat2) * math.sin(dlon / 2.0) ** 2
    )
    return 2.0 * EARTH_RADIUS_KM * math.asin(min(1.0, math.sqrt(a)))


def destination_point(
    lat: float, lon: float, bearing_deg: float, distance_km: float
) -> Tuple[float, float]:
    """基準点から指定の方角(度)に指定距離(km)進んだ緯度経度を計算する"""
    ang_dist = distance_km / EARTH_RADIUS_KM
    bearing = math.radians(bearing_deg)
    lat1 = math.radians(lat)
    lon1 = math.radians(lon)

    lat2 = math.asin(
        math.sin(lat1) * math.cos(ang_dist)
        + math.cos(lat1) * math.sin(ang_dist) * math.cos(bearing)
    )
    lon2 = lon1 + math.atan2(
        math.sin(bearing) * math.sin(ang_dist) * math.cos(lat1),
        math.cos(ang_dist) - math.sin(lat1) * math.sin(lat2),
    )
    return (math.degrees(lat2), math.degrees(lon2))


def initial_bearing(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    rlat1, rlon1, rlat2, rlon2 = map(math.radians, (lat1, lon1, lat2, lon2))
    dlon = rlon2 - rlon1
    x = math.sin(dlon) * math.cos(rlat2)
    y = math.cos(rlat1) * math.sin(rlat2) - math.sin(rlat1) * math.cos(rlat2) * math.cos(dlon)
    return (math.degrees(math.atan2(x, y)) + 360.0) % 360.0


def angle_diff(a: float, b: float) -> float:
    d = abs((a - b) % 360.0)
    return min(d, 360.0 - d)


def pick_fresh_bearing(exclude_bearings: List[float]) -> float:
    """直近で使った方角を避けて、毎回新鮮な方角をランダムに選ぶ"""
    recent = exclude_bearings[-6:] if exclude_bearings else []
    best_candidate = random.uniform(0.0, 360.0)
    best_min_gap = -1.0

    for _ in range(24):
        cand = random.uniform(0.0, 360.0)
        if not recent:
            return cand
        min_gap = min(angle_diff(cand, prev) for prev in recent)
        if min_gap >= 52.0:
            return cand
        if min_gap > best_min_gap:
            best_min_gap = min_gap
            best_candidate = cand

    return best_candidate


def compute_target_budget(
    mode: str,
    transport: str,
    target_distance_km: Optional[float],
    target_duration_min: Optional[int],
    until_time: Optional[str],
    current_time_iso: Optional[str],
    buffer_min: int,
    categories: List[str],
    include_stay_time: bool = True,
) -> Dict[str, Any]:
    """
    距離指定 / 時間指定 / 「次の予定(〇時)まで」指定から、
    目標移動距離(km)・目標移動時間(分)・寄り道滞在目安(分)を算出する。
    """
    speed_kmh = DRIVE_SPEED_KMH if transport == "drive" else WALK_SPEED_KMH

    # 寄り道滞在見積もり（選択カテゴリのうち最大2〜3箇所分の合計、ただし過剰にならないよう上限あり）
    raw_stay = 0
    if include_stay_time and categories:
        stays = [POI_CATEGORIES[c]["stay_min"] for c in categories if c in POI_CATEGORIES]
        raw_stay = sum(stays[:3])

    if mode == "distance":
        dist = float(target_distance_km or (10.0 if transport == "drive" else 1.5))
        dist = max(0.3, min(dist, 120.0 if transport == "drive" else 30.0))
        move_min = max(3, int(round((dist / speed_kmh) * 60.0)))
        stay_min = min(raw_stay, max(5, int(move_min * 0.6))) if include_stay_time else 0
        return {
            "target_distance_km": round(dist, 2),
            "target_move_min": move_min,
            "estimated_stay_min": stay_min,
            "total_budget_min": move_min + stay_min,
            "until_summary": None,
        }

    # duration または until_time
    if mode == "until_time":
        if not until_time or ":" not in until_time:
            raise ValueError("終了時刻は HH:MM 形式で指定してください（例: 15:30）")
        if current_time_iso:
            try:
                now = datetime.fromisoformat(current_time_iso.replace("Z", "+00:00"))
            except ValueError:
                now = datetime.now(JST)
        else:
            now = datetime.now(JST)

        hour_s, min_s = until_time.split(":", 1)
        target_dt = now.replace(hour=int(hour_s), minute=int(min_s), second=0, microsecond=0)
        if target_dt <= now:
            # 少し前または日付跨ぎの場合、翌日とみなす（最大24時間）
            target_dt = target_dt + timedelta(days=1)

        available_min = int((target_dt - now).total_seconds() // 60)
        usable_min = available_min - max(0, buffer_min)
        if usable_min < 8:
            raise ValueError(
                f"指定時刻まで残り{available_min}分（余裕{buffer_min}分を除く）のため、"
                "ルート作成にはもう少し時間が必要です。余裕時間を短くするか時刻を調整してください。"
            )
        # 長時間すぎる場合の上限（散歩は4時間、ドライブは6時間）
        max_min = 360 if transport == "drive" else 240
        total_min = min(usable_min, max_min)
        until_summary = f"{until_time}まで（余裕{buffer_min}分前着 / 約{total_min}分プラン）"
    else:
        total_min = int(target_duration_min or 30)
        total_min = max(8, min(total_min, 360 if transport == "drive" else 240))
        until_summary = None

    stay_min = min(raw_stay, int(total_min * 0.42)) if include_stay_time else 0
    move_min = max(6, total_min - stay_min)
    dist = (move_min / 60.0) * speed_kmh
    dist = max(0.35, min(dist, 120.0 if transport == "drive" else 25.0))

    return {
        "target_distance_km": round(dist, 2),
        "target_move_min": move_min,
        "estimated_stay_min": stay_min,
        "total_budget_min": total_min,
        "until_summary": until_summary,
    }


def _build_loop_anchors(
    start_lat: float,
    start_lon: float,
    bearing: float,
    radius_km: float,
    clockwise: bool,
    num_anchors: int = 2,
) -> List[Tuple[float, float]]:
    """自宅→自宅の周回ルート用の骨格アンカー座標を生成する"""
    sign = 1.0 if clockwise else -1.0
    if num_anchors == 2:
        b1 = (bearing - sign * random.uniform(22.0, 38.0)) % 360.0
        b2 = (bearing + sign * random.uniform(28.0, 48.0)) % 360.0
        p1 = destination_point(start_lat, start_lon, b1, radius_km * random.uniform(0.92, 1.08))
        p2 = destination_point(start_lat, start_lon, b2, radius_km * random.uniform(0.92, 1.08))
        return [p1, p2]

    b1 = (bearing - sign * random.uniform(42.0, 58.0)) % 360.0
    b2 = bearing % 360.0
    b3 = (bearing + sign * random.uniform(42.0, 58.0)) % 360.0
    p1 = destination_point(start_lat, start_lon, b1, radius_km * random.uniform(0.85, 1.02))
    p2 = destination_point(start_lat, start_lon, b2, radius_km * random.uniform(1.00, 1.15))
    p3 = destination_point(start_lat, start_lon, b3, radius_km * random.uniform(0.85, 1.02))
    return [p1, p2, p3]


def _build_oneway_anchors(
    start_lat: float,
    start_lon: float,
    end_lat: float,
    end_lon: float,
    target_distance_km: float,
    side_sign: float,
) -> List[Tuple[float, float]]:
    """スタート→別ゴールで、指定距離に合わせて寄り道膨らみアンカーを作る"""
    direct_km = haversine_km(start_lat, start_lon, end_lat, end_lon)
    extra_km = max(0.0, target_distance_km - direct_km * 1.25)
    if extra_km < 0.25:
        mid_lat = (start_lat + end_lat) / 2.0
        mid_lon = (start_lon + end_lon) / 2.0
        return [(mid_lat, mid_lon)]

    base_bearing = initial_bearing(start_lat, start_lon, end_lat, end_lon)
    perp_bearing = (base_bearing + side_sign * 90.0) % 360.0
    detour_offset = min(extra_km * 0.42, max(0.3, target_distance_km * 0.35))

    mid_lat = (start_lat + end_lat) / 2.0
    mid_lon = (start_lon + end_lon) / 2.0
    p_mid = destination_point(mid_lat, mid_lon, perp_bearing, detour_offset)
    return [p_mid]


def _select_waypoints_for_anchors(
    anchors: List[Tuple[float, float]],
    pois: List[Dict[str, Any]],
    road_anchors: List[Dict[str, Any]],
    requested_categories: List[str],
    prefer_major_roads: bool,
    bright_night: bool,
    quiet_streets: bool,
    search_tolerance_km: float,
) -> Tuple[List[Tuple[float, float]], List[Dict[str, Any]]]:
    """
    骨格アンカー周辺から、希望カテゴリのPOI・大通り/明るい道路アンカーをバランス良く選び、
    OSRMに渡す経由座標リストと、表示用の寄り道スポットリストを返す。
    """
    used_poi_ids = set()
    used_categories = set()
    selected_coords: List[Tuple[float, float]] = []
    selected_stops: List[Dict[str, Any]] = []

    for anchor_lat, anchor_lon in anchors:
        best_poi: Optional[Dict[str, Any]] = None
        best_score = -9999.0

        # まず希望POIから候補を評価
        for poi in pois:
            if poi["id"] in used_poi_ids:
                continue
            dist = haversine_km(anchor_lat, anchor_lon, poi["lat"], poi["lon"])
            if dist > search_tolerance_km:
                continue

            score = 10.0 - (dist / max(0.15, search_tolerance_km)) * 6.5

            # ユーザーが明示的に選んだカテゴリを強く優遇
            if poi["user_requested"]:
                score += 4.5
                # まだ通っていないカテゴリならボーナス（コンビニ＋公園のように多様化）
                if poi["category"] not in used_categories:
                    score += 3.0
            else:
                # 夜間モード補助のコンビニ等
                score += 1.0 if bright_night else -2.0

            if bright_night:
                score += poi.get("bright_bonus", 0.0)
                if poi.get("is_24h"):
                    score += 2.0
                if poi.get("is_lit"):
                    score += 1.5
                # 夜間は暗くなりやすい公園中心部の優先度を下げる（他候補があればそちらへ）
                if poi["category"] == "park" and len(requested_categories) > 1:
                    score -= 2.5

            # 毎回同じPOIばかりにならないよう適度にランダムゆらぎを加える
            score += random.uniform(-1.4, 1.4)

            if score > best_score:
                best_score = score
                best_poi = poi

        if best_poi is not None:
            used_poi_ids.add(best_poi["id"])
            used_categories.add(best_poi["category"])
            selected_coords.append((best_poi["lat"], best_poi["lon"]))
            selected_stops.append(best_poi)
            continue

        # 近くに希望POIがなければ、大通り/明るい道アンカーを優先活用
        if (prefer_major_roads or bright_night) and not quiet_streets and road_anchors:
            best_road = None
            best_road_score = -9999.0
            for ra in road_anchors:
                dist = haversine_km(anchor_lat, anchor_lon, ra["lat"], ra["lon"])
                if dist > search_tolerance_km * 1.1:
                    continue
                rscore = 8.0 - (dist / max(0.15, search_tolerance_km)) * 5.0
                if bright_night and ra.get("is_lit"):
                    rscore += 3.0
                if prefer_major_roads and ra.get("is_major"):
                    rscore += 2.5
                rscore += random.uniform(-1.0, 1.0)
                if rscore > best_road_score:
                    best_road_score = rscore
                    best_road = ra

            if best_road is not None:
                selected_coords.append((best_road["lat"], best_road["lon"]))
                continue

        # どちらも無ければ骨格アンカー座標そのままを使う
        selected_coords.append((anchor_lat, anchor_lon))

    # もし希望カテゴリが多くてまだ入っていない重要カテゴリがあれば、ルート上に1件追加寄り道
    if len(requested_categories) >= 2 and len(selected_stops) < min(3, len(requested_categories)):
        missing_cats = [c for c in requested_categories if c not in used_categories]
        if missing_cats and anchors:
            mid_anchor = anchors[len(anchors) // 2]
            extra_candidates = [
                p
                for p in pois
                if p["id"] not in used_poi_ids
                and p["category"] in missing_cats
                and haversine_km(mid_anchor[0], mid_anchor[1], p["lat"], p["lon"]) <= search_tolerance_km * 1.15
            ]
            if extra_candidates:
                pick = random.choice(extra_candidates[:5])
                insert_idx = max(1, len(selected_coords) // 2)
                selected_coords.insert(insert_idx, (pick["lat"], pick["lon"]))
                selected_stops.insert(min(insert_idx, len(selected_stops)), pick)

    return selected_coords, selected_stops


def _translate_maneuver(step: Dict[str, Any]) -> str:
    maneuver = step.get("maneuver", {})
    m_type = maneuver.get("type", "")
    modifier = maneuver.get("modifier", "")
    road = step.get("name") or ""
    dist_m = int(round(step.get("distance", 0)))

    dist_text = f"{dist_m}m" if dist_m < 1000 else f"{dist_m / 1000:.1f}km"
    road_part = f"（{road}）" if road else ""

    mod_map = {
        "left": "左折",
        "right": "右折",
        "slight left": "斜め左へ",
        "slight right": "斜め右へ",
        "sharp left": "大きく左折",
        "sharp right": "大きく右折",
        "straight": "直進",
        "uturn": "Uターン",
    }
    dir_ja = mod_map.get(modifier, "進む")

    if m_type == "depart":
        return f"出発して{road_part} {dist_text} 進む"
    if m_type == "arrive":
        return "目的地（または経由地）に到着"
    if m_type in ("turn", "end of road", "fork", "merge", "on ramp", "off ramp"):
        return f"{dir_ja}{road_part}し、{dist_text} 進む"
    if m_type in ("roundabout", "rotary"):
        exit_num = maneuver.get("exit")
        exit_str = f"{exit_num}番目の出口へ" if exit_num else "出る"
        return f"ロータリーを{exit_str}{road_part}（{dist_text}）"
    if m_type == "continue":
        return f"{road_part}そのまま{dir_ja}して {dist_text} 進む"
    return f"{road_part}{dist_text} 進む"


def _extract_instructions(osrm_route: Dict[str, Any], max_steps: int = 35) -> List[Dict[str, Any]]:
    instructions: List[Dict[str, Any]] = []
    for leg_idx, leg in enumerate(osrm_route.get("legs", [])):
        for step in leg.get("steps", []):
            dist_m = int(round(step.get("distance", 0)))
            m_type = step.get("maneuver", {}).get("type", "")
            if dist_m < 12 and m_type not in ("depart", "arrive"):
                continue
            loc = step.get("maneuver", {}).get("location")
            instructions.append(
                {
                    "leg": leg_idx + 1,
                    "text": _translate_maneuver(step),
                    "distance_m": dist_m,
                    "lat": loc[1] if loc and len(loc) == 2 else None,
                    "lon": loc[0] if loc and len(loc) == 2 else None,
                }
            )
            if len(instructions) >= max_steps:
                return instructions
    return instructions


def _build_google_maps_url(
    start: Tuple[float, float],
    end: Tuple[float, float],
    waypoints: List[Tuple[float, float]],
    transport: str,
) -> str:
    params: Dict[str, str] = {
        "api": "1",
        "origin": f"{start[0]:.6f},{start[1]:.6f}",
        "destination": f"{end[0]:.6f},{end[1]:.6f}",
        "travelmode": "driving" if transport == "drive" else "walking",
    }
    if waypoints:
        params["waypoints"] = "|".join(f"{lat:.6f},{lon:.6f}" for lat, lon in waypoints[:8])
    return f"https://www.google.com/maps/dir/?{urlencode(params)}"


def _build_route_title(
    bearing: float,
    transport: str,
    distance_km: float,
    stops: List[Dict[str, Any]],
    is_loop: bool,
    bright_night: bool,
    prefer_major_roads: bool,
) -> str:
    dir_name = bearing_to_japanese(bearing)
    mode_word = "ドライブ" if transport == "drive" else "散歩"
    night_prefix = "夜道安心・" if bright_night else ("大通り・" if prefer_major_roads else "")
    loop_word = f"{dir_name}まわり" if is_loop else "寄り道"

    if stops:
        unique_labels: List[str] = []
        for s in stops:
            if s["category_label"] not in unique_labels:
                unique_labels.append(s["category_label"])
        stop_part = "・".join(unique_labels[:2]) + "経由 "
    else:
        stop_part = ""

    return f"{night_prefix}{loop_word} {stop_part}{distance_km:.1f}km {mode_word}"


def _build_fallback_geometry(coords: List[Tuple[float, float]]) -> Dict[str, Any]:
    """OSRM API が一時的に到達できない場合でもアプリが止まらないための直線フォールバック"""
    total_km = 0.0
    for i in range(len(coords) - 1):
        total_km += haversine_km(coords[i][0], coords[i][1], coords[i + 1][0], coords[i + 1][1])
    return {
        "geometry": {
            "type": "LineString",
            "coordinates": [[lon, lat] for lat, lon in coords],
        },
        "distance": total_km * 1000.0,
        "duration": (total_km / WALK_SPEED_KMH) * 3600.0,
        "legs": [],
        "_fallback": True,
    }


async def generate_random_route(req: Dict[str, Any]) -> Dict[str, Any]:
    """
    ユーザーの条件に基づき、毎回異なるランダムな散歩・ドライブルートを生成するメインエンジン。
    """
    start_lat = float(req["start_lat"])
    start_lon = float(req["start_lon"])
    is_loop = bool(req.get("is_loop", True))
    end_lat = start_lat if is_loop else float(req.get("end_lat", start_lat))
    end_lon = start_lon if is_loop else float(req.get("end_lon", start_lon))

    transport = req.get("transport", "walk")
    if transport not in ("walk", "drive"):
        transport = "walk"

    mode = req.get("mode", "distance")
    categories = [c for c in req.get("categories", []) if c in POI_CATEGORIES]
    prefer_major_roads = bool(req.get("prefer_major_roads", False))
    bright_night = bool(req.get("bright_night", False))
    quiet_streets = bool(req.get("quiet_streets", False))
    include_stay_time = bool(req.get("include_stay_time", True))
    exclude_bearings = [float(b) for b in req.get("exclude_bearings", [])]

    budget = compute_target_budget(
        mode=mode,
        transport=transport,
        target_distance_km=req.get("target_distance_km"),
        target_duration_min=req.get("target_duration_min"),
        until_time=req.get("until_time"),
        current_time_iso=req.get("current_time_iso"),
        buffer_min=int(req.get("buffer_min", 10)),
        categories=categories,
        include_stay_time=include_stay_time,
    )
    target_km = budget["target_distance_km"]

    # POI と道路データの検索中心・半径
    if is_loop:
        search_center_lat, search_center_lon = start_lat, start_lon
        search_radius_m = int(min(max(target_km * 480.0, 420.0), 18000.0))
    else:
        search_center_lat = (start_lat + end_lat) / 2.0
        search_center_lon = (start_lon + end_lon) / 2.0
        direct_km = haversine_km(start_lat, start_lon, end_lat, end_lon)
        search_radius_m = int(min(max(max(target_km, direct_km) * 550.0, 500.0), 18000.0))

    osm_data = await fetch_pois_and_roads(
        center_lat=search_center_lat,
        center_lon=search_center_lon,
        radius_m=search_radius_m,
        categories=categories,
        need_major_roads=prefer_major_roads,
        need_lit_roads=bright_night,
    )
    pois = osm_data["pois"]
    road_anchors = osm_data["road_anchors"]

    # 今回の方角をランダム決定（直近と被らないように）
    chosen_bearing = pick_fresh_bearing(exclude_bearings)
    clockwise = random.choice([True, False])
    num_anchors = 3 if target_km >= (8.0 if transport == "drive" else 2.8) else 2

    # 距離合わせイテレーション（最大3回）
    loop_factor = 3.55 if transport == "drive" else 3.85
    anchor_radius_km = max(0.16, target_km / loop_factor)

    best_result: Optional[Dict[str, Any]] = None
    best_error = float("inf")

    for attempt in range(3):
        if is_loop:
            anchors = _build_loop_anchors(
                start_lat,
                start_lon,
                chosen_bearing,
                anchor_radius_km,
                clockwise=clockwise,
                num_anchors=num_anchors,
            )
            tol_km = max(0.22, anchor_radius_km * 0.72)
        else:
            side_sign = 1.0 if clockwise else -1.0
            anchors = _build_oneway_anchors(
                start_lat,
                start_lon,
                end_lat,
                end_lon,
                target_km * (1.0 if attempt == 0 else (anchor_radius_km * loop_factor / max(target_km, 0.3))),
                side_sign=side_sign,
            )
            tol_km = max(0.25, target_km * 0.35)

        waypoint_coords, selected_stops = _select_waypoints_for_anchors(
            anchors=anchors,
            pois=pois,
            road_anchors=road_anchors,
            requested_categories=categories,
            prefer_major_roads=prefer_major_roads,
            bright_night=bright_night,
            quiet_streets=quiet_streets,
            search_tolerance_km=tol_km,
        )

        full_coords = [(start_lat, start_lon)] + waypoint_coords + [(end_lat, end_lon)]
        osrm_route = await fetch_osrm_route(full_coords, transport=transport)
        if osrm_route is None:
            osrm_route = _build_fallback_geometry(full_coords)

        actual_km = float(osrm_route.get("distance", 0.0)) / 1000.0
        err_ratio = abs(actual_km - target_km) / max(target_km, 0.3)

        if err_ratio < best_error:
            best_error = err_ratio
            best_result = {
                "osrm_route": osrm_route,
                "waypoint_coords": waypoint_coords,
                "selected_stops": selected_stops,
                "actual_km": actual_km,
            }

        # 目標距離の±18%以内に収まったら終了（またはフォールバック時は即終了）
        if err_ratio <= 0.18 or osrm_route.get("_fallback"):
            break

        # 次回の半径を調整
        if actual_km > 0.1:
            scale = max(0.45, min(1.9, target_km / actual_km))
            anchor_radius_km = max(0.14, anchor_radius_km * (0.3 + 0.7 * scale))

    assert best_result is not None
    osrm_route = best_result["osrm_route"]
    waypoint_coords = best_result["waypoint_coords"]
    selected_stops = best_result["selected_stops"]
    actual_km = round(best_result["actual_km"], 2)

    # 所要時間の算出（徒歩は公道距離ベースで現実的な歩行速度を適用）
    if transport == "walk":
        move_min = max(2, int(round((actual_km / WALK_SPEED_KMH) * 60.0)))
    else:
        osrm_dur_min = int(round(float(osrm_route.get("duration", 0.0)) / 60.0))
        fallback_drive_min = max(3, int(round((actual_km / DRIVE_SPEED_KMH) * 60.0)))
        move_min = osrm_dur_min if osrm_dur_min >= 2 else fallback_drive_min

    # 実際に組み込んだ寄り道スポットの滞在時間目安
    actual_stay_min = 0
    if include_stay_time and selected_stops:
        actual_stay_min = sum(int(s.get("stay_min", 5)) for s in selected_stops)
    total_duration_min = move_min + actual_stay_min

    # 到着予想時刻
    if req.get("current_time_iso"):
        try:
            now_dt = datetime.fromisoformat(req["current_time_iso"].replace("Z", "+00:00"))
        except ValueError:
            now_dt = datetime.now(JST)
    else:
        now_dt = datetime.now(JST)
    eta_str = (now_dt + timedelta(minutes=total_duration_min)).strftime("%H:%M")

    # アドバイス・特徴タグ
    tips: List[str] = []
    tags: List[str] = ["ドライブ" if transport == "drive" else "散歩"]
    if is_loop:
        tags.append("周回")
    if prefer_major_roads:
        tags.append("大通り優先")
        tips.append("大通り・幹線道路を優先してルートを組み立てました。")
    if bright_night:
        tags.append("夜間あんしん")
        tips.append("夜間モード：街灯のある道や大通り・明るい店舗付近を優先しています。")
    if quiet_streets:
        tags.append("のんびり道")
    if osrm_route.get("_fallback"):
        tips.append("現在ルートAPIが混雑しているため簡易ルートを表示しています。少し時間をおいて再検索すると詳細道路ルートになります。")
    if categories and not selected_stops:
        tips.append("指定範囲内で条件に合う寄り道スポットが見つかりませんでした。距離を少し伸ばすとヒットしやすくなります。")

    for s in selected_stops:
        if s["category_label"] not in tags:
            tags.append(s["category_label"])

    title = _build_route_title(
        bearing=chosen_bearing,
        transport=transport,
        distance_km=actual_km,
        stops=selected_stops,
        is_loop=is_loop,
        bright_night=bright_night,
        prefer_major_roads=prefer_major_roads,
    )

    instructions = _extract_instructions(osrm_route)
    gmaps_url = _build_google_maps_url(
        start=(start_lat, start_lon),
        end=(end_lat, end_lon),
        waypoints=waypoint_coords,
        transport=transport,
    )

    return {
        "title": title,
        "transport": transport,
        "is_loop": is_loop,
        "bearing": round(chosen_bearing, 1),
        "direction_label": bearing_to_japanese(chosen_bearing),
        "target_distance_km": target_km,
        "distance_km": actual_km,
        "move_duration_min": move_min,
        "stay_duration_min": actual_stay_min,
        "total_duration_min": total_duration_min,
        "eta": eta_str,
        "until_summary": budget["until_summary"],
        "start": {"lat": start_lat, "lon": start_lon, "label": req.get("start_label", "スタート地点")},
        "end": {"lat": end_lat, "lon": end_lon, "label": req.get("end_label", "ゴール地点")},
        "stops": selected_stops,
        "geometry": osrm_route.get("geometry"),
        "instructions": instructions,
        "google_maps_url": gmaps_url,
        "tags": tags,
        "tips": tips,
        "is_fallback": bool(osrm_route.get("_fallback", False)),
    }
